package io.github.randomglitch.pixelthermal

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Bitmap
import android.graphics.ImageFormat
import android.graphics.Matrix
import android.graphics.Rect
import android.graphics.YuvImage
import android.hardware.camera2.*
import android.hardware.camera2.params.OutputConfiguration
import android.hardware.camera2.params.SessionConfiguration
import android.media.Image
import android.media.ImageReader
import android.os.Handler
import android.os.HandlerThread
import android.util.Size
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.util.concurrent.Executors

data class DepthMap(
    val width: Int,
    val height: Int,
    val depthMm: IntArray, // 0 = invalid, 1..65535 mm
    val centerM: Float,
    // Affine map from normalized image coords (px/w, py/h) -> depth texture normalized (u, v)
    val u0: Float,
    val v0: Float,
    val duDx: Float,
    val dvDx: Float,
    val duDy: Float,
    val dvDy: Float,
    val validPct: Int = 0,
)

data class VisIntrinsics(
    val fx: Double,
    val fy: Double,
    val cx: Double,
    val cy: Double,
    val width: Int,
    val height: Int,
    val isUndistorted: Boolean,
)

data class VisibleFrame(
    val width: Int,
    val height: Int,
    val timestampNs: Long,
    val exposureNs: Long,
    val focusDistance: Float,
    val nv21: ByteArray,
    val physicalId: String,
    val bitmap: Bitmap,
    val depth: DepthMap? = null,
    val intrinsics: VisIntrinsics? = null,
)

internal object YuvHelpers {
    fun yuv420ToNv21(image: Image): ByteArray {
        val w = image.width
        val h = image.height
        val ySize = w * h
        val uvSize = w * h / 2
        val out = ByteArray(ySize + uvSize)

        val yPlane = image.planes[0]
        val uPlane = image.planes[1]
        val vPlane = image.planes[2]

        copyPlane(yPlane.buffer, yPlane.rowStride, yPlane.pixelStride, w, h, out, 0, 1)
        val uBuf = uPlane.buffer
        val vBuf = vPlane.buffer
        val uStride = uPlane.rowStride
        val uPix = uPlane.pixelStride
        val vStride = vPlane.rowStride
        val vPix = vPlane.pixelStride
        val uRowSpan = (w / 2 - 1) * uPix + 1
        val vRowSpan = (w / 2 - 1) * vPix + 1
        val uRow = ByteArray(uRowSpan)
        val vRow = ByteArray(vRowSpan)
        var dst = ySize
        for (row in 0 until h / 2) {
            val uStart = row * uStride
            val vStart = row * vStride
            val uLen = uRowSpan.coerceAtMost(uBuf.limit() - uStart)
            val vLen = vRowSpan.coerceAtMost(vBuf.limit() - vStart)
            uBuf.position(uStart)
            uBuf.get(uRow, 0, uLen)
            vBuf.position(vStart)
            vBuf.get(vRow, 0, vLen)
            var uIdx = 0
            var vIdx = 0
            for (col in 0 until w / 2) {
                out[dst++] = if (vIdx < vLen) vRow[vIdx] else 0
                out[dst++] = if (uIdx < uLen) uRow[uIdx] else 0
                uIdx += uPix
                vIdx += vPix
            }
        }
        return out
    }

    private fun copyPlane(
        buf: ByteBuffer, rowStride: Int, pixelStride: Int,
        w: Int, h: Int, out: ByteArray, offset: Int, outStep: Int,
    ) {
        var dst = offset
        for (r in 0 until h) {
            buf.position(r * rowStride)
            if (pixelStride == 1 && outStep == 1) {
                buf.get(out, dst, w)
                dst += w
            } else {
                for (c in 0 until w) {
                    out[dst] = buf.get(r * rowStride + c * pixelStride)
                    dst += outStep
                }
            }
        }
    }

    fun nv21ToBitmapFast(nv21: ByteArray, w: Int, h: Int, step: Int): Bitmap {
        val ow = w / step
        val oh = h / step
        val ySize = w * h
        val px = IntArray(ow * oh)
        var dst = 0
        for (oy in 0 until oh) {
            val iy = oy * step
            val yRow = iy * w
            val uvRow = ySize + (iy ushr 1) * w
            for (ox in 0 until ow) {
                val ix = ox * step
                val y = nv21[yRow + ix].toInt() and 0xFF
                val uvIdx = uvRow + (ix and 0xFFFE)
                val v = (nv21[uvIdx].toInt() and 0xFF) - 128
                val u = (nv21[uvIdx + 1].toInt() and 0xFF) - 128
                val r = (y + ((359 * v) shr 8)).coerceIn(0, 255)
                val g = (y - ((88 * u + 183 * v) shr 8)).coerceIn(0, 255)
                val b = (y + ((454 * u) shr 8)).coerceIn(0, 255)
                px[dst++] = (0xFF shl 24) or (r shl 16) or (g shl 8) or b
            }
        }
        val bmp = Bitmap.createBitmap(ow, oh, Bitmap.Config.ARGB_8888)
        bmp.setPixels(px, 0, ow, 0, 0, ow, oh)
        return bmp
    }
}

class PixelCamera2(
    private val context: Context,
    private val onFrameReady: (VisibleFrame) -> Unit,
    private val onStatus: (String) -> Unit,
) {
    private val mgr = context.getSystemService(Context.CAMERA_SERVICE) as CameraManager
    private val readerLock = Any()
    private var thread: HandlerThread? = null
    private var handler: Handler? = null
    private val exec = Executors.newSingleThreadExecutor()
    private var device: CameraDevice? = null
    private var session: CameraCaptureSession? = null
    private var reader: ImageReader? = null
    @Volatile private var stopping = false

    @Volatile var activePhysicalId: String = "2" // Pixel 9 Pro Main (6.90 mm)
    @Volatile var lockFocus: Boolean = true
    @Volatile var focusDistanceD: Float = 0.0f
    @Volatile var latestMetaJson: JSONObject = JSONObject()
        private set
    @Volatile private var lastExpNs: Long = 0L
    @Volatile private var lastFocusD: Float = 0f

    fun detectPhysicalCameras(): Pair<String, String> {
        val c0 = mgr.getCameraCharacteristics("0")
        val ids = c0.physicalCameraIds.toList()
        var mainId = "2"
        var uwId = "3"
        var maxFocalMid = 0f
        var minFocal = Float.MAX_VALUE
        for (pid in ids) {
            val ch = mgr.getCameraCharacteristics(pid)
            val fl = ch.get(CameraCharacteristics.LENS_INFO_AVAILABLE_FOCAL_LENGTHS)?.firstOrNull() ?: continue
            if (fl in 4.5f..9.5f && fl > maxFocalMid) { maxFocalMid = fl; mainId = pid }
            if (fl < minFocal) { minFocal = fl; uwId = pid }
        }
        return mainId to uwId
    }

    fun cameraIntrinsicsJson(physicalId: String): JSONObject {
        val ch = try { mgr.getCameraCharacteristics(physicalId) } catch (_: Exception) { mgr.getCameraCharacteristics("0") }
        val j = JSONObject()
        j.put("physical_id", physicalId)
        ch.get(CameraCharacteristics.LENS_INFO_AVAILABLE_FOCAL_LENGTHS)?.let { j.put("focal_mm", it[0].toDouble()) }
        ch.get(CameraCharacteristics.SENSOR_INFO_PHYSICAL_SIZE)?.let {
            j.put("sensor_mm", JSONArray().put(it.width.toDouble()).put(it.height.toDouble()))
        }
        ch.get(CameraCharacteristics.SENSOR_INFO_PIXEL_ARRAY_SIZE)?.let {
            j.put("pixel_array", JSONArray().put(it.width).put(it.height))
        }
        ch.get(CameraCharacteristics.SENSOR_INFO_ACTIVE_ARRAY_SIZE)?.let { r ->
            j.put("active_array", JSONArray().put(r.left).put(r.top).put(r.right).put(r.bottom))
        }
        ch.get(CameraCharacteristics.LENS_INTRINSIC_CALIBRATION)?.let { arr ->
            val a = JSONArray(); arr.forEach { a.put(it.toDouble()) }; j.put("intrinsic_calibration", a)
        }
        ch.get(CameraCharacteristics.LENS_DISTORTION)?.let { arr ->
            val a = JSONArray(); arr.forEach { a.put(it.toDouble()) }; j.put("distortion", a)
        }
        ch.get(CameraCharacteristics.LENS_POSE_TRANSLATION)?.let { arr ->
            val a = JSONArray(); arr.forEach { a.put(it.toDouble()) }; j.put("pose_translation", a)
        }
        ch.get(CameraCharacteristics.LENS_POSE_ROTATION)?.let { arr ->
            val a = JSONArray(); arr.forEach { a.put(it.toDouble()) }; j.put("pose_rotation", a)
        }
        ch.get(CameraCharacteristics.SENSOR_INFO_TIMESTAMP_SOURCE)?.let { j.put("timestamp_source", it) }
        return j
    }

    @SuppressLint("MissingPermission")
    fun start(physicalId: String) {
        stop()
        stopping = false
        activePhysicalId = physicalId
        val ht = HandlerThread("cam2").also { it.start() }
        thread = ht
        val h = Handler(ht.looper)
        handler = h

        val ch = try { mgr.getCameraCharacteristics(physicalId) } catch (_: Exception) { mgr.getCameraCharacteristics("0") }
        val map = ch.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP)
        val choices = map?.getOutputSizes(ImageFormat.YUV_420_888) ?: arrayOf(Size(1920, 1440))
        // Prefer 4:3 near 1920x1440 / 2040x1536 (full sensor FOV, fast processing)
        val target = choices
            .filter { Math.abs(it.width.toFloat() / it.height - 4f / 3f) < 0.05f && it.width in 1280..2048 }
            .maxByOrNull { it.width } ?: Size(1920, 1440)
        latestMetaJson = cameraIntrinsicsJson(physicalId)
            .put("stream_size", JSONArray().put(target.width).put(target.height))

        val ir = ImageReader.newInstance(target.width, target.height, ImageFormat.YUV_420_888, 3)
        reader = ir

        lastExpNs = 0L
        lastFocusD = 0f

        ir.setOnImageAvailableListener({ r ->
            synchronized(readerLock) {
                if (stopping || r !== reader) return@setOnImageAvailableListener
                val img = try { r.acquireLatestImage() } catch (_: Exception) { null } ?: return@setOnImageAvailableListener
                try {
                    if (stopping) return@setOnImageAvailableListener
                    // Fast direct NV21->ARGB subsample (4x -> 512x384, ~1.5 ms vs ~70 ms JPEG round-trip)
                    val nv21 = YuvHelpers.yuv420ToNv21(img)
                    val bmp = YuvHelpers.nv21ToBitmapFast(nv21, img.width, img.height, 4)
                    onFrameReady(
                        VisibleFrame(img.width, img.height, img.timestamp, lastExpNs, lastFocusD, nv21, physicalId, bmp)
                    )
                } finally {
                    try { img.close() } catch (_: Exception) {}
                }
            }
        }, h)

        val captureCb = object : CameraCaptureSession.CaptureCallback() {
            override fun onCaptureCompleted(
                s: CameraCaptureSession,
                req: CaptureRequest,
                res: TotalCaptureResult,
            ) {
                lastExpNs = res.get(CaptureResult.SENSOR_EXPOSURE_TIME) ?: 0L
                lastFocusD = res.get(CaptureResult.LENS_FOCUS_DISTANCE) ?: 0f
            }
        }

        val stateCb = object : CameraDevice.StateCallback() {
            override fun onOpened(cam: CameraDevice) {
                device = cam
                val outCfg = OutputConfiguration(ir.surface)
                if (physicalId != "0") {
                    try { outCfg.setPhysicalCameraId(physicalId) } catch (_: Exception) {}
                }
                val sessCfg = SessionConfiguration(
                    SessionConfiguration.SESSION_REGULAR,
                    listOf(outCfg),
                    exec,
                    object : CameraCaptureSession.StateCallback() {
                        override fun onConfigured(s: CameraCaptureSession) {
                            session = s
                            val req = cam.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW)
                            req.addTarget(ir.surface)
                            val oisModes = ch.get(CameraCharacteristics.LENS_INFO_AVAILABLE_OPTICAL_STABILIZATION)
                            val hasOis = oisModes?.contains(CaptureRequest.LENS_OPTICAL_STABILIZATION_MODE_OFF) == true
                            if (hasOis) {
                                req.set(CaptureRequest.LENS_OPTICAL_STABILIZATION_MODE, CaptureRequest.LENS_OPTICAL_STABILIZATION_MODE_OFF)
                            }
                            if (lockFocus) {
                                req.set(CaptureRequest.CONTROL_AF_MODE, CaptureRequest.CONTROL_AF_MODE_OFF)
                                req.set(CaptureRequest.LENS_FOCUS_DISTANCE, focusDistanceD)
                            } else {
                                req.set(CaptureRequest.CONTROL_AF_MODE, CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_VIDEO)
                            }
                            s.setRepeatingRequest(req.build(), captureCb, h)
                            val oisTag = if (hasOis) "OIS=OFF" else "noOIS"
                            onStatus("Cam2 phy=$physicalId ${target.width}x${target.height} $oisTag")
                        }
                        override fun onConfigureFailed(s: CameraCaptureSession) {
                            onStatus("Cam2 configure failed (phy=$physicalId)")
                        }
                    }
                )
                cam.createCaptureSession(sessCfg)
            }
            override fun onDisconnected(cam: CameraDevice) { cam.close(); device = null }
            override fun onError(cam: CameraDevice, err: Int) {
                onStatus("Cam2 error $err")
                cam.close(); device = null
            }
        }
        try {
            mgr.openCamera("0", stateCb, h)
        } catch (e: Exception) {
            onStatus("Cam2 open failed: ${e.message}")
        }
    }

    fun stop() {
        stopping = true
        try { session?.close() } catch (_: Exception) {}
        session = null
        try { device?.close() } catch (_: Exception) {}
        device = null
        val oldReader = synchronized(readerLock) {
            val r = reader
            reader = null
            r?.setOnImageAvailableListener(null, null)
            r
        }
        thread?.quitSafely()
        try { thread?.join(1500) } catch (_: Exception) {}
        thread = null
        handler = null
        synchronized(readerLock) {
            try { oldReader?.close() } catch (_: Exception) {}
        }
    }
}

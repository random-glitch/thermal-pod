package io.github.randomglitch.pixelthermal

import android.content.Context
import android.opengl.EGL14
import android.opengl.EGLConfig
import android.opengl.EGLContext
import android.opengl.EGLDisplay
import android.opengl.EGLSurface
import android.opengl.GLES11Ext
import android.opengl.GLES20
import android.os.Handler
import android.os.HandlerThread
import android.os.SystemClock
import android.util.Log
import android.view.Surface
import com.google.ar.core.ArCoreApk
import com.google.ar.core.CameraConfig
import com.google.ar.core.CameraConfigFilter
import com.google.ar.core.Config
import com.google.ar.core.Coordinates2d
import com.google.ar.core.Session
import com.google.ar.core.TrackingState
import com.google.ar.core.exceptions.NotYetAvailableException
import java.util.EnumSet
import kotlin.math.abs

/**
 * Headless EGL pbuffer ARCore Depth provider.
 * Uses Pixel 9 Pro's rear camera via ARCore to supply live per-pixel metric depth
 * (acquireDepthImage16Bits, full 16-bit unsigned mm) alongside the matching CPU YUV frame
 * and live imageIntrinsics.
 */
class ArDepthCamera(
    private val context: Context,
    private val onFrameReady: (VisibleFrame) -> Unit,
    private val onStatus: (String) -> Unit,
) {
    companion object {
        private const val TAG = "ARDEPTH"
    }

    @Volatile var lockFocus: Boolean = true
    @Volatile private var running = false
    private var thread: HandlerThread? = null
    private var handler: Handler? = null

    fun start(displayRotation: Int = Surface.ROTATION_90) {
        if (running && thread?.isAlive == true) return
        running = true
        val ht = HandlerThread("arcore").also { it.start() }
        thread = ht
        val h = Handler(ht.looper)
        handler = h
        h.post { runLoop(displayRotation) }
    }

    fun requestStop() {
        running = false
    }

    fun stop(waitMs: Long = 1000) {
        running = false
        val t = thread
        thread = null
        handler = null
        if (t != null && waitMs > 0) {
            try { t.join(waitMs) } catch (_: Exception) {}
            t.quitSafely()
        }
    }

    private fun runLoop(displayRotation: Int) {
        var eglDisplay: EGLDisplay = EGL14.EGL_NO_DISPLAY
        var eglContext: EGLContext = EGL14.EGL_NO_CONTEXT
        var eglSurface: EGLSurface = EGL14.EGL_NO_SURFACE
        var session: Session? = null
        val texIds = IntArray(1)

        try {
            val avail = ArCoreApk.getInstance().checkAvailability(context)
            Log.i(TAG, "ARCore availability=$avail")
            if (!avail.isSupported) {
                onStatus("ARCore unsupported ($avail)")
                return
            }

            // Create minimal 1x1 EGL ES 2.0 pbuffer context for ARCore camera texture
            eglDisplay = EGL14.eglGetDisplay(EGL14.EGL_DEFAULT_DISPLAY)
            val vers = IntArray(2)
            if (!EGL14.eglInitialize(eglDisplay, vers, 0, vers, 1)) {
                onStatus("EGL init failed")
                return
            }
            val cfgAttribs = intArrayOf(
                EGL14.EGL_RENDERABLE_TYPE, EGL14.EGL_OPENGL_ES2_BIT,
                EGL14.EGL_SURFACE_TYPE, EGL14.EGL_PBUFFER_BIT,
                EGL14.EGL_RED_SIZE, 8,
                EGL14.EGL_GREEN_SIZE, 8,
                EGL14.EGL_BLUE_SIZE, 8,
                EGL14.EGL_NONE,
            )
            val configs = arrayOfNulls<EGLConfig>(1)
            val numCfg = IntArray(1)
            EGL14.eglChooseConfig(eglDisplay, cfgAttribs, 0, configs, 0, 1, numCfg, 0)
            val cfg = configs[0] ?: run { onStatus("No EGL config"); return }
            eglContext = EGL14.eglCreateContext(
                eglDisplay, cfg, EGL14.EGL_NO_CONTEXT,
                intArrayOf(EGL14.EGL_CONTEXT_CLIENT_VERSION, 2, EGL14.EGL_NONE), 0
            )
            eglSurface = EGL14.eglCreatePbufferSurface(
                eglDisplay, cfg,
                intArrayOf(EGL14.EGL_WIDTH, 1, EGL14.EGL_HEIGHT, 1, EGL14.EGL_NONE), 0
            )
            if (!EGL14.eglMakeCurrent(eglDisplay, eglSurface, eglSurface, eglContext)) {
                onStatus("eglMakeCurrent failed")
                return
            }

            GLES20.glGenTextures(1, texIds, 0)
            GLES20.glBindTexture(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, texIds[0])
            GLES20.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_LINEAR)
            GLES20.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES20.GL_TEXTURE_MAG_FILTER, GLES20.GL_LINEAR)

            session = Session(context)
            if (!session.isDepthModeSupported(Config.DepthMode.AUTOMATIC)) {
                onStatus("ARCore Depth unsupported")
                return
            }

            // Pick a 4:3 CPU image config (prefer 640x480 for fast per-pixel warp + low latency)
            val filter = CameraConfigFilter(session).apply {
                facingDirection = CameraConfig.FacingDirection.BACK
                targetFps = EnumSet.of(CameraConfig.TargetFps.TARGET_FPS_30)
            }
            val configsList = session.getSupportedCameraConfigs(filter)
            for (cc in configsList) {
                Log.i(TAG, "cfg id=${cc.cameraId} img=${cc.imageSize} tex=${cc.textureSize} depth=${cc.depthSensorUsage}")
            }
            val chosen = configsList
                .filter { abs(it.imageSize.width.toFloat() / it.imageSize.height - 4f / 3f) < 0.08f }
                .minByOrNull { abs(it.imageSize.width - 640) }
                ?: configsList.firstOrNull()
            if (chosen != null) {
                session.cameraConfig = chosen
                Log.i(TAG, "Selected ARCore cfg img=${chosen.imageSize} tex=${chosen.textureSize}")
            }

            val config = Config(session).apply {
                depthMode = Config.DepthMode.AUTOMATIC
                focusMode = if (lockFocus) Config.FocusMode.FIXED else Config.FocusMode.AUTO
                updateMode = Config.UpdateMode.LATEST_CAMERA_IMAGE
                lightEstimationMode = Config.LightEstimationMode.DISABLED
                planeFindingMode = Config.PlaneFindingMode.DISABLED
            }
            session.configure(config)
            session.setCameraTextureName(texIds[0])
            session.setDisplayGeometry(displayRotation, 2142, 960)
            session.resume()

            var loggedIntr = false
            var loggedDepth = false
            var frameCount = 0
            var lastStatusMs = 0L
            val srcPts = FloatArray(6)
            val dstPts = FloatArray(6)

            onStatus("ARCore starting…")

            while (running) {
                val frame = try {
                    session.update()
                } catch (e: Exception) {
                    Log.w(TAG, "session.update err: ${e.message}")
                    Thread.sleep(20)
                    continue
                }
                val ts = frame.timestamp
                if (ts == 0L) {
                    Thread.sleep(10)
                    continue
                }

                val cam = frame.camera
                val intr = cam.imageIntrinsics
                val fl = intr.focalLength
                val pp = intr.principalPoint
                val dims = intr.imageDimensions
                if (!loggedIntr && dims[0] > 0) {
                    val nowBoot = SystemClock.elapsedRealtimeNanos()
                    Log.i(TAG, "ARCore intr img=${dims[0]}x${dims[1]} f=(${fl[0]},${fl[1]}) c=(${pp[0]},${pp[1]}) tsDeltaMs=${(nowBoot - ts) / 1e6}")
                    loggedIntr = true
                }

                var depthMap: DepthMap? = null
                try {
                    val dImg = frame.acquireRawDepthImage16Bits()
                    val cImg = try { frame.acquireRawDepthConfidenceImage() } catch (_: Exception) { null }
                    try {
                        val dw = dImg.width
                        val dh = dImg.height
                        val dPlane = dImg.planes[0]
                        val dBuf = dPlane.buffer
                        val dRowStride = dPlane.rowStride
                        val dPixStride = dPlane.pixelStride
                        val cPlane = cImg?.planes?.get(0)
                        val cBuf = cPlane?.buffer
                        val cRowStride = cPlane?.rowStride ?: 0
                        val cPixStride = cPlane?.pixelStride ?: 0

                        val arr = IntArray(dw * dh)
                        var mn = 65535
                        var mx = 0
                        var confCnt = 0
                        for (r in 0 until dh) {
                            val dBase = r * dRowStride
                            val cBase = r * cRowStride
                            val dstBase = r * dw
                            for (c in 0 until dw) {
                                val off = dBase + c * dPixStride
                                val lo = dBuf.get(off).toInt() and 0xFF
                                val hi = dBuf.get(off + 1).toInt() and 0xFF
                                val mm = lo or (hi shl 8)
                                val conf = if (cBuf != null) (cBuf.get(cBase + c * cPixStride).toInt() and 0xFF) else 255
                                if (mm in 250..15000 && conf >= 180) {
                                    arr[dstBase + c] = mm
                                    confCnt++
                                    if (mm < mn) mn = mm
                                    if (mm > mx) mx = mm
                                } else {
                                    arr[dstBase + c] = 0
                                }
                            }
                        }
                        srcPts[0] = 0f; srcPts[1] = 0f
                        srcPts[2] = dims[0].toFloat(); srcPts[3] = 0f
                        srcPts[4] = 0f; srcPts[5] = dims[1].toFloat()
                        frame.transformCoordinates2d(
                            Coordinates2d.IMAGE_PIXELS, srcPts,
                            Coordinates2d.TEXTURE_NORMALIZED, dstPts
                        )
                        val u0 = dstPts[0]; val v0 = dstPts[1]
                        val duDx = dstPts[2] - u0; val dvDx = dstPts[3] - v0
                        val duDy = dstPts[4] - u0; val dvDy = dstPts[5] - v0

                        val cu = u0 + 0.5f * duDx + 0.5f * duDy
                        val cv = v0 + 0.5f * dvDx + 0.5f * dvDy
                        val cxD = (cu * dw).toInt().coerceIn(0, dw - 1)
                        val cyD = (cv * dh).toInt().coerceIn(0, dh - 1)
                        val cMm = arr[cyD * dw + cxD]
                        val cM = if (cMm > 0) cMm / 1000f else Float.NaN

                        if (!loggedDepth && confCnt > 50) {
                            Log.i(TAG, "ARCore rawDepth ${dw}x${dh} conf=$confCnt/${dw * dh} range=[$mn..$mx]mm ctr=$cMm uv0=($u0,$v0) dv=($duDy,$dvDy)")
                            loggedDepth = true
                        }
                        // Expose raw depth map with confident pixels only (0 = fall back to manual Z slider)
                        val pct = (confCnt * 100) / (dw * dh).coerceAtLeast(1)
                        depthMap = DepthMap(dw, dh, arr, cM, u0, v0, duDx, dvDx, duDy, dvDy, pct)
                    } finally {
                        try { cImg?.close() } catch (_: Exception) {}
                        dImg.close()
                    }
                } catch (_: NotYetAvailableException) {
                    // Depth warms up after slight phone motion
                } catch (e: Exception) {
                    Log.w(TAG, "rawDepth err: ${e.message}")
                }

                try {
                    val cImg = frame.acquireCameraImage()
                    try {
                        val nv21 = YuvHelpers.yuv420ToNv21(cImg)
                        val step = if (cImg.width > 960) 2 else 1
                        val bmp = YuvHelpers.nv21ToBitmapFast(nv21, cImg.width, cImg.height, step)
                        val visIntr = VisIntrinsics(
                            fx = fl[0].toDouble(),
                            fy = fl[1].toDouble(),
                            cx = pp[0].toDouble(),
                            cy = pp[1].toDouble(),
                            width = dims[0],
                            height = dims[1],
                            isUndistorted = false,
                        )
                        onFrameReady(
                            VisibleFrame(
                                width = cImg.width,
                                height = cImg.height,
                                timestampNs = ts,
                                exposureNs = 0L,
                                focusDistance = 0f,
                                nv21 = nv21,
                                physicalId = chosen?.cameraId ?: "2",
                                bitmap = bmp,
                                depth = depthMap,
                                intrinsics = visIntr,
                            )
                        )
                        frameCount++
                    } finally {
                        cImg.close()
                    }
                } catch (_: NotYetAvailableException) {
                } catch (e: Exception) {
                    Log.w(TAG, "cam img err: ${e.message}")
                }

                val nowMs = SystemClock.uptimeMillis()
                if (nowMs - lastStatusMs >= 1000L) {
                    val trk = if (cam.trackingState == TrackingState.TRACKING) "TRK" else cam.trackingState.name.take(4)
                    val dStr = if (depthMap != null && depthMap.validPct > 0) {
                        val c = if (!depthMap.centerM.isNaN()) String.format(java.util.Locale.US, " %.2fm", depthMap.centerM) else ""
                        "d=${depthMap.validPct}%$c"
                    } else "move.."
                    onStatus("AR $trk $dStr ${dims[0]}x${dims[1]}")
                    lastStatusMs = nowMs
                }
                Thread.sleep(8)
            }
        } catch (e: Exception) {
            Log.e(TAG, "ARCore failed: ${e.message}", e)
            onStatus("ARCore err: ${e.message?.take(40)}")
        } finally {
            try { session?.pause() } catch (_: Exception) {}
            try { session?.close() } catch (_: Exception) {}
            if (texIds[0] != 0) try { GLES20.glDeleteTextures(1, texIds, 0) } catch (_: Exception) {}
            if (eglDisplay !== EGL14.EGL_NO_DISPLAY) {
                EGL14.eglMakeCurrent(eglDisplay, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_CONTEXT)
                if (eglSurface !== EGL14.EGL_NO_SURFACE) EGL14.eglDestroySurface(eglDisplay, eglSurface)
                if (eglContext !== EGL14.EGL_NO_CONTEXT) EGL14.eglDestroyContext(eglDisplay, eglContext)
                EGL14.eglTerminate(eglDisplay)
            }
            Log.i(TAG, "ARCore stopped")
        }
    }
}

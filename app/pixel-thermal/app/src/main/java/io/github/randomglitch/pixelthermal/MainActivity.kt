package io.github.randomglitch.pixelthermal

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.ImageFormat
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.Rect
import android.graphics.YuvImage
import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.Executors

class MainActivity : ComponentActivity() {
    private lateinit var p2: P2ProUvc
    private lateinit var cam2: PixelCamera2
    private lateinit var arCam: ArDepthCamera
    private var calib: StereoCalib? = null
    private val saveExec = Executors.newSingleThreadExecutor()

    private val thFrame = mutableStateOf<ThermalFrame?>(null)
    private val visFrame = mutableStateOf<VisibleFrame?>(null)
    private val thStatus = mutableStateOf("P2 idle")
    private val camStatus = mutableStateOf("Cam2 idle")
    private val savedCount = mutableStateOf(0)
    private val burstActive = mutableStateOf(false)
    private val activeCam = mutableStateOf("main")
    private val arEnabled = mutableStateOf(true)
    private val viewMode = mutableStateOf("msx") // side | blend | msx | depth | th
    private val thRotDeg = mutableStateOf(0)
    private val blendAlpha = mutableStateOf(0.50f)
    private val edgeGain = mutableStateOf(1.20f)
    private val invDepthM = mutableStateOf(1.00f) // 1/Z (m^-1): 0=inf, 1=1.0m, 2.5=0.4m
    private val blendScale = mutableStateOf(0.90f)
    private val blendDx = mutableStateOf(0f)
    private val blendDy = mutableStateOf(0f)
    private val afLock = mutableStateOf(true)

    private var mainId = "2"
    private var uwId = "3"
    private var sessionDir: File? = null
    private var manifestFile: File? = null
    private var pairIdx = 0

    private val permLauncher = registerForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        if (ok) startVisibleCamera()
        else camStatus.value = "CAMERA permission denied"
    }

    private fun startVisibleCamera() {
        stopVisibleCamera()
        if (arEnabled.value && activeCam.value == "main") {
            arCam.lockFocus = afLock.value
            val rot = if (android.os.Build.VERSION.SDK_INT >= 30) display?.rotation ?: android.view.Surface.ROTATION_90 else android.view.Surface.ROTATION_90
            arCam.start(rot)
        } else {
            cam2.lockFocus = afLock.value
            cam2.start(if (activeCam.value == "main") mainId else uwId)
        }
    }

    private fun stopVisibleCamera() {
        arCam.stop(waitMs = 1000)
        cam2.stop()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)

        val prefs = getSharedPreferences("pixel_thermal", Context.MODE_PRIVATE)
        thRotDeg.value = prefs.getInt("rot", 0)
        blendAlpha.value = prefs.getFloat("alpha", 0.50f)
        edgeGain.value = prefs.getFloat("edge", 1.20f)
        invDepthM.value = prefs.getFloat("invZ", 1.00f)
        blendScale.value = prefs.getFloat("scale", 0.90f)
        blendDx.value = prefs.getFloat("dx", 0f)
        blendDy.value = prefs.getFloat("dy", 0f)
        arEnabled.value = prefs.getBoolean("ar", true)
        viewMode.value = prefs.getString("mode", "msx") ?: "msx"

        calib = try { StereoCalib.load(this) } catch (_: Exception) { null }

        p2 = P2ProUvc(
            context = this,
            onFrameReady = { f -> runOnUiThread { thFrame.value = f } },
            onStatus = { s -> runOnUiThread { thStatus.value = s } },
        )
        cam2 = PixelCamera2(
            context = this,
            onFrameReady = { f -> runOnUiThread { visFrame.value = f } },
            onStatus = { s -> runOnUiThread { camStatus.value = s } },
        )
        arCam = ArDepthCamera(
            context = this,
            onFrameReady = { f -> runOnUiThread { visFrame.value = f } },
            onStatus = { s -> runOnUiThread { camStatus.value = s } },
        )
        val (mId, uId) = cam2.detectPhysicalCameras()
        mainId = mId
        uwId = uId

        setContent {
            MaterialTheme(colorScheme = darkColorScheme()) {
                AppUi()
            }
        }
    }

    override fun onResume() {
        super.onResume()
        android.util.Log.i("PTLIFE", "onResume hash=${System.identityHashCode(this)} ar=${arEnabled.value}")
        p2.start()
        if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
            startVisibleCamera()
        } else {
            permLauncher.launch(Manifest.permission.CAMERA)
        }
    }

    override fun onPause() {
        super.onPause()
        android.util.Log.i("PTLIFE", "onPause hash=${System.identityHashCode(this)}")
        burstActive.value = false
        val prefs = getSharedPreferences("pixel_thermal", Context.MODE_PRIVATE)
        prefs.edit()
            .putInt("rot", thRotDeg.value)
            .putFloat("alpha", blendAlpha.value)
            .putFloat("edge", edgeGain.value)
            .putFloat("invZ", invDepthM.value)
            .putFloat("scale", blendScale.value)
            .putFloat("dx", blendDx.value)
            .putFloat("dy", blendDy.value)
            .putBoolean("ar", arEnabled.value)
            .putString("mode", viewMode.value)
            .apply()
        // Signal both threads to stop in parallel so onPause doesn't wait sequentially
        arCam.requestStop()
        p2.requestStop()
        stopVisibleCamera()
        p2.stop()
    }

    override fun onDestroy() {
        super.onDestroy()
        p2.destroy()
    }

    private fun ensureSession(): File {
        sessionDir?.let { return it }
        val stamp = SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US).format(Date())
        val dir = File(getExternalFilesDir(null), "captures/$stamp").also { it.mkdirs() }
        val mf = File(dir, "manifest.jsonl")
        File(dir, "camera_meta.json").writeText(cam2.latestMetaJson.toString(2))
        sessionDir = dir
        manifestFile = mf
        pairIdx = 0
        return dir
    }

    private fun savePair() {
        val tf = thFrame.value ?: return
        val vf = visFrame.value ?: return
        val dir = ensureSession()
        val mf = manifestFile ?: return
        val idx = pairIdx++
        val u16 = tf.tempU16?.copyOf()
        val nv21 = vf.nv21.copyOf()
        val depthCopy = vf.depth?.depthMm?.copyOf()
        val depthW = vf.depth?.width ?: 0
        val depthH = vf.depth?.height ?: 0
        val depthCtr = vf.depth?.centerM ?: Float.NaN
        saveExec.execute {
            if (u16 != null) {
                val bb = ByteBuffer.allocate(u16.size * 2).order(ByteOrder.LITTLE_ENDIAN)
                for (s in u16) bb.putShort(s)
                FileOutputStream(File(dir, String.format(Locale.US, "th_%04d.u16", idx))).use { it.write(bb.array()) }
            }
            if (depthCopy != null) {
                val bb = ByteBuffer.allocate(depthCopy.size * 2).order(ByteOrder.LITTLE_ENDIAN)
                for (mm in depthCopy) bb.putShort(mm.coerceIn(0, 65535).toShort())
                FileOutputStream(File(dir, String.format(Locale.US, "depth_%04d.u16", idx))).use { it.write(bb.array()) }
            }
            val yuv = YuvImage(nv21, ImageFormat.NV21, vf.width, vf.height, null)
            FileOutputStream(File(dir, String.format(Locale.US, "vis_%04d.jpg", idx))).use {
                yuv.compressToJpeg(Rect(0, 0, vf.width, vf.height), 94, it)
            }
            val rec = JSONObject()
                .put("i", idx)
                .put("th_ns", tf.timestampNs)
                .put("vis_ns", vf.timestampNs)
                .put("dt_ms", (tf.timestampNs - vf.timestampNs) / 1e6)
                .put("vis_size", "${vf.width}x${vf.height}")
                .put("th_size", "${tf.width}x${tf.height}")
                .put("has_radiometry", tf.hasRadiometry)
                .put("physical_id", vf.physicalId)
                .put("exposure_ns", vf.exposureNs)
                .put("focus_d", vf.focusDistance.toDouble())
                .put("min_c", tf.minC.toDouble())
                .put("center_c", tf.centerC.toDouble())
                .put("max_c", tf.maxC.toDouble())
            if (!depthCtr.isNaN()) {
                rec.put("depth_center_m", depthCtr.toDouble())
                rec.put("depth_size", "${depthW}x${depthH}")
            }
            FileOutputStream(mf, true).use { it.write((rec.toString() + "\n").toByteArray()) }
            runOnUiThread { savedCount.value = idx + 1 }
        }
    }

    private fun rotateBitmap(src: Bitmap, deg: Int): Bitmap {
        if (deg % 360 == 0) return src
        val m = Matrix().apply { postRotate(deg.toFloat()) }
        return Bitmap.createBitmap(src, 0, 0, src.width, src.height, m, false)
    }

    private fun makeBlend(vis: Bitmap, thRot: Bitmap, alpha: Float, scale: Float, dx: Float, dy: Float): Bitmap {
        val out = vis.copy(Bitmap.Config.ARGB_8888, true)
        val c = Canvas(out)
        val p = Paint(Paint.FILTER_BITMAP_FLAG).apply { this.alpha = (alpha * 255).toInt().coerceIn(0, 255) }
        val targetH = out.height * scale
        val targetW = targetH * thRot.width / thRot.height.toFloat()
        val cx = out.width * 0.5f + dx * out.width * 0.5f
        val cy = out.height * 0.5f + dy * out.height * 0.5f
        val dst = android.graphics.RectF(cx - targetW / 2, cy - targetH / 2, cx + targetW / 2, cy + targetH / 2)
        c.drawBitmap(thRot, null, dst, p)
        // Crosshair at center
        val cp = Paint().apply { color = Color.CYAN; strokeWidth = 2f; style = Paint.Style.STROKE }
        c.drawLine(out.width / 2f - 16, out.height / 2f, out.width / 2f + 16, out.height / 2f, cp)
        c.drawLine(out.width / 2f, out.height / 2f - 16, out.width / 2f, out.height / 2f + 16, cp)
        return out
    }

    @Composable
    private fun AppUi() {
        val tf = thFrame.value
        val vf = visFrame.value
        val burst = burstActive.value
        val mode = viewMode.value
        val rot = thRotDeg.value

        LaunchedEffect(burst) {
            while (burst) {
                savePair()
                delay(1000L)
            }
        }

        LaunchedEffect(Unit) {
            while (true) {
                if (p2.currentFps == 0f) {
                    val s = P2ProUvc.nativeGetStatus()
                    if (s.isNotEmpty() && s != "idle") thStatus.value = s
                }
                delay(500L)
            }
        }

        val useCal = calib != null && activeCam.value == "main" && rot % 360 == 0
        val arDepth = vf?.depth
        val hasArDepth = arEnabled.value && activeCam.value == "main" && arDepth != null
        val depthLabel = if (hasArDepth && !arDepth.centerM.isNaN()) {
            String.format(Locale.US, "AR %.2fm", arDepth.centerM)
        } else if (invDepthM.value < 0.05f) "∞" else String.format(Locale.US, "%.2fm", 1f / invDepthM.value)

        Surface(
            modifier = Modifier.fillMaxSize(),
            color = androidx.compose.ui.graphics.Color(0xFF101012),
            contentColor = androidx.compose.ui.graphics.Color(0xFFD0E8FF),
        ) {
        Column(
            Modifier
                .fillMaxSize()
                .safeDrawingPadding()
        ) {
            // Top status strip
            val dtMs = if (tf != null && vf != null) (tf.timestampNs - vf.timestampNs) / 1e6 else 0.0
            val tempText = if (tf != null && !tf.centerC.isNaN()) {
                String.format(Locale.US, "%.1f°C [%.1f..%.1f°C]", tf.centerC, tf.minC, tf.maxC)
            } else "no temp"
            val calTag = if (useCal) {
                if (hasArDepth && arDepth.validPct >= 5) "AR ${arDepth.validPct}% $depthLabel"
                else "CAL Z=$depthLabel"
            } else "UNCAL"
            Text(
                text = String.format(Locale.US, "P2: %s (%.1f fps) | %s | dt=%+.0fms | %s | saved=%d | %s",
                    thStatus.value, p2.currentFps, tempText, dtMs, calTag, savedCount.value, camStatus.value),
                fontSize = 11.sp,
                color = androidx.compose.ui.graphics.Color(0xFFD0E8FF),
                maxLines = 1,
                modifier = Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 4.dp),
            )

            // Main preview area
            Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                val thRot = remember(tf, rot) { tf?.let { rotateBitmap(it.bitmap, rot) } }
                when (mode) {
                    "th" -> {
                        if (thRot != null) {
                            Image(thRot.asImageBitmap(), "thermal", Modifier.fillMaxSize(), contentScale = ContentScale.Fit)
                        } else Text("Waiting for P2 Pro…", color = androidx.compose.ui.graphics.Color.Gray)
                    }
                    "depth" -> {
                        if (arDepth != null && calib != null) {
                            val db = calib!!.renderDepthBitmap(arDepth)
                            Image(db.asImageBitmap(), "depth", Modifier.fillMaxSize(), contentScale = ContentScale.Fit)
                        } else Text(
                            if (arEnabled.value) "Waiting for ARCore depth (move phone slightly)…" else "Enable AR button for depth map",
                            color = androidx.compose.ui.graphics.Color.Gray
                        )
                    }
                    "blend", "msx" -> {
                        if (vf != null && thRot != null) {
                            val bl = if (useCal) {
                                if (hasArDepth) {
                                    calib!!.renderWithDepth(vf.bitmap, thRot, arDepth!!, vf.intrinsics, invDepthM.value, blendAlpha.value, mode == "msx", edgeGain.value)
                                } else {
                                    calib!!.render(vf.bitmap, thRot, invDepthM.value, blendAlpha.value, mode == "msx", edgeGain.value)
                                }
                            } else {
                                makeBlend(vf.bitmap, thRot, blendAlpha.value, blendScale.value, blendDx.value, blendDy.value)
                            }
                            Image(bl.asImageBitmap(), mode, Modifier.fillMaxSize(), contentScale = ContentScale.Fit)
                        } else Text("Waiting for both cameras…", color = androidx.compose.ui.graphics.Color.Gray)
                    }
                    else -> {
                        Row(Modifier.fillMaxSize(), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                            Box(Modifier.weight(1f).fillMaxHeight(), contentAlignment = Alignment.Center) {
                                if (vf != null) Image(vf.bitmap.asImageBitmap(), "vis", Modifier.fillMaxSize(), contentScale = ContentScale.Fit)
                                else Text("Waiting for Pixel camera…", color = androidx.compose.ui.graphics.Color.Gray)
                            }
                            Box(Modifier.weight(1f).fillMaxHeight(), contentAlignment = Alignment.Center) {
                                if (thRot != null) Image(thRot.asImageBitmap(), "th", Modifier.fillMaxSize(), contentScale = ContentScale.Fit)
                                else Text("Waiting for P2 Pro…", color = androidx.compose.ui.graphics.Color.Gray)
                            }
                        }
                    }
                }
            }

            // Tuning row for blend / msx modes
            if (mode == "blend" || mode == "msx") {
                Row(
                    Modifier.fillMaxWidth().padding(horizontal = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    if (useCal) {
                        Text(if (hasArDepth && arDepth.validPct >= 5 && !arDepth.centerM.isNaN()) depthLabel else "Z=$depthLabel", fontSize = 11.sp, modifier = Modifier.width(72.dp))
                        Slider(invDepthM.value, { invDepthM.value = it }, valueRange = 0f..2.8f, modifier = Modifier.weight(1.4f))
                        if (mode == "msx") {
                            Text("edge", fontSize = 11.sp)
                            Slider(edgeGain.value, { edgeGain.value = it }, valueRange = 0f..2.5f, modifier = Modifier.weight(1f))
                        } else {
                            Text("α", fontSize = 11.sp)
                            Slider(blendAlpha.value, { blendAlpha.value = it }, modifier = Modifier.weight(1f))
                        }
                    } else {
                        Text("α", fontSize = 11.sp)
                        Slider(blendAlpha.value, { blendAlpha.value = it }, Modifier.weight(1f))
                        Text("sz", fontSize = 11.sp)
                        Slider(blendScale.value, { blendScale.value = it }, valueRange = 0.3f..1.4f, modifier = Modifier.weight(1f))
                        Text("dx", fontSize = 11.sp)
                        Slider(blendDx.value, { blendDx.value = it }, valueRange = -0.5f..0.5f, modifier = Modifier.weight(1f))
                        Text("dy", fontSize = 11.sp)
                        Slider(blendDy.value, { blendDy.value = it }, valueRange = -0.5f..0.5f, modifier = Modifier.weight(1f))
                    }
                }
            }

            // Controls bar
            Row(
                Modifier.fillMaxWidth().padding(6.dp),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Button(onClick = {
                    viewMode.value = when (mode) {
                        "side" -> "blend"
                        "blend" -> "msx"
                        "msx" -> "depth"
                        "depth" -> "th"
                        else -> "side"
                    }
                }) {
                    Text(mode.uppercase(), fontSize = 11.sp)
                }
                Button(onClick = {
                    arEnabled.value = !arEnabled.value
                    startVisibleCamera()
                },
                    colors = if (arEnabled.value && activeCam.value == "main")
                        ButtonDefaults.buttonColors(
                            containerColor = androidx.compose.ui.graphics.Color(0xFF2E7D32),
                            contentColor = androidx.compose.ui.graphics.Color.White,
                        )
                    else ButtonDefaults.buttonColors()
                ) {
                    Text(if (arEnabled.value) "AR:ON" else "AR:OFF", fontSize = 11.sp)
                }
                Button(onClick = { thRotDeg.value = (thRotDeg.value + 90) % 360 }) {
                    Text("Rot ${rot}°", fontSize = 11.sp)
                }
                Button(onClick = {
                    val next = if (activeCam.value == "main") "uw" else "main"
                    activeCam.value = next
                    startVisibleCamera()
                }) {
                    Text(if (activeCam.value == "main") "Main" else "UW", fontSize = 11.sp)
                }
                Button(onClick = {
                    afLock.value = !afLock.value
                    startVisibleCamera()
                }) {
                    Text(if (afLock.value) "AF:∞" else "AF:Auto", fontSize = 11.sp)
                }
                Button(onClick = { p2.stop(); p2.start() }) {
                    Text("P2", fontSize = 11.sp)
                }
                Spacer(Modifier.weight(1f))
                Button(onClick = { savePair() }) {
                    Text("CAP", fontSize = 12.sp)
                }
                Button(
                    onClick = {
                        if (!burst) ensureSession()
                        burstActive.value = !burst
                    },
                    colors = if (burst) ButtonDefaults.buttonColors(containerColor = androidx.compose.ui.graphics.Color(0xFFC62828))
                    else ButtonDefaults.buttonColors(),
                ) {
                    Text(if (burst) "STOP" else "CAL 1s", fontSize = 12.sp)
                }
            }
        }
        }
    }
}

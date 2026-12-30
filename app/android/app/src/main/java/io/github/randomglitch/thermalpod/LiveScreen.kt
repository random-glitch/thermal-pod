package io.github.randomglitch.thermalpod

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.FilterQuality
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import java.util.concurrent.TimeUnit

/** The numbers the pod sends with a frame, in headers. */
data class LiveNumbers(
    val minC: Double, val maxC: Double, val centreC: Double, val hotX: Int, val hotY: Int,
    val loC: Double, val hiC: Double, val ageS: Double, val source: String,
)

/** One colourised thermal frame from the pod's /live.png. */
data class LiveFrame(val image: Bitmap, val n: LiveNumbers)

private const val POD_HTTP_PORT = 8831
private val liveHttp = OkHttpClient.Builder().connectTimeout(3, TimeUnit.SECONDS).readTimeout(5, TimeUnit.SECONDS).build()

/** [headers] is looked up case-insensitively (HTTP/2 lower-cases them). Throws [ApiError] when a number is missing. */
fun parseLiveHeaders(headers: (String) -> String?): LiveNumbers {
    fun d(name: String) = headers(name)?.toDoubleOrNull() ?: throw ApiError("the pod's frame has no $name header: app and pod versions differ?")
    return LiveNumbers(d("X-Min-C"), d("X-Max-C"), d("X-Centre-C"), d("X-Hot-X").toInt(), d("X-Hot-Y").toInt(),
        d("X-Lo-C"), d("X-Hi-C"), d("X-Age-S"), headers("X-Source") ?: "?")
}

private fun fetchLive(host: String): LiveFrame {
    val req = Request.Builder().url("http://$host:$POD_HTTP_PORT/live.png").build()
    try {
        liveHttp.newCall(req).execute().use { r ->
            val body = r.body?.bytes() ?: ByteArray(0)
            if (r.code == 503) throw ApiError("waiting for the first frame")
            if (!r.isSuccessful) throw ApiError("pod said ${r.code}")
            val bmp = BitmapFactory.decodeByteArray(body, 0, body.size) ?: throw ApiError("the pod sent something that is not a picture")
            return LiveFrame(bmp, parseLiveHeaders { r.header(it) })
        }
    } catch (e: java.io.IOException) {
        throw ApiError("cannot reach the pod at $host (${e.message}): is its Wi-Fi on?")
    }
}

/**
 * Live tab: what the thermal camera sees, over the pod's Wi-Fi. For checking the camera and for searching by hand on the
 * ground. In flight the pod's Wi-Fi is off (it shares 2.4 GHz with the DJI link), so there is no picture then.
 */
@Composable
fun LiveScreen(podPrefs: android.content.SharedPreferences) {
    var host by remember { mutableStateOf(podPrefs.getString("pod_host", "192.0.2.18")!!) }
    var on by remember { mutableStateOf(false) }
    var frame by remember { mutableStateOf<LiveFrame?>(null) }
    var error by remember { mutableStateOf<String?>(null) }

    LaunchedEffect(on, host) {
        while (on) {
            try {
                frame = withContext(Dispatchers.IO) { fetchLive(host) }; error = null
            } catch (e: ApiError) { error = e.message }
            delay(400)
        }
    }

    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text("Live thermal", style = MaterialTheme.typography.titleLarge)
        Text("Needs the pod's Wi-Fi on (Pod tab). Colours stretch to the coldest and hottest thing in view, so read the numbers, not the colour. " +
            "The pod's Wi-Fi is off in flight: this is for the ground.", style = MaterialTheme.typography.bodyMedium)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
            OutlinedTextField(host, { host = it.trim(); podPrefs.edit().putString("pod_host", host).apply() }, label = { Text("Pod address") },
                singleLine = true, modifier = Modifier.weight(1f))
            Button({ on = !on; if (!on) { frame = null; error = null } }) { Text(if (on) "Stop" else "Start") }
        }
        error?.let { Text(it, color = Color(0xFFC62828)) }
        frame?.let { f ->
            Text("Hottest %.1f °C (ring)   Centre %.1f °C (cross)   Coldest %.1f °C".format(f.n.maxC, f.n.centreC, f.n.minC), style = MaterialTheme.typography.titleMedium)
            Text("Colour scale %.1f to %.1f °C  ·  frame %.1f s old  ·  %s".format(f.n.loC, f.n.hiC, f.n.ageS, if (f.n.source == "recording") "while recording" else "camera idle"),
                style = MaterialTheme.typography.bodySmall)
            if (f.n.ageS > 3) Text("This frame is old: the camera has stalled.", color = Color(0xFFC62828))
            BoxWithConstraints(Modifier.fillMaxWidth(), contentAlignment = androidx.compose.ui.Alignment.Center) {
                // as large as fits, but never taller than 360 dp, so the numbers above stay on screen on a landscape tablet
                val ratio = f.image.width.toFloat() / f.image.height
                val h = minOf(maxWidth / ratio, 360.dp)
                Box(Modifier.height(h).width(h * ratio)) {
                    Image(f.image.asImageBitmap(), "thermal frame", Modifier.fillMaxSize(), contentScale = ContentScale.FillBounds, filterQuality = FilterQuality.Low)
                    Canvas(Modifier.fillMaxSize()) {
                        val c = Offset(size.width / 2, size.height / 2)
                        drawLine(Color.White, Offset(c.x - 14, c.y), Offset(c.x + 14, c.y), 2f)
                        drawLine(Color.White, Offset(c.x, c.y - 14), Offset(c.x, c.y + 14), 2f)
                        val hx = (f.n.hotX + 0.5f) / f.image.width * size.width
                        val hy = (f.n.hotY + 0.5f) / f.image.height * size.height
                        drawCircle(Color.Cyan, 12f, Offset(hx, hy), style = Stroke(3f))
                    }
                }
            }
        }
        Text("Temperatures assume the camera's raw scale (hundredths of a kelvin); that is unconfirmed until the real P2 Pro is connected, and a thermal camera reads emissivity-dependent surface values, not true panel temperature.",
            style = MaterialTheme.typography.bodySmall)
    }
}

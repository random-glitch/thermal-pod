package io.github.randomglitch.thermalpod

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

private const val DEFAULT_POD = "192.0.2.18"        // placeholder pod address; configure in the app

/** Flights tab: what the pod holds after landing, and a button that makes the server pull it (the tablet never carries the stills). */
@Composable
fun FlightsScreen(server: () -> String, podPrefs: android.content.SharedPreferences) {
    val scope = rememberCoroutineScope()
    var pod by remember { mutableStateOf(podPrefs.getString("pod_host", DEFAULT_POD)!!) }
    var sessions by remember { mutableStateOf<List<PodSession>?>(null) }
    var qa by remember { mutableStateOf<Map<String, SessionQa>>(emptyMap()) }
    var state by remember { mutableStateOf<IngestState?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }

    fun guard(block: suspend () -> Unit) {
        podPrefs.edit().putString("pod_host", pod).apply()
        busy = true; error = null
        scope.launch { try { block() } catch (e: ApiError) { error = e.message } finally { busy = false } }
    }

    // while the server is pulling, poll its progress; the list is refreshed when it finishes so the ticks appear
    val running = state?.running == true
    LaunchedEffect(running) {
        while (running) {
            delay(2000)
            try {
                val s = Api(server()).ingestStatus()
                state = s
                if (!s.running) { sessions = Api(server()).podSessions(pod); qa = runCatching { Api(server()).sessionQa() }.getOrDefault(qa) }
            } catch (e: ApiError) { error = e.message; break }
        }
    }

    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text("Flights", style = MaterialTheme.typography.titleLarge)
        Text("After landing: switch the pod's Wi-Fi on (Pod tab), then List. Pull makes the server copy the finished sessions off the pod and check every file. " +
            "The pod's Wi-Fi is slow (about 0.3 MB/s, roughly 15 minutes for a full flight) and a pull can be repeated safely.", style = MaterialTheme.typography.bodyMedium)
        OutlinedTextField(pod, { pod = it.trim() }, label = { Text("Pod address") }, singleLine = true, modifier = Modifier.fillMaxWidth())
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button({ guard { sessions = Api(server()).podSessions(pod); qa = runCatching { Api(server()).sessionQa() }.getOrDefault(qa) } }, enabled = !busy && !running) { Text("List") }
            Button({ guard { state = Api(server()).ingestStart(pod) } }, enabled = !busy && !running) { Text("Pull new flights") }
        }
        if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
        error?.let { Text(it, color = Color(0xFFC62828)) }

        state?.let { s ->
            if (s.running) {
                Text("Pulling ${s.session ?: "…"}: file ${s.file} of ${s.files}")
                LinearProgressIndicator(progress = { if (s.files > 0) s.file.toFloat() / s.files else 0f }, modifier = Modifier.fillMaxWidth())
            } else if (s.error != null) {
                Text("Stopped: ${s.error}. Press Pull again to resume.", color = Color(0xFFC62828))
            } else if (s.done.isNotEmpty()) {
                Text("Pulled ${s.done.size} session(s) and verified every file.")
            } else if (s.files > 0 || s.session != null) {
                Text("Nothing new to pull.")
            }
        }

        HorizontalDivider()
        val list = sessions
        when {
            list == null -> Text("Press List to see what the pod holds.", style = MaterialTheme.typography.bodySmall)
            list.isEmpty() -> Text("The pod holds no sessions.")
            else -> list.asReversed().forEach { s ->       // newest first
                val q = qa[s.name]
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text(if (s.pulled) "✓" else if (s.active) "●" else "·", Modifier.width(20.dp))
                    Text(s.name, Modifier.width(170.dp), style = MaterialTheme.typography.titleSmall)
                    Text("${s.files} files, ${"%.1f".format(s.bytes / 1e6)} MB" + when {
                        s.active -> " (still recording, or never closed: skipped)"
                        s.pulled -> " on the server"
                        else -> ""
                    }, style = MaterialTheme.typography.bodyMedium)
                }
                if (q != null && s.pulled) Column(Modifier.padding(start = 30.dp)) {
                    Text("QA ${q.verdict}", color = when (q.verdict) { "OK" -> Color(0xFF2E7D32); "WARN" -> Color(0xFFEF6C00); else -> Color(0xFFC62828) },
                        style = MaterialTheme.typography.titleSmall)
                    q.findings.take(3).forEach { Text(it, style = MaterialTheme.typography.bodySmall) }
                }
            }
        }
    }
}

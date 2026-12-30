package io.github.randomglitch.thermalpod

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay

private val GOOD = Color(0xFF2E7D32)
private val BAD = Color(0xFFC62828)
private val MEH = Color(0xFFEF6C00)
private const val STALE_AFTER_MS = 5_000      // the pod pushes about once a second

/** Pod tab: link state, pre-flight checklist and start/stop/mark. [onConnect] must get the Bluetooth permissions first. */
@Composable
fun PodScreen(link: PodLink, onConnect: () -> Unit) {
    val st by link.state.collectAsState()
    var now by remember { mutableStateOf(System.currentTimeMillis()) }
    var marks by remember { mutableStateOf(0) }
    var confirmStop by remember { mutableStateOf(false) }
    var sent by remember { mutableStateOf("") }
    LaunchedEffect(Unit) { while (true) { now = System.currentTimeMillis(); delay(1000) } }

    val s = st.status
    val age = if (st.updatedMs == 0L) null else now - st.updatedMs
    val stale = age != null && age > STALE_AFTER_MS      // the link says LIVE but nothing new has arrived: do not trust the numbers
    fun cmd(label: String, op: Int, arg: Int = 0) { sent = if (link.send(op, arg)) "$label sent" else "$label NOT sent: not connected" }

    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text("Pod", style = MaterialTheme.typography.titleLarge)
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            when (st.phase) {
                Phase.OFF -> Button(onConnect) { Text("Connect") }
                else -> OutlinedButton({ link.disconnect() }) { Text("Disconnect") }
            }
            Text(when {
                st.phase == Phase.LIVE && stale -> "Link silent for ${age!! / 1000} s"
                st.phase == Phase.LIVE -> "Live"
                else -> st.phase.name.lowercase().replaceFirstChar { it.uppercase() }
            } + if (st.message.isNotEmpty()) ": ${st.message}" else "", color = if (stale) BAD else Color.Unspecified)
        }
        if (st.phase == Phase.SCANNING || st.phase == Phase.CONNECTING) LinearProgressIndicator(Modifier.fillMaxWidth())

        if (s == null) {
            Text("Switch the pod on, then Connect. Wi-Fi on the pod must be off in flight (it shares 2.4 GHz with the DJI link), and there is no live link in the air.",
                style = MaterialTheme.typography.bodyMedium)
            return@Column
        }

        val ready = Preflight.ready(s) && !stale
        Banner(when {
            stale -> "NO CURRENT DATA" to BAD
            ready -> "READY: recording, cameras fresh" to GOOD
            s.recording -> "RECORDING: check the list" to MEH
            else -> "NOT RECORDING" to MEH
        })
        Text("${s.stateName}  ·  session ${s.sessionS / 60}:%02d  ·  colour ${s.colourCount}  ·  thermal ${s.thermalCount}".format(s.sessionS % 60))

        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button({ cmd("Start", PodProto.CMD_START) }, enabled = !s.recording) { Text("Start recording") }
            Button({ confirmStop = true }, enabled = s.recording, colors = ButtonDefaults.buttonColors(containerColor = BAD)) { Text("Stop") }
            OutlinedButton({ marks++; cmd("Mark $marks", PodProto.CMD_MARK, marks) }, enabled = s.recording) { Text("Mark") }
            OutlinedButton({ cmd("Wi-Fi", PodProto.CMD_WIFI, if (s.has(PodProto.FLAG_WIFI_ON)) 0 else 1) }) {
                Text(if (s.has(PodProto.FLAG_WIFI_ON)) "Wi-Fi off" else "Wi-Fi on")
            }
        }
        if (sent.isNotEmpty()) Text(sent, style = MaterialTheme.typography.bodySmall)

        HorizontalDivider()
        Text("Pre-flight", style = MaterialTheme.typography.titleMedium)
        Preflight.checks(s).forEach { c ->
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Box(Modifier.size(14.dp).clip(RoundedCornerShape(7.dp)).background(when (c.level) { Level.OK -> GOOD; Level.WARN -> MEH; Level.FAIL -> BAD }))
                Text(c.label, Modifier.width(130.dp), style = MaterialTheme.typography.titleSmall)
                Text(c.detail, style = MaterialTheme.typography.bodyMedium)
            }
        }
        Text("Thresholds (>= ${Preflight.MIN_SATS} sats, HDOP < ${Preflight.MAX_HDOP}) are rules of thumb: nothing has been flown yet.",
            style = MaterialTheme.typography.bodySmall)
    }

    if (confirmStop) AlertDialog(
        onDismissRequest = { confirmStop = false },
        title = { Text("Stop recording?") },
        text = { Text("This ends the session. Frames already on the pod's disk are kept; the rest of the flight will not be recorded.") },
        confirmButton = { Button({ confirmStop = false; cmd("Stop", PodProto.CMD_STOP) }, colors = ButtonDefaults.buttonColors(containerColor = BAD)) { Text("Stop") } },
        dismissButton = { OutlinedButton({ confirmStop = false }) { Text("Keep recording") } },
    )
}

@Composable
private fun Banner(b: Pair<String, Color>) {
    Box(Modifier.fillMaxWidth().clip(RoundedCornerShape(8.dp)).background(b.second).padding(14.dp)) {
        Text(b.first, color = Color.White, style = MaterialTheme.typography.titleMedium)
    }
}

package io.github.randomglitch.thermalpod

import java.util.UUID

/** Wire format of the pod's BLE link: a port of thermal_pod/podproto.py (keep the two in step). */
object PodProto {
    val SERVICE: UUID = UUID.fromString("6f4c1a00-3b7e-4d52-9c18-a0b57e21d400")
    val STATUS: UUID = UUID.fromString("6f4c1a01-3b7e-4d52-9c18-a0b57e21d400")
    val COMMAND: UUID = UUID.fromString("6f4c1a02-3b7e-4d52-9c18-a0b57e21d400")
    const val LOCAL_NAME = "tpod"
    const val VERSION = 1
    const val SIZE = 20
    const val NO_VALUE = 255

    const val STATE_IDLE = 0; const val STATE_RECORDING = 1; const val STATE_STOPPING = 2; const val STATE_FAULT = 3
    val STATE_NAMES = listOf("idle", "recording", "stopping", "fault")

    const val FLAG_COLOUR_FRESH = 1 shl 0
    const val FLAG_THERMAL_FRESH = 1 shl 1
    const val FLAG_GPS_FIX = 1 shl 2
    const val FLAG_CLOCK_OK = 1 shl 3
    const val FLAG_LOW_DISK = 1 shl 4
    const val FLAG_WIFI_ON = 1 shl 5
    const val FLAG_PPS = 1 shl 6

    const val CMD_START = 1; const val CMD_STOP = 2; const val CMD_MARK = 3; const val CMD_WIFI = 4

    fun command(op: Int, arg: Int = 0) = byteArrayOf(op.toByte(), arg.toByte())

    /** -> null when the bytes are not a status this app understands (wrong length or version). */
    fun parse(b: ByteArray): PodStatus? {
        if (b.size != SIZE || (b[0].toInt() and 0xFF) != VERSION) return null
        fun u8(i: Int) = b[i].toInt() and 0xFF
        fun u16(i: Int) = u8(i) or (u8(i + 1) shl 8)
        fun u32(i: Int) = u16(i).toLong() or (u16(i + 2).toLong() shl 16)
        return PodStatus(
            state = u8(1), flags = u8(2), fault = u8(3), colourCount = u32(4), thermalCount = u32(8),
            colourAgeS = u8(12), thermalAgeDs = u8(13), freeMb = u16(14), sats = u8(16), hdop10 = u8(17), sessionS = u16(18),
        )
    }
}

data class PodStatus(
    val state: Int, val flags: Int, val fault: Int, val colourCount: Long, val thermalCount: Long,
    val colourAgeS: Int, val thermalAgeDs: Int, val freeMb: Int, val sats: Int, val hdop10: Int, val sessionS: Int,
) {
    fun has(flag: Int) = flags and flag != 0
    val stateName get() = PodProto.STATE_NAMES.getOrElse(state) { "?$state" }
    val recording get() = state == PodProto.STATE_RECORDING || state == PodProto.STATE_STOPPING
    val hdop get() = if (hdop10 == PodProto.NO_VALUE) null else hdop10 / 10.0
}

enum class Level { OK, WARN, FAIL }
data class Check(val label: String, val level: Level, val detail: String)

/**
 * The pre-flight list. A FAIL means "do not take off yet"; thresholds are rules of thumb (sats >= 6, HDOP < 2 are what the
 * GPS log is checked against, nothing has been flown), so they live here in one place.
 */
object Preflight {
    const val MIN_SATS = 6
    const val MAX_HDOP = 2.0

    fun checks(s: PodStatus): List<Check> {
        val out = mutableListOf<Check>()
        fun add(label: String, ok: Boolean, detail: String, bad: Level = Level.FAIL) =
            out.add(Check(label, if (ok) Level.OK else bad, detail))

        add("Pod state", s.state != PodProto.STATE_FAULT && s.fault == 0,
            if (s.fault == 0) s.stateName else "${s.stateName}, fault ${s.fault}")
        add("Clock", s.has(PodProto.FLAG_CLOCK_OK), if (s.has(PodProto.FLAG_CLOCK_OK)) "synchronised" else "not synchronised: timestamps cannot be trusted")
        val sats = if (s.sats == PodProto.NO_VALUE) null else s.sats
        val gpsOk = s.has(PodProto.FLAG_GPS_FIX) && (sats ?: 0) >= MIN_SATS && (s.hdop ?: 99.0) < MAX_HDOP
        add("GPS", gpsOk, when {
            sats == null -> "no GPS data"
            !s.has(PodProto.FLAG_GPS_FIX) -> "$sats sats, no fix yet"
            else -> "$sats sats, HDOP ${s.hdop ?: "?"}" + if (gpsOk) "" else " (want >= $MIN_SATS sats, HDOP < $MAX_HDOP)"
        })
        add("PPS", s.has(PodProto.FLAG_PPS), if (s.has(PodProto.FLAG_PPS)) "pulses arriving" else "no pulses (needs a fix)", Level.WARN)
        add("Disk", !s.has(PodProto.FLAG_LOW_DISK), "${s.freeMb} MB free")
        add("Wi-Fi", !s.has(PodProto.FLAG_WIFI_ON), if (s.has(PodProto.FLAG_WIFI_ON)) "on: it shares 2.4 GHz with the DJI link, turn it off" else "off")
        if (s.recording) {
            add("Colour camera", s.has(PodProto.FLAG_COLOUR_FRESH), if (s.has(PodProto.FLAG_COLOUR_FRESH)) "${s.colourCount} frames" else "STALE, last ${s.colourAgeS}s ago")
            add("Thermal camera", s.has(PodProto.FLAG_THERMAL_FRESH), if (s.has(PodProto.FLAG_THERMAL_FRESH)) "${s.thermalCount} frames" else "STALE")
        } else {
            out.add(Check("Cameras", Level.WARN, "checked once recording: start, then look for fresh frames"))
        }
        return out
    }

    /** Ready to take off: nothing failed, and the pod is recording with both cameras fresh. */
    fun ready(s: PodStatus) = s.recording && checks(s).none { it.level == Level.FAIL }
}

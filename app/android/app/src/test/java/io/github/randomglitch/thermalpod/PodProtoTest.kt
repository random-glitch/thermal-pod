package io.github.randomglitch.thermalpod

import org.junit.Assert.*
import org.junit.Test

class PodProtoTest {
    // Built by thermal_pod.podproto.Status(...).pack(), so a layout drift on either side fails here.
    private val recording = byteArrayOf(0x01.toByte(), 0x01.toByte(), 0x0B.toByte(), 0x00.toByte(), 0x40.toByte(), 0xE2.toByte(), 0x01.toByte(), 0x00.toByte(), 0x00.toByte(), 0x28.toByte(), 0x6B.toByte(), 0xEE.toByte(), 0x03.toByte(), 0x0C.toByte(), 0x22.toByte(), 0xC8.toByte(), 0x0E.toByte(), 0x09.toByte(), 0x10.toByte(), 0x0E.toByte())

    @Test fun parsesTheFrameFromPython() {
        val s = PodProto.parse(recording)!!
        assertEquals(PodProto.STATE_RECORDING, s.state)
        assertEquals(123456L, s.colourCount); assertEquals(4000000000L, s.thermalCount); assertEquals(51234, s.freeMb)
        assertEquals(14, s.sats); assertEquals(0.9, s.hdop!!, 1e-9); assertEquals(3600, s.sessionS)
    }

    @Test fun rejectsWrongLengthAndVersion() {
        assertNull(PodProto.parse(ByteArray(19)))
        assertNull(PodProto.parse(recording.copyOf().also { it[0] = 9 }))
    }

    @Test fun readyNeedsRecordingFreshCamerasAndAFix() {
        val ok = PodStatus(1, PodProto.FLAG_COLOUR_FRESH or PodProto.FLAG_THERMAL_FRESH or PodProto.FLAG_GPS_FIX or PodProto.FLAG_CLOCK_OK,
            0, 5, 50, 1, 2, 5000, 12, 9, 60)
        assertTrue(Preflight.ready(ok))
        assertFalse(Preflight.ready(ok.copy(flags = ok.flags and PodProto.FLAG_COLOUR_FRESH.inv())))
        assertFalse(Preflight.ready(ok.copy(sats = 4)))
        assertFalse(Preflight.ready(ok.copy(hdop10 = 25)))
        assertFalse(Preflight.ready(ok.copy(flags = ok.flags or PodProto.FLAG_WIFI_ON)))
        assertFalse(Preflight.ready(ok.copy(state = PodProto.STATE_IDLE)))
    }
}

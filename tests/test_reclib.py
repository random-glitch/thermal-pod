import json
import os
import struct
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "podrec"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from thermal_pod import mcaplite  # noqa: E402
import bme280  # noqa: E402
import rec_env  # noqa: E402
import reclib  # noqa: E402

# BMP280 datasheet rev 1.26 §3.12 worked example
DS_CAL = dict(T1=27504, T2=26435, T3=-1000, P1=36477, P2=-10685, P3=3024, P4=2855, P5=140, P6=-7, P7=15500,
              P8=-14600, P9=6000)
DS_ADC_T, DS_ADC_P = 519888, 415148
# Plausible BME280 humidity trim (from a real part's NVM dump)
H_CAL = dict(H1=75, H2=362, H3=0, H4=313, H5=50, H6=30)


class FakeClock:
    def __init__(self, t=0):
        self.t = t

    def __call__(self):
        return self.t


class TestMcapLite(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "x.mcap")

    def write(self, close=True):
        with open(self.path, "wb") as f:
            w = mcaplite.Writer(f, profile="test")
            w.add_schema(1, "s", "jsonschema", b"{}")
            w.add_channel(1, "/a", "json", 1, {"k": "v", "chip": "BME280"})
            w.add_channel(2, "/b", "", 0)
            for i in range(5):
                w.message(1, 1000 + i, json.dumps({"i": i}).encode())
            w.message(2, 2000, b"\x00\x01")
            if close:
                w.close()

    def test_round_trip(self):
        self.write()
        c = mcaplite.read(self.path)
        self.assertTrue(c.complete)
        self.assertEqual(c.header, {"profile": "test", "library": "thermal-pod mcaplite"})
        self.assertEqual(c.channels[1]["metadata"], {"k": "v", "chip": "BME280"})
        self.assertEqual(c.schemas[1]["data"], b"{}")
        a = c.by_topic("/a")
        self.assertEqual([m[1] for m in a], [1, 2, 3, 4, 5])          # per-channel sequence numbers
        self.assertEqual([m[2] for m in a], [1000, 1001, 1002, 1003, 1004])
        self.assertEqual(json.loads(a[4][4]), {"i": 4})
        self.assertEqual(c.by_topic("/b")[0][4], b"\x00\x01")

    def test_unclosed_and_torn_files_read_up_to_last_whole_record(self):
        self.write(close=False)
        c = mcaplite.read(self.path)
        self.assertFalse(c.complete)
        self.assertEqual(len(c.messages), 6)
        with open(self.path, "r+b") as f:                             # cut the last message in half
            f.truncate(os.path.getsize(self.path) - 3)
        c = mcaplite.read(self.path)
        self.assertFalse(c.complete)
        self.assertEqual(len(c.messages), 5)


class TestSegments(unittest.TestCase):
    def test_rotation_restart_and_fsync_content(self):
        d = tempfile.mkdtemp()
        clk = FakeClock()
        ch = [reclib.Channel("/x", "json", schema={"type": "object"}, metadata={"n": 1})]
        s = reclib.Segments(d, ch, segment_s=10, clock=clk)
        for i in range(25):
            clk.t = i * 1_000_000_000
            s.write("/x", clk.t, {"i": i})
        # segment 2 has not been closed: its contents must already be on disk
        self.assertEqual(len(mcaplite.read(os.path.join(d, "002.mcap")).messages), 5)
        s.close()
        self.assertEqual(sorted(os.listdir(d)), ["000.mcap", "001.mcap", "002.mcap"])
        counts = [len(mcaplite.read(os.path.join(d, f"{i:03d}.mcap")).messages) for i in range(3)]
        self.assertEqual(counts, [10, 10, 5])
        c = mcaplite.read(os.path.join(d, "001.mcap"))
        self.assertTrue(c.complete)
        self.assertEqual(c.channels[1]["metadata"], {"n": "1"})       # every segment stands alone
        self.assertEqual(c.schemas[1]["encoding"], "jsonschema")
        # a restarted recorder continues the numbering, never overwrites
        s2 = reclib.Segments(d, ch, clock=clk)
        s2.write("/x", 0, {"i": 0})
        s2.close()
        self.assertIn("003.mcap", os.listdir(d))


class TestHeartbeat(unittest.TestCase):
    def test_rate_limit_error_and_read(self):
        d = tempfile.mkdtemp()
        clk = FakeClock()
        hb = reclib.Heartbeat(d, "env", every_s=0.5, clock=clk)
        hb.beat(10)
        self.assertEqual(reclib.read_heartbeat(d, "env")["count"], 1)
        clk.t = 100_000_000
        hb.beat(20)                                                   # within 0.5 s: not written
        self.assertEqual(reclib.read_heartbeat(d, "env")["count"], 1)
        hb.beat(error="sensor: gone")                                 # errors always written
        doc = reclib.read_heartbeat(d, "env")
        self.assertEqual((doc["count"], doc["last_sample_mono_ns"], doc["error"]), (2, 20, "sensor: gone"))
        clk.t = 2_000_000_000
        hb.beat(30, error="")
        self.assertIsNone(reclib.read_heartbeat(d, "env")["error"])
        self.assertIsNone(reclib.read_heartbeat(d, "nope"))
        self.assertEqual(os.listdir(os.path.join(d, ".hb")), ["env"])  # no .tmp left behind


class TestTicks(unittest.TestCase):
    def test_grid_and_skip(self):
        stop = threading.Event()
        got = []
        t0 = time.monotonic()
        for t in reclib.ticks(0.01, stop):
            got.append(t)
            if len(got) == 3:
                time.sleep(0.035)                                     # overrun by 3+ periods
            if len(got) == 6:
                break
        steps = [(b - a) // 1_000_000 for a, b in zip(got, got[1:])]
        self.assertEqual(steps[:2], [10, 10])
        self.assertGreaterEqual(steps[2], 30)                         # skipped, not bunched
        self.assertEqual(steps[3:], [10, 10])
        self.assertTrue(all((t - got[0]) % 10_000_000 == 0 for t in got))
        self.assertLess(time.monotonic() - t0, 1)


def pack_tp(c):
    return struct.pack("<HhhHhhhhhhhh", *(c[k] for k in ("T1", "T2", "T3", "P1", "P2", "P3", "P4", "P5", "P6", "P7",
                                                         "P8", "P9")))


def pack_h(c):
    h4, h5 = c["H4"] & 0xFFF, c["H5"] & 0xFFF
    return struct.pack("<hB", c["H2"], c["H3"]) + bytes([h4 >> 4, (h4 & 0x0F) | ((h5 & 0x0F) << 4), h5 >> 4]) + \
        struct.pack("<b", c["H6"])


class FakeChip:
    """Register-level BMP280/BME280: forced-mode writes latch the configured ADC words into the data registers."""

    def __init__(self, chip_id=0x58, adc=(DS_ADC_P, DS_ADC_T, 30000), fail_after=None):
        self.r = bytearray(256)
        self.r[0xD0] = chip_id
        self.r[0x88:0x88 + 24] = pack_tp(DS_CAL)
        self.r[0xA1] = H_CAL["H1"]
        self.r[0xE1:0xE8] = pack_h(H_CAL)
        self.adc = adc
        self.writes = []
        self.fail_after = fail_after
        self.reads = 0
        self.closed = False

    def read(self, reg, n):
        self.reads += 1
        if self.fail_after is not None and self.reads > self.fail_after:
            raise OSError(121, "Remote I/O error")
        return bytes(self.r[reg:reg + n])

    def write(self, reg, v):
        self.writes.append((reg, v))
        self.r[reg] = v
        if reg == 0xF4 and v & 0x03 == 0x01:
            p, t, h = self.adc
            self.r[0xF7:0xFF] = bytes([p >> 12, (p >> 4) & 0xFF, (p & 0x0F) << 4, t >> 12, (t >> 4) & 0xFF,
                                       (t & 0x0F) << 4, h >> 8, h & 0xFF])

    def close(self):
        self.closed = True


def bosch_int_humidity(c, adc_h, t_fine):
    """Bosch's int32 reference (BME280 datasheet §4.2.3), as an independent check on the float version."""
    v = int(t_fine) - 76800
    v = ((((adc_h << 14) - (c["H4"] << 20) - (c["H5"] * v)) + 16384) >> 15) * \
        (((((((v * c["H6"]) >> 10) * (((v * c["H3"]) >> 11) + 32768)) >> 10) + 2097152) * c["H2"] + 8192) >> 14)
    v = v - (((((v >> 15) * (v >> 15)) >> 7) * c["H1"]) >> 4)
    v = min(max(v, 0), 419430400)
    return (v >> 12) / 1024.0


class TestBme280(unittest.TestCase):
    def test_datasheet_vector(self):
        t, t_fine = bme280.compensate_t(DS_CAL, DS_ADC_T)
        self.assertAlmostEqual(t, 25.08, places=2)
        self.assertAlmostEqual(t_fine, 128422, delta=1)
        self.assertAlmostEqual(bme280.compensate_p(DS_CAL, DS_ADC_P, t_fine), 100653.27, places=1)

    def test_calibration_parse_including_signed_nibble_split(self):
        for h4, h5 in ((313, 50), (-200, -1), (2047, -2048)):
            c = dict(H_CAL, H4=h4, H5=h5)
            got = bme280.parse_calibration(pack_tp(DS_CAL), c["H1"], pack_h(c))
            self.assertEqual(got, dict(DS_CAL, **c))

    def test_humidity_matches_bosch_integer_reference(self):
        _, t_fine = bme280.compensate_t(DS_CAL, DS_ADC_T)
        for adc_h in (20000, 27000, 30000, 34000, 40000):
            f = bme280.compensate_h(H_CAL, adc_h, t_fine)
            self.assertAlmostEqual(f, bosch_int_humidity(H_CAL, adc_h, t_fine), delta=0.05)
        self.assertEqual(bme280.compensate_h(H_CAL, 0, t_fine), 0.0)
        self.assertEqual(bme280.compensate_h(H_CAL, 65000, t_fine), 100.0)

    def test_bmp280_has_no_humidity(self):
        chip = FakeChip(0x58)
        s = bme280.BMx280(chip, sleep=lambda _: None)
        self.assertEqual(s.model, "BMP280")
        self.assertNotIn((0xF2, 1), chip.writes)                      # ctrl_hum is a BME-only register
        m = s.measure()
        self.assertNotIn("rh_pct", m)
        self.assertEqual((m["adc_p"], m["adc_t"]), (DS_ADC_P, DS_ADC_T))
        self.assertAlmostEqual(m["p_pa"], 100653.27, places=1)
        self.assertAlmostEqual(s.max_conversion_s(), 0.013325, places=6)

    def test_bme280_detected_and_configured(self):
        chip = FakeChip(0x60)
        s = bme280.BMx280(chip, sleep=lambda _: None)
        self.assertEqual(s.model, "BME280")
        w = [x for x in chip.writes if x[0] in (0xF2, 0xF4)]
        self.assertEqual(w[:2], [(0xF2, 0x01), (0xF4, (1 << 5) | (3 << 2))])   # ctrl_hum before ctrl_meas
        self.assertIn((0xF5, 0x00), chip.writes)                     # IIR off
        m = s.measure()
        self.assertEqual(chip.writes[-1], (0xF4, (1 << 5) | (3 << 2) | 1))     # forced
        self.assertAlmostEqual(m["rh_pct"], bosch_int_humidity(H_CAL, 30000, 128422), delta=0.05)
        self.assertEqual(s.settings()["model"], "BME280")
        self.assertEqual(s.calibration()["H4"], 313)

    def test_skipped_and_unknown(self):
        s = bme280.BMx280(FakeChip(0x58, adc=(0x80000, DS_ADC_T, 0)), sleep=lambda _: None)
        m = s.measure()
        self.assertIsNone(m["p_pa"])
        self.assertAlmostEqual(m["t_c"], 25.08, places=2)
        with self.assertRaises(OSError):
            bme280.BMx280(FakeChip(0x77), sleep=lambda _: None)


class TestRecEnv(unittest.TestCase):
    def run_for(self, session, open_sensor, seconds, lbo_read=None):
        stop = threading.Event()
        threading.Timer(seconds, stop.set).start()
        rec_env.record(session, open_sensor, stop, hz=100, lbo_read=lbo_read, retry_s=0.05)

    def test_records_baro_and_lbo(self):
        session = tempfile.mkdtemp()
        lbo = iter([True, False] + [False] * 100)        # polled at 1 Hz: two reads in 1.3 s
        self.run_for(session, lambda: bme280.BMx280(FakeChip(0x60), sleep=time.sleep), 1.3, lambda: next(lbo))
        c = mcaplite.read(os.path.join(session, "env", "000.mcap"))
        self.assertTrue(c.complete)
        baro = c.by_topic("/env/baro")
        self.assertGreater(len(baro), 50)
        m = json.loads(baro[0][4])
        self.assertAlmostEqual(m["p_pa"], 100653.27, places=1)
        self.assertGreaterEqual(m["done_ns"], baro[0][2])
        self.assertIn("rh_pct", m)
        meta = [ch for ch in c.channels.values() if ch["topic"] == "/env/baro"][0]["metadata"]
        self.assertEqual((meta["model"], meta["cal_T1"], meta["cal_H4"]), ("BME280", "27504", "313"))
        self.assertEqual([json.loads(m[4]) for m in c.by_topic("/env/lbo")], [{"low": False}, {"low": True}])
        hb = reclib.read_heartbeat(session, "env")
        self.assertEqual((hb["model"], hb["error"], hb["stopped"]), ("BME280", None, True))
        self.assertEqual(hb["count"], len(baro))

    def test_sensor_dropout_is_logged_and_recovered(self):
        session = tempfile.mkdtemp()
        chips = []

        def open_sensor():
            if len(chips) == 1 and not chips[0].closed:
                raise AssertionError("old device not closed before reopen")
            if len(chips) == 1:                                       # the bus is gone for one retry
                chips.append(None)
                raise OSError(6, "No such device or address")
            chip = FakeChip(0x58, fail_after=None if chips else 40)
            chips.append(chip)
            return bme280.BMx280(chip, sleep=time.sleep)

        self.run_for(session, open_sensor, 0.8)
        c = mcaplite.read(os.path.join(session, "env", "000.mcap"))
        errors = [json.loads(m[4])["error"] for m in c.by_topic("/env/error")]
        self.assertEqual(len(errors), 2)
        self.assertIn("Remote I/O", errors[0])
        self.assertIn("No such device", errors[1])
        times = [m[2] for m in c.by_topic("/env/baro")]
        gap = max(b - a for a, b in zip(times, times[1:]))
        self.assertGreater(gap, 40_000_000)                           # the outage shows as a gap
        self.assertGreater(len(times), len([t for t in times if t <= times[0] + gap]))   # samples after it
        self.assertIsNone(reclib.read_heartbeat(session, "env")["error"])


if __name__ == "__main__":
    unittest.main()

import datetime
import os
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "podrec"))
from thermal_pod import nmea, podproto as P  # noqa: E402
import gpslog  # noqa: E402
import podrec  # noqa: E402

UTC = datetime.timezone.utc
GGA = nmea.with_checksum("GNGGA,123519.00,3517.0000,S,14907.8000,E,1,12,0.7,580.0,M,0,M,,")
RMC = nmea.with_checksum("GNRMC,123519.00,A,3517.0000,S,14907.8000,E,3.5,90.0,261026,,,A")
NOFIX_GGA = nmea.with_checksum("GNGGA,123519.00,,,,,0,03,99.99,,,,,,")


def wall(sec):
    return datetime.datetime(2026, 10, 26, 12, 35, sec, tzinfo=UTC)


class Logger(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.g = gpslog.GpsLog(None, self.tmp.name, threading.Event(), serial=False)

    def read(self, name):
        self.g.flush()
        with open(os.path.join(self.tmp.name, name)) as f:
            return f.read().splitlines()

    def test_rmc_row_carries_position_and_the_pi_clock_offset(self):
        self.g.handle(GGA, 100.0, wall(19))
        self.g.handle(RMC, 100.05, wall(19) + datetime.timedelta(seconds=0.35))
        rows = self.read("gps.csv")
        self.assertEqual(len(rows), 2)
        cols = rows[1].split(",")
        self.assertEqual(cols[3], "0.350")                       # Pi was 0.35 s after the GPS epoch
        self.assertAlmostEqual(float(cols[4]), -(35 + 17 / 60), places=6)
        self.assertEqual((cols[9], cols[10], cols[11]), ("12", "0.7", "1"))
        self.assertEqual(len(self.read("gps.nmea")), 2)

    def test_position_is_none_until_a_fix_and_goes_stale(self):
        self.assertIsNone(self.g.position(now=1.0))
        self.g.handle(NOFIX_GGA, 10.0, wall(0))
        self.assertFalse(self.g.has_fix(now=10.1))
        self.g.handle(GGA, 20.0, wall(1))
        lat, lon, alt, age = self.g.position(now=21.0)
        self.assertAlmostEqual(age, 1.0)
        self.assertEqual(alt, 580.0)
        self.assertIsNone(self.g.position(now=20.0 + gpslog.FIX_STALE_S + 0.1))   # cable pulled, fix is old

    def test_bad_checksum_is_counted_and_not_logged(self):
        self.g.handle(GGA.replace("580.0", "581.0"), 1.0, wall(0))
        self.assertEqual(self.g.bad, 1)
        self.assertEqual(self.read("gps.nmea"), [])
        self.assertIsNone(self.g.last_line_mono)

    def test_bytes_split_across_reads_and_garbage(self):
        data = b"\xff\xfe junk\r\n" + GGA.encode() + b"\r\n" + RMC.encode() + b"\r\n"
        for i in range(0, len(data), 7):
            self.g.feed_bytes(data[i:i + 7], 5.0, wall(0))
        self.assertEqual(self.g.rmc, 1)
        self.assertTrue(self.g.has_fix(now=5.5))
        self.g.feed_bytes(b"x" * 5000, 6.0, wall(0))
        self.assertLessEqual(len(self.g._buf), 512)


class Pps(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sysfs = os.path.join(self.tmp.name, "assert")
        self.pps = gpslog.PpsReader(self.tmp.name, threading.Event(), path=self.sysfs)

    def pulse(self, text):
        with open(self.sysfs, "w") as f:
            f.write(text)

    def test_parse(self):
        self.assertEqual(gpslog.PpsReader.parse("1761456000.000123456#42\n"), (1761456000.000123456, 42))
        self.assertIsNone(gpslog.PpsReader.parse("0.000000000#0"))       # no pulse yet
        self.assertIsNone(gpslog.PpsReader.parse("garbage"))

    def test_each_edge_is_logged_once_and_a_missing_file_is_quiet(self):
        self.assertFalse(self.pps.poll_once())
        self.pulse("1000.500000000#1")
        self.assertTrue(self.pps.poll_once(now_wall=1000.55, now_mono=50.05))
        self.assertFalse(self.pps.poll_once(now_wall=1000.60, now_mono=50.10))   # same sequence number
        self.pulse("1001.500000000#2")
        self.assertTrue(self.pps.poll_once(now_wall=1001.52, now_mono=51.02))
        self.pps.close()
        rows = open(os.path.join(self.tmp.name, "gps_pps.csv")).read().splitlines()
        self.assertEqual(len(rows), 3)
        self.assertAlmostEqual(float(rows[1].split(",")[2]), 50.0, places=6)     # 1000.5 - (1000.55 - 50.05)

    def test_edge_before_picks_the_pulse_that_started_this_second(self):
        self.pulse("1000.5#1")
        self.pps.poll_once(now_wall=1000.5, now_mono=50.0)
        self.assertIsNone(self.pps.edge_before(49.9))
        self.assertIsNotNone(self.pps.edge_before(50.3))
        self.assertIsNone(self.pps.edge_before(51.2))           # a full second later: that pulse is for another second

    def test_pi_clock_error_comes_out_of_pulse_and_rmc_pairing(self):
        with tempfile.TemporaryDirectory() as d:
            g = gpslog.GpsLog(None, d, threading.Event(), serial=False)
            g.pps = self.pps
            fast = 0.8                      # the Pi clock is 0.8 s ahead of GPS time
            gps_second = datetime.datetime(2026, 10, 26, 12, 35, 19, tzinfo=UTC)
            self.pulse(f"{gps_second.timestamp() + fast:.9f}#7")
            self.pps.poll_once(now_wall=gps_second.timestamp() + fast + 0.05, now_mono=500.05)
            # the RMC for that second arrives 0.2 s after the pulse; the Pi stamps it with its fast clock
            g.handle(GGA, 500.2, gps_second + datetime.timedelta(seconds=fast + 0.2))
            g.handle(RMC, 500.21, gps_second + datetime.timedelta(seconds=fast + 0.21))
            g.flush()
            last = open(os.path.join(d, "gps.csv")).read().splitlines()[-1].split(",")
            self.assertAlmostEqual(float(last[3]), fast + 0.21, places=3)    # serial-path offset includes latency
            self.assertAlmostEqual(float(last[-1]), fast, places=3)          # the pulse pairing does not
            self.assertAlmostEqual(g.summary()["last_pps_offset_s"], fast, places=3)

    def test_rows_without_pps_leave_the_column_empty(self):
        with tempfile.TemporaryDirectory() as d:
            g = gpslog.GpsLog(None, d, threading.Event(), serial=False)
            g.handle(RMC, 1.0, wall(19))
            g.flush()
            self.assertEqual(open(os.path.join(d, "gps.csv")).read().splitlines()[-1].split(",")[-1], "")


class SerialPort(unittest.TestCase):
    def test_reads_sentences_from_a_real_tty(self):
        master, slave = os.openpty()
        name = os.ttyname(slave)
        stop = threading.Event()
        with tempfile.TemporaryDirectory() as d:
            g = gpslog.GpsLog(gpslog.open_serial(name, 115200), d, stop)
            th = threading.Thread(target=g.run)
            th.start()
            os.write(master, (GGA + "\r\n" + RMC + "\r\n").encode())
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not (g.rmc and g.has_fix()):
                time.sleep(0.05)
            stop.set()
            th.join(5)
            self.assertFalse(th.is_alive())
            self.assertTrue(g.rmc and g.tracker.sats == 12)
            self.assertEqual(len(open(os.path.join(d, "gps.csv")).read().splitlines()), 2)
        os.close(master)
        os.close(slave)


class InRecorder(unittest.TestCase):
    def test_frames_csv_gets_position_columns_and_status_gets_sats(self):
        with tempfile.TemporaryDirectory() as root:
            cfg = dict(podrec.DEFAULTS, root=root)
            rec = podrec.Recorder(cfg)
            rec.gps = gpslog.GpsLog(None, rec.dir, rec.stop, serial=False)
            rec.log.position = rec.gps.position
            rec.log.row("mark", 1, "before-fix", podrec.utcnow(), time.monotonic())
            now = time.monotonic()
            rec.gps.handle(GGA, now, podrec.utcnow())
            rec.gps.handle(RMC, now, podrec.utcnow())
            rec.log.row("mark", 2, "with-fix", podrec.utcnow(), time.monotonic())
            rec.log.close()
            rows = open(os.path.join(rec.dir, "frames.csv")).read().splitlines()
            self.assertEqual(rows[0].split(",")[-4:], ["lat", "lon", "alt_m", "gps_age_s"])
            self.assertEqual(rows[1].split(",")[5:], ["", "", "", ""])
            self.assertAlmostEqual(float(rows[2].split(",")[5]), -(35 + 17 / 60), places=6)

            pod = podrec.Pod(cfg)
            pod.rec = rec
            pod.thread = threading.Thread(target=time.sleep, args=(1,))
            pod.thread.start()
            st = pod.status()
            self.assertTrue(st.flags & P.FLAG_GPS_FIX)
            self.assertFalse(st.flags & P.FLAG_PPS)                     # no PPS wired in this test
            self.assertEqual((st.sats, st.hdop_10), (12, 7))
            pod.thread.join()


if __name__ == "__main__":
    unittest.main()

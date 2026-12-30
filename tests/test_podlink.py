import os
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "podrec"))
from thermal_pod import podproto as P  # noqa: E402
import podrec  # noqa: E402


class Wire(unittest.TestCase):
    def test_status_is_20_bytes_and_round_trips(self):
        s = P.Status(state=P.STATE_RECORDING, flags=P.FLAG_COLOUR_FRESH | P.FLAG_CLOCK_OK, fault=0,
                     colour_count=123456, thermal_count=4000000000, colour_age_s=3, thermal_age_ds=12,
                     free_mb=51234, sats=14, hdop_10=9, session_s=3600)
        b = s.pack()
        self.assertEqual(len(b), 20)
        self.assertEqual(P.Status.unpack(b), s)

    def test_out_of_range_values_are_clamped_not_wrapped(self):
        b = P.Status(colour_age_s=9999, thermal_age_ds=9999, free_mb=10**9, session_s=10**9, sats=300).pack()
        s = P.Status.unpack(b)
        self.assertEqual((s.colour_age_s, s.thermal_age_ds, s.free_mb, s.session_s, s.sats), (254, 254, 0xFFFF, 0xFFFF, 254))

    def test_no_value_sentinel_survives(self):
        s = P.Status.unpack(P.Status().pack())
        self.assertEqual((s.colour_age_s, s.thermal_age_ds, s.sats, s.hdop_10), (255, 255, 255, 255))

    def test_bad_length_and_version_rejected(self):
        with self.assertRaises(ValueError):
            P.Status.unpack(b"\0" * 19)
        with self.assertRaises(ValueError):
            P.Status.unpack(bytes([9]) + b"\0" * 19)

    def test_healthy_needs_recording_and_both_cameras_fresh(self):
        both = P.FLAG_COLOUR_FRESH | P.FLAG_THERMAL_FRESH
        self.assertTrue(P.Status(state=P.STATE_RECORDING, flags=both).healthy())
        self.assertFalse(P.Status(state=P.STATE_RECORDING, flags=P.FLAG_COLOUR_FRESH).healthy())
        self.assertFalse(P.Status(state=P.STATE_IDLE, flags=both).healthy())
        self.assertFalse(P.Status(state=P.STATE_RECORDING, flags=both, fault=P.FAULT_DISK).healthy())

    def test_commands(self):
        self.assertEqual(P.parse_command(P.pack_command(P.CMD_MARK, 7)), (P.CMD_MARK, 7))
        self.assertEqual(P.parse_command(b"\x01"), (P.CMD_START, 0))      # arg defaults to 0
        for bad in (b"", b"\x09\x00", b"\x01\x00\x00"):
            with self.assertRaises(ValueError):
                P.parse_command(bad)

    def test_describe_flags_stale_cameras(self):
        text = P.Status(state=P.STATE_RECORDING, colour_age_s=30).describe()
        self.assertIn("STALE", text)
        self.assertIn("no gps", text)

    def test_idle_is_not_reported_stale(self):
        self.assertNotIn("STALE", P.Status(state=P.STATE_IDLE).describe())


class FakeRec:
    def __init__(self, cfg, colour_age=1.0, thermal_age=0.2):
        self.cfg, self.stop = cfg, threading.Event()
        self.counts = {"colour": 5, "thermal": 40}
        self.start_mono = time.monotonic() - 100
        self.stopped_because = None
        self.marks = []
        self.gps = None
        self._a = (colour_age, thermal_age)

    def freshness(self):
        c, t = self._a
        return c, t, c < 2.5 * self.cfg["colour_interval_s"] + 1, t < max(3 / self.cfg["thermal_hz"], 1.5)

    def mark(self, label):
        self.marks.append(label)


class PodStatus(unittest.TestCase):
    def pod(self, **kw):
        cfg = dict(podrec.DEFAULTS, root="/tmp")
        pod = podrec.Pod(cfg)
        pod._clock = (time.monotonic(), True)          # skip timedatectl
        pod.rec = FakeRec(cfg, **kw)
        pod.thread = threading.Thread(target=time.sleep, args=(5,), daemon=True)
        pod.thread.start()
        return pod

    def test_recording_and_fresh(self):
        st = self.pod().status()
        self.assertEqual(st.state, P.STATE_RECORDING)
        self.assertTrue(st.flags & P.FLAG_COLOUR_FRESH and st.flags & P.FLAG_THERMAL_FRESH)
        self.assertEqual((st.colour_count, st.thermal_count), (5, 40))
        self.assertTrue(st.healthy())

    def test_a_dead_camera_goes_stale_while_the_process_is_still_alive(self):
        st = self.pod(colour_age=60.0).status()
        self.assertEqual(st.state, P.STATE_RECORDING)
        self.assertFalse(st.flags & P.FLAG_COLOUR_FRESH)
        self.assertTrue(st.flags & P.FLAG_THERMAL_FRESH)
        self.assertFalse(st.healthy())

    def test_stop_command_shows_stopping_and_records_why(self):
        pod = self.pod()
        pod.command(P.CMD_STOP, 0)
        self.assertEqual(pod.status().state, P.STATE_STOPPING)
        self.assertEqual(pod.rec.stopped_because, "stop command")

    def test_mark_labels_and_ignored_when_not_recording(self):
        pod = self.pod()
        pod.command(P.CMD_MARK, 2)
        self.assertEqual(pod.rec.marks, ["pilot-2"])
        idle = podrec.Pod(dict(podrec.DEFAULTS, root="/tmp"))
        idle.command(P.CMD_MARK, 1)                      # no recorder: must not raise

    def test_idle_when_nothing_started(self):
        pod = podrec.Pod(dict(podrec.DEFAULTS, root="/tmp"))
        pod._clock = (time.monotonic(), True)
        st = pod.status()
        self.assertEqual((st.state, st.fault), (P.STATE_IDLE, 0))

    def test_fault_codes_from_stop_reason(self):
        pod = podrec.Pod(dict(podrec.DEFAULTS, root="/tmp"))
        pod._clock = (time.monotonic(), True)
        rec = FakeRec(pod.cfg)
        rec.run = lambda: setattr(rec, "stopped_because", "rpicam-still exited 1")
        pod._run(rec)
        self.assertEqual(pod.fault, P.FAULT_CAMERA)
        self.assertEqual(pod.status().state, P.STATE_FAULT)
        rec.run = lambda: setattr(rec, "stopped_because", "disk nearly full")
        pod._run(rec)
        self.assertEqual(pod.fault, P.FAULT_DISK)


if __name__ == "__main__":
    unittest.main()

import csv
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from thermal_pod import sessionqa  # noqa: E402

HEAD = ["kind", "index", "file", "wall_utc", "mono_s", "lat", "lon", "alt_m", "gps_age_s"]


def make(d, thermal_every=0.2, n=100, colour_every=4.0, ended=True, gps_port=None, gps_rows=(), lat="", why="stop command",
         drop_file=None, rmc=0):
    os.makedirs(os.path.join(d, "thermal")), os.makedirs(os.path.join(d, "colour"))
    rows = []
    for i in range(n):
        rows.append(["thermal", i + 1, f"thermal/t_{i + 1:06d}.raw", "w", 100 + i * thermal_every, lat, lat, "", ""])
    for i in range(int(n * thermal_every / colour_every)):
        rows.append(["colour", i + 1, f"colour/c_{i + 1:06d}.jpg", "w", 100 + i * colour_every, lat, lat, "", ""])
    rows.append(["mark", 1, "pilot-1", "w", 105, "", "", "", ""])
    with open(os.path.join(d, "frames.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(HEAD), w.writerows(rows)
    for r in rows:
        if r[0] != "mark" and r[2] != drop_file:
            open(os.path.join(d, r[2]), "wb").close()
    with open(os.path.join(d, "gps.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["pi_mono_s", "pi_wall_utc", "gps_utc", "offset_s", "lat", "lon", "alt_m", "speed_mps", "course_deg", "sats", "hdop", "quality", "pps_offset_s"])
        w.writerows(gps_rows)
    meta = {"config": {"thermal_hz": 1 / thermal_every if thermal_every <= 0.2 else 5.0, "colour_interval_s": 4.0, "gps_port": gps_port},
            "stopped_because": why, "clock": {"ntp_synchronized": True}, "gps": {"rmc": rmc, "sentences": 10, "bad_checksum": 0}}
    if ended:
        meta["ended_utc"] = "2026-10-26T00:00:00+00:00"
    with open(os.path.join(d, "session.json"), "w") as f:
        json.dump(meta, f)


class Qa(unittest.TestCase):
    def run_qa(self, **kw):
        with tempfile.TemporaryDirectory() as d:
            s = os.path.join(d, "20261026T000000Z")
            os.makedirs(s)
            make(s, **kw)
            return sessionqa.check(s)

    def texts(self, r):
        return " | ".join(t for _, t in r["findings"])

    def test_a_clean_session_without_gps_only_warns_about_position(self):
        r = self.run_qa()
        self.assertEqual(r["verdict"], "WARN")
        self.assertEqual([t for _, t in r["findings"]], ["no GPS port configured: positions can only come from the flight log"])
        self.assertEqual(r["stats"]["thermal"]["count"], 100)

    def test_a_recorder_far_below_its_configured_rate_fails(self):
        r = self.run_qa(thermal_every=1.0, n=30)
        self.assertEqual(r["verdict"], "FAIL")
        self.assertIn("thermal: one frame per 1 s, 5.0x", self.texts(r))

    def test_a_missing_frame_file_fails(self):
        r = self.run_qa(drop_file="colour/c_000002.jpg")
        self.assertEqual(r["verdict"], "FAIL")
        self.assertIn("not on disk, e.g. colour/c_000002.jpg", self.texts(r))

    def test_a_session_that_never_closed_warns_and_a_self_stop_fails(self):
        self.assertIn("never closed", self.texts(self.run_qa(ended=False)))
        self.assertEqual(self.run_qa(why="rpicam-still exited 1")["verdict"], "FAIL")

    def test_gps_talking_without_a_fix_is_not_called_silent(self):
        t = self.texts(self.run_qa(gps_port="/dev/serial0", rmc=42))
        self.assertIn("never had a fix", t)
        self.assertNotIn("nothing arrived", t)
        self.assertIn("nothing arrived", self.texts(self.run_qa(gps_port="/dev/serial0")))

    def test_a_good_fix_and_a_clock_off_by_a_second(self):
        rows = [[1, "w", "g", 1.2, -35.1, 149.1, 600, 0, 0, 9, 1.1, 1, ""]] * 5
        r = self.run_qa(gps_port="/dev/serial0", gps_rows=rows, lat="-35.1", rmc=5)
        t = self.texts(r)
        self.assertNotIn("never had a fix", t)
        self.assertIn("+1.20 s from GPS time", t)
        self.assertEqual((r["stats"]["gps"]["max_sats"], r["stats"]["gps"]["best_hdop"]), (9, 1.1))

    def test_a_big_gap_is_listed_with_where_it_happened(self):
        with tempfile.TemporaryDirectory() as d:
            make(d)
            with open(os.path.join(d, "frames.csv")) as f:
                rows = list(csv.reader(f))
            for r in rows[1:]:
                if r[0] == "thermal" and int(r[1]) > 50:
                    r[4] = str(float(r[4]) + 6.0)          # a 6 s hole after frame 50
            with open(os.path.join(d, "frames.csv"), "w", newline="") as f:
                csv.writer(f).writerows(rows)
            self.assertIn("1 gap(s) over 2 s: 6.2 s at +9.8 s", self.texts(sessionqa.check(d)))

    def test_not_a_session_fails_cleanly(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(sessionqa.check(d)["verdict"], "FAIL")

    def test_the_server_lists_only_real_sessions_newest_first(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server"))
        import siteserver
        with tempfile.TemporaryDirectory() as d:
            for n in ("20261025T000000Z", "20261026T000000Z"):
                os.makedirs(os.path.join(d, n))
                make(os.path.join(d, n))
            os.makedirs(os.path.join(d, "stray"))
            got = siteserver.qa_all(d)["sessions"]
            self.assertEqual([r["name"] for r in got], ["20261026T000000Z", "20261025T000000Z"])
            self.assertEqual(siteserver.qa_all(os.path.join(d, "nope")), {"sessions": []})


if __name__ == "__main__":
    unittest.main()

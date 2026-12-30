import csv
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from thermal_pod import flightlog, sessiongeo  # noqa: E402

HEAD = ["kind", "index", "file", "wall_utc", "mono_s", "lat", "lon", "alt_m", "gps_age_s"]


def write_session(d, rows):
    with open(os.path.join(d, "frames.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(HEAD), w.writerows(rows)


def write_log(path, rows, alt="altitude(feet)"):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["latitude", "longitude", alt, "compass_heading(degrees)", "gimbal_pitch(degrees)", "datetime(utc)"])
        w.writerows(rows)


class Geo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.addCleanup(self.tmp.cleanup)

    def test_flight_log_fills_only_the_frames_the_pod_could_not_place(self):
        write_session(self.d, [
            ["thermal", 1, "t1", "2026-10-26T03:00:00.000Z", 1, -35.0, 149.0, 600, 0.1],
            ["thermal", 2, "t2", "2026-10-26T03:00:01.000Z", 2, "", "", "", ""],
            ["mark", 1, "pilot-1", "2026-10-26T03:00:01.000Z", 2, "", "", "", ""]])
        log = os.path.join(self.d, "log.csv")
        write_log(log, [[-36.0, 150.0, 100, 90, -90, "2026-10-26 03:00:00.500"], [-36.0, 150.002, 100, 90, -80, "2026-10-26 03:00:01.500"]])
        fr = sessiongeo.frames(self.d, flightlog.load(log))
        self.assertEqual([f["source"] for f in fr], ["pod", "flightlog"])        # the mark row is not a frame
        self.assertEqual((fr[0]["lat"], fr[0]["lon"]), (-35.0, 149.0))           # the pod's own fix is never overwritten
        self.assertAlmostEqual(fr[1]["lon"], 150.001, 6)                         # halfway between the two samples
        self.assertAlmostEqual(fr[1]["alt_m"], 100 * 0.3048, 4)                  # feet column converted
        self.assertAlmostEqual(fr[1]["gimbal_pitch"], -85, 6)

    def test_a_hole_in_the_log_is_not_bridged(self):
        log = os.path.join(self.d, "log.csv")
        write_log(log, [[-36, 150, 10, 0, 0, "2026-10-26 03:00:00"], [-36, 150.1, 10, 0, 0, "2026-10-26 03:00:30"]], alt="altitude(m)")
        fx = flightlog.load(log)
        self.assertIsNone(flightlog.at(fx, flightlog.parse_time("2026-10-26T03:00:15Z")))
        self.assertIsNone(flightlog.at(fx, flightlog.parse_time("2026-10-26T02:59:00Z")))         # before the log starts
        self.assertEqual(flightlog.load(log)[0].alt_m, 10)                                        # (m) is not converted

    def test_clock_offset_moves_the_lookup(self):
        log = os.path.join(self.d, "log.csv")
        write_log(log, [[-36, 150.000, 1, 0, 0, "2026-10-26 03:00:00"], [-36, 150.001, 1, 0, 0, "2026-10-26 03:00:01"]])
        fx = flightlog.load(log)
        t = flightlog.parse_time("2026-10-26T03:00:00Z")
        self.assertAlmostEqual(flightlog.at(fx, t, 0.5).lon, 150.0005, 6)

    def test_zero_zero_rows_and_a_log_without_a_time_column(self):
        log = os.path.join(self.d, "log.csv")
        write_log(log, [[0, 0, 0, 0, 0, "2026-10-26 03:00:00"], [-36, 150, 5, 0, 0, "2026-10-26 03:00:01"]])
        self.assertEqual(len(flightlog.load(log)), 1)
        with open(log, "w") as f:
            f.write("latitude,longitude\n1,2\n")
        with self.assertRaisesRegex(ValueError, "header"):
            flightlog.load(log)

    def test_geojson_and_track_stats(self):
        rows = [["thermal", i + 1, f"t{i}", f"2026-10-26T03:00:0{i}.000Z", i, -35.0, 149.0 + i * 0.0001, 600, 0.1] for i in range(5)]
        rows.append(["colour", 1, "c1", "2026-10-26T03:00:02.000Z", 2, "", "", "", ""])
        write_session(self.d, rows)
        fr = sessiongeo.frames(self.d)
        st = sessiongeo.stats(fr)
        self.assertEqual(st["by_source"], {"pod": 5, "flightlog": 0, "none": 1})
        self.assertAlmostEqual(st["track_m"], 4 * 0.0001 * 111320 * 0.8192, delta=0.1)     # cos(35 deg) = 0.8192
        self.assertAlmostEqual(st["mean_speed_mps"], st["track_m"] / 4, delta=0.05)
        gj = sessiongeo.geojson(fr)
        self.assertEqual([f["geometry"]["type"] for f in gj["features"]], ["Point"] * 5 + ["LineString"])
        json.dumps(gj)


if __name__ == "__main__":
    unittest.main()

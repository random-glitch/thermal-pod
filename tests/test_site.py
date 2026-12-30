import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from thermal_pod import site  # noqa: E402

LAT, LON = 10.30, 20.12


def way(i, lat, lon, w=30.0, h=4.0):
    dx, dy = w / 91000.0, h / 111300.0
    pts = [(lat, lon), (lat, lon + dx), (lat + dy, lon + dx), (lat + dy, lon), (lat, lon)]
    return {"id": i, "geometry": [{"lat": a, "lon": b} for a, b in pts], "tags": {"power": "generator"}}


def fake(elements):
    return lambda q: {"elements": elements}


ROWS = [way(i, LAT + i * 8 / 111300.0, LON) for i in range(12)]            # 12 rows, 8 m apart


class PlanSite(unittest.TestCase):
    def test_solar_rows_become_a_plan_with_csv(self):
        r = site.plan_site({"lat": LAT, "lon": LON}, fake(ROWS))
        self.assertEqual(r["source"], "openstreetmap")
        self.assertEqual(len(r["outlines"]["features"]), 12)
        self.assertGreaterEqual(r["plan"]["batteries"], 1)
        self.assertIn("latitude", r["plan"]["parts"][0]["csv"].splitlines()[0])
        self.assertEqual(r["plan"]["summary"]["thermal_cm_per_pixel"], 8.0)
        self.assertIn("OpenStreetMap", r["attribution"])
        part = r["plan"]["parts"][0]
        self.assertEqual(len(part["path"]), part["waypoints"])           # one lat/lon per CSV row, in flying order
        self.assertAlmostEqual(part["path"][0][0], float(part["csv"].splitlines()[1].split(",")[0]), places=6)

    def test_nothing_mapped_says_so_instead_of_failing(self):
        r = site.plan_site({"lat": LAT, "lon": LON}, fake([]))
        self.assertIsNone(r["plan"])
        self.assertTrue(any("draw the outline" in n for n in r["notes"]))

    def test_building_picks_the_nearest_and_uses_the_roof_preset(self):
        near, far = way(1, LAT, LON, 12, 10), way(2, LAT + 0.0005, LON + 0.0005, 12, 10)
        r = site.plan_site({"lat": LAT + 0.00004, "lon": LON + 0.00006, "kind": "building", "roof_height_m": 6},
                           fake([far, near]))
        self.assertEqual([f["properties"]["osm"] for f in r["outlines"]["features"]], [1])
        self.assertEqual(r["plan"]["summary"]["thermal_cm_per_pixel"], 2.5)
        self.assertAlmostEqual(r["plan"]["altitude_m"] - r["plan"]["height_above_surface_m"], 6.0, places=1)
        self.assertTrue(any("nearest" in n for n in r["notes"]))

    def test_a_huge_area_is_flagged_not_silently_planned(self):
        big = way(9, LAT, LON, 400, 400)
        r = site.plan_site({"lat": LAT, "lon": LON, "kind": "building"}, fake([big]))
        self.assertGreater(r["plan"]["batteries"], site.MAX_SENSIBLE_BATTERIES)
        self.assertTrue(any("too much for one outing" in n for n in r["notes"]))

    def test_edited_outlines_replan_without_any_lookup(self):
        def boom(q):
            raise AssertionError("must not call Overpass")
        first = site.plan_site({"lat": LAT, "lon": LON}, fake(ROWS))
        r = site.plan_site({"outlines": first["outlines"], "cm_per_pixel": 12}, boom)
        self.assertEqual(r["source"], "edited")
        self.assertEqual(r["plan"]["summary"]["thermal_cm_per_pixel"], 12.0)

    def test_bad_input_is_a_value_error(self):
        for bad in ({"lat": 95, "lon": 0}, {"lat": 0, "lon": 0, "radius_m": 5000}, {"lat": 0, "lon": 0, "kind": "x"},
                    {"lat": 0, "lon": 0, "preset": "x"}, {"lat": 0, "lon": 0, "cm_per_pixel": 0}):
            with self.assertRaises(ValueError, msg=bad):
                site.plan_site(bad, fake([]))
        with self.assertRaises(KeyError):
            site.plan_site({}, fake([]))


class Http(unittest.TestCase):
    def test_server_round_trip_and_errors(self):
        from http.server import ThreadingHTTPServer
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server"))
        import siteserver
        srv = ThreadingHTTPServer(("127.0.0.1", 0), siteserver.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_port}"
        try:
            self.assertEqual(json.load(urllib.request.urlopen(base + "/health")), {"ok": True})
            rows = site.plan_site({"lat": LAT, "lon": LON}, fake(ROWS))["outlines"]
            req = urllib.request.Request(base + "/plan", json.dumps({"outlines": rows}).encode())
            self.assertGreaterEqual(json.load(urllib.request.urlopen(req))["plan"]["batteries"], 1)
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(urllib.request.Request(base + "/plan", b'{"lat": 99, "lon": 0}'))
            self.assertEqual(cm.exception.code, 400)
        finally:
            srv.shutdown()


if __name__ == "__main__":
    unittest.main()

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from thermal_pod import goal as G, survey as S  # noqa: E402


def rect(w, h, lat0=10.49, lon0=20.14):
    g = S.Grid(lat0, lon0)
    return [g.to_ll(x, y) for x, y in ((0, 0), (w, 0), (w, h), (0, h))]


class Goal(unittest.TestCase):
    def test_height_matches_the_footprint_maths(self):
        # 8.3 cm/pixel is what 20 m gave in the planner before this module existed
        self.assertAlmostEqual(G.height_for(8.3), 20.0, delta=0.1)
        for cm in (1.7, 4.1, 12.0):
            h = G.height_for(cm)
            self.assertAlmostEqual(100 * S.footprint(h, 56.0) / 256, cm, places=6)

    def test_screening_flies_fast_without_colour(self):
        p, notes = G.params_for(G.PRESETS["screening"])
        self.assertAlmostEqual(p.alt_m, 19.3, delta=0.1)
        self.assertEqual(p.speed_mps, 4.0)
        self.assertEqual(notes, [])

    def test_clearance_raises_the_height_and_says_so(self):
        p, notes = G.params_for(G.Goal(cm_per_pixel=1.0, clearance_m=5.0))
        self.assertEqual(p.height_m, 5.0)
        self.assertTrue(any("clearance" in n for n in notes))

    def test_height_is_capped(self):
        p, notes = G.params_for(G.Goal(cm_per_pixel=60.0, clearance_m=1.0))
        self.assertEqual(p.height_m, G.MAX_HEIGHT_M)
        self.assertTrue(any("limit" in n for n in notes))

    def test_colour_slows_to_the_overlap_speed(self):
        g = G.Goal(cm_per_pixel=8.0, colour=True, max_speed_mps=4.0)
        p, notes = G.params_for(g)
        along_c = S.footprint(p.height_m, p.colour_along_fov_deg)
        self.assertAlmostEqual(p.speed_mps * p.colour_interval_s / along_c, 0.4, delta=0.02)
        self.assertTrue(any("colour" in n for n in notes))

    def test_colour_speed_never_below_the_floor(self):
        p, notes = G.params_for(G.PRESETS["roof"])         # 6 m high: 0.45 m/s would be needed
        self.assertEqual(p.speed_mps, G.MIN_SPEED_MPS)
        self.assertTrue(any("overlap less" in n for n in notes))

    def test_faster_colour_camera_allows_a_faster_flight(self):
        slow, _ = G.params_for(G.PRESETS["roof"])
        fast, _ = G.params_for(G.PRESETS["roof"], base=S.Params(colour_interval_s=1.0))
        self.assertGreater(fast.speed_mps, slow.speed_mps)

    def test_roof_height_goes_into_the_altitude_not_the_pixel_size(self):
        g = G.Goal(cm_per_pixel=4.0, surface_m=7.0, clearance_m=3.0)
        p, notes = G.params_for(g)
        self.assertAlmostEqual(p.alt_m - 7.0, G.height_for(4.0), places=6)
        plan = S.plan_survey(rect(20, 12), p)
        s = S.summary(plan)
        self.assertAlmostEqual(s["thermal_cm_per_pixel"], 4.0, delta=0.05)
        self.assertIn(f"{p.alt_m:g}", S.litchi_csv(plan, plan.segments).splitlines()[1].split(",")[2])
        self.assertTrue(any("7 m above it" in n for n in s["notes"]))

    def test_base_settings_survive(self):
        p, _ = G.params_for(G.PRESETS["screening"], base=S.Params(bearing_deg=33.0, max_minutes=9.0))
        self.assertEqual((p.bearing_deg, p.max_minutes), (33.0, 9.0))

    def test_roof_plan_has_more_lines_than_the_farm_plan_for_the_same_area(self):
        farm, _ = G.params_for(G.PRESETS["screening"])
        roof, _ = G.params_for(G.PRESETS["roof"])
        a = S.plan_survey(rect(40, 30), farm)
        b = S.plan_survey(rect(40, 30), roof)
        self.assertGreater(len(b.lines), len(a.lines))


if __name__ == "__main__":
    unittest.main()

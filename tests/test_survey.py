import csv
import io
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from thermal_pod import survey as S  # noqa: E402

LAT, LON = 10.30, 20.12


def rect(w_m, h_m, lat=LAT, lon=LON, rot_deg=0.0):
    """Rectangle w east x h north, optionally rotated, as (lat, lon) corners."""
    g = S.Grid(lat, lon)
    th = math.radians(rot_deg)
    out = []
    for x, y in ((0, 0), (w_m, 0), (w_m, h_m), (0, h_m)):
        out.append(g.to_ll(x * math.cos(th) - y * math.sin(th), x * math.sin(th) + y * math.cos(th)))
    return out


class Geometry(unittest.TestCase):
    def test_footprint_matches_the_design_numbers(self):
        # 20 m, 56 deg: 2*20*tan(28) = 21.3 m across 256 px = 8.3 cm/pixel
        self.assertAlmostEqual(S.footprint(20, 56), 21.27, places=1)

    def test_grid_round_trip(self):
        g = S.Grid(LAT, LON)
        lat, lon = g.to_ll(*g.to_xy(10.301, 20.123))
        self.assertAlmostEqual(lat, 10.301, places=9)
        self.assertAlmostEqual(lon, 20.123, places=9)

    def test_grid_distances_are_metres(self):
        g = S.Grid(LAT, LON)
        x, y = g.to_xy(LAT + 0.001, LON)
        self.assertAlmostEqual(y, 111.3, delta=0.5)
        self.assertAlmostEqual(x, 0.0, places=6)


class Lines(unittest.TestCase):
    def plan(self, poly, **kw):
        return S.plan_survey(poly, S.Params(**kw))

    def test_spacing_gives_at_least_the_asked_sidelap(self):
        pl = self.plan(rect(100, 60), bearing_deg=90)
        across = S.footprint(20, 56)
        self.assertLessEqual(pl.spacing_m, across * 0.4 + 1e-6)
        self.assertGreaterEqual(1 - pl.spacing_m / across, 0.6 - 1e-6)

    def test_lines_run_along_the_long_side_by_default(self):
        pl = self.plan(rect(120, 40))
        self.assertAlmostEqual(pl.bearing_deg, 90.0, delta=1.5)       # east-west
        pl = self.plan(rect(40, 120))
        self.assertLess(min(pl.bearing_deg, 180 - pl.bearing_deg), 1.5)  # north-south

    def test_rotated_site_is_followed(self):
        pl = self.plan(rect(120, 40, rot_deg=30))                      # long side points 30 deg ccw from east
        self.assertAlmostEqual(pl.bearing_deg, 60.0, delta=1.5)

    def test_every_line_covers_the_polygon_and_overruns(self):
        pl = self.plan(rect(100, 40), bearing_deg=90, overrun_m=3.0)
        for line in pl.lines:
            (x0, y0, x1, y1), = line
            self.assertAlmostEqual(abs(x1 - x0), 106.0, delta=0.5)

    def test_serpentine_alternates_direction(self):
        pl = self.plan(rect(100, 80), bearing_deg=90)
        self.assertGreater(len(pl.lines), 2)
        dirs = [math.copysign(1, l[0][2] - l[0][0]) for l in pl.lines]
        self.assertTrue(all(a != b for a, b in zip(dirs, dirs[1:])))

    def test_consecutive_lines_join_at_the_same_end(self):
        pl = self.plan(rect(100, 80), bearing_deg=90)
        for a, b in zip(pl.lines, pl.lines[1:]):
            self.assertAlmostEqual(a[-1][2], b[0][0], delta=0.01)       # same x: the turn is short

    def test_concave_polygon_skips_the_gap(self):
        g = S.Grid(LAT, LON)
        # a U shape opening north: the notch is 30..70 m in x, 20..60 m in y
        xy = [(0, 0), (100, 0), (100, 60), (70, 60), (70, 20), (30, 20), (30, 60), (0, 60)]
        poly = [g.to_ll(x, y) for x, y in xy]
        pl = self.plan(poly, bearing_deg=90)
        two = [l for l in pl.lines if len(l) == 2]
        self.assertTrue(two, "lines through the arms should be split in two")
        for l in two:
            gap = l[1][0] - l[0][2] if l[0][2] < l[1][0] else l[0][2] - l[1][0]
            self.assertGreater(abs(gap), 30)

    def test_tiny_or_degenerate_polygon_is_rejected(self):
        with self.assertRaises(ValueError):
            S.plan_survey([(LAT, LON), (LAT, LON + 1e-6)])
        with self.assertRaises(ValueError):
            self.plan([(LAT, LON), (LAT, LON + 5e-6), (LAT, LON + 1e-5)])

    def test_higher_means_fewer_lines(self):
        lo = self.plan(rect(100, 100), alt_m=15, bearing_deg=90)
        hi = self.plan(rect(100, 100), alt_m=30, bearing_deg=90)
        self.assertGreater(len(lo.lines), len(hi.lines))


class Parts(unittest.TestCase):
    def test_a_big_site_is_split_for_battery_and_waypoint_limit(self):
        pl = S.plan_survey(rect(400, 300), S.Params(bearing_deg=90, max_minutes=5))
        parts = S.split_parts(pl)
        self.assertGreater(len(parts), 1)
        for pt in parts:
            self.assertLessEqual(pl.minutes(pt), 5 + 1e-6)
            self.assertLessEqual(2 * len(pt), pl.params.max_waypoints)
        self.assertEqual(sum(len(p) for p in parts), len(pl.segments))

    def test_small_site_is_one_part(self):
        pl = S.plan_survey(rect(60, 40))
        self.assertEqual(len(S.split_parts(pl)), 1)

    def test_a_single_overlong_segment_still_gets_its_own_part(self):
        pl = S.plan_survey(rect(600, 20), S.Params(bearing_deg=90, max_minutes=1))
        parts = S.split_parts(pl)
        self.assertEqual(sum(len(p) for p in parts), len(pl.segments))


class Csv(unittest.TestCase):
    def rows(self, text):
        return list(csv.reader(io.StringIO(text)))

    def test_header_and_rows_have_the_same_width(self):
        pl = S.plan_survey(rect(100, 60))
        rows = self.rows(S.litchi_csv(pl, pl.segments))
        self.assertEqual(rows[0][0], "latitude")
        self.assertEqual({len(r) for r in rows}, {len(S.LITCHI_HEADER.split(","))})

    def test_two_waypoints_per_segment_at_the_planned_height_and_speed(self):
        pl = S.plan_survey(rect(100, 60), S.Params(alt_m=25, speed_mps=3.5, agl=True))
        rows = self.rows(S.litchi_csv(pl, pl.segments))[1:]
        self.assertEqual(len(rows), 2 * len(pl.segments))
        cols = S.LITCHI_HEADER.split(",")
        ia, isp, im = cols.index("altitude(m)"), cols.index("speed(m/s)"), cols.index("altitudemode")
        for r in rows:
            self.assertEqual((r[ia], r[isp], r[im]), ("25", "3.5", "1"))

    def test_heading_follows_the_line_and_actions_are_none(self):
        pl = S.plan_survey(rect(100, 60), S.Params(bearing_deg=90))
        rows = self.rows(S.litchi_csv(pl, pl.segments))[1:]
        cols = S.LITCHI_HEADER.split(",")
        ih, it = cols.index("heading(deg)"), cols.index("actiontype1")
        self.assertAlmostEqual(float(rows[0][ih]), 90.0, delta=0.5)
        self.assertAlmostEqual(float(rows[2][ih]), 270.0, delta=0.5)
        self.assertTrue(all(r[it] == "-1" for r in rows))

    def test_coordinates_land_back_on_the_polygon(self):
        poly = rect(100, 60)
        pl = S.plan_survey(poly, S.Params(overrun_m=0))
        rows = self.rows(S.litchi_csv(pl, pl.segments))[1:]
        lats = [float(r[0]) for r in rows]
        lons = [float(r[1]) for r in rows]
        self.assertGreaterEqual(min(lats), min(a for a, _ in poly) - 1e-6)
        self.assertLessEqual(max(lats), max(a for a, _ in poly) + 1e-6)
        self.assertGreaterEqual(min(lons), min(b for _, b in poly) - 1e-6)
        self.assertLessEqual(max(lons), max(b for _, b in poly) + 1e-6)


class Summary(unittest.TestCase):
    def test_design_numbers(self):
        s = S.summary(S.plan_survey(rect(100, 60), S.Params(bearing_deg=90)))
        self.assertAlmostEqual(s["thermal_cm_per_pixel"], 8.3, delta=0.1)
        self.assertGreaterEqual(s["thermal_sidelap"], 0.6)
        self.assertGreater(s["thermal_forward_overlap"], 0.9)

    def test_slow_colour_camera_is_flagged(self):
        s = S.summary(S.plan_survey(rect(100, 60)))          # 4 m/s x 4 s = 16 m vs a ~15 m footprint
        self.assertLess(s["colour_forward_overlap"], 0.6)
        self.assertTrue(any("colour camera" in n for n in s["notes"]))

    def test_slower_clears_the_colour_note(self):
        s = S.summary(S.plan_survey(rect(100, 60), S.Params(speed_mps=1.2)))
        self.assertFalse(any("colour camera" in n for n in s["notes"]))

    def test_svg_has_the_polygon_and_path(self):
        svg = S.preview_svg(S.plan_survey(rect(100, 60)))
        self.assertIn("<polygon", svg)
        self.assertIn("<polyline", svg)


class MultiRing(unittest.TestCase):
    """Several separate things to image (solar rows): fly where they are, not over the empty ground between."""

    def blocks(self, gap_m):
        a = rect(40, 60)                                   # two 40 x 60 m blocks side by side, gap_m apart
        b = rect(40, 60, lon=LON + (40 + gap_m) / 91000.0)
        return [a, b]

    def test_small_gap_is_bridged_into_one_segment_per_line(self):
        plan = S.plan_survey(self.blocks(10), S.Params(bearing_deg=90))
        self.assertTrue(all(len(line) == 1 for line in plan.lines))

    def test_large_gap_splits_every_line_and_is_not_flown(self):
        near = S.plan_survey(self.blocks(10), S.Params(bearing_deg=90))
        far = S.plan_survey(self.blocks(80), S.Params(bearing_deg=90))
        self.assertTrue(all(len(line) == 2 for line in far.lines))
        flown = lambda pl: sum(math.hypot(x1 - x0, y1 - y0) for x0, y0, x1, y1 in pl.segments)
        self.assertLess(flown(far), 2 * 60 * len(far.lines) * 0.9 + 1)          # ~2 blocks wide, not the 160 m span
        self.assertGreater(flown(near), flown(far) * 0.8)

    def test_empty_band_between_two_blocks_gets_no_line(self):
        a = rect(60, 20)
        b = rect(60, 20, lat=LAT + 150 / 111300.0)          # 130 m of bare ground north of a
        plan = S.plan_survey([a, b], S.Params(bearing_deg=90))
        ys = [y for line in plan.lines for _, y0, _, y1 in line for y in (y0, y1)]     # local metres, centred on the pair
        self.assertFalse(any(abs(y) < 50 for y in ys))      # blocks sit at y = -85..-65 and 65..85: nothing between
        self.assertTrue(any(y < -50 for y in ys) and any(y > 50 for y in ys))

    def test_zigzag_survives_an_empty_band(self):
        # two blocks with bare ground between: consecutive flown lines must start where the last one ended, whatever
        # the number of empty bands skipped (an odd count used to flip the direction and fly a diagonal across the block)
        for gap_m in range(30, 70, 5):
            a, b = rect(60, 20), rect(60, 20, lat=LAT + (20 + gap_m) / 111300.0)
            plan = S.plan_survey([a, b], S.Params(bearing_deg=90))
            flat = [seg for line in plan.lines for seg in line]
            for s0, s1 in zip(flat, flat[1:]):
                self.assertLess(abs(s1[0] - s0[2]), 15.0, f"gap {gap_m} m: diagonal transit across the block")

    def test_single_ring_in_a_list_equals_the_bare_ring(self):
        r = rect(100, 60)
        one, wrapped = S.plan_survey(r), S.plan_survey([r])
        self.assertEqual(one.segments, wrapped.segments)

    def test_svg_draws_one_polygon_per_ring(self):
        svg = S.preview_svg(S.plan_survey(self.blocks(10)))
        self.assertEqual(svg.count("<polygon"), 2)


if __name__ == "__main__":
    unittest.main()

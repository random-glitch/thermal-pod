"""Survey planner: a polygon on the ground -> lawnmower flight lines -> Litchi waypoint CSVs.

Pure Python, no dependencies, so the same logic can be ported to the tablet app. Everything is worked out in a
local metre grid around the polygon (fine for a site under a few km), then converted back to lat/lon.

The pod records continuously from power-on, so the mission does not trigger the camera: the waypoints only
have to fly straight, level and at a steady speed over the panels. Litchi's global settings (heading mode,
path mode, finish action) are not stored in a CSV and are set in the app.
"""
import csv
import io
import math
from dataclasses import dataclass, field

R_EARTH = 6378137.0
LITCHI_MAX_WAYPOINTS = 99
LITCHI_HEADER = ("latitude,longitude,altitude(m),heading(deg),curvesize(m),rotationdir,gimbalmode,"
                 "gimbalpitchangle,actiontype1,actionparam1,altitudemode,speed(m/s),poi_latitude,"
                 "poi_longitude,poi_altitude(m),poi_altitudemode,photo_timeinterval,photo_distinterval")


@dataclass
class Params:
    alt_m: float = 20.0              # height over the take-off point (or the ground with agl=True)
    surface_m: float = 0.0           # top of what is being imaged (a roof), in the same reference as alt_m
    agl: bool = False                # Litchi altitudemode: False = above take-off (0), True = above ground (1)
    speed_mps: float = 4.0
    sidelap: float = 0.60            # thermal image overlap between neighbouring lines
    forward_overlap: float = 0.80
    thermal_across_fov_deg: float = 56.0   # InfiRay P2 Pro 256x192: 56 x 42.2; the wide side across the track
    thermal_along_fov_deg: float = 42.2
    thermal_hz: float = 5.0
    colour_across_fov_deg: float = 66.0    # Camera Module 3 standard lens: 66 x 41
    colour_along_fov_deg: float = 41.0
    colour_interval_s: float = 4.0
    merge_gap_m: float = 25.0        # several targets: fly straight over a gap this short instead of stopping and turning
    overrun_m: float = 3.0           # fly this far past the polygon edge so the aircraft is steady over the panels
    bearing_deg: float = None        # compass bearing of the lines; None = the direction that needs the fewest lines
    max_minutes: float = 14.0        # flight time per mission part (one Phantom 4 battery is ~25 min, keep a reserve)
    turn_s: float = 15.0             # allowance per 180 degree turn; calibrated so a 22-waypoint, 1798 m mission at 4 m/s reads
                                     # 10 min like the Litchi app (it stops and turns at every waypoint)
    max_waypoints: int = LITCHI_MAX_WAYPOINTS - 1

    @property
    def height_m(self):
        """Height of the aircraft above what it is imaging; this, not alt_m, sets the pixel size."""
        return self.alt_m - self.surface_m


def footprint(alt_m, fov_deg):
    return 2.0 * alt_m * math.tan(math.radians(fov_deg) / 2.0)


class Grid:
    """Equirectangular metres around a reference point; x east, y north."""

    def __init__(self, lat0, lon0):
        self.lat0, self.lon0 = lat0, lon0
        self.kx = R_EARTH * math.cos(math.radians(lat0)) * math.pi / 180.0
        self.ky = R_EARTH * math.pi / 180.0

    def to_xy(self, lat, lon):
        return ((lon - self.lon0) * self.kx, (lat - self.lat0) * self.ky)

    def to_ll(self, x, y):
        return (self.lat0 + y / self.ky, self.lon0 + x / self.kx)


def best_direction(pts):
    """Angle (radians, from +x) of travel that minimises the polygon's extent across it = fewest lines."""
    best = None
    for deg in range(0, 180):
        th = math.radians(deg)
        nx, ny = -math.sin(th), math.cos(th)
        v = [nx * x + ny * y for x, y in pts]
        w = max(v) - min(v)
        if best is None or w < best[0] - 1e-9:
            best = (w, th)
    return best[1]


def _line_segments(pts, th, s):
    """u-ranges of the polygon along the line n.p = s, as sorted [(u0, u1), ...]."""
    ux, uy, nx, ny = math.cos(th), math.sin(th), -math.sin(th), math.cos(th)
    s += 1e-6                     # keeps the line off exact vertices
    us = []
    for i in range(len(pts)):
        a, b = pts[i], pts[(i + 1) % len(pts)]
        da, db = nx * a[0] + ny * a[1] - s, nx * b[0] + ny * b[1] - s
        if da * db < 0:
            t = da / (da - db)
            px, py = a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])
            us.append(ux * px + uy * py)
    us.sort()
    return [(us[i], us[i + 1]) for i in range(0, len(us) - 1, 2)]


def _clip_band(ring, nx, ny, lo, hi):
    """Sutherland-Hodgman clip of a ring to lo <= n.p <= hi (exact for convex rings; concave ones keep their hull extent)."""
    for sign, edge in ((1.0, lo), (-1.0, -hi)):
        out = []
        for i in range(len(ring)):
            a, b = ring[i], ring[(i + 1) % len(ring)]
            da, db = sign * (nx * a[0] + ny * a[1]) - edge, sign * (nx * b[0] + ny * b[1]) - edge
            if da >= 0:
                out.append(a)
            if (da >= 0) != (db >= 0):
                t = da / (da - db)
                out.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
        ring = out
        if not ring:
            break
    return ring


def _swath_segments(rings, th, lo, hi, merge_gap):
    """u-ranges where any ring lies inside the band lo..hi across the travel direction, merged over small gaps."""
    ux, uy, nx, ny = math.cos(th), math.sin(th), -math.sin(th), math.cos(th)
    spans = []
    for ring in rings:
        c = _clip_band(ring, nx, ny, lo, hi)
        if len(c) >= 2:
            us = [ux * x + uy * y for x, y in c]
            spans.append((min(us), max(us)))
    spans.sort()
    merged = []
    for a, b in spans:
        if merged and a - merged[-1][1] <= merge_gap:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


@dataclass
class Plan:
    params: Params
    grid: Grid
    lines: list = field(default_factory=list)      # per line: [(x0, y0, x1, y1), ...] in travel order
    segments: list = field(default_factory=list)   # flat travel-order list of (x0, y0, x1, y1)
    spacing_m: float = 0.0
    bearing_deg: float = 0.0
    rings_xy: list = field(default_factory=list)   # the target outline(s) in metres, for the preview

    @property
    def across_m(self):
        return footprint(self.params.height_m, self.params.thermal_across_fov_deg)

    def seg_length(self, s):
        return math.hypot(s[2] - s[0], s[3] - s[1])

    def path_length_m(self):
        total, prev = 0.0, None
        for s in self.segments:
            total += self.seg_length(s)
            if prev is not None:
                total += math.hypot(s[0] - prev[2], s[1] - prev[3])
            prev = s
        return total

    def minutes(self, segments=None):
        segs = self.segments if segments is None else segments
        t, prev = 0.0, None
        for s in segs:
            t += self.seg_length(s) / self.params.speed_mps
            if prev is not None:
                t += math.hypot(s[0] - prev[2], s[1] - prev[3]) / self.params.speed_mps + self.params.turn_s
            prev = s
        return t / 60.0


def _as_rings(target_ll):
    """One ring [(lat, lon), ...] or a list of rings -> list of rings."""
    if target_ll and isinstance(target_ll[0][0], (int, float)):
        return [list(target_ll)]
    return [list(r) for r in target_ll]


def plan_survey(target_ll, params=None):
    """target_ll: one ring [(lat, lon), ...] (not closed) or a list of rings. Returns a Plan.

    One ring is an area to cover: lines run through it and concave shapes split into several segments.
    Several rings are separate things to image (the rows of a solar farm): a line is flown wherever a ring falls
    inside that line's swath, so empty ground between blocks is not flown over (gaps under merge_gap_m are).
    """
    p = params or Params()
    rings_ll = [r for r in _as_rings(target_ll) if len(r) >= 3]
    if not rings_ll:
        raise ValueError("need at least 3 polygon corners")
    allp = [q for r in rings_ll for q in r]
    lat0 = sum(a for a, _ in allp) / len(allp)
    lon0 = sum(b for _, b in allp) / len(allp)
    grid = Grid(lat0, lon0)
    rings = [[grid.to_xy(a, b) for a, b in r] for r in rings_ll]
    pts = [q for r in rings for q in r]

    if p.bearing_deg is None:
        th = best_direction(pts)
    else:                         # compass bearing (clockwise from north) -> math angle (counter-clockwise from east)
        th = math.radians(90.0 - p.bearing_deg)
    ux, uy, nx, ny = math.cos(th), math.sin(th), -math.sin(th), math.cos(th)

    across = footprint(p.height_m, p.thermal_across_fov_deg)
    target = across * (1.0 - p.sidelap)
    v = [nx * x + ny * y for x, y in pts]
    smin, smax = min(v), max(v)
    n = max(1, math.ceil((smax - smin) / target))
    spacing = (smax - smin) / n

    plan = Plan(p, grid, spacing_m=spacing, rings_xy=rings)
    for i in range(n):
        s = smin + (i + 0.5) * spacing
        if len(rings) == 1:
            raw = _line_segments(pts, th, s)
        else:
            raw = _swath_segments(rings, th, s - spacing / 2, s + spacing / 2, p.merge_gap_m)
        segs = [(u0 - p.overrun_m, u1 + p.overrun_m) for u0, u1 in raw if u1 - u0 >= 1.0]
        if len(plan.lines) % 2:               # alternate by lines actually flown, so an empty band does not break the zigzag
            segs = [(u1, u0) for u0, u1 in reversed(segs)]
        line = [(ux * a + nx * s, uy * a + ny * s, ux * b + nx * s, uy * b + ny * s) for a, b in segs]
        if line:
            plan.lines.append(line)
            plan.segments.extend(line)
    if not plan.segments:
        raise ValueError("the polygon is too small or degenerate to put a flight line in")
    plan.bearing_deg = (90.0 - math.degrees(th)) % 180.0
    return plan


def split_parts(plan):
    """Cut the travel-order segments into mission parts that fit Litchi's waypoint limit and one battery each."""
    parts, cur = [], []
    for s in plan.segments:
        trial = cur + [s]
        if cur and (2 * len(trial) > plan.params.max_waypoints or plan.minutes(trial) > plan.params.max_minutes):
            parts.append(cur)
            cur = [s]
        else:
            cur = trial
    if cur:
        parts.append(cur)
    return parts


def _bearing(x0, y0, x1, y1):
    return math.degrees(math.atan2(x1 - x0, y1 - y0)) % 360.0


def litchi_csv(plan, segments):
    p = plan.params
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    out.write(LITCHI_HEADER + "\n")
    for s in segments:
        hd = _bearing(*s)
        for x, y in ((s[0], s[1]), (s[2], s[3])):
            lat, lon = plan.grid.to_ll(x, y)
            w.writerow([f"{lat:.8f}", f"{lon:.8f}", f"{p.alt_m:g}", f"{hd:.1f}", 0, 0, 0, 0, -1, 0,
                        1 if p.agl else 0, f"{p.speed_mps:g}", 0, 0, 0, 0, -1, -1])
    return out.getvalue()


def summary(plan):
    """Numbers to read before flying, including whether the two cameras get enough overlap at this speed."""
    p = plan.params
    along_t = footprint(p.height_m, p.thermal_along_fov_deg)
    along_c = footprint(p.height_m, p.colour_along_fov_deg)
    across_c = footprint(p.height_m, p.colour_across_fov_deg)
    adv_t = p.speed_mps / p.thermal_hz
    adv_c = p.speed_mps * p.colour_interval_s
    parts = split_parts(plan)
    colour_fwd = 1.0 - adv_c / along_c
    # fastest speed that still gives the colour camera 60 % forward overlap at its configured interval
    fast_enough = 0.4 * along_c / p.colour_interval_s
    notes = []
    if colour_fwd < 0.6:
        notes.append(f"colour camera: {max(colour_fwd, 0) * 100:.0f}% forward overlap at {p.speed_mps:g} m/s with a "
                     f"{p.colour_interval_s:g} s interval; 60% needs <= {fast_enough:.1f} m/s (or a faster Pi)")
    if not p.agl and not p.surface_m:
        notes.append("altitudes are above the take-off point: launch from the same level as the panels")
    elif not p.agl:
        notes.append(f"altitudes are above the take-off point and assume the surface is {p.surface_m:g} m above it")
    return {
        "lines": len(plan.lines),
        "segments": len(plan.segments),
        "waypoints": 2 * len(plan.segments),
        "bearing_deg": round(plan.bearing_deg, 1),
        "line_spacing_m": round(plan.spacing_m, 2),
        "thermal_footprint_m": [round(footprint(p.height_m, p.thermal_across_fov_deg), 1), round(along_t, 1)],
        "thermal_cm_per_pixel": round(100 * footprint(p.height_m, p.thermal_across_fov_deg) / 256, 1),
        "thermal_sidelap": round(1 - plan.spacing_m / footprint(p.height_m, p.thermal_across_fov_deg), 2),
        "thermal_forward_overlap": round(1 - adv_t / along_t, 2),
        "colour_footprint_m": [round(across_c, 1), round(along_c, 1)],
        "colour_forward_overlap": round(max(colour_fwd, 0.0), 2),
        "path_km": round(plan.path_length_m() / 1000, 2),
        "minutes_total": round(plan.minutes(), 1),
        "parts": [{"waypoints": 2 * len(pt), "minutes": round(plan.minutes(pt), 1)} for pt in parts],
        "notes": notes,
    }


def preview_svg(plan, width=720):
    """A quick look at the polygon and the path, no map tiles, so a wrong circle is obvious."""
    xs = [x for r in plan.rings_xy for x, _ in r] + [s[i] for s in plan.segments for i in (0, 2)]
    ys = [y for r in plan.rings_xy for _, y in r] + [s[i] for s in plan.segments for i in (1, 3)]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    sc = (width - 20) / max(x1 - x0, y1 - y0, 1.0)
    h = int((y1 - y0) * sc) + 20

    def pt(x, y):
        return f"{10 + (x - x0) * sc:.1f},{h - 10 - (y - y0) * sc:.1f}"
    poly = "".join('<polygon points="' + " ".join(pt(x, y) for x, y in r) + '" fill="#fde68a" stroke="#b45309" stroke-width="1.5"/>'
                   for r in plan.rings_xy)
    path = " ".join(f"{pt(s[0], s[1])} {pt(s[2], s[3])}" for s in plan.segments)
    sx, sy = pt(plan.segments[0][0], plan.segments[0][1]).split(",")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{h}" viewBox="0 0 {width} {h}">'
            f'<rect width="100%" height="100%" fill="#fff"/>{poly}'
            f'<polyline points="{path}" fill="none" stroke="#1d4ed8" stroke-width="1.5"/>'
            f'<circle cx="{sx}" cy="{sy}" r="5" fill="#16a34a"/></svg>')

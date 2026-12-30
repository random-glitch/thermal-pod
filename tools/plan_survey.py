#!/usr/bin/env python3
"""Plan a thermal survey from a polygon and write Litchi waypoint CSVs.

    plan_survey.py site.geojson --alt 20 --speed 4 --out mission

The polygon is a GeoJSON Polygon / Feature / FeatureCollection (geojson.io, QGIS, Google Earth exports all work), or
a plain text file of "lat,lon" lines. Writes mission-1.csv, mission-2.csv ... (one per battery) and mission.svg, and
prints the numbers worth reading before flying. Import the CSVs through Litchi Hub (flylitchi.com/hub) or the app.
"""
import argparse
import json
from dataclasses import replace
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from thermal_pod import goal as goalmod, survey  # noqa: E402


def load_polygon(path):
    text = open(path).read()
    try:
        g = json.loads(text)
    except ValueError:
        pts = []
        for line in text.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                a, b = line.replace(";", ",").split(",")[:2]
                pts.append((float(a), float(b)))
        return pts
    polys = []

    def collect(g):
        t = g.get("type")
        if t == "FeatureCollection":
            for f in g["features"]:
                collect(f)
        elif t == "Feature":
            collect(g["geometry"])
        elif t == "Polygon":
            polys.append(g["coordinates"][0])             # outer ring only; GeoJSON is lon,lat and the ring is closed
        elif t == "MultiPolygon":
            polys.extend(c[0] for c in g["coordinates"])
        else:
            raise SystemExit(f"need Polygons, got {t}")
    collect(g)
    rings = [[(lat, lon) for lon, lat, *_ in (r[:-1] if r[0] == r[-1] else r)] for r in polys]
    return rings[0] if len(rings) == 1 else rings


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("polygon")
    ap.add_argument("--preset", choices=sorted(goalmod.PRESETS),
                    help="plan from a goal instead of --alt/--speed (screening = solar farm, roof = house)")
    ap.add_argument("--cm-per-pixel", type=float, help="goal: thermal pixel size on the surface (sets the height)")
    ap.add_argument("--roof-height", type=float, help="goal: height of the surface above the take-off point, metres")
    ap.add_argument("--clearance", type=float, help="goal: lowest height above the surface allowed, metres")
    ap.add_argument("--max-speed", type=float, help="goal: speed cap, m/s")
    ap.add_argument("--colour", action="store_true", help="goal: slow down until the colour camera overlaps too")
    ap.add_argument("--alt", type=float, default=20.0, help="height in metres (default 20)")
    ap.add_argument("--agl", action="store_true", help="Litchi 'above ground' altitude mode (default: above take-off)")
    ap.add_argument("--speed", type=float, default=4.0, help="m/s (default 4)")
    ap.add_argument("--sidelap", type=float, default=0.6)
    ap.add_argument("--bearing", type=float, help="line bearing in degrees from north (default: fewest lines)")
    ap.add_argument("--minutes", type=float, default=14.0, help="flight time per battery (default 14)")
    ap.add_argument("--colour-interval", type=float, default=4.0, help="seconds between colour frames")
    ap.add_argument("--out", default="mission", help="output prefix")
    a = ap.parse_args()

    p = survey.Params(alt_m=a.alt, agl=a.agl, speed_mps=a.speed, sidelap=a.sidelap, bearing_deg=a.bearing,
                      max_minutes=a.minutes, colour_interval_s=a.colour_interval)
    goal_notes = []
    if a.preset or a.cm_per_pixel:
        g = goalmod.PRESETS[a.preset or "screening"]
        over = {"cm_per_pixel": a.cm_per_pixel, "surface_m": a.roof_height, "clearance_m": a.clearance,
                "max_speed_mps": a.max_speed, "colour": True if a.colour else None}
        g = replace(g, **{k: v for k, v in over.items() if v is not None})
        p, goal_notes = goalmod.params_for(g, base=p)
        print(f"goal: {g.cm_per_pixel:g} cm/pixel -> {p.height_m:.1f} m above the surface "
              f"({p.alt_m:.1f} m above take-off), {p.speed_mps:g} m/s")
    plan = survey.plan_survey(load_polygon(a.polygon), p)
    parts = survey.split_parts(plan)
    for i, seg in enumerate(parts, 1):
        name = f"{a.out}-{i}.csv"
        with open(name, "w") as f:
            f.write(survey.litchi_csv(plan, seg))
        print(f"wrote {name}: {2 * len(seg)} waypoints, {plan.minutes(seg):.1f} min")
    with open(a.out + ".svg", "w") as f:
        f.write(survey.preview_svg(plan))
    print(f"wrote {a.out}.svg")
    s = survey.summary(plan)
    for k in ("lines", "bearing_deg", "line_spacing_m", "thermal_footprint_m", "thermal_cm_per_pixel", "thermal_sidelap",
              "thermal_forward_overlap", "colour_footprint_m", "colour_forward_overlap", "path_km", "minutes_total"):
        print(f"  {k:<24} {s[k]}")
    for n in goal_notes + s["notes"]:
        print("  NOTE:", n)
    print("Litchi's Heading Mode, Path Mode and Finish Action are not in the CSV; set them in the app "
          "(Heading Mode = Custom to use the per-waypoint headings).")


if __name__ == "__main__":
    main()

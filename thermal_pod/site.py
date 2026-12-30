"""One call from the app: coordinates + goal in, outlines + plan out.

The server finds what to image (OpenStreetMap today; imagery detection later for places nobody has mapped), the app shows
the outlines and the plan, and the person edits or confirms. If the person edited the outlines the app sends them back as
`outlines` and no lookup happens, so the same call re-plans an edit.

Request (JSON): lat, lon, radius_m (100), kind "solar"|"building", preset "screening"|"roof", and optionally
cm_per_pixel, colour, roof_height_m, clearance_m, max_speed_mps, bearing_deg, outlines (GeoJSON).
"""
from . import goal as goalmod
from . import osm, survey

MAX_RADIUS_M = 500.0
MAX_SENSIBLE_BATTERIES = 4


def rings_from_geojson(g):
    polys = []

    def walk(o):
        t = o.get("type")
        if t == "FeatureCollection":
            for f in o["features"]:
                walk(f)
        elif t == "Feature":
            walk(o["geometry"])
        elif t == "Polygon":
            polys.append(o["coordinates"][0])
        elif t == "MultiPolygon":
            polys.extend(c[0] for c in o["coordinates"])
        else:
            raise ValueError(f"need Polygons, got {t}")
    walk(g)
    rings = [[(lat, lon) for lon, lat, *_ in (r[:-1] if r[0] == r[-1] else r)] for r in polys]
    rings = [r for r in rings if len(r) >= 3]
    if not rings:
        raise ValueError("no polygons")
    return rings[0] if len(rings) == 1 else rings


def plan_site(req, fetcher=osm.fetch):
    kind = req.get("kind", "solar")
    if kind not in ("solar", "building"):
        raise ValueError("kind must be solar or building")
    preset = req.get("preset") or ("roof" if kind == "building" else "screening")
    if preset not in goalmod.PRESETS:
        raise ValueError(f"preset must be one of {sorted(goalmod.PRESETS)}")
    base = goalmod.PRESETS[preset]
    goal = goalmod.Goal(
        cm_per_pixel=float(req.get("cm_per_pixel", base.cm_per_pixel)),
        colour=bool(req.get("colour", base.colour)),
        surface_m=float(req.get("roof_height_m", 0.0)),
        clearance_m=float(req.get("clearance_m", base.clearance_m)),
        max_speed_mps=float(req.get("max_speed_mps", base.max_speed_mps)),
        sidelap=base.sidelap)
    for name, lo, hi in (("cm_per_pixel", 0.5, 50), ("clearance_m", 1, 100), ("max_speed_mps", 0.5, 15),
                         ("roof_height_m", 0, 100)):
        v = float(req.get(name, 1))
        if not lo <= v <= hi:
            raise ValueError(f"{name} must be {lo}..{hi}")

    source, notes = "edited", []
    outlines = req.get("outlines")
    if not outlines:
        radius = float(req.get("radius_m", 100))
        if not 5 <= radius <= MAX_RADIUS_M:
            raise ValueError(f"radius_m must be 5..{MAX_RADIUS_M:g}")
        lat, lon = float(req["lat"]), float(req["lon"])
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError("lat/lon out of range")
        outlines = osm.outlines(lat, lon, radius, kind == "building", fetcher)
        source = "openstreetmap"
        if not outlines["features"]:
            return {"source": source, "outlines": outlines, "plan": None,
                    "notes": ["nothing is mapped within that radius: draw the outline in the app"]}
        if kind == "building" and len(outlines["features"]) > 1:       # the house is the nearest, not every neighbour
            outlines = {"type": "FeatureCollection", "features": [_nearest(outlines["features"], lat, lon)]}
            notes.append("several buildings are mapped here: using the nearest to the point; pick another in the app if wrong")

    params, goal_notes = goalmod.params_for(goal, survey.Params(bearing_deg=req.get("bearing_deg")))
    plan = survey.plan_survey(rings_from_geojson(outlines), params)
    summ = survey.summary(plan)
    parts = survey.split_parts(plan)
    if len(parts) > MAX_SENSIBLE_BATTERIES:
        notes.append(f"{len(parts)} batteries ({summ['minutes_total'] / 60:.1f} h in the air): too much for one outing; "
                     f"use a coarser cm_per_pixel (faster, higher) or draw a smaller area")
    return {
        "source": source,
        "outlines": outlines,
        "plan": {
            "summary": {k: v for k, v in summ.items() if k != "notes"},
            "height_above_surface_m": round(params.height_m, 1),
            "altitude_m": round(params.alt_m, 1),
            "speed_mps": params.speed_mps,
            "batteries": len(parts),
            "parts": [{"waypoints": 2 * len(pt), "minutes": round(plan.minutes(pt), 1),
                       "path": [[round(c, 7) for c in plan.grid.to_ll(x, y)] for sg in pt for x, y in ((sg[0], sg[1]), (sg[2], sg[3]))],
                       "csv": survey.litchi_csv(plan, pt)} for pt in parts],
            "svg": survey.preview_svg(plan),
        },
        "notes": notes + goal_notes + summ["notes"],
        "attribution": "Map data (c) OpenStreetMap contributors, ODbL" if source == "openstreetmap" else None,
    }


def _nearest(features, lat, lon):
    def d(f):
        ring = f["geometry"]["coordinates"][0]
        cx = sum(p[0] for p in ring) / len(ring)
        cy = sum(p[1] for p in ring) / len(ring)
        return (cy - lat) ** 2 + (cx - lon) ** 2
    return min(features, key=d)

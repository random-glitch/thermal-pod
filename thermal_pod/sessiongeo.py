"""Where each frame of a pulled session was taken, as GeoJSON, plus the track statistics.

Position comes from the pod's own GPS (frames.csv lat/lon) and, for frames it could not place, from an optional aircraft
flight log (thermal_pod/flightlog.py) matched by time. Each frame says which one it used; nothing is guessed.
"""
import csv
import datetime as dt
import math
import os

from thermal_pod import flightlog

R_EARTH = 6371008.8


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _epoch(s):
    return flightlog.parse_time(s)


def dist_m(a, b):
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b[1] - a[1]) / 2) ** 2
    return 2 * R_EARTH * math.asin(math.sqrt(h))


def frames(session_dir, log=None, clock_offset_s=0.0):
    """-> list of dicts {kind, index, file, t, lat, lon, alt_m, source, heading, gimbal_pitch}; source is 'pod', 'flightlog' or None."""
    out = []
    with open(os.path.join(session_dir, "frames.csv"), newline="") as f:
        for r in csv.DictReader(f):
            if r["kind"] not in ("colour", "thermal"):
                continue
            t = _epoch(r["wall_utc"])
            d = dict(kind=r["kind"], index=int(r["index"]), file=r["file"], t=t, lat=_num(r["lat"]), lon=_num(r["lon"]),
                     alt_m=_num(r["alt_m"]), source=None, heading=None, gimbal_pitch=None)
            if d["lat"] is not None and d["lon"] is not None:
                d["source"] = "pod"
            if log:
                fx = flightlog.at(log, t, clock_offset_s)
                if fx:
                    d["heading"], d["gimbal_pitch"] = fx.heading, fx.gimbal_pitch
                    if d["source"] is None:
                        d.update(lat=fx.lat, lon=fx.lon, alt_m=fx.alt_m, source="flightlog")
            out.append(d)
    return out


def stats(fr):
    """Counts per source and the track length / mean speed of the thermal frames that have a position."""
    placed = [f for f in fr if f["kind"] == "thermal" and f["lat"] is not None]
    length = sum(dist_m((a["lat"], a["lon"]), (b["lat"], b["lon"])) for a, b in zip(placed, placed[1:]))
    span = placed[-1]["t"] - placed[0]["t"] if len(placed) > 1 else 0.0
    n = {k: sum(1 for f in fr if f["source"] == k) for k in ("pod", "flightlog")}
    n["none"] = sum(1 for f in fr if f["source"] is None)
    return {"frames": len(fr), "by_source": n, "track_m": round(length, 1), "span_s": round(span, 1),
            "mean_speed_mps": round(length / span, 2) if span > 0 else None}


def geojson(fr):
    """Frames as Points (properties carry kind/index/file/source/time) plus one LineString of the thermal track."""
    feats = []
    for f in fr:
        if f["lat"] is None:
            continue
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [f["lon"], f["lat"]] + ([f["alt_m"]] if f["alt_m"] is not None else [])},
                      "properties": {"kind": f["kind"], "index": f["index"], "file": f["file"], "source": f["source"],
                                     "time": dt.datetime.fromtimestamp(f["t"], dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
                                     "heading": f["heading"], "gimbal_pitch": f["gimbal_pitch"]}})
    line = [[f["lon"], f["lat"]] for f in fr if f["kind"] == "thermal" and f["lat"] is not None]
    if len(line) > 1:
        feats.append({"type": "Feature", "geometry": {"type": "LineString", "coordinates": line}, "properties": {"track": "thermal"}})
    return {"type": "FeatureCollection", "features": feats}

#!/usr/bin/env python3
"""Fetch the solar panel rows (or a building) around a point from OpenStreetMap as a GeoJSON for plan_survey.py.

    osm_solar.py 10.0 20.0 --radius 120 --out site.geojson

`--buildings` fetches building outlines instead (the house case).
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from thermal_pod import osm  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("lat", type=float)
    ap.add_argument("lon", type=float)
    ap.add_argument("--radius", type=float, default=100.0, help="metres around the point (default 100)")
    ap.add_argument("--buildings", action="store_true")
    ap.add_argument("--out", default="site.geojson")
    a = ap.parse_args()
    fc = osm.outlines(a.lat, a.lon, a.radius, a.buildings)
    if not fc["features"]:
        raise SystemExit("nothing mapped there; draw the outline instead")
    json.dump(fc, open(a.out, "w"))
    print(f"wrote {a.out}: {len(fc['features'])} polygons")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""session_geo.py <session dir> [--flightlog LOG.csv] [--offset SECONDS] [--out geo.geojson]

Writes where each frame was taken (pod GPS, else the flight log) and prints the track statistics. --offset is added to the pod
clock before looking up the flight log (use the clock offset from session_report.py when the pod had no NTP and GPS time).
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from thermal_pod import flightlog, sessiongeo  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("session")
    ap.add_argument("--flightlog")
    ap.add_argument("--offset", type=float, default=0.0)
    ap.add_argument("--out")
    a = ap.parse_args()
    log = flightlog.load(a.flightlog) if a.flightlog else None
    fr = sessiongeo.frames(a.session, log, a.offset)
    out = a.out or os.path.join(a.session, "geo.geojson")
    with open(out, "w") as f:
        json.dump(sessiongeo.geojson(fr), f)
    print(json.dumps(sessiongeo.stats(fr), indent=1))
    print("wrote", out)


if __name__ == "__main__":
    main()

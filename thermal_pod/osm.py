"""Outlines from OpenStreetMap through Overpass. Map data (c) OpenStreetMap contributors, ODbL.

Solar farms are often mapped one polygon per panel row (power=generator), which is what the planner wants. The public
servers are busy, so mirrors are tried in turn with a back-off.
"""
import hashlib
import json
import os
import sys
import time
import urllib.parse
import urllib.request

# overpass-api.de answered in under a second when kumi.systems and private.coffee were timing out (2026-10-26)
MIRRORS = ("https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter",
           "https://overpass.private.coffee/api/interpreter")
CACHE_DIR = os.environ.get("THERMALPOD_CACHE", os.path.expanduser("~/.cache/thermalpod/osm"))
CACHE_DAYS = 7
# overpass-api.de took 40.6 s to answer a 90 m query on 2026-10-26 (it was slow, not down: a 30 s timeout made every request fail);
# the query's own limit is 50 s. The other mirrors either answer fast or not at all. Worst case 2 x (60+20+20) + back-off stays
# under the app's 240 s read timeout.
FIRST_TIMEOUT_S, OTHER_TIMEOUT_S = 60, 20


def query(lat, lon, radius, buildings=False):
    lat, lon, radius = round(lat, 4), round(lon, 4), round(radius)     # ~10 m grid so a re-tap of the same place hits the cache
    if buildings:
        sel = f'way(around:{radius},{lat},{lon})["building"];'
    else:
        sel = (f'way(around:{radius},{lat},{lon})["power"="generator"]["generator:source"="solar"];'
               f'way(around:{radius},{lat},{lon})["power"="generator"]["generator:type"="solar_photovoltaic_panel"];')
    return f"[out:json][timeout:50];({sel});out geom tags;"


def fetch(q, tries=2, mirrors=MIRRORS, cache_dir=None):
    """Overpass JSON for query q; answers are cached on disk for a week (a roof does not move, and the servers are slow)."""
    cache_dir = CACHE_DIR if cache_dir is None else cache_dir
    path = os.path.join(cache_dir, hashlib.sha1(q.encode()).hexdigest() + ".json") if cache_dir else None
    have = bool(path) and os.path.exists(path)
    if have and time.time() - os.path.getmtime(path) < CACHE_DAYS * 86400:
        with open(path) as f:
            return json.load(f)
    try:
        result = _fetch(q, tries, mirrors)
    except RuntimeError:
        if not have:
            raise
        print(f"Overpass down: using the expired cache entry {path}", file=sys.stderr)    # an old outline beats none
        with open(path) as f:
            return json.load(f)
    if path:
        os.makedirs(cache_dir, exist_ok=True)
        with open(path + ".tmp", "w") as f:
            json.dump(result, f)
        os.replace(path + ".tmp", path)
    return result


def _fetch(q, tries, mirrors):
    data = urllib.parse.urlencode({"data": q}).encode()
    for attempt in range(tries):
        for n, url in enumerate(mirrors):
            try:
                req = urllib.request.Request(url, data=data, headers={"User-Agent": "thermal-pod/0.1"})
                with urllib.request.urlopen(req, timeout=FIRST_TIMEOUT_S if n == 0 else OTHER_TIMEOUT_S) as r:
                    return json.loads(r.read())
            except Exception as e:  # noqa: BLE001 - any failure means try the next mirror
                print(f"{url}: {e}", file=sys.stderr)
        time.sleep(5 * (attempt + 1))
    raise RuntimeError("no Overpass server answered")


def outlines(lat, lon, radius, buildings=False, fetcher=fetch):
    """-> GeoJSON FeatureCollection of the closed ways found (empty features list if nothing is mapped)."""
    feats = []
    for e in fetcher(query(lat, lon, radius, buildings))["elements"]:
        ring = [[n["lon"], n["lat"]] for n in e.get("geometry", [])]
        if len(ring) >= 4 and ring[0] == ring[-1]:
            feats.append({"type": "Feature", "properties": {"osm": e["id"], **e.get("tags", {})},
                          "geometry": {"type": "Polygon", "coordinates": [ring]}})
    return {"type": "FeatureCollection", "features": feats}

"""Place search for the planner app, through OpenStreetMap Nominatim. Map data (c) OpenStreetMap contributors, ODbL.

Nominatim knows streets far better than house numbers (ACT addresses are mostly absent), so a number that finds nothing
falls back to the street and the answer says so: the pilot taps the right roof on the satellite view instead.
"""
import json
import re
import urllib.parse
import urllib.request

URL = "https://nominatim.openstreetmap.org/search"


def _fetch(q, limit=5):
    params = {"q": q, "format": "json", "countrycodes": "au", "limit": limit}
    req = urllib.request.Request(URL + "?" + urllib.parse.urlencode(params), headers={"User-Agent": "thermal-pod/0.1"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def search(q, fetcher=_fetch):
    """-> {"results": [{"name", "lat", "lon", "exact"}]}; exact is False when a house number was dropped to find the street."""
    q = " ".join(str(q).split())
    if not q:
        raise ValueError("q is empty")
    found = [(r, r.get("class") != "highway") for r in fetcher(q)]      # Nominatim itself drops a number it does not know
    stripped = re.sub(r"^\s*(?:unit\s+)?\d+[a-z]?(?:/\d+)?\s*[,-]?\s+", "", q, flags=re.I)
    if not found and stripped != q:
        found = [(r, False) for r in fetcher(stripped)]
    return {"results": [{"name": r["display_name"], "lat": float(r["lat"]), "lon": float(r["lon"]), "exact": exact}
                        for r, exact in found]}

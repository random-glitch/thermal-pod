"""Aircraft flight log -> position at a given time, to fill in frames the pod's own GPS could not place.

Reads the CSV that Litchi (and Airdata-style exporters) write: a header row and one row per ~10 Hz sample, with columns such as
`latitude`, `longitude`, `altitude(feet)` or `altitude(m)`, `compass_heading(degrees)`, `gimbal_pitch(degrees)` and a time as
`datetime(utc)` or `time(millisecond)`. ASSUMPTION: that layout is from memory of those exporters, no real Litchi-written log
has been seen yet, so columns are found by name prefix and a missing time column is an error with the header printed, never a guess.
"""
import csv
import datetime as dt
import bisect

FT = 0.3048
MAX_GAP_S = 2.0       # never interpolate across a hole bigger than this (a dropped log is not a straight line)


class Fix:
    __slots__ = ("t", "lat", "lon", "alt_m", "heading", "gimbal_pitch")

    def __init__(self, t, lat, lon, alt_m=None, heading=None, gimbal_pitch=None):
        self.t, self.lat, self.lon, self.alt_m, self.heading, self.gimbal_pitch = t, lat, lon, alt_m, heading, gimbal_pitch


def parse_time(s):
    """ISO-8601 or 'YYYY-MM-DD HH:MM:SS(.fff)' (UTC) -> epoch seconds."""
    s = s.strip().replace(" ", "T")
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    d = dt.datetime.fromisoformat(s)
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.timestamp()


def _col(header, name):
    """First column whose name starts with [name], ignoring case and the unit in brackets."""
    for h in header:
        if h.strip().lower().split("(")[0].strip() == name:
            return h
    return None


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def load(path):
    """-> list[Fix] sorted by time. Raises ValueError (naming the header) when there is no usable time or position column."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        rd = csv.DictReader(f)
        head = rd.fieldnames or []
        rows = list(rd)
    tcol = next((h for h in head if h.strip().lower().startswith("datetime")), None)
    lat, lon = _col(head, "latitude"), _col(head, "longitude")
    if not (tcol and lat and lon):
        raise ValueError(f"cannot find datetime/latitude/longitude in the header: {head}")
    alt = _col(head, "altitude")
    feet = bool(alt) and "feet" in alt.lower()
    hdg, gp = _col(head, "compass_heading"), _col(head, "gimbal_pitch")
    out = []
    for r in rows:
        try:
            t = parse_time(r[tcol])
        except (ValueError, TypeError):
            continue
        la, lo = _num(r[lat]), _num(r[lon])
        if la is None or lo is None or (la == 0 and lo == 0):       # a log writes 0,0 before it has a fix
            continue
        a = _num(r[alt]) if alt else None
        out.append(Fix(t, la, lo, a * FT if (a is not None and feet) else a, _num(r[hdg]) if hdg else None, _num(r[gp]) if gp else None))
    out.sort(key=lambda x: x.t)
    return out


def _lerp(a, b, f):
    return None if a is None or b is None else a + (b - a) * f


def at(fixes, t, clock_offset_s=0.0):
    """Interpolated Fix at epoch time [t] (+ [clock_offset_s] to put the pod clock on the log's clock), or None when the log has
    no samples within MAX_GAP_S on both sides."""
    t += clock_offset_s
    ts = [f.t for f in fixes]
    i = bisect.bisect_left(ts, t)
    if i < len(ts) and ts[i] == t:
        return fixes[i]
    if i == 0 or i == len(ts):
        return None
    a, b = fixes[i - 1], fixes[i]
    if b.t - a.t > MAX_GAP_S:
        return None
    f = (t - a.t) / (b.t - a.t)
    return Fix(t, a.lat + (b.lat - a.lat) * f, a.lon + (b.lon - a.lon) * f, _lerp(a.alt_m, b.alt_m, f),
               a.heading, _lerp(a.gimbal_pitch, b.gimbal_pitch, f))      # a heading is not interpolated across 0/360

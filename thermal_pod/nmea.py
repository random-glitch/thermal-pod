"""Minimal NMEA 0183 reader: checksum, RMC and GGA, folded into a running Tracker.

Enough for a u-blox module left at its defaults (no UBX configuration). Everything the recorder
needs from the GPS is here: a position, a UTC time (to measure the Pi's clock error), speed over
ground, course over ground, satellites and HDOP. The raw sentences are logged as well, so the
ground station can re-derive anything this module throws away.
"""
import datetime

KNOT = 0.514444


def checksum(body):
    c = 0
    for ch in body.encode("ascii"):
        c ^= ch
    return f"{c:02X}"


def with_checksum(body):
    return f"${body}*{checksum(body)}"


def split(line):
    """'$GNGGA,...*47' -> list of fields, or None if it is not a sentence with a good checksum."""
    line = line.strip()
    if not line.startswith("$") or "*" not in line:
        return None
    body, _, cs = line[1:].rpartition("*")
    if len(cs) < 2 or checksum(body) != cs[:2].upper():
        return None
    return body.split(",")


def _deg(value, hemi):
    if not value or not hemi:
        return None
    dot = value.index(".") if "." in value else len(value)
    d, m = float(value[: dot - 2]), float(value[dot - 2:])
    deg = d + m / 60.0
    return -deg if hemi in ("S", "W") else deg


def _f(s):
    return float(s) if s not in ("", None) else None


def _utc(hhmmss, ddmmyy):
    if len(hhmmss) < 6 or len(ddmmyy) != 6:
        return None
    try:
        sec = float(hhmmss[4:])
        return datetime.datetime(2000 + int(ddmmyy[4:6]), int(ddmmyy[2:4]), int(ddmmyy[0:2]),
                                 int(hhmmss[0:2]), int(hhmmss[2:4]), 0, tzinfo=datetime.timezone.utc) \
            + datetime.timedelta(seconds=sec)
    except ValueError:
        return None


class Tracker:
    """Latest GPS state. feed() takes one line; returns the sentence type it understood, else None."""

    def __init__(self):
        self.lat = self.lon = self.alt_m = None
        self.speed_mps = self.course_deg = None
        self.sats = self.hdop = None
        self.quality = 0              # GGA fix quality: 0 none, 1 GPS, 2 DGPS ...
        self.rmc_valid = False
        self.time_utc = None          # from the newest RMC: the GPS time of that epoch
        self.rmc_count = 0

    @property
    def has_fix(self):
        return self.quality > 0 and self.lat is not None

    def feed(self, line):
        f = split(line)
        if not f or len(f[0]) < 5:
            return None
        kind = f[0][2:]
        if kind == "GGA" and len(f) >= 10:
            self.quality = int(f[6] or 0)
            self.sats = int(f[7]) if f[7] else None
            self.hdop = _f(f[8])
            if self.quality > 0:
                self.lat, self.lon, self.alt_m = _deg(f[2], f[3]), _deg(f[4], f[5]), _f(f[9])
            return "GGA"
        if kind == "RMC" and len(f) >= 10:
            self.rmc_valid = f[2] == "A"
            self.time_utc = _utc(f[1], f[9]) if self.rmc_valid else self.time_utc
            if self.rmc_valid:
                self.lat, self.lon = _deg(f[3], f[4]), _deg(f[5], f[6])
                sp = _f(f[7])
                self.speed_mps = None if sp is None else sp * KNOT
                self.course_deg = _f(f[8])
            self.rmc_count += 1
            return "RMC"
        return None

"""Quality check of one pulled pod session: did the recorder do its job, before anyone trusts the data.

Everything is judged against what the session's own config asked for (thermal_hz, colour_interval_s). The limits below are
rules of thumb, nothing has been flown yet, and live in one place so they are easy to change.
"""
import csv
import json
import os
import statistics

OK, WARN, FAIL = "OK", "WARN", "FAIL"
SLOW_WARN = 1.5          # an effective interval this many times the configured one is worth a look ...
SLOW_FAIL = 3.0          # ... and this many times means frames were being lost
GAP_FACTOR = 3.0         # a single gap this many times the configured interval is listed
GAP_MIN_S = 2.0          # ... but never below this (the 12 MP still alone takes ~3.7 s on a Zero W)
CLOCK_WARN_S = 0.5       # Pi clock minus GPS time beyond this breaks the join to the flight log
MAX_LISTED = 5


def _read_csv(path):
    try:
        with open(path, newline="") as f:
            return list(csv.DictReader(f))
    except OSError:
        return []


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _interval(kind, rows, expected):
    t = [_num(r["mono_s"]) for r in rows]
    t = sorted(x for x in t if x is not None)
    out = {"count": len(rows), "expected_s": expected}
    if len(t) < 2:
        return out, []
    gaps = [b - a for a, b in zip(t, t[1:])]
    out.update(median_s=round(statistics.median(gaps), 3), max_s=round(max(gaps), 3), span_s=round(t[-1] - t[0], 1),
               effective_s=round((t[-1] - t[0]) / (len(t) - 1), 3))
    limit = max(GAP_FACTOR * expected, GAP_MIN_S)
    big = [(round(a - t[0], 1), round(g, 1)) for a, g in zip(t, gaps) if g > limit]
    out["gaps"] = big
    return out, big


def check(session_dir):
    """-> {"name", "verdict", "findings": [(level, text)], "stats": {...}}"""
    f = []
    stats = {}
    name = os.path.basename(os.path.normpath(session_dir))
    try:
        with open(os.path.join(session_dir, "session.json")) as fh:
            meta = json.load(fh)
    except (OSError, ValueError):
        return {"name": name, "verdict": FAIL, "findings": [(FAIL, "no readable session.json: not a pod session, or the pull was cut")], "stats": {}}
    cfg = meta.get("config", {})
    rows = _read_csv(os.path.join(session_dir, "frames.csv"))
    by = {k: [r for r in rows if r["kind"] == k] for k in ("colour", "thermal", "mark")}

    if not meta.get("ended_utc"):
        f.append((WARN, "never closed: no end time (power cut or crash), so the last frames may be missing"))
    why = meta.get("stopped_because") or ""
    if why.startswith(("rpicam", "disk", "crashed")):
        f.append((FAIL, f"the recorder stopped itself: {why}"))
    stats["stopped_because"] = why

    for kind, expected in (("thermal", 1 / max(_num(cfg.get("thermal_hz")) or 5.0, 0.01)),
                           ("colour", _num(cfg.get("colour_interval_s")) or 4.0)):
        st, gaps = _interval(kind, by[kind], expected)
        stats[kind] = st
        if not by[kind]:
            f.append((FAIL, f"no {kind} frames"))
            continue
        eff = st.get("effective_s")
        if eff is not None and eff > SLOW_FAIL * expected:
            f.append((FAIL, f"{kind}: one frame per {eff:g} s, {eff / expected:.1f}x the configured {expected:g} s"))
        elif eff is not None and eff > SLOW_WARN * expected:
            f.append((WARN, f"{kind}: one frame per {eff:g} s, {eff / expected:.1f}x the configured {expected:g} s"))
        if gaps:
            shown = ", ".join(f"{g} s at +{at} s" for at, g in gaps[:MAX_LISTED])
            f.append((WARN, f"{kind}: {len(gaps)} gap(s) over {max(GAP_FACTOR * expected, GAP_MIN_S):g} s: {shown}" + (" ..." if len(gaps) > MAX_LISTED else "")))

    missing = [r["file"] for r in rows if r["kind"] in ("colour", "thermal") and not os.path.isfile(os.path.join(session_dir, r["file"]))]
    if missing:
        f.append((FAIL, f"{len(missing)} frame file(s) listed in frames.csv are not on disk, e.g. {missing[0]} (incomplete pull?)"))
    stats["missing_files"] = len(missing)
    stats["marks"] = [r["file"] for r in by["mark"]]

    fixed = [r for r in rows if r["kind"] != "mark" and r.get("lat")]
    stats["frames_with_position"] = f"{len(fixed)}/{len(rows) - len(by['mark'])}"
    gps = _read_csv(os.path.join(session_dir, "gps.csv"))
    g = meta.get("gps") or {}
    if not cfg.get("gps_port"):
        f.append((WARN, "no GPS port configured: positions can only come from the flight log"))
    elif not gps and (g.get("rmc") or 0) > 0:
        f.append((WARN, f"GPS talked ({g['rmc']} RMC lines, {g.get('sentences', '?')} sentences, checksums bad: {g.get('bad_checksum', '?')}) "
                        "but never had a fix: indoors or no sky view; frames carry no position"))
    elif not gps:
        f.append((WARN, "GPS configured but nothing arrived: check the wiring, baud and that the login console is off the port" + (f" ({g['error']})" if g.get("error") else "")))
    else:
        fixes = [r for r in gps if _num(r.get("quality")) and _num(r["quality"]) > 0 and r.get("lat")]
        sats = [_num(r.get("sats")) for r in gps if _num(r.get("sats")) is not None]
        hd = [_num(r.get("hdop")) for r in fixes if _num(r.get("hdop")) is not None]
        stats["gps"] = {"rmc": len(gps), "with_fix": len(fixes), "max_sats": max(sats) if sats else None,
                        "best_hdop": min(hd) if hd else None, "pps_edges": g.get("pps_edges")}
        if not fixes:
            f.append((WARN, f"GPS never had a fix in {len(gps)} RMC lines (best sats {max(sats) if sats else '?'}): frames carry no position"))
        elif len(fixed) < 0.9 * (len(rows) - len(by["mark"])):
            f.append((WARN, f"only {len(fixed)} of {len(rows) - len(by['mark'])} frames carry a position"))
        offs = [_num(r.get("offset_s")) for r in gps if _num(r.get("offset_s")) is not None]
        if offs:
            worst = max(offs, key=abs)
            stats["clock_offset_s"] = {"min": min(offs), "max": max(offs)}
            if abs(worst) > CLOCK_WARN_S:
                f.append((WARN, f"Pi clock was {worst:+.2f} s from GPS time: the join to the flight log needs that correction"))
    if not (meta.get("clock") or {}).get("ntp_synchronized") and not gps:
        f.append((WARN, "clock not synchronised and no GPS time to check it: timestamps cannot be trusted"))

    verdict = FAIL if any(l == FAIL for l, _ in f) else WARN if f else OK
    return {"name": name, "verdict": verdict, "findings": f, "stats": stats}


def render(r):
    s = r["stats"]
    lines = [f"{r['name']}  {r['verdict']}"]
    for k in ("thermal", "colour"):
        if k in s and s[k].get("count"):
            e = s[k]
            lines.append(f"  {k:8} {e['count']:5d} frames" + (f", one per {e['effective_s']:g} s (asked {e['expected_s']:g}), worst gap {e['max_s']:g} s" if "effective_s" in e else ""))
    if s.get("marks"):
        lines.append(f"  marks    {', '.join(s['marks'])}")
    lines.append(f"  position {s.get('frames_with_position', '?')} frames")
    for level, text in r["findings"]:
        lines.append(f"  {level}: {text}")
    return "\n".join(lines)

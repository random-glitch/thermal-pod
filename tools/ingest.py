#!/usr/bin/env python3
"""Pull flight sessions off the pod over its read-only HTTP view (podrec/podhttp.py).

    ingest.py 192.0.2.18 ~/pod-sessions            list what is new and pull every finished session
    ingest.py 192.0.2.18 ~/pod-sessions --list     only list
    ingest.py 192.0.2.18 ~/pod-sessions --session 20261026T030222Z --force-active

Safe to repeat or interrupt: a file whose size already matches the pod's is skipped, a partial file resumes, and a
session is only reported complete when every file's size matches the manifest. The session being recorded is skipped
unless --force-active (its files are still growing).
"""
import argparse
import os
import sys
import urllib.error

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from thermal_pod.podpull import PORT, fetch_file, get_json, pull_session  # noqa: E402,F401


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pod", help="pod host or host:port")
    ap.add_argument("dest")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--session", action="append", help="only this session (repeatable)")
    ap.add_argument("--force-active", action="store_true")
    a = ap.parse_args(argv)
    base = "http://" + (a.pod if ":" in a.pod else f"{a.pod}:{PORT}")
    try:
        sess = get_json(base, "/sessions")
    except (urllib.error.URLError, OSError) as e:
        print(f"cannot reach the pod at {base}: {e} (is its Wi-Fi on?)", file=sys.stderr)
        return 2
    bad = 0
    for s in sess:
        if a.session and s["name"] not in a.session:
            continue
        mb = s["bytes"] / 1e6
        if a.list:
            print(f"{s['name']}  {s['files']:5d} files  {mb:8.1f} MB  {'ACTIVE' if s['active'] else 'done'}")
            continue
        if s["active"] and not a.force_active:
            print(f"{s['name']}: still recording or never closed, skipped (--force-active to take it anyway)")
            continue
        try:
            got, had = pull_session(base, s["name"], a.dest,
                                    lambda n, i, t: print(f"\r{n} {i}/{t}", end="", file=sys.stderr, flush=True))
            print(f"{s['name']}: {got} fetched, {had} already there, {mb:.1f} MB")
        except (IOError, urllib.error.URLError) as e:
            bad += 1
            print(f"{s['name']}: FAILED {e}", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

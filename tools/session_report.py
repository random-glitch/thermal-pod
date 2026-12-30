#!/usr/bin/env python3
"""Check pulled pod sessions: did the recorder get what it was asked for?

    session_report.py ~/thermal-pod-sessions            every session in the folder
    session_report.py ~/thermal-pod-sessions/2026...Z   one session
    --json for machines. Exit 1 if any session FAILs.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from thermal_pod import sessionqa  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    p = os.path.normpath(a.path)
    dirs = [p] if os.path.isfile(os.path.join(p, "session.json")) else sorted(
        os.path.join(p, d) for d in os.listdir(p) if os.path.isdir(os.path.join(p, d)))
    results = [sessionqa.check(d) for d in dirs]
    print(json.dumps(results, indent=1) if a.json else "\n\n".join(sessionqa.render(r) for r in results))
    return 1 if any(r["verdict"] == sessionqa.FAIL for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""HTTP front for thermal_pod.site. Standard library only, no auth: run it on the LAN, not the internet.

    siteserver.py [--host 0.0.0.0] [--port 8830]
    curl -s localhost:8830/ingest -d '{"pod":"192.0.2.18"}'      pull finished sessions off the pod (one job at a time)
    curl -s localhost:8830/ingest                                  progress of that job
    curl -s 'localhost:8830/ingest/sessions?pod=192.0.2.18'      what the pod holds, and what is already pulled
    curl -s localhost:8830/sessions/qa                             QA verdict of every pulled session (thermal_pod/sessionqa.py)
    curl -s 'localhost:8830/geocode?q=10+Example+Street,+Testville'   find a place (street-level when the house number is unknown)
    curl -s localhost:8830/plan -d '{"lat":10.0,"lon":20.0,"radius_m":90,"preset":"screening"}'
"""
import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from thermal_pod import geocode, ingestjob, sessionqa, site  # noqa: E402

JOB = ingestjob.Job()

MAX_BODY = 4 * 1024 * 1024


def qa_all(root=None):
    root = root or ingestjob.DEST
    names = sorted((n for n in os.listdir(root) if os.path.isfile(os.path.join(root, n, "session.json"))), reverse=True) \
        if os.path.isdir(root) else []
    return {"sessions": [sessionqa.check(os.path.join(root, n)) for n in names]}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/health":
            return self._send(200, {"ok": True})
        if u.path == "/ingest":
            return self._send(200, JOB.snapshot())
        if u.path == "/ingest/sessions":
            try:
                return self._send(200, ingestjob.list_sessions((parse_qs(u.query).get("pod") or [""])[0]))
            except ValueError as e:
                return self._send(400, {"error": str(e)})
            except OSError as e:
                return self._send(502, {"error": str(e)})
        if u.path == "/sessions/qa":
            return self._send(200, qa_all())
        if u.path == "/geocode":
            try:
                return self._send(200, geocode.search((parse_qs(u.query).get("q") or [""])[0]))
            except ValueError as e:
                return self._send(400, {"error": str(e)})
            except OSError as e:
                return self._send(502, {"error": f"place search failed: {e}"})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path not in ("/plan", "/ingest"):
            return self._send(404, {"error": "not found"})
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > MAX_BODY:
            return self._send(400, {"error": "body must be 1 byte to 4 MB of JSON"})
        try:
            req = json.loads(self.rfile.read(n))
            if not isinstance(req, dict):
                raise ValueError("body must be a JSON object")
            if self.path == "/ingest":
                started = JOB.start(str(req.get("pod", "")), req.get("sessions"))
                return self._send(200 if started else 409, JOB.snapshot())
            self._send(200, site.plan_site(req))
        except (ValueError, KeyError, TypeError) as e:
            self._send(400, {"error": f"{type(e).__name__}: {e}"})
        except RuntimeError as e:                       # Overpass unreachable
            self._send(502, {"error": str(e)})

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8830)
    a = ap.parse_args()
    ThreadingHTTPServer((a.host, a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()

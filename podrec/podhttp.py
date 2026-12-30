"""Read-only HTTP view of the session folder, for pulling flights off the pod after landing.

    GET /sessions                      [{name, bytes, files, ended, active}]  newest last
    GET /sessions/<name>/manifest      {name, files: [{path, bytes}]}
    GET /sessions/<name>/<path>        the file; Range: bytes=N- resumes (a 12 MP still is ~3 MB on a slow Zero W link)
    GET /live.png                      the newest thermal frame, colourised (X-Min-C, X-Max-C, X-Centre-C, X-Hot-X/Y, X-Age-S headers)
    GET /live                          the same numbers as JSON; 503 until the first frame (the request also wakes the camera)

No authentication, like the BLE link: it is for a pilot's own network after landing, and it exposes GPS tracks, so do not
leave the pod on a network you do not trust. It only ever reads below the session root.
"""
import json
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

PORT = 8831
_NAME = re.compile(r"^\d{8}T\d{6}Z$")


def list_files(session_dir):
    out = []
    for dirpath, _, names in os.walk(session_dir):
        for n in sorted(names):
            p = os.path.join(dirpath, n)
            if os.path.isfile(p) and not p.endswith(".tmp"):
                out.append({"path": os.path.relpath(p, session_dir), "bytes": os.path.getsize(p)})
    return sorted(out, key=lambda f: f["path"])


def summary(root, name, active_name=None):
    d = os.path.join(root, name)
    files = list_files(d)
    ended = None
    try:
        with open(os.path.join(d, "session.json")) as f:
            ended = json.load(f).get("ended_utc")
    except (OSError, ValueError):
        pass
    return {"name": name, "bytes": sum(f["bytes"] for f in files), "files": len(files), "ended": ended,
            "active": name == active_name or ended is None}


def sessions(root, active_name=None):
    try:
        names = sorted(n for n in os.listdir(root) if _NAME.match(n) and os.path.isdir(os.path.join(root, n)))
    except OSError:
        names = []
    return [summary(root, n, active_name) for n in names]


def resolve(root, name, rel):
    """-> absolute file path below root/name, or None for anything that is not a plain file inside it."""
    if not _NAME.match(name):
        return None
    base = os.path.realpath(os.path.join(root, name))
    p = os.path.realpath(os.path.join(base, rel))
    return p if p.startswith(base + os.sep) and os.path.isfile(p) else None


def make_handler(root, active=lambda: None, preview=None):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, obj, code=200):
            b = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            parts = [unquote(p) for p in self.path.split("?")[0].strip("/").split("/")]
            if parts in (["live"], ["live.png"]) and preview is not None:
                return self._live(parts[0] == "live.png")
            if parts == ["sessions"]:
                return self._json(sessions(root, active()))
            if len(parts) >= 3 and parts[0] == "sessions" and parts[2:] == ["manifest"]:
                d = os.path.join(root, parts[1])
                if not _NAME.match(parts[1]) or not os.path.isdir(d):
                    return self._json({"error": "no such session"}, 404)
                return self._json({"name": parts[1], "files": list_files(d)})
            if len(parts) >= 3 and parts[0] == "sessions":
                path = resolve(root, parts[1], os.path.join(*parts[2:]))
                if path is None:
                    return self._json({"error": "not found"}, 404)
                return self._send_file(path)
            self._json({"error": "not found"}, 404)

        def _live(self, as_png):
            preview.want()
            try:
                got = preview.picture()
            except Exception as e:  # noqa: BLE001 - a bad frame must not kill the server thread
                return self._json({"error": f"cannot render the frame: {e}"}, 500)
            if got is None:
                return self._json({"error": "no frame yet: the camera is starting, ask again in a second"}, 503)
            png, st = got
            if not as_png:
                return self._json(st)
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(png)))
            self.send_header("Cache-Control", "no-store")
            for h, k in (("X-Min-C", "min_c"), ("X-Max-C", "max_c"), ("X-Centre-C", "centre_c"), ("X-Hot-X", "hot_x"), ("X-Hot-Y", "hot_y"),
                         ("X-Lo-C", "lo_c"), ("X-Hi-C", "hi_c"), ("X-Age-S", "age_s"), ("X-Source", "source")):
                self.send_header(h, str(st[k]))
            self.end_headers()
            try:
                self.wfile.write(png)
            except OSError:
                pass

        def _send_file(self, path):
            size = os.path.getsize(path)
            start = 0
            m = re.match(r"bytes=(\d+)-$", self.headers.get("Range", ""))
            if m:
                start = int(m.group(1))
                if start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
            self.send_response(206 if m else 200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(size - start))
            if m:
                self.send_header("Content-Range", f"bytes {start}-{size - 1}/{size}")
            self.end_headers()
            with open(path, "rb") as f:
                f.seek(start)
                while chunk := f.read(65536):
                    try:
                        self.wfile.write(chunk)
                    except OSError:
                        return
    return H


def serve_in_thread(root, active=lambda: None, port=PORT, preview=None):
    srv = ThreadingHTTPServer(("0.0.0.0", port), make_handler(root, active, preview))
    threading.Thread(target=srv.serve_forever, daemon=True, name="podhttp").start()
    return srv

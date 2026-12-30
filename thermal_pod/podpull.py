"""Pull flight sessions off the pod over its read-only HTTP view (podrec/podhttp.py). Used by tools/ingest.py and the site server."""
import json
import os
import urllib.request

PORT = 8831


def get_json(base, path, timeout=15):
    with urllib.request.urlopen(f"{base}{path}", timeout=timeout) as r:
        return json.loads(r.read())


def fetch_file(base, name, rel, dest, size, timeout=30):
    """Download one file, resuming a partial one. -> bytes written this call."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = dest + ".part"
    have = os.path.getsize(part) if os.path.exists(part) else 0
    if have > size:
        os.remove(part)
        have = 0
    wrote = 0
    if have < size:
        req = urllib.request.Request(f"{base}/sessions/{name}/{rel}", headers={"Range": f"bytes={have}-"} if have else {})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if have and r.status != 206:      # server ignored the range: start over rather than append a whole file
                have = 0
            with open(part, "ab" if have else "wb") as f:
                while chunk := r.read(65536):
                    f.write(chunk)
                    wrote += len(chunk)
    if os.path.getsize(part) != size:
        raise IOError(f"{rel}: got {os.path.getsize(part)} bytes, expected {size}")
    os.replace(part, dest)
    return wrote


def pull_session(base, name, dest_root, progress=lambda *_: None):
    """-> (files fetched, files already there). Raises if any file ends up the wrong size."""
    manifest = get_json(base, f"/sessions/{name}/manifest")["files"]
    got = had = 0
    for i, f in enumerate(manifest, 1):
        dest = os.path.join(dest_root, name, f["path"])
        if os.path.isfile(dest) and os.path.getsize(dest) == f["bytes"]:
            had += 1
            continue
        fetch_file(base, name, f["path"], dest, f["bytes"])
        got += 1
        progress(name, i, len(manifest))
    return got, had

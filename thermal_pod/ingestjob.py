"""One background pull from the pod at a time, with progress the app can poll. Standard library only."""
import os
import threading
import time
import urllib.error

from . import podpull

DEST = os.environ.get("THERMALPOD_SESSIONS", os.path.expanduser("~/thermal-pod-sessions"))
DONE_MARK = ".ingested"          # written only after every file of a session matched the pod's manifest


def _base(pod):
    if not pod or any(c in pod for c in "/?# "):
        raise ValueError("pod must be a host or host:port")
    return "http://" + (pod if ":" in pod else f"{pod}:{podpull.PORT}")


def is_pulled(dest, name):
    return os.path.exists(os.path.join(dest, name, DONE_MARK))


def list_sessions(pod, dest=DEST):
    """The pod's sessions, each with `pulled`. Raises OSError when the pod cannot be reached."""
    try:
        sess = podpull.get_json(_base(pod), "/sessions", timeout=8)
    except urllib.error.URLError as e:
        raise OSError(f"cannot reach the pod at {pod}: {e.reason} (is its Wi-Fi on?)") from e
    return [{**s, "pulled": is_pulled(dest, s["name"])} for s in sess]


class Job:
    def __init__(self, dest=DEST):
        self.dest = dest
        self.lock = threading.Lock()
        self.state = {"running": False}

    def snapshot(self):
        with self.lock:
            return dict(self.state)

    def _set(self, **kw):
        with self.lock:
            self.state.update(kw)

    def start(self, pod, names=None):
        """-> False if a pull is already running. Pulls every finished session not yet pulled, or just `names`."""
        base = _base(pod)
        with self.lock:
            if self.state.get("running"):
                return False
            self.state = {"running": True, "pod": pod, "started": time.time(), "session": None, "file": 0, "files": 0,
                          "done": [], "error": None}
        threading.Thread(target=self._run, args=(base, pod, names), daemon=True, name="ingest").start()
        return True

    def _run(self, base, pod, names):
        try:
            for s in list_sessions(pod, self.dest):
                if names is not None and s["name"] not in names:
                    continue
                if s["active"] or (names is None and s["pulled"]):
                    continue
                self._set(session=s["name"], file=0, files=s["files"])
                podpull.pull_session(base, s["name"], self.dest, lambda n, i, t: self._set(file=i, files=t))
                open(os.path.join(self.dest, s["name"], DONE_MARK), "w").close()
                with self.lock:
                    self.state["done"].append(s["name"])
        except Exception as e:  # noqa: BLE001 - whatever went wrong, the app shows it and the next press resumes
            self._set(error=f"{type(e).__name__}: {e}")
        finally:
            self._set(running=False, session=None)

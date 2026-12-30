"""Shared plumbing for the per-sensor recorders (docs/datalog-design.md, "Processes").

Every recorder is one process that owns one directory of a session (`<session>/<name>/`). It writes MCAP segments
through `Segments` and tells the supervisor it is alive through `Heartbeat`. All timestamps are CLOCK_MONOTONIC
nanoseconds (`mono_ns()`); the session's PPS log maps them to GPS time on the ground.

    seg = Segments(session / "env", channels=[Channel("/env/baro", "json", schema=...)])
    hb = Heartbeat(session, "env")
    for tick in ticks(0.04, stop):
        ...
        seg.write("/env/baro", t, payload)
        hb.beat(t)
    seg.close()

Power-cut model: a segment is only appended to, and it is flushed and fsync'd at least every `fsync_s`. A cut loses
at most that much of the stream, and `mcaplite.read` takes the file up to its last whole record. Segments rotate every
`segment_s`, so a damaged file costs one minute, not a flight. A restarted recorder never reuses a segment number.
"""
import json
import os
import signal
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from thermal_pod import mcaplite  # noqa: E402


def mono_ns():
    return time.clock_gettime_ns(time.CLOCK_MONOTONIC)


class Channel:
    """One MCAP topic. `schema` is the schema body (bytes or a dict for jsonschema); `metadata` goes into the channel
    record, which is where per-device constants belong (chip id, calibration words, settings)."""

    def __init__(self, topic, message_encoding="json", schema=None, schema_name=None, schema_encoding=None,
                 metadata=None):
        self.topic = topic
        self.message_encoding = message_encoding
        if isinstance(schema, dict):
            schema = json.dumps(schema, sort_keys=True).encode()
            schema_encoding = schema_encoding or "jsonschema"
        self.schema = schema
        self.schema_name = schema_name or topic.strip("/").replace("/", ".")
        self.schema_encoding = schema_encoding or ""
        self.metadata = {k: str(v) for k, v in (metadata or {}).items()}


def next_segment_index(directory):
    """First NNN not yet used by a NNN.mcap in directory, so a restarted recorder never overwrites its predecessor."""
    used = [int(n[:-5]) for n in os.listdir(directory) if n.endswith(".mcap") and n[:-5].isdigit()]
    return max(used) + 1 if used else 0


class Segments:
    """Rotating MCAP writer for one recorder. Not thread-safe: one writer thread per instance."""

    def __init__(self, directory, channels, segment_s=60.0, fsync_s=1.0, clock=mono_ns, profile=""):
        os.makedirs(directory, exist_ok=True)
        self.directory = directory
        self.channels = list(channels)
        self.ids = {c.topic: i + 1 for i, c in enumerate(self.channels)}
        self.segment_ns = int(segment_s * 1e9)
        self.fsync_ns = int(fsync_s * 1e9)
        self.clock = clock
        self.profile = profile
        self.index = next_segment_index(directory)
        self.f = self.w = None
        self.count = 0
        self.paths = []

    def _open(self, now):
        path = os.path.join(self.directory, f"{self.index:03d}.mcap")
        self.index += 1
        self.f = open(path, "xb")                       # "x": refuse to clobber, whatever happened before
        self.w = mcaplite.Writer(self.f, profile=self.profile)
        for c in self.channels:
            cid = self.ids[c.topic]
            sid = 0
            if c.schema is not None:
                sid = cid
                self.w.add_schema(sid, c.schema_name, c.schema_encoding, c.schema)
            self.w.add_channel(cid, c.topic, c.message_encoding, sid, c.metadata)
        self.opened_ns = self.synced_ns = now
        self.paths.append(path)
        self._sync()

    def _sync(self):
        self.f.flush()
        os.fsync(self.f.fileno())

    def _finish(self):
        if self.f:
            self.w.close()
            self._sync()
            self.f.close()
            self.f = self.w = None

    def write(self, topic, log_time_ns, data, publish_time_ns=None):
        """data: bytes, or anything json.dumps takes (for json channels)."""
        if not isinstance(data, (bytes, bytearray, memoryview)):
            data = json.dumps(data, separators=(",", ":")).encode()
        now = self.clock()
        if self.f is not None and now - self.opened_ns >= self.segment_ns:
            self._finish()
        if self.f is None:
            self._open(now)
        self.w.message(self.ids[topic], log_time_ns, bytes(data), publish_time_ns)
        self.count += 1
        if now - self.synced_ns >= self.fsync_ns:
            self._sync()
            self.synced_ns = now

    def close(self):
        self._finish()


class Heartbeat:
    """`<session>/.hb/<name>`: one JSON object, replaced atomically, at most every `every_s`. The supervisor reads it
    to decide fresh/stale and to notice a recorder that died. `error` is sticky until cleared with error=""."""

    def __init__(self, session_dir, name, every_s=0.5, clock=mono_ns):
        self.dir = os.path.join(session_dir, ".hb")
        os.makedirs(self.dir, exist_ok=True)
        self.path = os.path.join(self.dir, name)
        self.name = name
        self.every_ns = int(every_s * 1e9)
        self.clock = clock
        self.count = 0
        self.last_sample_ns = None
        self.error = None
        self.written_ns = None
        self.extra = {}

    def beat(self, sample_mono_ns=None, n=1, error=None, force=False, **extra):
        if sample_mono_ns is not None:
            self.last_sample_ns = sample_mono_ns
            self.count += n
        if error is not None:
            self.error = error or None
        self.extra.update(extra)
        now = self.clock()
        if force or error or self.written_ns is None or now - self.written_ns >= self.every_ns:
            self._write(now)

    def _write(self, now):
        doc = dict(self.extra, name=self.name, pid=os.getpid(), mono_ns=now, last_sample_mono_ns=self.last_sample_ns,
                   count=self.count, error=self.error)
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(doc, f)
        os.replace(tmp, self.path)
        self.written_ns = now


def read_heartbeat(session_dir, name):
    try:
        with open(os.path.join(session_dir, ".hb", name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def stop_on_signals(stop=None):
    """A threading.Event set by SIGTERM/SIGINT, so a recorder closes its segment properly when told to stop."""
    stop = stop or threading.Event()
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: stop.set())
    return stop


def ticks(period_s, stop, clock=mono_ns):
    """Yield the mono_ns of each scheduled tick on a fixed grid (no drift). Ticks that were missed because a read ran
    long are skipped, not bunched up; the caller sees the gap in the timestamps."""
    period = int(period_s * 1e9)
    nxt = clock()
    while not stop.is_set():
        now = clock()
        if now - nxt >= period:                         # a whole tick or more behind: jump to the latest grid point
            nxt += ((now - nxt) // period) * period
        if now < nxt and stop.wait((nxt - now) / 1e9):
            return
        yield nxt
        nxt += period

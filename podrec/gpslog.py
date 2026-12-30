"""GPS logging for podrec: the HGLRC M100-5883 (u-blox M10) on the Pi's UART, read as plain NMEA.

Per session it writes
    gps.nmea   every sentence as received, one per line: "<mono_s> <wall_utc> <sentence>"
    gps.csv    one row per RMC: pi_mono_s, pi_wall_utc, gps_utc, offset_s, lat, lon, alt_m, speed_mps,
               course_deg, sats, hdop, quality
offset_s = Pi clock minus GPS time at the moment the RMC line was read. It includes the module's
output delay and the serial transfer (tens of ms at 115200), so it is a bound on the Pi clock error,
not the error itself. The Pi has no RTC; this is what lets the ground station check the join to
the Litchi log. Nothing here is on the recording path: no GPS (or no wiring) means empty files.

With a PPS pad wired to a GPIO and `dtoverlay=pps-gpio,gpiopin=N`, the kernel timestamps each pulse edge
in its interrupt handler (/sys/class/pps/pps0/assert). PpsReader logs those to gps_pps.csv, and each RMC row
then also carries pps_offset_s: Pi clock at the pulse minus the GPS second that pulse starts. That one is good
to about a millisecond, because the pairing is by monotonic time and no serial latency is in it.
"""
import collections
import datetime
import os
import sys
import termios
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from thermal_pod import nmea  # noqa: E402

BAUD = {9600: termios.B9600, 38400: termios.B38400, 57600: termios.B57600, 115200: termios.B115200}
FIX_STALE_S = 3.0       # a position older than this no longer counts as a fix
PPS_ASSERT = "/sys/class/pps/pps0/assert"
PPS_STALE_S = 2.5


def open_serial(path, baud=115200):
    """Raw 8N1 port, reads give up after 1 s (so a stop request is noticed). Returns a binary file."""
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY)
    try:
        attrs = termios.tcgetattr(fd)
        attrs[0] = 0                                   # iflag
        attrs[1] = 0                                   # oflag
        attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
        attrs[3] = 0                                   # lflag: no echo, no canonical mode
        attrs[4] = attrs[5] = BAUD[baud]
        attrs[6][termios.VMIN], attrs[6][termios.VTIME] = 0, 10
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
        termios.tcflush(fd, termios.TCIFLUSH)
    except Exception:
        os.close(fd)
        raise
    return os.fdopen(fd, "rb", buffering=0)


class PpsReader:
    """Polls the kernel PPS assert timestamp ("<sec>.<nsec>#<seq>") and keeps the recent edges.

    Each edge is (pulse_wall_s, pulse_mono_s). The kernel gives CLOCK_REALTIME at the interrupt; the monotonic
    time is that minus the wall-minus-monotonic offset read right after, which is exact to well under a ms
    over the 50 ms poll period."""

    def __init__(self, directory, stop, path=PPS_ASSERT, poll_s=0.05):
        self.path, self.stop, self.poll_s = path, stop, poll_s
        self.edges = collections.deque(maxlen=8)
        self.seq = 0
        self._csv = open(os.path.join(directory, "gps_pps.csv"), "w")
        self._csv.write("seq,pulse_wall_s,pulse_mono_s\n")

    @staticmethod
    def parse(text):
        """'1761456000.000123456#42' -> (wall_s, seq), or None (no pulse yet, or unreadable)."""
        try:
            stamp, seq = text.strip().split("#")
            sec, _, ns = stamp.partition(".")
            seq = int(seq)
            return (int(sec) + int((ns + "000000000")[:9]) / 1e9, seq) if seq > 0 else None
        except ValueError:
            return None

    def poll_once(self, now_wall=None, now_mono=None):
        try:
            with open(self.path) as f:
                got = self.parse(f.read())
        except OSError:
            return False
        if got is None or got[1] == self.seq:
            return False
        wall_s, self.seq = got
        now_wall = time.time() if now_wall is None else now_wall
        now_mono = time.monotonic() if now_mono is None else now_mono
        mono_s = wall_s - (now_wall - now_mono)
        self.edges.append((wall_s, mono_s))
        self._csv.write(f"{self.seq},{wall_s:.9f},{mono_s:.6f}\n")
        return True

    def edge_before(self, mono, max_age_s=1.0):
        """Newest edge at or before `mono` and no older than max_age_s, else None."""
        for wall_s, mono_s in reversed(self.edges):
            if mono_s <= mono:
                return (wall_s, mono_s) if mono - mono_s <= max_age_s else None
        return None

    def alive(self, now=None):
        now = time.monotonic() if now is None else now
        return bool(self.edges) and now - self.edges[-1][1] < PPS_STALE_S

    def run(self):
        while not self.stop.is_set():
            self.poll_once()
            self.stop.wait(self.poll_s)
        self.close()

    def close(self):
        try:
            self._csv.flush()
            os.fsync(self._csv.fileno())
            self._csv.close()
        except (OSError, ValueError):
            pass


class GpsLog:
    """Reads lines from `source` (a binary file) until stopped; keeps the latest state in `.tracker`."""

    def __init__(self, source, directory, stop, serial=True):
        self.source = source
        self.stop = stop
        self.serial = serial          # a serial read that returns nothing is a timeout; for a file it is the end
        self.tracker = nmea.Tracker()
        self.fix_mono = None          # monotonic time of the last GGA that carried a position
        self.last_line_mono = None    # last time any valid sentence arrived: tells "wired" from "silent"
        self.offset_s = None
        self.pps = None               # a PpsReader, if the pulse line is wired
        self.pps_offset_s = None
        self.lines = self.bad = self.rmc = 0
        self._raw = open(os.path.join(directory, "gps.nmea"), "w")
        self._csv = open(os.path.join(directory, "gps.csv"), "w")
        self._csv.write("pi_mono_s,pi_wall_utc,gps_utc,offset_s,lat,lon,alt_m,speed_mps,course_deg,sats,hdop,quality,pps_offset_s\n")
        self._buf = b""
        self._since_sync = time.monotonic()

    # -- the part the tests drive directly ---------------------------------------------------
    def handle(self, line, mono, wall):
        line = line.strip()
        if not line:
            return None
        self.lines += 1
        kind = self.tracker.feed(line)
        if nmea.split(line) is None:
            self.bad += 1
            return None
        self.last_line_mono = mono
        self._raw.write(f"{mono:.3f} {wall.strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3]}Z {line}\n")
        t = self.tracker
        if kind == "GGA" and t.has_fix:
            self.fix_mono = mono
        if kind == "RMC":
            self.rmc += 1
            if t.rmc_valid and t.time_utc is not None:
                self.offset_s = (wall - t.time_utc).total_seconds()
                edge = self.pps.edge_before(mono) if self.pps else None
                if edge is not None:
                    self.pps_offset_s = edge[0] - t.time_utc.timestamp()
                self._csv.write(",".join([
                    f"{mono:.3f}", wall.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
                    t.time_utc.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z", f"{self.offset_s:.3f}",
                    *(("" if v is None else fmt % v) for v, fmt in (
                        (t.lat, "%.7f"), (t.lon, "%.7f"), (t.alt_m, "%.1f"), (t.speed_mps, "%.2f"),
                        (t.course_deg, "%.1f"), (t.sats, "%d"), (t.hdop, "%.1f"))),
                    str(t.quality),
                    "" if edge is None else f"{self.pps_offset_s:.4f}"]) + "\n")
        if time.monotonic() - self._since_sync > 3:
            self.flush()
        return kind

    def feed_bytes(self, data, mono, wall):
        self._buf += data
        while b"\n" in self._buf:
            raw, self._buf = self._buf.split(b"\n", 1)
            self.handle(raw.decode("ascii", "replace"), mono, wall)
        self._buf = self._buf[-512:]      # garbage with no newline must not grow without bound

    # -- views for the rest of the recorder --------------------------------------------------
    def has_fix(self, now=None):
        now = time.monotonic() if now is None else now
        return self.fix_mono is not None and now - self.fix_mono < FIX_STALE_S

    def position(self, now=None):
        """-> (lat, lon, alt_m, age_s) of the newest fix, or None when there is no current fix."""
        now = time.monotonic() if now is None else now
        if not self.has_fix(now):
            return None
        t = self.tracker
        return t.lat, t.lon, t.alt_m, now - self.fix_mono

    def summary(self):
        return {"sentences": self.lines, "bad_checksum": self.bad, "rmc": self.rmc,
                "last_offset_s": self.offset_s, "last_pps_offset_s": self.pps_offset_s,
                "pps_edges": self.pps.seq if self.pps else None, "ever_fixed": self.fix_mono is not None}

    # -- thread ------------------------------------------------------------------------------
    def run(self):
        while not self.stop.is_set():
            try:
                data = self.source.read(256)
            except OSError as e:
                print("gps read error:", e, file=sys.stderr)
                break
            if not data:
                if not self.serial:
                    break
                continue
            self.feed_bytes(data, time.monotonic(), datetime.datetime.now(datetime.timezone.utc))
        self.close()

    def flush(self):
        for f in (self._raw, self._csv):
            f.flush()
        self._since_sync = time.monotonic()

    def close(self):
        for f in (self._raw, self._csv):
            try:
                f.flush()
                os.fsync(f.fileno())
                f.close()
            except (OSError, ValueError):
                pass
        try:
            self.source.close()
        except OSError:
            pass

#!/usr/bin/env python3
"""podrec: the pod's dumb recorder. No processing, no decisions in the air.

Every session it writes, under <root>/<UTC start time>/:
    colour/c_000001.jpg ...   stills from rpicam-still in timelapse mode (+ colour/meta.txt, per-frame libcamera metadata)
    thermal/t_000001.raw ...  one raw frame each (see ThermalSource)
    frames.csv                kind,index,file,wall_utc,mono_s,lat,lon,alt_m,gps_age_s   (wall = system clock, mono = CLOCK_MONOTONIC;
                              position columns are empty without a current GPS fix)
    gps.nmea, gps.csv         raw NMEA with Pi timestamps, and one fix + clock-offset row per RMC (see gpslog.py)
    session.json              config, clock-sync state, wall/mono offsets at start, versions, end time

Joining to the Litchi/DJI log is the ground station's job and is done by time, so the one thing that
matters here is that the clock is right at boot (see session.json "clock").
"""
import argparse
import csv
import datetime
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import tomllib
from array import array

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from thermal_pod import podproto  # noqa: E402
import gpslog  # noqa: E402

DEFAULTS = {
    "root": "/home/pi/sessions",
    "colour_interval_s": 4.0,     # 12 MP on a Zero W takes ~2.7 s; Zero 2 W can go well below this
    "colour_width": 4608,
    "colour_height": 2592,
    "colour_quality": 90,
    "lens_position": 0.0,         # Camera Module 3: 0.0 = focus at infinity, locked
    "thermal_source": "fake",     # "fake" until the P2 Pro is here; "uvc" is not written yet
    "thermal_hz": 5.0,
    "min_free_mb": 200,
    "led_gpio": None,             # BCM number of the recording LED, or None
    "gps_port": None,             # e.g. "/dev/serial0" for the M100-5883 on GPIO14/15; None = no GPS
    "gps_baud": 115200,
    "gps_pps": None,              # e.g. "/sys/class/pps/pps0/assert" with dtoverlay=pps-gpio; None = no PPS wired
    "autostart": False,           # --serve: begin recording at boot without waiting for a BLE command
    "wifi_on_at_boot": True,      # --serve: a BLE "wifi off" must never survive a reboot
}


def utcnow():
    return datetime.datetime.now(datetime.timezone.utc)


def stamp(t):
    return t.strftime("%Y%m%dT%H%M%SZ")


def load_config(path):
    cfg = dict(DEFAULTS)
    if path and os.path.exists(path):
        with open(path, "rb") as f:
            cfg.update(tomllib.load(f))
    return cfg


def clock_state():
    """What we know about the system clock: there is no RTC, so this is the key fact for the ground station."""
    out = {"source": "unknown"}
    try:
        r = subprocess.run(["timedatectl", "show", "-p", "NTPSynchronized", "-p", "TimeUSec"],
                           capture_output=True, text=True, timeout=5)
        kv = dict(line.split("=", 1) for line in r.stdout.splitlines() if "=" in line)
        out["ntp_synchronized"] = kv.get("NTPSynchronized") == "yes"
        out["timedatectl_time"] = kv.get("TimeUSec")
    except Exception as e:  # noqa: BLE001 - recorder must keep going
        out["error"] = str(e)
    return out


class Log:
    """frames.csv, flushed per row and fsynced every few seconds so a power cut loses little."""

    def __init__(self, path):
        self.f = open(path, "w", newline="")
        self.w = csv.writer(self.f)
        self.w.writerow(["kind", "index", "file", "wall_utc", "mono_s", "lat", "lon", "alt_m", "gps_age_s"])
        self.position = lambda: None      # -> (lat, lon, alt_m, age_s) or None; set once a GPS is attached
        self.lock = threading.Lock()
        self.last_sync = time.monotonic()

    def row(self, kind, index, file, wall, mono):
        with self.lock:
            pos = self.position()
            cols = ["", "", "", ""] if pos is None else [f"{pos[0]:.7f}", f"{pos[1]:.7f}",
                                                         "" if pos[2] is None else f"{pos[2]:.1f}", f"{pos[3]:.1f}"]
            self.w.writerow([kind, index, file, wall.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z", f"{mono:.3f}", *cols])
            self.f.flush()
            if time.monotonic() - self.last_sync > 3:
                os.fsync(self.f.fileno())
                self.last_sync = time.monotonic()

    def close(self):
        with self.lock:
            self.f.flush()
            os.fsync(self.f.fileno())
            self.f.close()


class ThermalSource:
    """A source returns (w, h, bytes_of_uint16_LE) for the newest frame."""

    def grab(self):
        raise NotImplementedError

    def close(self):
        """Release the device. The P2 Pro will be a UVC camera that one process may open at a time."""


class FakeThermal(ThermalSource):
    """Synthetic 256x192 16-bit frame (a moving hot blob) so the whole chain can run without the P2 Pro."""

    W, H = 256, 192

    BLOB = 24      # square side in pixels

    def __init__(self):
        self.n = 0
        self.base = array("H", [27315 + 2000]).tobytes() * (self.W * self.H)
        self.hot = array("H", [27315 + 5000]).tobytes() * self.BLOB

    def grab(self):
        """A flat frame with a hot square that moves. Cheap on purpose: a per-pixel Python loop took ~1 s per frame on the
        Zero W's single core and capped the bench sessions at 1 Hz, which measured the fake and not the recorder."""
        self.n += 1
        frame = bytearray(self.base)
        x0 = (self.n * 7) % (self.W - self.BLOB)
        for y in range(self.H // 2 - self.BLOB // 2, self.H // 2 + self.BLOB // 2):
            i = (y * self.W + x0) * 2
            frame[i:i + 2 * self.BLOB] = self.hot
        return self.W, self.H, bytes(frame)


def make_thermal(name):
    if name == "fake":
        return FakeThermal()
    raise SystemExit(f"thermal_source {name!r} is not implemented yet (P2 Pro not here)")


class Preview:
    """The newest thermal frame, for the live view over Wi-Fi (podhttp /live.png). Never touches the recording.

    While a session records, its thermal thread hands every frame here. When idle, a thread opens the camera itself, but only
    while someone has asked for the view in the last WANT_S seconds, and it lets go of the camera before a session starts
    (pause) because the device can only be opened once."""

    IDLE_HZ = 2.0
    WANT_S = 30.0

    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.Lock()
        self.src_lock = threading.Lock()
        self.src = None
        self.frame = None            # (n, w, h, data, mono, source)
        self.n = 0
        self.paused = threading.Event()
        self.wanted_until = 0.0
        self.thread = None
        self._png = (0, None)

    def put(self, w, h, data, source="recording"):
        with self.lock:
            self.n += 1
            self.frame = (self.n, w, h, data, time.monotonic(), source)

    def want(self):
        """Called per request: keeps the idle grabber alive for a while, starting it if needed."""
        with self.lock:
            self.wanted_until = time.monotonic() + self.WANT_S
            if not self.paused.is_set() and not (self.thread and self.thread.is_alive()):
                self.thread = threading.Thread(target=self._idle, name="preview", daemon=True)
                self.thread.start()

    def pause(self):
        """A session is about to start: let go of the camera, and stay off it until resume()."""
        self.paused.set()
        with self.src_lock:
            self._drop()

    def resume(self):
        self.paused.clear()

    def _drop(self):
        src, self.src = self.src, None
        if src is not None:
            try:
                src.close()
            except Exception as e:  # noqa: BLE001
                print("preview: closing the camera failed:", e, file=sys.stderr)

    def _idle(self):
        try:
            while time.monotonic() < self.wanted_until and not self.paused.is_set():
                with self.src_lock:
                    if self.paused.is_set():
                        break
                    try:
                        if self.src is None:
                            self.src = make_thermal(self.cfg["thermal_source"])
                        w, h, data = self.src.grab()
                        self.put(w, h, data, "idle")
                    except Exception as e:  # noqa: BLE001 - a camera that will not open must not take the recorder down
                        print("preview: camera failed:", e, file=sys.stderr)
                        self._drop()
                        break
                time.sleep(1.0 / self.IDLE_HZ)
        finally:
            with self.src_lock:
                self._drop()

    def picture(self):
        """-> (png_bytes, stats) of the newest frame, or None. Rendering takes ~0.2 s on the Zero W, so it is cached per frame."""
        from thermal_pod import preview
        with self.lock:
            f = self.frame
            cached = self._png
        if f is None:
            return None
        n, w, h, data, mono, source = f
        if cached[0] != n:
            png, stats = preview.render(w, h, data)
            cached = (n, (png, stats))
            with self.lock:
                self._png = cached
        png, stats = cached[1]
        return png, dict(stats, n=n, age_s=round(time.monotonic() - mono, 2), source=source)


class Recorder:
    def __init__(self, cfg, duration=None, on_thermal=None):
        self.cfg = cfg
        self.on_thermal = on_thermal
        self.duration = duration
        self.stop = threading.Event()
        self.t0 = utcnow()
        self.dir = os.path.join(cfg["root"], stamp(self.t0))
        os.makedirs(os.path.join(self.dir, "colour"))
        os.makedirs(os.path.join(self.dir, "thermal"))
        self.log = Log(os.path.join(self.dir, "frames.csv"))
        self.proc = None
        self.counts = {"colour": 0, "thermal": 0}
        self.stopped_because = None
        self.start_mono = time.monotonic()
        self.last_write = {"colour": None, "thermal": None}   # monotonic time of the newest frame on disk
        self.marks = 0
        self.gps = None
        self.gps_error = None
        if cfg["gps_port"]:
            try:
                self.gps = gpslog.GpsLog(gpslog.open_serial(cfg["gps_port"], cfg["gps_baud"]), self.dir, self.stop)
                self.log.position = self.gps.position
                if cfg["gps_pps"]:
                    self.gps.pps = gpslog.PpsReader(self.dir, self.stop, path=cfg["gps_pps"])
            except Exception as e:  # noqa: BLE001 - a missing or unwired GPS must not stop the cameras
                self.gps_error = str(e)
                print("gps unavailable:", e, file=sys.stderr)

    def led(self, on):
        pin = self.cfg["led_gpio"]
        if pin is not None and shutil.which("pinctrl"):
            subprocess.run(["pinctrl", "set", str(pin), "op", "dh" if on else "dl"], check=False)

    def write_session(self, ended=None):
        now_wall, now_mono, now_boot = time.time(), time.monotonic(), time.clock_gettime(time.CLOCK_BOOTTIME)
        info = {
            "started_utc": self.t0.isoformat(),
            "ended_utc": ended,
            "stopped_because": self.stopped_because,
            "config": self.cfg,
            "clock": clock_state(),
            # wall = mono + wall_minus_mono; lets the ground station turn libcamera's SensorTimestamp into UTC
            "wall_minus_mono_s": now_wall - now_mono,
            "wall_minus_boottime_s": now_wall - now_boot,
            "counts": self.counts,
            "host": os.uname().nodename,
            "gps": self.gps.summary() if self.gps else {"error": self.gps_error or "gps_port not set"},
        }
        tmp = os.path.join(self.dir, "session.json.tmp")
        with open(tmp, "w") as f:
            json.dump(info, f, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, os.path.join(self.dir, "session.json"))

    def free_mb(self):
        return shutil.disk_usage(self.dir).free // (1 << 20)

    def mark(self, label):
        """A pilot marker (e.g. survey start) in frames.csv: kind=mark, file=label."""
        self.marks += 1
        self.log.row("mark", self.marks, label, utcnow(), time.monotonic())

    def freshness(self):
        """-> (colour_age_s, thermal_age_s, colour_fresh, thermal_fresh), ages measured from the session
        start until the first frame arrives, so a camera that never starts also goes stale."""
        now = time.monotonic()
        ca = now - (self.last_write["colour"] or self.start_mono)
        ta = now - (self.last_write["thermal"] or self.start_mono)
        c_limit = 2.5 * self.cfg["colour_interval_s"] + 1.0
        t_limit = max(3.0 / self.cfg["thermal_hz"], 1.5)
        return ca, ta, ca < c_limit, ta < t_limit

    def colour_thread(self):
        c = self.cfg
        cdir = os.path.join(self.dir, "colour")
        cmd = ["rpicam-still", "-n", "-t", "0", "--timelapse", str(int(c["colour_interval_s"] * 1000)),
               "--width", str(c["colour_width"]), "--height", str(c["colour_height"]),
               "-q", str(c["colour_quality"]), "--lens-position", str(c["lens_position"]), "--framestart", "1",
               "--metadata", os.path.join(cdir, "meta.txt"), "--metadata-format", "txt",
               "-o", os.path.join(cdir, "c_%06d.jpg")]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=open(os.path.join(self.dir, "rpicam.log"), "w"))
        seen = set()
        while not self.stop.is_set() and self.proc.poll() is None:
            # a file is complete once the next one starts or it stops growing; mtime is when libcamera finished it
            for name in sorted(os.listdir(cdir)):
                if name.endswith(".jpg") and name not in seen:
                    p = os.path.join(cdir, name)
                    s1 = os.stat(p).st_size
                    time.sleep(0.15)
                    if os.stat(p).st_size != s1 or s1 == 0:
                        break
                    seen.add(name)
                    self.counts["colour"] += 1
                    st = os.stat(p)
                    wall = datetime.datetime.fromtimestamp(st.st_mtime, datetime.timezone.utc)
                    self.log.row("colour", self.counts["colour"], "colour/" + name, wall,
                                 st.st_mtime - (time.time() - time.monotonic()))
                    self.last_write["colour"] = time.monotonic()
            time.sleep(0.2)
        if self.proc.poll() is not None and not self.stop.is_set():
            self.stopped_because = f"rpicam-still exited {self.proc.returncode}"
            self.stop.set()

    def thermal_thread(self):
        src = make_thermal(self.cfg["thermal_source"])
        period = 1.0 / self.cfg["thermal_hz"]
        nxt = time.monotonic()
        while not self.stop.is_set():
            mono = time.monotonic()
            wall = utcnow()
            w, h, data = src.grab()
            if self.on_thermal:
                self.on_thermal(w, h, data)
            self.counts["thermal"] += 1
            name = f"t_{self.counts['thermal']:06d}.raw"
            with open(os.path.join(self.dir, "thermal", name), "wb") as f:
                f.write(data)
            self.log.row("thermal", self.counts["thermal"], "thermal/" + name, wall, mono)
            self.last_write["thermal"] = time.monotonic()
            nxt += period
            self.stop.wait(max(0, nxt - time.monotonic()))

    def run(self):
        self.write_session()
        self.led(True)
        threads = [threading.Thread(target=self.colour_thread, name="colour"),
                   threading.Thread(target=self.thermal_thread, name="thermal")]
        if self.gps:
            threads.append(threading.Thread(target=self.gps.run, name="gps"))
            if self.gps.pps:
                threads.append(threading.Thread(target=self.gps.pps.run, name="pps"))
        for t in threads:
            t.start()
        end = time.monotonic() + self.duration if self.duration else None
        last_json = time.monotonic()
        try:
            while not self.stop.is_set():
                if end and time.monotonic() >= end:
                    self.stopped_because = "duration reached"
                    break
                if self.free_mb() < self.cfg["min_free_mb"]:
                    self.stopped_because = "disk nearly full"
                    break
                if time.monotonic() - last_json > 10:
                    self.write_session()
                    last_json = time.monotonic()
                self.stop.wait(0.5)
        finally:
            self.stop.set()
            if self.proc and self.proc.poll() is None:
                self.proc.send_signal(signal.SIGINT)
                try:
                    self.proc.wait(5)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
            for t in threads:
                t.join(10)
            self.stopped_because = self.stopped_because or "signal"
            self.write_session(ended=utcnow().isoformat())
            self.log.close()
            self.led(False)
        return self.dir


class Pod:
    """What the radio talks to: owns at most one Recorder at a time and turns its state into a Status.

    Recording never depends on the link: autostart begins a session at boot, and a dropped
    connection changes nothing here."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.RLock()
        self.rec = None
        self.thread = None
        self.fault = podproto.FAULT_NONE
        self.boot = time.monotonic()
        self._clock = (0.0, False)
        self.preview = Preview(cfg)

    # -- commands -------------------------------------------------------------------------
    def start(self):
        with self.lock:
            if self.running():
                return
            self.fault = podproto.FAULT_NONE
            self.preview.pause()        # the live view lets go of the camera first: the recorder needs it to itself
            try:
                rec = Recorder(self.cfg, on_thermal=self.preview.put)
            except Exception as e:  # noqa: BLE001 - e.g. root dir unwritable
                print("cannot start session:", e, file=sys.stderr)
                self.fault = podproto.FAULT_OTHER
                self.preview.resume()
                return
            self.rec = rec
            self.thread = threading.Thread(target=self._run, args=(rec,), name="session", daemon=True)
            self.thread.start()

    def _run(self, rec):
        try:
            rec.run()
        except Exception as e:  # noqa: BLE001
            rec.stopped_because = f"crashed: {e}"
        self.preview.resume()
        why = rec.stopped_because or ""
        if why.startswith("rpicam"):
            self.fault = podproto.FAULT_CAMERA
        elif why.startswith("disk"):
            self.fault = podproto.FAULT_DISK
        elif why.startswith("crashed"):
            self.fault = podproto.FAULT_OTHER

    def stop(self, why="stop command"):
        with self.lock:
            if self.running():
                self.rec.stopped_because = self.rec.stopped_because or why
                self.rec.stop.set()

    def join(self, timeout=15):
        t = self.thread
        if t:
            t.join(timeout)

    def mark(self, arg):
        with self.lock:
            if self.running() and not self.rec.stop.is_set():
                self.rec.mark(f"pilot-{arg}")

    def set_wifi(self, on):
        if shutil.which("nmcli"):
            cmd = ["nmcli", "radio", "wifi", "on" if on else "off"]
        else:
            cmd = ["rfkill", "unblock" if on else "block", "wifi"]
        subprocess.run(cmd, check=False, capture_output=True, timeout=15)

    def command(self, op, arg):
        if op == podproto.CMD_START:
            self.start()
        elif op == podproto.CMD_STOP:
            self.stop()
        elif op == podproto.CMD_MARK:
            self.mark(arg)
        elif op == podproto.CMD_WIFI:
            threading.Thread(target=self.set_wifi, args=(bool(arg),), daemon=True).start()

    # -- status ---------------------------------------------------------------------------
    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def _clock_ok(self):
        t, ok = self._clock
        if time.monotonic() - t > 30:
            ok = bool(clock_state().get("ntp_synchronized"))
            self._clock = (time.monotonic(), ok)
        return ok

    @staticmethod
    def _wifi_on():
        try:
            with open("/sys/class/net/wlan0/operstate") as f:
                return f.read().strip() == "up"
        except OSError:
            return False

    def status(self):
        P = podproto
        st = P.Status()
        root = self.cfg["root"]
        try:
            st.free_mb = shutil.disk_usage(root if os.path.isdir(root) else "/").free // (1 << 20)
        except OSError:
            pass
        flags = 0
        if st.free_mb < self.cfg["min_free_mb"] * 2:
            flags |= P.FLAG_LOW_DISK
        if self._clock_ok():
            flags |= P.FLAG_CLOCK_OK
        if self._wifi_on():
            flags |= P.FLAG_WIFI_ON
        rec = self.rec
        if self.running() and rec is not None:
            st.state = P.STATE_STOPPING if rec.stop.is_set() else P.STATE_RECORDING
            ca, ta, cf, tf = rec.freshness()
            st.colour_count, st.thermal_count = rec.counts["colour"], rec.counts["thermal"]
            st.colour_age_s, st.thermal_age_ds = int(ca), int(ta * 10)
            st.session_s = int(time.monotonic() - rec.start_mono)
            if cf:
                flags |= P.FLAG_COLOUR_FRESH
            if tf:
                flags |= P.FLAG_THERMAL_FRESH
            g = rec.gps
            if g is not None:
                if g.tracker.sats is not None and g.last_line_mono and time.monotonic() - g.last_line_mono < gpslog.FIX_STALE_S:
                    st.sats = g.tracker.sats
                    if g.tracker.hdop is not None:
                        st.hdop_10 = int(round(g.tracker.hdop * 10))
                if g.has_fix():
                    flags |= P.FLAG_GPS_FIX
                if g.pps is not None and g.pps.alive():
                    flags |= P.FLAG_PPS
        else:
            st.state = P.STATE_FAULT if self.fault else P.STATE_IDLE
            if rec is not None:
                st.colour_count, st.thermal_count = rec.counts["colour"], rec.counts["thermal"]
        st.flags, st.fault = flags, self.fault
        return st


def serve(cfg):
    """Daemon mode: advertise over BLE, record on command (or at boot with autostart)."""
    import blelink

    pod = Pod(cfg)
    import podhttp
    try:
        podhttp.serve_in_thread(cfg["root"], lambda: os.path.basename(pod.rec.dir) if pod.running() else None, preview=pod.preview)
    except OSError as e:     # port taken: recording and the BLE link matter more than pulling files
        print("session server not started:", e, file=sys.stderr)
    if cfg["wifi_on_at_boot"]:
        pod.set_wifi(True)
    if cfg["autostart"]:
        pod.start()
    app = blelink.Link(pod)

    def quit_(*_):
        app.quit()
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, quit_)
    try:
        app.run()
    finally:
        pod.stop("signal")
        pod.join()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="/home/pi/podrec.toml")
    ap.add_argument("--duration", type=float, help="stop after this many seconds (tests)")
    ap.add_argument("--serve", action="store_true", help="run as the BLE-controlled daemon instead of one session")
    a = ap.parse_args()
    cfg = load_config(a.config)
    if a.serve:
        return serve(cfg)
    rec = Recorder(cfg, a.duration)
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: rec.stop.set())
    print("session:", rec.run())


if __name__ == "__main__":
    sys.exit(main())

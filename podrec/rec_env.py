#!/usr/bin/env python3
"""rec-env: BMP280/BME280 pressure, air temperature (and humidity on a BME280), plus the PowerBoost LBO line.

    <session>/env/NNN.mcap
      /env/baro   json, one message per sample, log_time = mono_ns at the trigger:
                  {done_ns, adc_p, adc_t[, adc_h], p_pa, t_c[, rh_pct]}
                  channel metadata: chip model and id, settings, calibration words (recompute from adc_* on the ground)
      /env/lbo    json {low: bool}, on change only (and once at start)
      /env/error  json {error}, whenever the sensor drops out; the recorder keeps retrying once a second

Run by the supervisor; also runs on its own for bench tests:

    python3 podrec/rec_env.py --session /tmp/s --duration 10

LBO: the PowerBoost's LBO is reportedly pulled up to the battery through 200 kΩ. Measure it before wiring it to a GPIO,
and if it rises above 3.3 V, remove that pull-up and use the Pi's own.
"""
import argparse
import os
import shutil
import subprocess
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bme280  # noqa: E402
import reclib  # noqa: E402

NAME = "env"
BARO_SCHEMA = {
    "type": "object",
    "properties": {
        "done_ns": {"type": "integer", "description": "mono_ns when the data registers were read"},
        "adc_p": {"type": "integer"}, "adc_t": {"type": "integer"}, "adc_h": {"type": "integer"},
        "p_pa": {"type": ["number", "null"]}, "t_c": {"type": ["number", "null"]}, "rh_pct": {"type": "number"},
    },
}


def read_gpio(pin):
    """True = high. Uses `pinctrl` (Pi OS Bookworm and later); None if it isn't there or the output is unexpected."""
    if not shutil.which("pinctrl"):
        return None
    out = subprocess.run(["pinctrl", "get", str(pin)], capture_output=True, text=True, check=False).stdout
    if "| hi" in out:
        return True
    if "| lo" in out:
        return False
    return None


def baro_channel(sensor):
    meta = dict(sensor.settings())
    meta.update({f"cal_{k}": v for k, v in sensor.calibration().items()})
    return reclib.Channel("/env/baro", "json", schema=BARO_SCHEMA, metadata=meta)


def record(session, open_sensor, stop, hz=25.0, lbo_read=None, segment_s=60.0, clock=reclib.mono_ns, retry_s=1.0):
    """The recorder loop, separated from main() so a test can drive it with a fake sensor and clock.

    open_sensor() returns a bme280.BMx280 (or raises). lbo_read() returns True/False/None (None = unknown)."""
    hb = reclib.Heartbeat(session, NAME, clock=clock)
    sensor, seg, last_lbo, next_lbo = None, None, None, 0
    channels = None
    try:
        for tick in reclib.ticks(1.0 / hz, stop, clock=clock):
            if sensor is None:
                try:
                    sensor = open_sensor()
                except OSError as e:
                    hb.beat(error=f"sensor: {e}", force=True)
                    if seg:
                        seg.write("/env/error", clock(), {"error": str(e)})
                    if stop.wait(retry_s):
                        break
                    continue
                if seg is None or channels[0].metadata != baro_channel(sensor).metadata:
                    if seg:
                        seg.close()                     # a different chip appeared: its constants need a new segment
                    channels = [baro_channel(sensor), reclib.Channel("/env/lbo", "json"),
                                reclib.Channel("/env/error", "json")]
                    seg = reclib.Segments(os.path.join(session, NAME), channels, segment_s=segment_s, clock=clock)
                hb.beat(error="", force=True, model=sensor.model)
            try:
                t0 = clock()
                m = sensor.measure()
                m["done_ns"] = clock()
            except OSError as e:
                seg.write("/env/error", clock(), {"error": str(e)})
                hb.beat(error=f"sensor: {e}", force=True)
                sensor.close()
                sensor = None
                continue
            seg.write("/env/baro", t0, m)
            hb.beat(t0, p_pa=m["p_pa"], t_c=m["t_c"])
            if lbo_read and tick >= next_lbo:           # 1 Hz is plenty for a low-battery line
                next_lbo = tick + 1_000_000_000
                lbo = lbo_read()
                if lbo is not None and lbo != last_lbo:
                    low = not lbo
                    seg.write("/env/lbo", clock(), {"low": low})
                    hb.beat(lbo_low=low)
                    last_lbo = lbo
    finally:
        if sensor:
            sensor.close()
        if seg:
            seg.close()
        hb.beat(force=True, stopped=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--session", required=True)
    ap.add_argument("--bus", type=int, default=1)
    ap.add_argument("--addr", type=lambda s: int(s, 0), default=0x76)
    ap.add_argument("--hz", type=float, default=25.0)
    ap.add_argument("--lbo-gpio", type=int, default=None, help="BCM pin of the PowerBoost LBO line")
    ap.add_argument("--duration", type=float, default=None, help="seconds, for bench runs")
    a = ap.parse_args(argv)

    stop = reclib.stop_on_signals()
    if a.duration:
        t = threading.Timer(a.duration, stop.set)
        t.daemon = True
        t.start()

    def open_sensor():
        dev = bme280.I2CDevice(a.bus, a.addr)
        try:
            return bme280.BMx280(dev)
        except BaseException:
            dev.close()
            raise

    lbo = (lambda: read_gpio(a.lbo_gpio)) if a.lbo_gpio is not None else None
    record(a.session, open_sensor, stop, hz=a.hz, lbo_read=lbo)


if __name__ == "__main__":
    main()

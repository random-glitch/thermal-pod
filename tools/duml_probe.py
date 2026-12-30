#!/usr/bin/env python3
"""Listen on a port (or replay a capture) and report whether it speaks DUML.

    duml_probe.py /dev/ttyACM0 --seconds 20 --save aircraft.bin
    duml_probe.py aircraft.bin                    # replay a saved capture

Prints a verdict first, then the per-(cmd set, cmd id) frame counts and a few
decoded flight-controller OSD samples. Read-only: it never writes to the port.
"""
import argparse
import collections
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from thermal_pod import duml  # noqa: E402


def chunks(path, baud, seconds):
    if os.path.isfile(path):
        with open(path, "rb") as f:
            while True:
                b = f.read(4096)
                if not b:
                    return
                yield b
    import serial

    end = time.monotonic() + seconds
    with serial.Serial(path, baud, timeout=0.2) as s:
        while time.monotonic() < end:
            b = s.read(4096)
            if b:
                yield b


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", help="serial device or capture file")
    ap.add_argument("--baud", type=int, default=115200, help="ignored for USB CDC, matters for real UARTs")
    ap.add_argument("--seconds", type=float, default=15)
    ap.add_argument("--save", help="write the raw bytes here for later analysis")
    ap.add_argument("--osd", type=int, default=5, help="how many decoded OSD samples to print")
    a = ap.parse_args()

    parser = duml.Parser()
    counts = collections.Counter()
    osd_samples = []
    raw_head = b""
    out = open(a.save, "wb") if a.save else None
    t0 = time.monotonic()
    try:
        for chunk in chunks(a.source, a.baud, a.seconds):
            if out:
                out.write(chunk)
            if len(raw_head) < 64:
                raw_head += chunk[: 64 - len(raw_head)]
            for f in parser.feed(chunk):
                counts[(f.cmd_set, f.cmd_id)] += 1
                if (f.cmd_set, f.cmd_id) == (duml.CMD_SET_FLYC, duml.CMD_OSD_GENERAL) and len(osd_samples) < a.osd:
                    o = duml.decode_osd_general(f.payload)
                    if o:
                        osd_samples.append(o)
    except KeyboardInterrupt:
        pass
    except OSError as e:  # includes serial.SerialException
        print(f"cannot read {a.source}: {e}", file=sys.stderr)
        return 1
    finally:
        if out:
            out.close()
    dt = max(time.monotonic() - t0, 1e-6)

    print(f"read {parser.bytes_in} bytes in {dt:.1f}s from {a.source}")
    if parser.bytes_in == 0:
        print("VERDICT: silence. Port opened but nothing was sent (wrong device, aircraft not in a mode that talks, or it needs a request first).")
        return 2
    print(f"frames ok={parser.frames_ok}  bad_header={parser.bad_header}  bad_crc16={parser.bad_crc16}  skipped_bytes={parser.skipped}")
    if parser.frames_ok == 0:
        print("VERDICT: bytes but no valid DUML frame. First bytes:", raw_head.hex(" "))
        print("         ASCII? another protocol? wrong baud? Save a capture with --save and look at it.")
        return 3
    print("VERDICT: valid DUML frames. Per command (set/id: count):")
    for (s, i), n in counts.most_common(25):
        tag = "  <- flyc OSD General" if (s, i) == (duml.CMD_SET_FLYC, duml.CMD_OSD_GENERAL) else ""
        print(f"  0x{s:02x}/0x{i:02x}: {n}{tag}")
    if not osd_samples:
        print("no OSD General (0x03/0x43) seen: the port talks DUML but telemetry may need a request.")
        return 4
    print("OSD samples (lat/lon decoded as radians):")
    for o in osd_samples:
        print(f"  lat={o.lat_deg:.6f} lon={o.lon_deg:.6f} h={o.rel_height_m:.1f}m yaw={o.yaw_deg:.1f} "
              f"sats={o.gps_sats} batt={o.batt_pct}% plausible={o.plausible()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

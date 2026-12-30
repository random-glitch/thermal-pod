#!/usr/bin/env python3
"""Send ONE read-only request on a DUML serial port and print every frame that comes back.

    duml_ask.py /dev/ttyACM1 --to 0x03 --set 0x00 --id 0x01

Use only for queries (version inquiry, state reads). It prints the frame it is about to send.
"""
import argparse, os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from thermal_pod import duml  # noqa: E402
import serial  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("port"); ap.add_argument("--to", type=lambda x: int(x, 0), required=True)
ap.add_argument("--set", type=lambda x: int(x, 0), required=True, dest="cset")
ap.add_argument("--id", type=lambda x: int(x, 0), required=True, dest="cid")
ap.add_argument("--src", type=lambda x: int(x, 0), default=0x0a)
ap.add_argument("--type", type=lambda x: int(x, 0), default=0x40)
ap.add_argument("--payload", default="")
ap.add_argument("--seconds", type=float, default=3)
a = ap.parse_args()

fr = duml.Frame(a.src, a.to, 0x1234, a.type, a.cset, a.cid, bytes.fromhex(a.payload))
wire = duml.encode(fr)
print("send:", wire.hex(" "))
p = duml.Parser()
with serial.Serial(a.port, 115200, timeout=0.2) as s:
    s.write(wire)
    end = time.monotonic() + a.seconds
    while time.monotonic() < end:
        for f in p.feed(s.read(4096)):
            if (f.cmd_set, f.cmd_id) == (0, 0x0e):
                continue
            print(f"recv snd={f.sender:#04x} rcv={f.receiver:#04x} seq={f.seq:#06x} type={f.cmd_type:#04x} "
                  f"{f.cmd_set:#04x}/{f.cmd_id:#04x} len={len(f.payload)}")
            print("     ", f.payload[:96].hex(" "), "|", bytes(c if 32 <= c < 127 else 46 for c in f.payload[:96]).decode())

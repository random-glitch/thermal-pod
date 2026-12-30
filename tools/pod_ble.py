#!/usr/bin/env python3
"""Watch (and optionally command) the pod over BLE. Needs bleak.

    pod_ble.py --seconds 30                        # scan, connect, print status lines
    pod_ble.py --cmd start --seconds 20            # send a command first
    pod_ble.py --cmd mark:1 --seconds 5
    pod_ble.py --address <POD_BLE_MAC> ...     # skip the scan

Exit code: 0 if the last status seen was healthy (recording, both cameras fresh), 1 if a status
arrived but was not, 2 if no status arrived (not found / no notifications).
"""
import argparse
import asyncio
import os
import sys
import time

from bleak import BleakClient, BleakScanner

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from thermal_pod import podproto as P  # noqa: E402


def parse_cmd(text):
    name, _, arg = text.partition(":")
    ops = {v: k for k, v in P.CMD_NAMES.items()}
    if name not in ops:
        raise SystemExit(f"unknown command {name!r}; one of {sorted(ops)} (optionally name:arg)")
    return P.pack_command(ops[name], int(arg or 0))


async def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--address")
    ap.add_argument("--seconds", type=float, default=15)
    ap.add_argument("--cmd", action="append", default=[], help="start | stop | mark[:n] | wifi:0/1 (repeatable)")
    a = ap.parse_args()
    cmds = [parse_cmd(c) for c in a.cmd]

    addr = a.address
    if not addr:
        print("scanning for the pod ...")
        dev = None
        seen = await BleakScanner.discover(timeout=15, return_adv=True)
        for d, adv in seen.values():
            if P.SERVICE_UUID in [u.lower() for u in (adv.service_uuids or [])] or adv.local_name == P.LOCAL_NAME:
                dev = d
        if dev is None:
            print("pod not found")
            return 2
        addr = dev.address
        print("found", addr, dev.name)

    last = []
    t0 = time.monotonic()

    def on_status(_, data):
        try:
            st = P.Status.unpack(bytes(data))
        except ValueError as e:
            print("bad status:", e)
            return
        last.append(st)
        print(f"{time.monotonic() - t0:6.1f}s  {st.describe()}")

    async with BleakClient(addr) as c:
        await c.start_notify(P.STATUS_UUID, on_status)
        for b in cmds:
            await c.write_gatt_char(P.COMMAND_UUID, b, response=True)
            print("sent", P.CMD_NAMES[b[0]], b[1])
        await asyncio.sleep(a.seconds)
        await c.stop_notify(P.STATUS_UUID)
    if not last:
        print("no status notifications received")
        return 2
    return 0 if last[-1].healthy() else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

"""Wire format of the pod's BLE link.

Shared by podrec (the Pi), tools/pod_ble.py (desk) and the Android app, so it is a fixed binary
layout, not JSON: the whole status fits one 20-byte notification, which works at the default
ATT MTU of 23 with no negotiation.

Service
    SERVICE_UUID   advertised by the pod (local name "tpod")
Characteristics
    STATUS_UUID    read + notify, 20 bytes, pushed about once a second
    COMMAND_UUID   write (with or without response), 2 bytes: opcode, argument

The status is built from what was actually written to disk, not from "the process is alive":
the *_fresh flags drop when the newest frame is older than the cadence allows, which is what
tells the pilot in the air that a camera has stopped.
"""
import struct
from dataclasses import dataclass

SERVICE_UUID = "6f4c1a00-3b7e-4d52-9c18-a0b57e21d400"
STATUS_UUID = "6f4c1a01-3b7e-4d52-9c18-a0b57e21d400"
COMMAND_UUID = "6f4c1a02-3b7e-4d52-9c18-a0b57e21d400"
LOCAL_NAME = "tpod"

VERSION = 1

STATE_IDLE, STATE_RECORDING, STATE_STOPPING, STATE_FAULT = range(4)
STATE_NAMES = ("idle", "recording", "stopping", "fault")

FLAG_COLOUR_FRESH = 1 << 0
FLAG_THERMAL_FRESH = 1 << 1
FLAG_GPS_FIX = 1 << 2
FLAG_CLOCK_OK = 1 << 3      # NTP-synchronised or GPS-set
FLAG_LOW_DISK = 1 << 4
FLAG_WIFI_ON = 1 << 5
FLAG_PPS = 1 << 6           # GPS pulse-per-second edges are arriving

FAULT_NONE, FAULT_CAMERA, FAULT_DISK, FAULT_THERMAL = 0, 1, 2, 3
FAULT_OTHER = 255

CMD_START, CMD_STOP, CMD_MARK, CMD_WIFI = 1, 2, 3, 4
CMD_NAMES = {CMD_START: "start", CMD_STOP: "stop", CMD_MARK: "mark", CMD_WIFI: "wifi"}

NO_VALUE = 255          # age with no frame ever / GPS fields with no GPS

_FMT = "<BBBBIIBBHBBH"
SIZE = struct.calcsize(_FMT)    # 20


def _u8(v):
    return max(0, min(254, int(v)))


@dataclass
class Status:
    state: int = STATE_IDLE
    flags: int = 0
    fault: int = FAULT_NONE
    colour_count: int = 0
    thermal_count: int = 0
    colour_age_s: int = NO_VALUE      # seconds since the newest colour frame (or since start if none yet)
    thermal_age_ds: int = NO_VALUE    # tenths of a second, same rule
    free_mb: int = 0
    sats: int = NO_VALUE
    hdop_10: int = NO_VALUE           # HDOP x 10
    session_s: int = 0

    def pack(self):
        return struct.pack(
            _FMT, VERSION, self.state, self.flags, self.fault,
            self.colour_count & 0xFFFFFFFF, self.thermal_count & 0xFFFFFFFF,
            _u8(self.colour_age_s) if self.colour_age_s != NO_VALUE else NO_VALUE,
            _u8(self.thermal_age_ds) if self.thermal_age_ds != NO_VALUE else NO_VALUE,
            max(0, min(0xFFFF, int(self.free_mb))),
            _u8(self.sats) if self.sats != NO_VALUE else NO_VALUE,
            _u8(self.hdop_10) if self.hdop_10 != NO_VALUE else NO_VALUE,
            max(0, min(0xFFFF, int(self.session_s))),
        )

    @classmethod
    def unpack(cls, b):
        if len(b) != SIZE:
            raise ValueError(f"status is {SIZE} bytes, got {len(b)}")
        ver, state, flags, fault, cc, tc, ca, ta, free, sats, hdop, sess = struct.unpack(_FMT, bytes(b))
        if ver != VERSION:
            raise ValueError(f"status version {ver}, this code reads {VERSION}")
        return cls(state, flags, fault, cc, tc, ca, ta, free, sats, hdop, sess)

    @property
    def state_name(self):
        return STATE_NAMES[self.state] if self.state < len(STATE_NAMES) else f"?{self.state}"

    def healthy(self):
        """Recording, and both cameras produced a frame recently."""
        want = FLAG_COLOUR_FRESH | FLAG_THERMAL_FRESH
        return self.state == STATE_RECORDING and self.flags & want == want and self.fault == FAULT_NONE

    def describe(self):
        f = self.flags
        gps = f"{self.sats} sats" if self.sats != NO_VALUE else "no gps"
        if f & FLAG_PPS:
            gps += " pps"
        if f & FLAG_GPS_FIX and self.hdop_10 != NO_VALUE:
            gps += f" hdop {self.hdop_10 / 10:.1f}"
        ca = "-" if self.colour_age_s == NO_VALUE else f"{self.colour_age_s}s"
        ta = "-" if self.thermal_age_ds == NO_VALUE else f"{self.thermal_age_ds / 10:.1f}s"
        rec = self.state in (STATE_RECORDING, STATE_STOPPING)
        stale_c = ' STALE' if rec and not f & FLAG_COLOUR_FRESH else ''
        stale_t = ' STALE' if rec and not f & FLAG_THERMAL_FRESH else ''
        return (f"{self.state_name:<9} colour {self.colour_count:>5} (last {ca:>4}{stale_c})  "
                f"thermal {self.thermal_count:>6} (last {ta:>5}{stale_t})  "
                f"free {self.free_mb} MB{' LOW' if f & FLAG_LOW_DISK else ''}  {gps}  "
                f"clock {'ok' if f & FLAG_CLOCK_OK else 'UNSYNCED'}  wifi {'on' if f & FLAG_WIFI_ON else 'off'}  "
                f"t={self.session_s}s" + (f"  FAULT {self.fault}" if self.fault else ""))


def pack_command(op, arg=0):
    return bytes([op & 0xFF, arg & 0xFF])


def parse_command(b):
    """-> (opcode, arg). Raises ValueError for anything that is not a known command."""
    b = bytes(b)
    if len(b) == 1:
        b += b"\0"
    if len(b) != 2:
        raise ValueError(f"command is 2 bytes, got {len(b)}")
    if b[0] not in CMD_NAMES:
        raise ValueError(f"unknown command 0x{b[0]:02x}")
    return b[0], b[1]

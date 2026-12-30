"""DJI DUML v1 framing, as used between the modules of a Phantom 4.

Layout and checksums are taken from o-gs/dji-firmware-tools (comm_mkdupc.py,
comm_dat2pcap.py, comm_dissector/wireshark/dji-dumlv1-flyc.lua):

    0      0x55 start of frame
    1..2   u16 LE: low 10 bits = whole packet length, high 6 bits = version
    3      CRC8 of bytes 0..2 (seed 0x77)
    4      sender, 5 receiver, 6..7 sequence (u16 LE)
    8      cmd type / ack / encryption flags
    9      cmd set, 10 cmd id
    11..   payload
    last 2 CRC16 of everything before it (seed 0x3692), LE

Nothing here has been checked against a live aircraft yet; see README.
"""
from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from typing import Iterator, Optional

SOF = 0x55
HEADER_LEN = 11
CRC8_SEED = 0x77
CRC16_SEED = 0x3692


def _crc8_table() -> list[int]:
    # reflected poly 0x31 (0x8C): matches the 256-entry table in comm_dat2pcap.py
    table = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = (c >> 1) ^ 0x8C if c & 1 else c >> 1
        table.append(c)
    return table


def _crc16_table() -> list[int]:
    # reflected CCITT poly 0x8408 (CRC-16/X.25 table)
    table = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = (c >> 1) ^ 0x8408 if c & 1 else c >> 1
        table.append(c)
    return table


_CRC8 = _crc8_table()
_CRC16 = _crc16_table()


def crc8(data: bytes, seed: int = CRC8_SEED) -> int:
    c = seed
    for b in data:
        c = _CRC8[(b ^ c) & 0xFF]
    return c


def crc16(data: bytes, seed: int = CRC16_SEED) -> int:
    v = seed
    for b in data:
        v = (v >> 8) ^ _CRC16[(b ^ v) & 0xFF]
    return v


@dataclass(frozen=True)
class Frame:
    sender: int
    receiver: int
    seq: int
    cmd_type: int
    cmd_set: int
    cmd_id: int
    payload: bytes
    version: int = 1


def encode(frame: Frame) -> bytes:
    """Build a wire frame. Used by tests and by anything that needs to talk back."""
    total = HEADER_LEN + len(frame.payload) + 2
    if total > 1023:
        raise ValueError("frame too long for the 10-bit length field")
    head = bytes([SOF]) + struct.pack("<H", (frame.version << 10) | total)
    head += bytes([crc8(head)])
    head += bytes([frame.sender, frame.receiver])
    head += struct.pack("<H", frame.seq)
    head += bytes([frame.cmd_type, frame.cmd_set, frame.cmd_id])
    body = head + frame.payload
    return body + struct.pack("<H", crc16(body))


class Parser:
    """Incremental stream parser that resyncs on 0x55 after garbage.

    `feed()` yields every frame whose CRC8 and CRC16 both verify. Counters
    record how much of the stream was not a valid frame, which is the thing
    to look at first when poking an unknown port.
    """

    def __init__(self) -> None:
        self._buf = bytearray()
        self.bytes_in = 0
        self.frames_ok = 0
        self.bad_header = 0   # 0x55 seen but CRC8/length did not check out
        self.bad_crc16 = 0    # header fine, whole-packet CRC failed
        self.skipped = 0      # bytes discarded while hunting for a frame start

    def feed(self, data: bytes) -> Iterator[Frame]:
        self._buf += data
        self.bytes_in += len(data)
        buf = self._buf
        while True:
            i = buf.find(SOF)
            if i < 0:
                self.skipped += len(buf)
                buf.clear()
                return
            if i:
                self.skipped += i
                del buf[:i]
            if len(buf) < 4:
                return
            ver_len = buf[1] | (buf[2] << 8)
            total = ver_len & 1023
            if total < HEADER_LEN + 2 or crc8(bytes(buf[:3])) != buf[3]:
                self.bad_header += 1
                del buf[:1]
                continue
            if len(buf) < total:
                return
            if crc16(bytes(buf[: total - 2])) != struct.unpack_from("<H", buf, total - 2)[0]:
                self.bad_crc16 += 1
                del buf[:1]
                continue
            f = Frame(
                sender=buf[4],
                receiver=buf[5],
                seq=buf[6] | (buf[7] << 8),
                cmd_type=buf[8],
                cmd_set=buf[9],
                cmd_id=buf[10],
                payload=bytes(buf[HEADER_LEN : total - 2]),
                version=ver_len >> 10,
            )
            del buf[:total]
            self.frames_ok += 1
            yield f


# --- Flight controller: OSD General Data (cmd set 0x03, cmd id 0x43) ---------

CMD_SET_FLYC = 0x03
CMD_OSD_GENERAL = 0x43

_OSD_PREFIX = struct.Struct("<ddhhhhhhh")  # lon, lat, height, vg x/y/z, pitch, roll, yaw
_OSD_GPS_NUMS_AT = 36   # offsets follow the order in dji-dumlv1-flyc.lua
_OSD_BATT_REMAIN_AT = 40


@dataclass(frozen=True)
class Osd:
    lon_deg: float
    lat_deg: float
    rel_height_m: float
    vg_mps: tuple[float, float, float]
    pitch_deg: float
    roll_deg: float
    yaw_deg: float
    gps_sats: Optional[int]
    batt_pct: Optional[int]

    def plausible(self) -> bool:
        """Cheap sanity check, because the units are inferred from the dissector.

        Lat/lon are decoded as radians. If this is False on a real capture,
        the unit or the offset assumption is wrong, not the aircraft.
        """
        return (
            -90 <= self.lat_deg <= 90
            and -180 <= self.lon_deg <= 180
            and -50 <= self.rel_height_m <= 600
            and all(abs(v) < 40 for v in self.vg_mps)
        )


def decode_osd_general(payload: bytes) -> Optional[Osd]:
    if len(payload) < _OSD_PREFIX.size:
        return None
    lon, lat, h, vx, vy, vz, pitch, roll, yaw = _OSD_PREFIX.unpack_from(payload)
    if not (math.isfinite(lon) and math.isfinite(lat)):
        return None
    sats = payload[_OSD_GPS_NUMS_AT] if len(payload) > _OSD_GPS_NUMS_AT else None
    batt = payload[_OSD_BATT_REMAIN_AT] if len(payload) > _OSD_BATT_REMAIN_AT else None
    return Osd(
        lon_deg=math.degrees(lon),
        lat_deg=math.degrees(lat),
        rel_height_m=h / 10.0,
        vg_mps=(vx / 10.0, vy / 10.0, vz / 10.0),
        pitch_deg=pitch / 10.0,
        roll_deg=roll / 10.0,
        yaw_deg=yaw / 10.0,
        gps_sats=sats,
        batt_pct=batt,
    )

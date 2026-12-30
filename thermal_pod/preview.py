"""A viewable picture of one raw thermal frame, for the live view. Standard library only: it runs on the Pi Zero W.

The frame is uint16 little-endian in hundredths of a kelvin, which is what podrec's FakeThermal produces. The InfiRay
P2 Pro's real raw scale is NOT confirmed yet (RAW_PER_KELVIN is the one number to fix when it arrives), so the
temperatures shown are only as good as that constant.
"""
import struct
import zlib
from array import array

RAW_PER_KELVIN = 100.0
MIN_SPAN_K = 4.0          # never stretch a flat scene: sensor noise would look like detail


def _ironbow():
    """256 RGB entries, black -> purple -> red -> orange -> yellow -> white."""
    stops = [(0, (0, 0, 0)), (60, (50, 0, 120)), (120, (200, 20, 60)), (180, (250, 130, 0)), (230, (255, 230, 60)), (255, (255, 255, 255))]
    out = bytearray()
    for i in range(256):
        for (a, ca), (b, cb) in zip(stops, stops[1:]):
            if a <= i <= b:
                f = (i - a) / (b - a)
                out += bytes(round(ca[k] + (cb[k] - ca[k]) * f) for k in range(3))
                break
    return bytes(out)


PALETTE = _ironbow()


def _chunk(tag, data):
    c = tag + data
    return struct.pack(">I", len(data)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)


def png(w, h, index, palette=PALETTE):
    """8-bit indexed PNG of w*h palette indices."""
    rows = b"".join(b"\x00" + bytes(index[y * w:(y + 1) * w]) for y in range(h))
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 3, 0, 0, 0))
            + _chunk(b"PLTE", palette) + _chunk(b"IDAT", zlib.compress(rows, 1)) + _chunk(b"IEND", b""))


def render(w, h, raw, raw_per_kelvin=RAW_PER_KELVIN):
    """-> (png_bytes, stats). stats: min_c, max_c, centre_c, hot_x, hot_y (pixel of the hottest point), lo_c/hi_c (the colour scale)."""
    if len(raw) != w * h * 2:
        raise ValueError(f"frame is {len(raw)} bytes, expected {w * h * 2} for {w}x{h}")
    px = array("H")
    px.frombytes(raw)
    if px.itemsize != 2:
        raise RuntimeError("array('H') is not 16 bit here")
    lo, hi = min(px), max(px)
    span = max(hi - lo, int(MIN_SPAN_K * raw_per_kelvin))
    index = bytes((v - lo) * 255 // span for v in px)
    hot = px.index(hi)

    def c(v):
        return round(v / raw_per_kelvin - 273.15, 1)
    stats = {"min_c": c(lo), "max_c": c(hi), "centre_c": c(px[(h // 2) * w + w // 2]), "hot_x": hot % w, "hot_y": hot // w,
             "lo_c": c(lo), "hi_c": c(lo + span), "w": w, "h": h}
    return png(w, h, index), stats

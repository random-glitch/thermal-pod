import struct
import unittest
import zlib
from array import array

from thermal_pod import preview


def frame(w, h, base, spots=()):
    a = array("H", [base]) * (w * h)
    for x, y, v in spots:
        a[y * w + x] = v
    return a.tobytes()


def decode_indices(data, w, h):
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat = 8, b""
    while pos < len(data):
        n, tag = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        assert struct.unpack(">I", data[pos + 8 + n:pos + 12 + n])[0] == zlib.crc32(tag + body) & 0xFFFFFFFF
        if tag == b"IDAT":
            idat += body
        pos += 12 + n
    raw = zlib.decompress(idat)
    return [raw[y * (w + 1) + 1:(y + 1) * (w + 1)] for y in range(h)]


class Preview(unittest.TestCase):
    def test_hot_spot_is_found_and_scaled_to_the_top_of_the_palette(self):
        w, h = 16, 8
        png, st = preview.render(w, h, frame(w, h, 27315 + 2000, [(5, 3, 27315 + 5000)]))
        self.assertEqual((st["hot_x"], st["hot_y"]), (5, 3))
        self.assertEqual((st["min_c"], st["max_c"]), (20.0, 50.0))
        rows = decode_indices(png, w, h)
        self.assertEqual(rows[3][5], 255)
        self.assertEqual(rows[0][0], 0)

    def test_a_flat_scene_is_not_stretched(self):
        w, h = 8, 8
        png, st = preview.render(w, h, frame(w, h, 27315 + 2000, [(1, 1, 27315 + 2010)]))      # 0.1 K of noise
        self.assertLess(max(max(r) for r in decode_indices(png, w, h)), 10)
        self.assertEqual(st["hi_c"] - st["lo_c"], preview.MIN_SPAN_K)

    def test_centre_temperature(self):
        w, h = 16, 8
        _, st = preview.render(w, h, frame(w, h, 27315 + 3000, [(8, 4, 27315 + 4500)]))
        self.assertEqual(st["centre_c"], 45.0)

    def test_wrong_size_is_refused(self):
        with self.assertRaises(ValueError):
            preview.render(16, 8, b"\x00" * 10)


if __name__ == "__main__":
    unittest.main()

import math
import struct
import unittest

from thermal_pod import duml


def osd_payload(lat_deg, lon_deg, h_dm, sats=12, batt=80):
    p = struct.pack(
        "<ddhhhhhhh",
        math.radians(lon_deg), math.radians(lat_deg), h_dm, 10, -20, 5, 15, -7, 1800,
    )
    p = p.ljust(41, b"\0")
    p = bytearray(p)
    p[36] = sats
    p[40] = batt
    return bytes(p)


class Tables(unittest.TestCase):
    def test_crc_tables_match_dji_source(self):
        # first entries of arr_2A103 and crc[] from comm_dat2pcap.py
        self.assertEqual(duml._CRC8[:4], [0x00, 0x5E, 0xBC, 0xE2])
        self.assertEqual(duml._CRC8[15], 0x41)
        self.assertEqual(duml._CRC8[255], 0x35)
        self.assertEqual(duml._CRC16[:4], [0x0000, 0x1189, 0x2312, 0x329B])
        self.assertEqual(duml._CRC16[8], 0x8C48)


class Framing(unittest.TestCase):
    def frame(self, **kw):
        base = dict(sender=0x03, receiver=0x09, seq=7, cmd_type=0x00,
                    cmd_set=0x03, cmd_id=0x43, payload=b"\x01\x02\x03")
        base.update(kw)
        return duml.Frame(**base)

    def test_round_trip(self):
        f = self.frame()
        out = list(duml.Parser().feed(duml.encode(f)))
        self.assertEqual(out, [f])

    def test_split_across_reads_and_garbage_between(self):
        a, b = self.frame(seq=1), self.frame(seq=2, payload=b"")
        wire = b"\xff\x55\x00" + duml.encode(a) + b"\x12\x34" + duml.encode(b)
        p = duml.Parser()
        got = []
        for i in range(0, len(wire), 3):
            got += list(p.feed(wire[i : i + 3]))
        self.assertEqual(got, [a, b])
        self.assertGreater(p.skipped, 0)

    def test_corrupt_payload_is_dropped_and_next_frame_survives(self):
        a, b = self.frame(seq=1), self.frame(seq=2)
        bad = bytearray(duml.encode(a))
        bad[12] ^= 0xFF
        p = duml.Parser()
        got = list(p.feed(bytes(bad) + duml.encode(b)))
        self.assertEqual([f.seq for f in got], [2])
        self.assertEqual(p.bad_crc16, 1)

    def test_corrupt_header_counted(self):
        bad = bytearray(duml.encode(self.frame()))
        bad[1] ^= 0x04
        p = duml.Parser()
        self.assertEqual(list(p.feed(bytes(bad))), [])
        self.assertGreaterEqual(p.bad_header, 1)


class Osd(unittest.TestCase):
    def test_decode(self):
        o = duml.decode_osd_general(osd_payload(10.28, 20.13, 203))
        self.assertAlmostEqual(o.lat_deg, 10.28, places=6)
        self.assertAlmostEqual(o.lon_deg, 20.13, places=6)
        self.assertAlmostEqual(o.rel_height_m, 20.3)
        self.assertEqual(o.vg_mps, (1.0, -2.0, 0.5))
        self.assertAlmostEqual(o.yaw_deg, 180.0)
        self.assertEqual((o.gps_sats, o.batt_pct), (12, 80))
        self.assertTrue(o.plausible())

    def test_wrong_units_are_flagged_implausible(self):
        # degrees stored where radians are expected -> lat of thousands of degrees
        p = struct.pack("<ddhhhhhhh", 20.13, 10.28, 100, 0, 0, 0, 0, 0, 0)
        self.assertFalse(duml.decode_osd_general(p).plausible())

    def test_short_payload(self):
        self.assertIsNone(duml.decode_osd_general(b"\0" * 10))


if __name__ == "__main__":
    unittest.main()

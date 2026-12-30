import datetime
import unittest

from thermal_pod import nmea

# the textbook examples; their checksums are 47 and 6A
GGA = "$GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,*47"
RMC = "$GPRMC,123519,A,4807.038,N,01131.000,E,022.4,084.4,230394,003.1,W*6A"
RMC_2026 = nmea.with_checksum("GPRMC,123519,A,4807.038,N,01131.000,E,022.4,084.4,261026,003.1,W")


class Nmea(unittest.TestCase):
    def test_checksums_match_the_textbook_values(self):
        self.assertEqual(nmea.checksum(GGA[1:GGA.index("*")]), "47")
        self.assertEqual(nmea.checksum(RMC[1:RMC.index("*")]), "6A")
        self.assertIsNotNone(nmea.split(GGA))
        self.assertIsNone(nmea.split(GGA.replace("545.4", "545.5")))     # one digit flipped
        self.assertIsNone(nmea.split("garbage"))
        self.assertIsNone(nmea.split("$GPGGA,1,2,3"))                    # no checksum

    def test_gga_and_rmc_fold_into_one_state(self):
        t = nmea.Tracker()
        self.assertEqual(t.feed(GGA), "GGA")
        self.assertEqual(t.feed(RMC), "RMC")
        self.assertEqual(t.feed(RMC_2026), "RMC")
        self.assertTrue(t.has_fix)
        self.assertAlmostEqual(t.lat, 48 + 7.038 / 60, places=6)
        self.assertAlmostEqual(t.lon, 11 + 31.0 / 60, places=6)
        self.assertEqual((t.sats, t.hdop, t.alt_m), (8, 0.9, 545.4))
        self.assertAlmostEqual(t.speed_mps, 22.4 * 0.514444, places=3)
        self.assertEqual(t.course_deg, 84.4)
        self.assertEqual(t.time_utc, datetime.datetime(2026, 10, 26, 12, 35, 19, tzinfo=datetime.timezone.utc))

    def test_southern_and_western_hemispheres_are_negative(self):
        t = nmea.Tracker()
        t.feed(nmea.with_checksum("GNGGA,000001.00,3517.0000,S,14907.8000,E,1,12,0.7,580.0,M,0,M,,"))
        self.assertAlmostEqual(t.lat, -(35 + 17 / 60), places=6)
        self.assertGreater(t.lon, 0)
        t.feed(nmea.with_checksum("GNGGA,000002.00,3517.0000,S,07907.8000,W,1,12,0.7,580.0,M,0,M,,"))
        self.assertLess(t.lon, 0)

    def test_no_fix_keeps_has_fix_false_and_does_not_invent_a_position(self):
        t = nmea.Tracker()
        t.feed(nmea.with_checksum("GNGGA,000001.00,,,,,0,00,99.99,,,,,,"))
        t.feed(nmea.with_checksum("GNRMC,000001.00,V,,,,,,,261026,,,N"))
        self.assertFalse(t.has_fix)
        self.assertIsNone(t.lat)
        self.assertEqual(t.sats, 0)
        self.assertIsNone(t.time_utc)

    def test_other_sentences_and_bad_lines_are_ignored(self):
        t = nmea.Tracker()
        self.assertIsNone(t.feed(nmea.with_checksum("GPGSV,3,1,12,01,40,083,46")))
        self.assertIsNone(t.feed("$GPGGA,bad"))
        self.assertIsNone(t.feed(""))


if __name__ == "__main__":
    unittest.main()

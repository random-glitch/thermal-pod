import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from thermal_pod import osm  # noqa: E402


class Cache(unittest.TestCase):
    def test_second_call_is_served_from_disk(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(osm, "_fetch", return_value={"elements": [1]}) as f:
            self.assertEqual(osm.fetch("q", cache_dir=d), {"elements": [1]})
            self.assertEqual(osm.fetch("q", cache_dir=d), {"elements": [1]})
            self.assertEqual(f.call_count, 1)
            osm.fetch("other", cache_dir=d)
            self.assertEqual(f.call_count, 2)

    def test_an_expired_entry_is_refetched(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(osm, "_fetch", return_value={"elements": []}) as f:
            osm.fetch("q", cache_dir=d)
            for n in os.listdir(d):
                os.utime(os.path.join(d, n), (0, 0))
            osm.fetch("q", cache_dir=d)
            self.assertEqual(f.call_count, 2)

    def test_a_failed_lookup_is_not_cached(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(osm, "_fetch", side_effect=RuntimeError("down")):
            with self.assertRaises(RuntimeError):
                osm.fetch("q", cache_dir=d)
            self.assertEqual(os.listdir(d), [])

    def test_an_expired_entry_is_used_when_every_server_is_down(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(osm, "_fetch", return_value={"elements": [7]}):
                osm.fetch("q", cache_dir=d)
            for n in os.listdir(d):
                os.utime(os.path.join(d, n), (0, 0))
            with mock.patch.object(osm, "_fetch", side_effect=RuntimeError("down")):
                self.assertEqual(osm.fetch("q", cache_dir=d), {"elements": [7]})


if __name__ == "__main__":
    unittest.main()

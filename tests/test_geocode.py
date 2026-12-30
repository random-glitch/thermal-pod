import unittest

from thermal_pod import geocode

ROW = {"display_name": "Example Street, Testville, 2000, Exampleland", "lat": "10.123", "lon": "20.456", "class": "highway"}


class Geocode(unittest.TestCase):
    def test_house_number_falls_back_to_the_street_and_says_so(self):
        asked = []

        def fake(q):
            asked.append(q)
            return [ROW] if q == "Example Street, Testville" else []
        out = geocode.search("10 Example Street, Testville", fake)
        self.assertEqual(asked, ["10 Example Street, Testville", "Example Street, Testville"])
        self.assertEqual(out["results"], [{"name": ROW["display_name"], "lat": 10.123, "lon": 20.456, "exact": False}])

    def test_street_hit_for_a_numbered_query_is_not_exact(self):
        self.assertFalse(geocode.search("10 Example Street", lambda q: [ROW])["results"][0]["exact"])

    def test_a_house_hit_is_exact(self):
        house = dict(ROW, **{"class": "building"})
        self.assertTrue(geocode.search("11 Somewhere St", lambda q: [house])["results"][0]["exact"])

    def test_nothing_found_is_an_empty_list(self):
        self.assertEqual(geocode.search("12 Nowhere Rd", lambda q: []), {"results": []})

    def test_blank_query_is_refused(self):
        with self.assertRaises(ValueError):
            geocode.search("   ", lambda q: [])


if __name__ == "__main__":
    unittest.main()

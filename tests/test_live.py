import json
import os
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "podrec"))
import podhttp  # noqa: E402
import podrec  # noqa: E402

CFG = {"thermal_source": "fake"}


class CountingSource(podrec.FakeThermal):
    opened = 0
    closed = 0

    def __init__(self):
        super().__init__()
        CountingSource.opened += 1

    def close(self):
        CountingSource.closed += 1


class Live(unittest.TestCase):
    def setUp(self):
        CountingSource.opened = CountingSource.closed = 0
        self.real = podrec.make_thermal
        podrec.make_thermal = lambda name: CountingSource()
        self.preview = podrec.Preview(CFG)
        self.srv = podhttp.serve_in_thread("/nonexistent", port=0, preview=self.preview)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        podrec.make_thermal = self.real
        self.preview.pause()
        self.srv.shutdown()

    def get(self, path):
        try:
            return urllib.request.urlopen(self.base + path, timeout=5)
        except urllib.error.HTTPError as e:
            return e

    def wait_frame(self):
        for _ in range(40):
            r = self.get("/live")
            if r.status == 200:
                return json.load(r)
            time.sleep(0.1)
        self.fail("no frame")

    def test_first_request_wakes_the_camera_and_then_serves_a_png_with_numbers(self):
        st = self.wait_frame()
        self.assertEqual(st["source"], "idle")
        self.assertEqual((st["w"], st["h"]), (256, 192))
        r = self.get("/live.png")
        self.assertEqual(r.headers["Content-Type"], "image/png")
        self.assertEqual(r.read()[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(float(r.headers["X-Max-C"]), 50.0)
        self.assertEqual(CountingSource.opened, 1)

    def test_no_frame_yet_is_503_not_a_broken_image(self):
        self.preview.pause()
        r = self.get("/live.png")
        self.assertEqual(r.status, 503)
        self.assertIn("no frame yet", json.load(r)["error"])

    def test_pause_releases_the_camera_and_stops_the_idle_grab(self):
        self.get("/live")
        self.wait_frame()
        self.preview.pause()
        self.assertEqual(CountingSource.closed, 1)
        n = self.preview.n
        time.sleep(0.8)
        self.assertEqual(self.preview.n, n)                     # nothing grabs while a session owns the camera
        self.get("/live")
        time.sleep(0.5)
        self.assertEqual(CountingSource.opened, 1)              # and a request does not reopen it

    def test_recorder_frames_are_labelled_as_recording(self):
        self.preview.pause()                                    # a session is running: the idle grabber stays off the camera
        self.preview.put(256, 192, podrec.FakeThermal().grab()[2])
        self.assertEqual(json.load(self.get("/live"))["source"], "recording")

    def test_idle_grabber_stops_when_nobody_asks(self):
        self.preview.WANT_S = 0.3
        self.get("/live")
        self.wait_frame()
        time.sleep(1.0)
        self.assertEqual(CountingSource.closed, 1)
        self.assertFalse(self.preview.thread.is_alive())

    def test_no_preview_means_404(self):
        srv = podhttp.serve_in_thread("/nonexistent", port=0)
        try:
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/live", timeout=5)
            self.assertEqual(cm.exception.code, 404)
        finally:
            srv.shutdown()


if __name__ == "__main__":
    unittest.main()

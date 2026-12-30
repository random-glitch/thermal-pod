import json
import os
import pathlib
import sys
import tempfile
import unittest
import urllib.error
import urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "podrec"))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import podhttp  # noqa: E402
import ingest  # noqa: E402
from thermal_pod import ingestjob  # noqa: E402
import time  # noqa: E402

DONE, LIVE = "20261026T030222Z", "20261026T040000Z"


def make_session(root, name, ended, files):
    d = os.path.join(root, name)
    for rel, data in files.items():
        os.makedirs(os.path.dirname(os.path.join(d, rel)), exist_ok=True)
        with open(os.path.join(d, rel), "wb") as f:
            f.write(data)
    with open(os.path.join(d, "session.json"), "w") as f:
        json.dump({"ended_utc": ended}, f)


class Ingest(unittest.TestCase):
    def setUp(self):
        self.pod, self.out = tempfile.TemporaryDirectory(), tempfile.TemporaryDirectory()
        make_session(self.pod.name, DONE, "2026-10-26T03:03:00+00:00",
                     {"frames.csv": b"kind,index\n" * 50, "colour/c_000001.jpg": bytes(range(256)) * 300})
        make_session(self.pod.name, LIVE, None, {"frames.csv": b"kind\n"})
        self.srv = podhttp.serve_in_thread(self.pod.name, lambda: LIVE, port=0)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.pod.cleanup()
        self.out.cleanup()

    def test_lists_sessions_and_marks_the_live_one(self):
        s = ingest.get_json(self.base, "/sessions")
        self.assertEqual([(x["name"], x["active"]) for x in s], [(DONE, False), (LIVE, True)])
        self.assertEqual(s[0]["files"], 3)

    def test_pulls_every_file_byte_for_byte_and_a_second_pull_fetches_nothing(self):
        self.assertEqual(ingest.pull_session(self.base, DONE, self.out.name), (3, 0))
        for rel in ("frames.csv", "colour/c_000001.jpg", "session.json"):
            a, b = (pathlib.Path(r, DONE, rel).read_bytes() for r in (self.pod.name, self.out.name))
            self.assertEqual(a, b)
        self.assertEqual(ingest.pull_session(self.base, DONE, self.out.name), (0, 3))

    def test_a_partial_file_resumes_and_only_the_rest_is_sent(self):
        rel, data = "colour/c_000001.jpg", bytes(range(256)) * 300
        dest = os.path.join(self.out.name, DONE, rel)
        os.makedirs(os.path.dirname(dest))
        with open(dest + ".part", "wb") as f:
            f.write(data[:1000])
        self.assertEqual(ingest.fetch_file(self.base, DONE, rel, dest, len(data)), len(data) - 1000)
        self.assertEqual(pathlib.Path(dest).read_bytes(), data)

    def test_a_short_download_is_an_error_not_a_file(self):
        dest = os.path.join(self.out.name, "x.bin")
        with self.assertRaises(IOError):
            ingest.fetch_file(self.base, DONE, "frames.csv", dest, 10_000)      # manifest claims more than the pod has
        self.assertFalse(os.path.exists(dest))

    def test_main_skips_the_live_session(self):
        self.assertEqual(ingest.main([self.base[7:], self.out.name]), 0)
        self.assertTrue(os.path.isdir(os.path.join(self.out.name, DONE)))
        self.assertFalse(os.path.exists(os.path.join(self.out.name, LIVE)))

    def test_cannot_read_outside_the_session_root(self):
        pathlib.Path(self.pod.name, "secret.txt").write_text("x")
        for path in (f"/sessions/{DONE}/../secret.txt", f"/sessions/..%2Fsecret.txt/x", f"/sessions/{DONE}/%2e%2e/secret.txt"):
            with self.assertRaises(urllib.error.HTTPError) as c:
                urllib.request.urlopen(self.base + path)
            self.assertEqual(c.exception.code, 404, path)
        self.assertIsNone(podhttp.resolve(self.pod.name, DONE, "../secret.txt"))

    def test_unreachable_pod_says_so(self):
        self.assertEqual(ingest.main(["127.0.0.1:1", self.out.name]), 2)


    def _wait(self, job):
        for _ in range(100):
            if not job.snapshot()["running"]:
                return job.snapshot()
            time.sleep(0.05)
        self.fail("job did not finish")

    def test_job_pulls_finished_sessions_marks_them_and_does_not_repeat(self):
        job = ingestjob.Job(self.out.name)
        pod = self.base[7:]
        self.assertTrue(job.start(pod))
        st = self._wait(job)
        self.assertEqual((st["done"], st["error"]), ([DONE], None))
        self.assertTrue(ingestjob.is_pulled(self.out.name, DONE))
        self.assertFalse(ingestjob.is_pulled(self.out.name, LIVE))
        self.assertEqual([(s["name"], s["pulled"]) for s in ingestjob.list_sessions(pod, self.out.name)], [(DONE, True), (LIVE, False)])
        job.start(pod)
        self.assertEqual(self._wait(job)["done"], [])

    def test_job_reports_an_unreachable_pod_and_rejects_a_bad_host(self):
        job = ingestjob.Job(self.out.name)
        job.start("127.0.0.1:1")
        self.assertIn("cannot reach", self._wait(job)["error"])
        with self.assertRaises(ValueError):
            job.start("a/b")


if __name__ == "__main__":
    unittest.main()

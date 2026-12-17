import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

from axidraw_web.runner import Runner
from axidraw_web.server import make_server

from test_runner import FAKE, SVG


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["FAKE_LOG"] = str(Path(self.tmp.name) / "log.jsonl")
        os.environ["FAKE_AXICLI"] = "done"
        os.environ.pop("FAKE_DIGEST", None)
        self.runner = Runner(Path(self.tmp.name) / "data", FAKE)
        self.server = make_server(self.runner, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.runner.shutdown(5)
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def req(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        ctype = resp.getheader("Content-Type", "")
        return resp.status, (json.loads(data) if "json" in ctype else data), ctype

    def upload(self, data=SVG, name="my%20file.svg"):
        return self.req("POST", "/api/upload", data, {"X-Filename": name})

    def test_index_served(self):
        status, _, ctype = self.req("GET", "/")
        self.assertEqual(status, 200)
        self.assertTrue(ctype.startswith("text/html"))

    def test_state_empty(self):
        status, body, _ = self.req("GET", "/api/state")
        self.assertEqual((status, body["state"]), (200, "empty"))

    def test_upload_and_file(self):
        status, body, _ = self.upload()
        self.assertEqual((status, body["filename"]), (200, "my file.svg"))
        status, data, ctype = self.req("GET", "/api/file")
        self.assertEqual((status, data, ctype), (200, SVG, "image/svg+xml"))

    def test_file_missing(self):
        self.assertEqual(self.req("GET", "/api/file")[0], 404)

    def test_upload_rejects_empty(self):
        status, body, _ = self.upload(b"")
        self.assertEqual((status, body["error"]), (400, "The file is empty."))

    def test_upload_rejects_non_svg(self):
        status, body, _ = self.upload(b"hello")
        self.assertEqual((status, body["error"]), (409, "This file is not an SVG."))

    def test_upload_rejects_too_large(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.putrequest("POST", "/api/upload")
        conn.putheader("Content-Length", str(20 * 1024 * 1024 + 1))
        conn.endheaders()
        resp = conn.getresponse()
        self.assertEqual(resp.status, 413)
        conn.close()
        self.assertEqual(self.runner.state()["state"], "empty")

    def test_settings_get_put(self):
        status, body, _ = self.req("PUT", "/api/settings", {"accel": 50})
        self.assertEqual((status, body["accel"]), (200, 50))
        self.assertEqual(self.req("GET", "/api/settings")[1]["accel"], 50)
        status, body, _ = self.req("PUT", "/api/settings", {"accel": 500})
        self.assertEqual(status, 400)
        self.assertIn("accel", body["error"])
        status, _, _ = self.req("PUT", "/api/settings", b"{nope")
        self.assertEqual(status, 400)

    def test_view_put(self):
        status, body, _ = self.req("PUT", "/api/view", {"view": "cut"})
        self.assertEqual((status, body["view"]), (200, "cut"))
        status, body, _ = self.req("PUT", "/api/view", {"view": "x"})
        self.assertEqual(status, 400)

    def test_plot_conflict(self):
        self.upload()
        os.environ["FAKE_AXICLI"] = "slow"
        self.assertEqual(self.req("POST", "/api/plot")[0], 200)
        status, body, _ = self.req("POST", "/api/plot")
        self.assertEqual(status, 409)
        self.assertTrue(body["error"])

    def test_actions_flow(self):
        self.upload()
        os.environ["FAKE_AXICLI"] = "slow"
        self.req("POST", "/api/plot")
        end = time.time() + 5
        while self.req("GET", "/api/state")[1]["progress"] in (None, 0) and time.time() < end:
            time.sleep(0.05)
        self.assertEqual(self.req("POST", "/api/pause")[0], 200)
        while self.req("GET", "/api/state")[1]["state"] != "paused" and time.time() < end:
            time.sleep(0.05)
        status, body, _ = self.req("POST", "/api/cancel")
        self.assertEqual((status, body["busy"]), (200, True))

    def wait_state(self, pred, timeout=5):
        end = time.time() + timeout
        while time.time() < end:
            st = self.req("GET", "/api/state")[1]
            if pred(st):
                return st
            time.sleep(0.05)
        raise AssertionError(st)

    def test_cut_flow(self):
        self.req("PUT", "/api/view", {"view": "cut"})
        self.upload()
        st = self.wait_state(lambda s: s["cut_ready"] and not s["background"])
        status, data, ctype = self.req("GET", "/api/file?kind=cut")
        self.assertEqual((status, ctype), (200, "image/svg+xml"))
        self.assertIn(b"<polyline", data)
        status, data, ctype = self.req("GET", "/api/file?kind=preview")
        self.assertEqual((status, ctype), (200, "image/svg+xml"))
        self.assertIn(b'class="line"', data)
        status, body, _ = self.req("POST", "/api/cut")
        self.assertEqual((status, body["mode"]), (200, "cut"))
        self.wait_state(lambda s: s["state"] == "done")

    def test_cut_file_missing(self):
        self.assertEqual(self.req("GET", "/api/file?kind=cut")[0], 404)

    def test_cut_before_ready_conflict(self):
        os.environ["FAKE_DIGEST"] = "empty"
        self.req("PUT", "/api/view", {"view": "cut"})
        self.upload()
        self.wait_state(lambda s: not s["background"])
        status, body, _ = self.req("POST", "/api/cut")
        self.assertEqual((status, body["error"]), (409, "Nothing to cut in this file."))

    def test_poweroff_conflict_while_plotting(self):
        self.upload()
        os.environ["FAKE_AXICLI"] = "slow"
        self.req("POST", "/api/plot")
        self.assertEqual(self.req("POST", "/api/poweroff")[0], 409)

    def test_restart_conflict_while_plotting(self):
        self.upload()
        os.environ["FAKE_AXICLI"] = "slow"
        self.req("POST", "/api/plot")
        self.assertEqual(self.req("POST", "/api/restart")[0], 409)

    def test_manual_bad_cmd(self):
        self.assertEqual(self.req("POST", "/api/manual", {"cmd": "dance"})[0], 400)
        self.assertEqual(self.req("POST", "/api/manual", {"cmd": "pen_up", "settings": {"pen_pos_up": 999}})[0], 400)

    def test_manual_ok(self):
        status, body, _ = self.req("POST", "/api/manual", {"cmd": "pen_up", "settings": {"pen_pos_up": 70}})
        self.assertEqual(status, 200)

    def test_unknown_route(self):
        self.assertEqual(self.req("GET", "/nope")[0], 404)
        self.assertEqual(self.req("POST", "/api/nope")[0], 404)


if __name__ == "__main__":
    unittest.main()

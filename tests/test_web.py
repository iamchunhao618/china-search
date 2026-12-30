"""The local page answers only its own origin, and the tunnel bridge restarts failed children."""
from http.client import HTTPConnection
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

from support import OfflineRuntime
from china_search import pages, service, web, zhihu
from china_search.core import batch, new_item

ROOT = Path(__file__).resolve().parents[1]


class LocalPageTests(OfflineRuntime, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.server = web.Server(("127.0.0.1", 0), web.Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, body=None, headers=None, marker=True):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            data = body if isinstance(body, bytes) else json.dumps(body or {}).encode()
            connection.request(method, path, data if method == "POST" else None,
                               {**({web.MARKER: "1"} if marker else {}), **(headers or {})})
            reply = connection.getresponse()
            return reply.status, dict(reply.getheaders()), reply.read()
        finally:
            connection.close()

    def test_page_and_assets_are_served_with_a_strict_policy(self):
        for path, kind in (("/", "text/html"), ("/app.js", "text/javascript"), ("/app.css", "text/css"), ("/icon.svg", "image/svg+xml")):
            status, headers, content = self.request("GET", path)
            self.assertEqual(status, 200)
            self.assertTrue(headers["Content-Type"].startswith(kind))
            self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
            self.assertGreater(len(content), 100)
        self.assertEqual(self.request("GET", "/../service.py")[0], 404)
        self.assertNotIn(b"innerHTML", self.request("GET", "/app.js")[2])

    def test_other_sites_cannot_use_the_api(self):
        with patch.object(service, "status", side_effect=AssertionError("reached")):
            self.assertEqual(self.request("POST", "/api/status", marker=False)[0], 403)
            self.assertEqual(self.request("POST", "/api/status", headers={"Origin": "https://evil.example"})[0], 403)
            self.assertEqual(self.request("POST", "/api/status", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(self.request("GET", "/", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(self.request("GET", "/api/status")[0], 404)

    def test_search_history_and_recall(self):
        item = new_item("https://www.zhihu.com/question/1/answer/2", "opencli_browser_search")
        item["title"] = "示例"
        with patch.object(zhihu, "search", return_value=batch([item], "ok")) as live:
            found = json.loads(self.request("POST", "/api/search", {"platform": "zhihu", "query": "合肥 书店", "limit": 8})[2])
            self.assertEqual(found["items"][0]["title"], "示例")
            row, = json.loads(self.request("POST", "/api/recent")[2])["searches"]
            kept = json.loads(self.request("POST", "/api/recall", {"id": row["id"]})[2])
        self.assertEqual(live.call_count, 1)
        self.assertEqual((row["label"], row["items"]), ("合肥 书店", 1))
        self.assertTrue(kept["cache"]["hit"])
        self.request("POST", "/api/clear")
        self.assertEqual(json.loads(self.request("POST", "/api/recent")[2])["searches"], [])

    def test_goods_search_carries_preferences_and_a_price_summary(self):
        card = {"title": "重力星球K98机械键盘", "sales": "1000+人付款", "shop": "重力星球旗舰店", "shop_tags": ["品牌旗舰"]}
        rows = [{**card, "id": str(index), "price": str(500 + index)} for index in range(1, 6)] + [{**card, "id": "9", "price": "9.9"}]
        with patch.object(pages, "read_page", return_value={"rows": rows}) as read:
            found = json.loads(self.request("POST", "/api/search", {"platform": "taobao", "query": "重力星球 K98", "limit": 10, "sort": "sales", "min_price": 5})[2])
            row, = json.loads(self.request("POST", "/api/recent")[2])["searches"]
            kept = json.loads(self.request("POST", "/api/recall", {"id": row["id"]})[2])
        self.assertIn("sort=sale-desc", read.call_args.args[0])
        self.assertEqual((found["ranking"]["sort"], row["arguments"]["sort"], row["arguments"]["min_price"]), ("sales", "sales", 5))
        self.assertEqual((found["market"]["min"], found["market"]["median"], found["market"]["excluded"]), (501, 503, 1))
        self.assertEqual(kept["market"], found["market"])
        for wrong in ({"sort": "latest"}, {"seller": "personal"}, {"max_price": -1}, {"max_price": "9"}):
            self.assertEqual(json.loads(self.request("POST", "/api/search", {"platform": "taobao", "query": "x", **wrong})[2])["status"], "invalid_input")
        options = json.loads(self.request("POST", "/api/status")[2])
        self.assertEqual((options["sites"]["jd"], options["sellers"]["jd"][-1]), ("京东", "self_operated"))

    def test_bad_requests_are_refused_and_faults_stay_private(self):
        self.assertEqual(self.request("POST", "/api/search", b"[1]")[0], 400)
        self.assertEqual(self.request("POST", "/api/search", b"x" * (web.MAX_BODY + 1))[0], 413)
        missing = json.loads(self.request("POST", "/api/search", {"platform": "zhihu"})[2])
        self.assertEqual(missing["status"], "invalid_input")
        with patch.object(service, "search", side_effect=RuntimeError("private detail")), self.assertLogs(web.logger, "ERROR"):
            status, _, content = self.request("POST", "/api/search", {"platform": "zhihu", "query": "x"})
        self.assertEqual((status, json.loads(content)["status"]), (200, "internal_error"))
        self.assertNotIn(b"private detail", content)

    def test_second_start_finds_the_running_page(self):
        with patch.object(service, "status", return_value={"status": "ok"}):
            self.assertTrue(web.already_running(self.port))


class BridgeSupervisorTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("private_plugin", ROOT / "scripts/private_plugin.py")
        self.bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.bridge)

    @staticmethod
    def child(code):
        return lambda: subprocess.Popen([sys.executable, "-c", code])

    def test_dropped_tunnel_is_started_again_and_the_server_is_kept(self):
        server = self.bridge.Supervised("服务", self.child("import time; time.sleep(30)"))
        starts = []

        def tunnel_start():
            starts.append(time.monotonic())
            if len(starts) == 3:
                raise KeyboardInterrupt  # What Ctrl+C does to the loop.
            return self.child("pass")()
        tunnel = self.bridge.Supervised("隧道", tunnel_start)
        real_sleep = time.sleep
        try:
            with patch.object(self.bridge, "server_answers", return_value=True), patch("builtins.print"), \
                 patch.object(self.bridge, "sleep", side_effect=lambda seconds: real_sleep(0.02)):
                with self.assertRaises(KeyboardInterrupt):
                    self.bridge.supervise(server, tunnel, 1)
            self.assertIsNone(server.process.poll())
        finally:
            self.bridge.stop_process(server.process)

    def test_child_that_never_stays_up_stops_the_bridge(self):
        child = self.bridge.Supervised("隧道", self.child("pass"))
        child.launch()
        with patch.object(self.bridge, "sleep") as pause, patch("builtins.print"):
            with self.assertRaisesRegex(RuntimeError, "连续 5 次"):
                while True:
                    child.process.wait()
                    child.revive("已断开")
        self.assertEqual([call.args[0] for call in pause.call_args_list], [4, 8, 16, 32])


if __name__ == "__main__":
    unittest.main()

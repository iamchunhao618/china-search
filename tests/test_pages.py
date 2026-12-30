"""Page engine and bridge readiness: retries, gates, budgets and clear failure reasons."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from support import RELEASED
from china_search import bilibili, bridge, douban, marketplace, opencli, pages, tieba, xiaohongshu, zhihu
from china_search.core import SearchError

URLS = ["https://www.zhihu.com/a", "https://www.zhihu.com/b"]
READY = {"ready": True, "rows": [1]}
WAITING = {"ready": False, "ready_state": "complete", "page_kind": "search"}
BLANK = {"ready": False, "waiting": "navigation"}


class Clock:
    """Advance time by each command's own cost, so budgets are checked without sleeping."""

    def __init__(self, replies, cost=1):
        self.now, self.replies, self.cost, self.calls = 0, list(replies), cost, []

    def run(self, prefix, args, *, timeout, diagnostic):
        self.calls.append((args[5], timeout))
        if args[5] == "close":
            self.now += 0.5
            return RELEASED
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        self.now += timeout if isinstance(reply, SearchError) and reply.code == "opencli_timeout" else self.cost
        if isinstance(reply, SearchError):
            raise SearchError(reply.code, reply.message)
        return reply


class PageEngineTests(unittest.TestCase):
    def setUp(self):
        prefix = patch.object(opencli, "command_prefix", return_value=["opencli"])
        prefix.start()
        self.addCleanup(prefix.stop)

    def read(self, replies, *, cost=1, **options):
        clock, record = Clock(replies, cost), {}
        with patch.object(pages, "monotonic", side_effect=lambda: clock.now), patch.object(opencli, "run_command", clock.run), \
             patch.object(pages, "sleep", side_effect=lambda seconds: setattr(clock, "now", clock.now + seconds)):
            try:
                outcome = pages.read_page(URLS, "() => ({})", operation="test.read", diagnostic=record, **options)
            except SearchError as error:
                outcome = error
        return outcome, record, clock

    def test_blank_page_and_mid_read_redirect_are_waited_out_in_one_tab(self):
        redirect = SearchError("opencli_transient", "navigated")
        page, record, _ = self.read(["navigating", BLANK, redirect, WAITING, READY])
        self.assertEqual(page, READY)
        self.assertEqual(record["attempts"], 1)
        self.assertTrue(record["cleanup_succeeded"])

    def test_gates_stop_at_once(self):
        for gate in ("verification_required", "login_required", "rate_limited", "permission_denied"):
            with self.subTest(gate=gate), self.assertLogs(pages.logger):
                error, record, _ = self.read(["navigating", {"gate": gate}])
                self.assertEqual(error.code, gate)
                self.assertEqual(record["attempts"], 1)
                self.assertTrue(record["cleanup_succeeded"])

    def test_two_failed_attempts_fit_the_budget_and_name_the_stage(self):
        with self.assertLogs(pages.logger):
            error, record, clock = self.read(["navigating", WAITING], cost=2, budget=32)
        self.assertEqual((error.code, error.details["failure_stage"]), ("opencli_timeout", "page_readiness"))
        self.assertEqual(record["attempts"], 2)
        self.assertLessEqual(clock.now, 33)
        self.assertEqual([name for name, _ in clock.calls].count("close"), 2)

    def test_hung_commands_still_leave_time_to_close_the_tab(self):
        with self.assertLogs(pages.logger):
            error, record, clock = self.read([SearchError("opencli_timeout", "deadline")], budget=32)
        self.assertEqual(error.details["timeout_stage"], "navigation")
        self.assertEqual(clock.calls[-1][0], "close")
        self.assertLessEqual(clock.now, 32)

    def test_unconfirmed_cleanup_prevents_a_second_tab(self):
        with patch.object(opencli, "run_command", side_effect=SearchError("opencli_timeout", "deadline")) as command, \
             self.assertLogs(pages.logger):
            with self.assertRaises(SearchError):
                pages.read_page(URLS, "() => ({})", operation="test.read")
        self.assertEqual(command.call_count, 2)  # one navigation, one close

    def test_reader_fault_is_reported_as_a_changed_page(self):
        with self.assertLogs(pages.logger):
            error, record, _ = self.read(["navigating", {"ready": False, "waiting": "reader", "reader_error": "x is null"}])
        self.assertEqual(error.code, "parser_changed")
        self.assertEqual(record["attempts"], 1)

    @unittest.skipUnless(shutil.which("node"), "JavaScript runtime")
    def test_reader_scripts_parse_and_respect_their_origin(self):
        readers = {"https://example.com/x": [
            xiaohongshu.CARDS_JS, xiaohongshu.NOTE_JS.replace("NOTE_ID", '"1"'), zhihu.SEARCH_JS, zhihu.ARTICLE_JS,
            zhihu.ANSWERS_JS.replace("ANSWER_ID", "null"), tieba.SEARCH_JS, tieba.THREAD_JS.replace("THREAD_ID", '"1"'),
            douban.SEARCH_JS, douban.SUBJECT_JS.replace("SUBJECT_ID", '"1"'), opencli.CTRIP_ARTICLE,
            bilibili.SEARCH_JS, bilibili.DETAIL_JS.replace("VIDEO_ID", '"1"'), marketplace.TAOBAO_JS, marketplace.TAOBAO_ITEM_JS, marketplace.JD_JS, marketplace.JD_ITEM_JS,
            marketplace.XIANYU_ITEM_JS.replace("ITEM_ID", '"1"'),
            marketplace.XIANYU_JS.replace("FILTER_VALUE", '""').replace("REGION_VALUE", '"{}"').replace("KEYWORD_VALUE", '"x"')]}
        fixture = """
            const [scripts, url] = JSON.parse(require('fs').readFileSync(0, 'utf8'));
            global.window = global;
            global.document = {body: {innerText: ''}, title: '', readyState: 'complete', querySelector: () => null, querySelectorAll: () => []};
            const at = async (script, href) => { global.location = new URL(href); return eval(script); };
            (async () => { const out = [];
              for (const script of scripts) out.push([(await at(script, 'about:blank')).waiting, (await at(script, url)).gate]);
              console.log(JSON.stringify(out)); })();
        """
        for url, group in readers.items():
            scripts = [pages.wait_script(reader, 0.2) for reader in group]
            output = subprocess.check_output(["node", "-e", fixture], input=json.dumps([scripts, url]).encode(), timeout=20)
            self.assertEqual(json.loads(output), [["navigation", "permission_denied"]] * len(group))


class BilibiliTests(unittest.TestCase):
    def test_search_cards_become_canonical_videos(self):
        rows = [{"id": "BV1ZbCvzHE7g", "title": "键盘推荐", "view": "49.7万", "danmaku": "161", "duration": "52:53", "author": "某UP主", "date": "12月9日"},
                {"id": "not-a-video", "title": "广告"}]
        with patch.object(pages, "read_page", return_value={"ready": True, "rows": rows}):
            result = bilibili.search("键盘", 5)
        item, = result["items"]
        self.assertEqual(item["canonical_url"], "https://www.bilibili.com/video/BV1ZbCvzHE7g/")
        self.assertEqual((item["metrics"]["view"]["value"], item["facts"]["duration"], item["published_at_raw"]), (497000, "52:53", "12月9日"))
        self.assertIsNone(item["published_at"])

    def test_detail_keeps_the_requested_part_and_rejects_another_video(self):
        video = {"bvid": "BV14k4y1G7bW", "title": "教程", "author": "某UP主", "description": "第一行\n第二行", "published": 1700000000,
                 "stats": {"view": 12, "like": 3}, "category": "科技", "parts": [{"page": 1, "title": "一", "duration": 65}, {"page": 2, "title": "二", "duration": 3700}]}
        with patch.object(pages, "read_page", return_value={"ready": True, "video": video}):
            item, = bilibili.fetch("https://www.bilibili.com/video/BV14k4y1G7bW/?p=2")["items"]
            self.assertEqual(item["facts"]["duration"], "1:01:40")
            self.assertEqual(item["description"], "第一行\n第二行")
            self.assertTrue(item["canonical_url"].endswith("?p=2"))
            for url, code in (("https://www.bilibili.com/video/BV14k4y1G7bW/?p=3", "invalid_input"), ("https://www.bilibili.com/video/BV1ZbCvzHE7g/", "parser_changed")):
                with self.assertRaises(SearchError) as caught:
                    bilibili.fetch(url)
                self.assertEqual(caught.exception.code, code)


def profiles(*names):
    """What the daemon reports. With two profiles it calls itself disconnected."""
    return {"extensionConnected": len(names) == 1, "profileRequired": len(names) > 1, "profiles": [{"contextId": name} for name in names]}


class BridgeTests(unittest.TestCase):
    online, offline = {"extensionConnected": True}, {"extensionConnected": False}

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="china-search-bridge-")
        self.addCleanup(folder.cleanup)
        self.memory = Path(folder.name) / "browser-profile.json"
        for started in (patch.object(bridge, "memory_path", return_value=self.memory), patch.object(opencli, "browser_profile", None),
                        patch.object(bridge, "get_setting", return_value=""),
                        patch.dict(bridge.os.environ, {"OPENCLI_CONFIG_DIR": folder.name, "OPENCLI_PROFILE": ""})):
            started.start()
            self.addCleanup(started.stop)

    def test_second_profile_waking_up_does_not_stop_searches(self):
        self.assertIsNone(self.ready([profiles("usual")], running=True)[0])
        code, record, _, _, elapsed = self.ready([profiles("usual", "other")], running=True)
        self.assertEqual((code, record["state"], elapsed), (None, "ready", 0.0))
        self.assertEqual(opencli.child_environment(10)["OPENCLI_PROFILE"], "usual")

    def test_unknown_choice_between_profiles_is_explained(self):
        code, _, launched, _, elapsed = self.ready([profiles("a", "b")], running=True)
        self.assertEqual((code, launched), ("browser_profile_required", 0))
        self.assertLess(elapsed, 8)
        self.assertFalse(self.memory.exists())

    def test_only_available_profile_is_used_without_forgetting_the_usual_one(self):
        self.ready([profiles("usual")], running=True)
        code, record, *_ = self.ready([profiles("other")], running=True)
        self.assertIsNone(code)
        self.assertTrue(record["substitute_profile"])
        self.assertEqual(opencli.browser_profile, "other")
        self.assertEqual(json.loads(self.memory.read_text())["profile"], "usual")
        with patch.object(bridge, "time", return_value=bridge.time() + 2 * 86400):
            self.ready([profiles("other")], running=True)
        self.assertEqual(json.loads(self.memory.read_text())["profile"], "other")

    def test_named_profile_is_never_replaced(self):
        with patch.object(bridge, "get_setting", return_value="work"):
            self.assertEqual(self.ready([profiles("home")], running=True)[0], "browser_profile_offline")
            self.assertIsNone(self.ready([profiles("home", "work")], running=True)[0])
        self.assertEqual(opencli.browser_profile, "work")

    def ready(self, statuses, *, running, auto_start=True):
        clock, record = [0.0], {}
        states = iter(statuses)
        last = [None]

        def status(timeout=1.5):
            last[0] = next(states, last[0])
            return last[0]
        with patch.object(bridge, "daemon_status", side_effect=status), patch.object(bridge, "edge_path", return_value="msedge.exe"), \
             patch.object(bridge, "browser_running", return_value=running), patch.object(bridge, "launch") as launch, \
             patch.object(bridge, "restart_daemon") as restart, patch.object(bridge, "enabled", return_value=auto_start), \
             patch.object(bridge, "WINDOWS", True), patch.object(bridge, "monotonic", side_effect=lambda: clock[0]), \
             patch.object(bridge, "sleep", side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds)):
            try:
                bridge.ensure_ready(record)
                code = None
            except SearchError as error:
                code = error.details["reason_code"]
        return code, record, launch.call_count, restart.call_count, clock[0]

    def test_connected_bridge_costs_one_probe(self):
        self.assertEqual(self.ready([self.online], running=True), (None, {"state": "ready", "elapsed_ms": 0}, 0, 0, 0.0))

    def test_closed_browser_is_started_once(self):
        code, record, launched, _, _ = self.ready([self.offline] * 5 + [self.online], running=False)
        self.assertIsNone(code)
        self.assertEqual(launched, 1)
        self.assertTrue(record["browser_started"])

    def test_auto_start_can_be_turned_off(self):
        code, _, launched, _, elapsed = self.ready([self.offline], running=False, auto_start=False)
        self.assertEqual((code, launched, elapsed), ("browser_not_running", 0, 0.0))

    def test_running_browser_without_extension_is_named_and_left_alone(self):
        code, _, launched, _, elapsed = self.ready([self.offline], running=True)
        self.assertEqual((code, launched), ("extension_not_connected", 0))
        self.assertLess(elapsed, 8)

    def test_missing_daemon_is_restarted(self):
        code, _, launched, restarted, _ = self.ready([None, None, self.online], running=True)
        self.assertEqual((code, launched, restarted), (None, 0, 1))


if __name__ == "__main__":
    unittest.main()

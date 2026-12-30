"""Xiaohongshu search, note links and process-cleanup regressions."""
import asyncio
import importlib.util
import json
import sys
import threading
from time import monotonic
import unittest
from unittest.mock import patch

from support import OfflineRuntime, RELEASED
from china_search import opencli, service, xiaohongshu as xhs
from china_search.core import SearchError

NOTE_ID = "123456789012345678901234"
URL = f"https://www.xiaohongshu.com/search_result/{NOTE_ID}?xsec_token=synthetic-private"
CANONICAL = "https://www.xiaohongshu.com/explore/" + NOTE_ID
PAGE = {"ready": True, "rows": [{"url": URL, "title": "书店", "published_at": "10-30", "likes": "1.2万"}], "page_kind": "search_result"}
NOTE = {"ready": True, "title": "书店", "content": "正文", "rows": [], "likes": "91"}


class SearchTests(OfflineRuntime, unittest.TestCase):
    def setUp(self):
        super().setUp()
        links = patch.object(xhs, "note_links", xhs.OrderedDict())
        links.start()
        self.addCleanup(links.stop)

    def test_query_is_preserved_and_diagnostics_hold_no_private_values(self):
        query, diagnostic = "合肥 书店", {}
        with patch.object(opencli, "run_command", side_effect=["navigating", PAGE, RELEASED]) as command:
            rows, _ = xhs.search_page(query, diagnostic=diagnostic)
        self.assertEqual(rows[0]["title"], "书店")
        self.assertIn("keyword=%E5%90%88%E8%82%A5%20%E4%B9%A6%E5%BA%97", command.call_args_list[0].args[1][-1])
        self.assertEqual([step["phase"] for step in diagnostic["stages"]], ["navigation", "read", "cleanup"])
        self.assertNotIn(query, json.dumps(diagnostic, ensure_ascii=False))
        self.assertNotIn("synthetic-private", json.dumps(diagnostic))

    def test_retry_uses_the_other_search_route_in_a_new_tab(self):
        timeout = SearchError("opencli_timeout", "deadline")
        diagnostic = {}
        with patch.object(opencli, "run_command", side_effect=[timeout, RELEASED, "navigating", PAGE, RELEASED]) as command, \
             self.assertLogs("china_search.pages", "WARNING") as logs:
            rows, _ = xhs.search_page("私有关键词", diagnostic=diagnostic)
        self.assertEqual(len(rows), 1)
        first, second = command.call_args_list[0].args[1], command.call_args_list[2].args[1]
        self.assertIn("/search_result?", first[-1])
        self.assertIn("/search_result_ai?", second[-1])
        self.assertNotEqual(first[2], second[2])
        self.assertEqual(diagnostic["recovered_from"]["timeout_stage"], "navigation")
        self.assertNotIn("私有关键词", "\n".join(logs.output))

    def test_results_carry_likes_and_only_canonical_links(self):
        with patch.object(xhs, "search_page", return_value=(PAGE["rows"], PAGE)):
            result = service.search("xiaohongshu", "合肥 书店", latest=True)
        self.assertEqual((result["ranking"]["sort"], result["ranking"]["scope"]), ("latest", "candidates"))
        self.assertTrue(any("不是全站排序" in text for text in result["limitations"]))
        self.assertEqual(result["query"], "合肥 书店")
        self.assertEqual(result["items"][0]["canonical_url"], CANONICAL)
        self.assertEqual(result["items"][0]["metrics"]["like"]["value"], 12000)
        self.assertNotIn("synthetic-private", json.dumps(result))

    def test_notes_are_opened_in_the_same_tab_and_decide_the_order(self):
        ids = [f"67{index:06x}0000000000000000" for index in range(1, 4)]
        page = {"ready": True, "rows": [{"url": f"https://www.xiaohongshu.com/search_result/{note}?xsec_token=t", "title": "跑步鞋推荐", "likes": "100", "collects": "50"} for note in ids]}
        advert = "专利科技，国货之光！高颜值，闭眼入！橱窗下单领券，私信我进群。跑步鞋推荐"
        lived = "这双跑步鞋我穿了半年，自己买的，跑了 500 公里。鞋底有点硬，下雨天会打滑，不适合体重大的朋友。199 元入手。"
        notes = {"ready": True, "notes": [{"id": ids[0], "title": "跑步鞋推荐", "content": advert, "time": 1790000000000, "rows": []},
                                          {"id": ids[2], "title": "跑步鞋推荐", "content": lived, "time": 1790000000000, "rows": []}]}
        with patch.object(opencli, "run_command", side_effect=["navigating", page, notes, RELEASED]) as command:
            result = service.search("xiaohongshu", "跑步鞋 推荐", limit=3)
        opened = command.call_args_list[2].args[1]
        self.assertEqual(opened[2], command.call_args_list[1].args[1][2])
        self.assertTrue(all(note in opened[-1] for note in ids))
        # Read notes come first, the unread card last, and the advertisement says why it is lower.
        self.assertEqual([item["platform_id"] for item in result["items"]], [ids[2], ids[0], ids[1]])
        self.assertEqual(result["items"][1]["assessment"]["commercial"], "likely")
        self.assertIn("商业推广", result["items"][1]["limitations"][0])
        self.assertEqual(result["ranking"]["read_in_full"], 2)
        self.assertEqual(result["items"][0]["published_at"][:4], "2026")

    def test_verification_while_opening_notes_keeps_the_cards_and_pauses_the_site(self):
        with patch.object(opencli, "run_command", side_effect=["navigating", PAGE, {"gate": "verification_required"}, RELEASED]):
            result = service.search("xiaohongshu", "合肥 书店")
        self.assertEqual((result["status"], len(result["items"]), result["follow_error"]), ("ok", 1, "verification_required"))
        self.assertEqual(service.search("xiaohongshu", "合肥 咖啡")["reason_codes"], ["local_cooldown"])

    def test_note_link_is_found_again_after_a_restart(self):
        with patch.object(xhs, "search_page", return_value=(PAGE["rows"], PAGE)) as search, \
             patch.object(xhs, "read_note_page", return_value=dict(NOTE)) as read:
            service.search("xiaohongshu", "合肥 书店")
            xhs.note_links.clear()  # What a new process starts with.
            result = service.fetch(CANONICAL)
        self.assertEqual(search.call_count, 2)
        self.assertEqual(search.call_args.args[0], "合肥 书店")
        self.assertEqual(read.call_args.args[0], URL)
        self.assertEqual(result["items"][0]["body_text"], "正文")

    def test_comment_disabled_fetch_does_not_reuse_cache_with_comments(self):
        note = {**NOTE, "rows": [{"text": "一条评论"}]}
        with patch.object(xhs, "read_note_page", return_value=note) as read:
            with_comments = service.fetch(URL)
            without_comments = service.fetch(URL, comment_limit=0)
            repeated = service.fetch(CANONICAL, comment_limit=0)
        self.assertEqual(len(with_comments["items"][0]["reviews"]), 1)
        self.assertIsNone(without_comments["items"][0]["reviews"])
        self.assertEqual(without_comments["items"][0]["reviews_status"], "not_requested")
        self.assertTrue(repeated["cache"]["hit"])
        self.assertEqual([call.kwargs["comment_limit"] for call in read.call_args_list], [5, 0])

    def test_unknown_note_link_names_the_next_step_without_a_page_visit(self):
        with patch.object(opencli, "run_command") as command:
            result = service.fetch(CANONICAL)
        command.assert_not_called()
        self.assertEqual(result["status"], "access_link_expired")
        self.assertEqual(result["errors"][0]["next_action"], "search_again")

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "optional MCP runtime")
    def test_running_search_leaves_server_loop_free(self):
        # Sync tools once ran inline on FastMCP's loop, so every other request waited for the browser.
        from china_search import mcp_server as m
        started, release = threading.Event(), threading.Event()

        def browser_search(query, diagnostic=None, follow=None):
            started.set()
            release.wait(3)
            return PAGE["rows"], PAGE

        async def overlap():
            first = asyncio.create_task(m.server.call_tool("search", {"platform": "xiaohongshu", "query": "合肥 书店"}))
            while not started.is_set():
                await asyncio.sleep(0.01)
            sent = monotonic()
            state = await m.server.call_tool("status", {})
            other = await m.server.call_tool("search", {"platform": "xiaohongshu", "query": "合肥 咖啡"})
            waited = monotonic() - sent
            release.set()
            return await first, state, other, waited

        with patch.object(xhs, "search_page", side_effect=browser_search) as rows, patch.object(service, "QUEUE_WAIT_S", 0.2), \
             patch.object(service.bridge, "daemon_status", return_value={"extensionConnected": True}):
            first, state, other, waited = asyncio.run(asyncio.wait_for(overlap(), timeout=10))
        self.assertTrue(state[1]["browser_busy"])
        self.assertEqual(other[1]["status"], "busy")
        self.assertLess(waited, 2)
        self.assertEqual(first[1]["status"], "ok")
        self.assertEqual(rows.call_count, 1)
        self.assertFalse(service.BROWSER_LOCK.locked())


class ProcessCleanupTests(unittest.TestCase):
    def test_real_timed_out_child_is_killed_and_reaped_without_logging_output(self):
        diagnostic = {}
        with self.assertRaises(SearchError) as caught:
            opencli.run_command([sys.executable], ["-c", "import time; print('synthetic-private'); time.sleep(10)"],
                                timeout=0.3, diagnostic=diagnostic)
        self.assertEqual(caught.exception.code, "opencli_timeout")
        self.assertTrue(diagnostic["process_reaped"])
        self.assertIsNotNone(diagnostic["exit_code"])
        self.assertGreater(diagnostic["pid"], 0)
        self.assertNotIn("synthetic-private", json.dumps(diagnostic))


if __name__ == "__main__":
    unittest.main()

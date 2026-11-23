"""Bounded search-stage and process-cleanup regressions."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from china_search import opencli, xiaohongshu as xhs
from china_search.core import SearchError

URL = "https://www.xiaohongshu.com/search_result/123456789012345678901234?xsec_token=synthetic-private"
PAGE = {"rows": [{"url": URL, "title": "书店", "published_at": "10-30"}],
        "noMatch": False, "page_kind": "search_result_ai", "ready_state": "complete"}
RELEASED = "Browser session tab lease released"


class SearchStageTests(unittest.TestCase):
    def setUp(self):
        prefix = patch.object(opencli, "command_prefix", return_value=["opencli"])
        prefix.start()
        self.addCleanup(prefix.stop)

    def test_direct_route_preserves_query_and_has_no_adapter_or_input_wait(self):
        query = "合肥 书店"
        diagnostic = {}
        with patch.object(opencli, "run_command", side_effect=[{}, PAGE, RELEASED]) as command:
            rows = xhs.search_page(query, 1, diagnostic=diagnostic)
        self.assertEqual(rows[0]["title"], "书店")
        self.assertIn("keyword=%25E5%2590%2588%25E8%2582%25A5%2520", command.call_args_list[0].args[1][-1])
        self.assertEqual([step["phase"] for step in diagnostic["stages"]], ["navigation", "extract", "cleanup"])
        self.assertNotIn(query, json.dumps(diagnostic, ensure_ascii=False))
        self.assertNotIn("synthetic-private", json.dumps(diagnostic))
        self.assertEqual(diagnostic["page_state"]["row_count"], 1)
        self.assertTrue(diagnostic["cleanup_succeeded"])

    def test_timeout_is_retried_once_after_confirmed_cleanup(self):
        timeout = SearchError("opencli_timeout", "deadline", process_reaped=True)
        diagnostic = {}
        with patch.object(opencli, "run_command", side_effect=[timeout, RELEASED, {}, PAGE, RELEASED]) as command, \
             self.assertLogs(xhs.logger, "WARNING") as logs:
            rows = xhs.search_page("私有关键词", 1, diagnostic=diagnostic)
        self.assertEqual(len(rows), 1)
        self.assertEqual(diagnostic["attempts"], 2)
        self.assertEqual(diagnostic["recovered_from"]["timeout_stage"], "navigation")
        first = command.call_args_list[0].args[1][2]
        second = command.call_args_list[2].args[1][2]
        self.assertNotEqual(first, second)
        self.assertNotIn("私有关键词", "\n".join(logs.output))

    def test_two_timeouts_stop_and_expose_original_stages(self):
        timeout = lambda: SearchError("opencli_timeout", "deadline", process_reaped=True)
        with patch.object(opencli, "run_command", side_effect=[timeout(), RELEASED, timeout(), RELEASED]) as command, \
             self.assertLogs(xhs.logger, "WARNING"):
            with self.assertRaises(SearchError) as caught:
                xhs.search_page("合肥 书店")
        self.assertEqual(command.call_count, 4)
        self.assertEqual(caught.exception.details["timeout_stage"], "navigation")
        self.assertEqual(caught.exception.details["diagnostics"]["attempts"], 2)
        self.assertTrue(caught.exception.details["diagnostics"]["cleanup_succeeded"])

    def test_failed_cleanup_prevents_retry(self):
        timeout = SearchError("opencli_timeout", "deadline")
        cleanup = SearchError("opencli_timeout", "cleanup deadline")
        with patch.object(opencli, "run_command", side_effect=[timeout, cleanup]) as command, \
             self.assertLogs(xhs.logger, "WARNING"):
            with self.assertRaises(SearchError) as caught:
                xhs.search_page("合肥 书店")
        self.assertEqual(command.call_count, 2)
        self.assertFalse(caught.exception.details["diagnostics"]["cleanup_succeeded"])

    def test_gate_during_result_wait_stops_without_retry(self):
        empty = {"rows": [], "noMatch": False}
        with patch.object(opencli, "run_command", side_effect=[{}, empty, {"gate": "verification_required"}, RELEASED]) as command:
            with self.assertRaises(SearchError) as caught:
                xhs.search_page("合肥 书店")
        self.assertEqual(caught.exception.code, "verification_required")
        self.assertEqual(caught.exception.details["diagnostics"]["attempts"], 1)
        self.assertEqual(command.call_count, 4)

    def test_empty_unready_and_explicit_no_match_are_distinct(self):
        empty = {"rows": [], "noMatch": False}
        with patch.object(opencli, "run_command", side_effect=[{}, empty, {"rows": [], "noMatch": True}, RELEASED]):
            self.assertEqual(xhs.search_page("不存在的笔记"), [])
        with patch.object(opencli, "run_command", side_effect=[{}, empty, empty, RELEASED] * 2):
            with self.assertRaises(SearchError) as caught:
                xhs.search_page("合肥 书店")
        self.assertEqual(caught.exception.code, "opencli_timeout")
        self.assertEqual(caught.exception.details["timeout_stage"], "results_wait")

    def test_request_budget_includes_retry_and_cleanup(self):
        elapsed = [0]
        empty = {"rows": [], "noMatch": False}
        def bounded(prefix, args, *, timeout, diagnostic):
            elapsed[0] += timeout
            if args[5] == "close":
                return RELEASED
            if elapsed[0] > 29:
                raise SearchError("opencli_timeout", "deadline")
            return {} if args[5] == "open" else empty
        with patch.object(xhs, "monotonic", side_effect=lambda: elapsed[0]), \
             patch.object(opencli, "run_command", side_effect=bounded), self.assertLogs(xhs.logger):
            with self.assertRaises(SearchError) as caught:
                xhs.search_page("合肥 书店")
        self.assertLessEqual(elapsed[0], 40)
        self.assertEqual(caught.exception.details["diagnostics"]["attempts"], 2)

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "optional MCP runtime")
    def test_failed_search_releases_browser_lock_for_the_next_request(self):
        from china_search import mcp_server as m
        failure = SearchError("opencli_timeout", "deadline", timeout_stage="navigation")
        with patch.object(m, "xhs_page_rows", side_effect=[failure, PAGE["rows"]]):
            self.assertEqual(m.search("xiaohongshu", "合肥 书店")["status"], "opencli_timeout")
            success = m.search("xiaohongshu", "合肥 书店", latest=True)
        self.assertEqual(success["status"], "partial")
        self.assertEqual(success["original_query"], success["effective_query"])
        self.assertIn("sort_unverified", success["reason_codes"])


class ProcessCleanupTests(unittest.TestCase):
    def test_real_timed_out_child_is_killed_and_reaped_without_logging_output(self):
        diagnostic = {}
        with self.assertRaises(SearchError) as caught:
            opencli.run_command([sys.executable], ["-c", "import time; print('synthetic-private'); time.sleep(10)"],
                                timeout=0.1, diagnostic=diagnostic)
        self.assertEqual(caught.exception.code, "opencli_timeout")
        self.assertTrue(diagnostic["process_reaped"])
        self.assertIsNotNone(diagnostic["exit_code"])
        self.assertGreater(diagnostic["pid"], 0)
        self.assertNotIn("synthetic-private", json.dumps(diagnostic))


if __name__ == "__main__":
    unittest.main()

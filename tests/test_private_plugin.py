"""Regression checks for the private plugin's credential boundaries."""
import importlib.util
import io
import json
import logging
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from support import OfflineRuntime, RELEASED
from china_search import opencli, xiaohongshu


class PluginArchiveTests(unittest.TestCase):
    def test_private_archive_binds_only_the_registered_app(self):
        spec = importlib.util.spec_from_file_location("private_plugin", ROOT / "scripts/private_plugin.py")
        builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)
        with tempfile.TemporaryDirectory(prefix="china-search-plugin-") as temp:
            offline = builder.build_plugin(output_dir=temp)
            connected = builder.build_plugin("plugin_asdk_app_test123", output_dir=temp)
            for archive, bound in ((offline, False), (connected, True)):
                with ZipFile(archive) as package:
                    names = package.namelist()
                    self.assertIn("plugin.json", names)
                    self.assertIn("skills/china-search/SKILL.md", names)
                    self.assertFalse(any(Path(name).name.startswith(".env") for name in names))
                    self.assertEqual(".app.json" in names, bound)
                    if bound:
                        binding = json.loads(package.read(".app.json"))
                        self.assertEqual(binding["apps"]["china-search"]["id"], "asdk_app_test123")


@unittest.skipUnless(importlib.util.find_spec("mcp"), "optional MCP runtime is not installed")
class MCPBoundaryTests(OfflineRuntime, unittest.TestCase):
    def test_live_request_path_does_not_log_amap_query_key(self):
        import httpx
        from china_search import mcp_server

        def handle(request):
            self.assertEqual(request.url.params["key"], "synthetic-private-map-key")
            return httpx.Response(200, json={"status": "1", "infocode": "10000", "pois": []})

        def serve(**kwargs):
            client = httpx.Client(transport=httpx.MockTransport(handle))
            with patch("httpx.Client", return_value=client), \
                 patch("china_search.amap.get_setting", return_value="synthetic-private-map-key"):
                result = mcp_server.search("amap", "李鸿章故居", city="合肥")
            self.assertEqual(result["status"], "no_match")
            self.assertNotIn("synthetic-private-map-key", json.dumps(result))

        logger = logging.getLogger("httpx")
        old_level = logger.level
        output = io.StringIO()
        handler = logging.StreamHandler(output)
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        try:
            with patch.object(sys, "argv", ["china_search_mcp.py"]), patch.object(mcp_server.server, "run", side_effect=serve):
                mcp_server.main()
            self.assertNotIn("synthetic-private-map-key", output.getvalue())
        finally:
            logger.removeHandler(handler)
            logger.setLevel(old_level)

    def test_signed_links_stay_internal_and_canonical_fetch_reuses_them(self):
        from china_search import mcp_server

        url = "https://www.xiaohongshu.com/search_result/123456789012345678901234?xsec_token=private-test-token"
        canonical = "https://www.xiaohongshu.com/explore/123456789012345678901234"
        page = {"ready": True, "title": "样例", "rows": [
            {"text": "示例评论", "author": "读者", "time": "11-27", "profileUrl": url, "images": [url]},
        ]}
        with patch.object(xiaohongshu, "note_links", xiaohongshu.OrderedDict()), \
             patch.object(xiaohongshu, "search_page", return_value=([{"title": "样例", "url": url}], {})), \
             patch.object(opencli, "run_command", side_effect=["navigating", page, RELEASED]) as browser:
            search = mcp_server.search("xiaohongshu", "合肥")
            self.assertEqual(search["items"][0]["canonical_url"], canonical)
            self.assertNotIn("private-test-token", json.dumps(search))
            detail = mcp_server.fetch(canonical)
        navigate, read, close = [call.args[1] for call in browser.call_args_list]
        self.assertEqual([command[5] for command in (navigate, read, close)], ["eval", "eval", "close"])
        self.assertIn(json.dumps(url), navigate[6])
        self.assertEqual(navigate[:5], read[:5])
        self.assertEqual(read[:5], close[:5])
        self.assertTrue(detail["diagnostics"]["cleanup_succeeded"])
        self.assertEqual(detail["items"][0]["canonical_url"], canonical)
        self.assertEqual(detail["items"][0]["reviews_status"], "partial")
        self.assertEqual(detail["items"][0]["reviews"][0], {
            "text": "示例评论", "author": "读者", "published_at_raw": "11-27",
            "rating_raw": None, "source_location": "xiaohongshu.comments",
        })
        self.assertNotIn("private-test-token", json.dumps(detail))

    def test_note_is_kept_when_comment_sample_is_empty(self):
        from china_search import mcp_server

        url = "https://www.xiaohongshu.com/explore/123456789012345678901234?xsec_token=private-test-token"
        page = {"title": "标题", "content": "正文", "rows": []}
        with patch.object(xiaohongshu, "read_note_page",
                          side_effect=lambda url, note, diagnostic, **kwargs: diagnostic.update(cleanup_succeeded=True) or page):
            detail = mcp_server.fetch(url)
        self.assertEqual(detail["status"], "partial")
        self.assertEqual(detail["reason_codes"], ["comments_not_observed"])
        self.assertEqual(detail["items"][0]["body_text"], "正文")
        self.assertEqual(detail["items"][0]["reviews_status"], "not_observed")
        self.assertIsNone(detail["items"][0]["reviews"])

    def test_note_verification_stops_after_releasing_lease(self):
        from china_search import mcp_server

        url = "https://www.xiaohongshu.com/explore/123456789012345678901234?xsec_token=private-test-token"
        with patch.object(opencli, "run_command", side_effect=["navigating", {"gate": "verification_required"}, RELEASED]) as browser:
            detail = mcp_server.fetch(url)
        self.assertEqual(detail["status"], "verification_required")
        self.assertEqual(detail["items"], [])
        self.assertEqual([call.args[1][5] for call in browser.call_args_list], ["eval", "eval", "close"])

    def test_bilibili_preview_preserves_part_and_returns_native_image(self):
        import asyncio
        from china_search import mcp_server

        url = "https://www.bilibili.com/video/BV14k4y1G7bW/?p=2"
        preview = {"status": "ok", "duration_s": 30, "title": "示例",
                   "frames": [{"seconds": 6, "requested_seconds": [7], "width": 160,
                               "height": 90, "jpeg": "/9j/2Q=="}]}
        with patch.object(opencli, "run_command", side_effect=["navigating", {"ready": True, "result": preview}, RELEASED]) as browser:
            result = asyncio.run(mcp_server.server.call_tool("bilibili_video_frames", {"url": url, "seconds": [7]}))

        self.assertEqual(result.structuredContent["canonical_url"], url)
        self.assertEqual(result.structuredContent["part"], 2)
        self.assertEqual(result.structuredContent["frames"][0]["seconds"], 6)
        self.assertNotIn("jpeg", result.structuredContent["frames"][0])
        self.assertEqual(result.content[1].type, "image")
        self.assertEqual(result.content[1].mimeType, "image/jpeg")
        self.assertIn(json.dumps(url), browser.call_args_list[0].args[1][-1])
        self.assertEqual(browser.call_args_list[-1].args[1][-1], "close")

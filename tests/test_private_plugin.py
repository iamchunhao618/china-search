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
class MCPBoundaryTests(unittest.TestCase):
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
        with patch.object(mcp_server, "note_links", mcp_server.OrderedDict()), \
             patch.object(mcp_server, "xhs_page_rows", return_value=[{"title": "样例", "url": url}]), \
             patch.object(mcp_server, "prefix", return_value=["opencli"]), \
             patch.object(mcp_server.opencli, "run_adapter", return_value=[{"field": "title", "value": "样例"}]) as adapter:
            search = mcp_server.search("xiaohongshu", "合肥")
            self.assertEqual(search["items"][0]["canonical_url"], canonical)
            self.assertNotIn("private-test-token", json.dumps(search))
            detail = mcp_server.fetch(canonical)
            adapter.assert_called_once_with(["opencli"], "xiaohongshu", "note", url)
            self.assertEqual(detail["items"][0]["canonical_url"], canonical)
            self.assertNotIn("private-test-token", json.dumps(detail))

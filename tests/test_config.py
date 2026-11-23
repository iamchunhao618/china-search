"""Exercise local .env discovery and reloads without reading a user's real keys."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import httpx
from china_search import config, search
from china_search.cli import doctor
from china_search.core import SearchError


class ConfigTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="china-search-config-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.project = self.root / "project.env"
        self.bundle = self.root / "bundle.env"
        paths = patch("china_search.config.configuration_paths", return_value=[self.project, self.bundle])
        paths.start()
        self.addCleanup(paths.stop)
        environment = patch.dict(os.environ, {"AMAP_API_KEY": "synthetic-environment", "TAVILY_API_KEY": ""})
        environment.start()
        self.addCleanup(environment.stop)

    def test_local_files_override_environment_and_blanks_fall_back(self):
        self.project.write_text("AMAP_API_KEY=synthetic-project\nTAVILY_API_KEY=\n", encoding="utf-8")
        self.bundle.write_text("AMAP_API_KEY=synthetic-bundle\nTAVILY_API_KEY=synthetic-tavily\n", encoding="utf-8")
        settings = config.load_settings()
        self.assertEqual(settings["values"], {"AMAP_API_KEY": "synthetic-project", "TAVILY_API_KEY": "synthetic-tavily"})
        self.assertEqual(settings["sources"]["AMAP_API_KEY"], str(self.project))
        self.project.write_text("AMAP_API_KEY=\n", encoding="utf-8")
        self.assertEqual(config.get_setting("AMAP_API_KEY"), "synthetic-bundle")
        self.bundle.write_text("AMAP_API_KEY=\n", encoding="utf-8")
        settings = config.load_settings()
        self.assertEqual(settings["values"]["AMAP_API_KEY"], "synthetic-environment")
        self.assertEqual(settings["sources"]["AMAP_API_KEY"], "environment")

    def test_quotes_comments_bom_and_literal_values(self):
        self.project.write_bytes(('\ufeff# local configuration\r\nexport AMAP_API_KEY="synthetic#key" # comment\r\n'
                                  "TAVILY_API_KEY='$(literal)${AMAP_API_KEY}'\r\nOTHER=ignored\r\n").encode("utf-8"))
        settings = config.load_settings()
        self.assertEqual(settings["values"]["AMAP_API_KEY"], "synthetic#key")
        self.assertEqual(settings["values"]["TAVILY_API_KEY"], "$(literal)${AMAP_API_KEY}")
        self.assertNotIn("OTHER", settings["values"])

    def test_unquoted_comments_and_last_assignment(self):
        self.project.write_text("AMAP_API_KEY=old\nAMAP_API_KEY=synthetic-new # comment\nTAVILY_API_KEY= # optional\n",
                                encoding="utf-8")
        settings = config.load_settings()
        self.assertEqual(settings["values"]["AMAP_API_KEY"], "synthetic-new")
        self.assertNotIn("TAVILY_API_KEY", settings["values"])

    def test_changes_reload_and_never_modify_process_environment(self):
        for value in ("synthetic-first", "synthetic-second"):
            self.project.write_text(f"AMAP_API_KEY={value}\n", encoding="utf-8")
            self.assertEqual(config.get_setting("AMAP_API_KEY"), value)
            self.assertEqual(os.environ["AMAP_API_KEY"], "synthetic-environment")

    def test_invalid_local_config_is_actionable_without_echoing_values(self):
        for data in (b'AMAP_API_KEY="synthetic-private\n', b'AMAP_API_KEY synthetic-private\n',
                     b'AMAP_API_KEY=\xff\xfe', b'#' + b'x' * config.MAX_ENV_BYTES):
            self.project.write_bytes(data)
            with self.subTest(data_size=len(data)), self.assertRaises(SearchError) as caught:
                config.get_setting("AMAP_API_KEY")
            self.assertEqual(caught.exception.code, "configuration_required")
            self.assertNotIn("synthetic-private", str(caught.exception))
        self.project.write_text('OTHER="unclosed\nAMAP_API_KEY=synthetic-ok\n', encoding="utf-8")
        self.assertEqual(config.get_setting("AMAP_API_KEY"), "synthetic-ok")

    def test_doctor_reports_configuration_source_without_key(self):
        self.project.write_text("AMAP_API_KEY=synthetic-doctor-secret\n", encoding="utf-8")
        result = doctor()
        self.assertTrue(result["amap_key_configured"])
        self.assertEqual(result["configuration"]["sources"]["AMAP_API_KEY"], str(self.project))
        self.assertNotIn("synthetic-doctor-secret", json.dumps(result))

    def test_amap_reads_dotenv_key_for_real_request_path(self):
        self.project.write_text("AMAP_API_KEY=synthetic-file-key\n", encoding="utf-8")
        calls = []
        def handle(request):
            calls.append(request)
            self.assertEqual(request.url.params["key"], "synthetic-file-key")
            return httpx.Response(200, json={"status": "1", "infocode": "10000", "pois": []})
        client = httpx.Client(transport=httpx.MockTransport(handle))
        with patch("httpx.Client", return_value=client):
            result = search("餐馆", "amap", city="合肥")
        self.assertEqual(result["status"], "no_match")
        self.assertEqual(len(calls), 1)
        self.assertNotIn("synthetic-file-key", json.dumps(result))

    def test_discovery_is_bounded_to_cwd_and_real_bundle(self):
        # Use the real function, rather than the isolated file list installed by setUp.
        with patch("china_search.config.configuration_paths", new=self._real_paths), \
             patch("pathlib.Path.cwd", return_value=self.root):
            paths = config.configuration_paths()
            self.assertEqual(paths[0], self.root.resolve() / ".env")
            self.assertEqual(paths[1], Path(__file__).resolve().parents[1] / ".env")
            fake_module = self.root / "Lib" / "site-packages" / "china_search" / "config.py"
            with patch.object(config, "__file__", str(fake_module)):
                self.assertEqual(config.configuration_paths(), [self.root.resolve() / ".env"])

    _real_paths = staticmethod(config.configuration_paths)


if __name__ == "__main__":
    unittest.main()

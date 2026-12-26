"""Exercise a moved skill bundle through its normal source launcher."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]


class ReleaseTests(unittest.TestCase):
    def test_portable_release_and_reproducible_build(self):
        spec = importlib.util.spec_from_file_location("build_release", ROOT / "scripts/build_release.py")
        builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)
        with tempfile.TemporaryDirectory(prefix="china-search-release-") as temporary:
            release = builder.build_release(Path(temporary) / "output")
            digest = hashlib.sha256(release.read_bytes()).hexdigest()
            self.assertEqual(hashlib.sha256(builder.build_release(release.parent).read_bytes()).hexdigest(), digest)
            destination = Path(temporary) / "another project" / ".agents" / "skills"
            with zipfile.ZipFile(release) as archive:
                self.assertIn("china-search/.env.example", archive.namelist())
                self.assertNotIn("china-search/.env", archive.namelist())
                for needed in ("src/china_search/webui/index.html", "src/china_search/webui/app.js", "src/china_search/webui/app.css",
                               "src/china_search/webui/icon.svg", "start-china-search.cmd", "pyproject.toml"):
                    self.assertIn("china-search/" + needed, archive.namelist())
                for entry in archive.namelist():
                    self.assertTrue(entry.startswith("china-search/"))
                    self.assertNotIn("..", Path(entry).parts)
                    self.assertNotIn("__pycache__", entry)
                archive.extractall(destination)
            skill = destination / "china-search"
            instructions = (skill / "SKILL.md").read_text(encoding="utf-8")
            self.assertNotIn("C:\\Users", instructions)
            # Follow local reference links throughout the moved skill, not just its entrypoint.
            for markdown in skill.rglob("*.md"):
                for reference in re.findall(r"\]\(([^)]+)\)", markdown.read_text(encoding="utf-8")):
                    if reference.startswith(("https://", "http://", "#")):
                        continue
                    target = (markdown.parent / reference.split("#", 1)[0]).resolve()
                    self.assertTrue(target.is_relative_to(skill.resolve()), reference)
                    self.assertTrue(target.is_file(), f"{markdown.name}: {reference}")
            environment = dict(os.environ, AMAP_API_KEY="")
            for arguments, expected in ((["doctor"], 0),
                                        (["route", "--origin", "117.267,31.836", "--destination", "117.28,31.85"], 3),
                                        (["search", "江西菜", "--platform", "amap", "--city", "合肥"], 3),
                                        (["search", "STM", "--platform", "bilibili", "--provider", "native"], 20)):
                process = subprocess.run([sys.executable, "-X", "utf8", str(skill / "scripts/china_search.py"),
                                          *arguments], cwd=temporary, env=environment, capture_output=True,
                                         check=False, timeout=15)
                self.assertEqual(process.returncode, expected, process.stderr.decode("utf-8", errors="replace"))
                payload = json.loads(process.stdout)
                self.assertIn(payload["status"], ("ok", "configuration_required", "handoff_required"))
            # A moved bundle reads its own .env even when invoked from another directory.
            (skill / ".env").write_text("AMAP_API_KEY=synthetic-release-private\n", encoding="utf-8")
            process = subprocess.run([sys.executable, "-X", "utf8", str(skill / "scripts/china_search.py"), "doctor"],
                                     cwd=temporary, env=environment, capture_output=True, check=False, timeout=15)
            self.assertEqual(process.returncode, 0)
            self.assertTrue(json.loads(process.stdout)["amap_key_configured"])
            self.assertNotIn(b"synthetic-release-private", process.stdout)
            with patch.object(builder, "ROOT", skill):
                rebuilt = builder.build_release(Path(temporary) / "rebuilt")
                self.assertEqual(hashlib.sha256(rebuilt.read_bytes()).hexdigest(), digest)
                (skill / ".env.example").write_text("AMAP_API_KEY=synthetic-mistaken-example\n", encoding="utf-8")
                with self.assertRaises(ValueError):
                    builder.build_release(Path(temporary) / "unsafe")


if __name__ == "__main__":
    unittest.main()

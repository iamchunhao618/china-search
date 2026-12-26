import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from china_search import local_video
from china_search.core import SearchError


class LocalVideoTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is optional")
    def test_non_aligned_window_keeps_last_sample(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            video = root / "fixture.mp4"
            subprocess.run(
                ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=blue:s=96x64:r=12:d=6",
                 "-c:v", "mpeg4", str(video)], capture_output=True, check=True, timeout=15)
            frames = root / "frames"
            frames.mkdir()
            self.assertEqual(local_video.duration_of("ffprobe", video), 6)
            samples = local_video.extract_window("ffmpeg", video, 1.5, 4.25, 2, 3, frames)
            self.assertEqual(len(samples), 3)

    def test_remote_reader_rejects_paths_and_ignores_timeline(self):
        identifier = "video_" + "a" * 32
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / identifier
            folder.mkdir()
            report = {"status": "ok", "report_id": identifier, "summary": "一张蓝色的画面"}
            (folder / "report.json").write_text(json.dumps(report), encoding="utf-8")
            (folder / "timeline.jsonl").write_text("private raw timeline", encoding="utf-8")
            with patch.object(local_video, "reports_dir", return_value=root):
                self.assertEqual(local_video.read_report(identifier), report)
                with self.assertRaises(SearchError) as error:
                    local_video.read_report(str(folder / "timeline.jsonl"))
                self.assertEqual(error.exception.code, "invalid_input")

    def test_api_presets_send_jpeg_with_correct_endpoint_and_thinking_mode(self):
        client = httpx.Client
        for provider, url, model, thinking in (
            ("deepseek", "https://api.deepseek.com/chat/completions", "deepseek-flash", "disabled"),
            ("bigmodel", "https://open.bigmodel.cn/api/paas/v4/chat/completions", "glm-5.3-flash", "enabled"),
        ):
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as directory:
                def reply(request):
                    self.assertEqual(str(request.url), url)
                    self.assertEqual(request.headers["Authorization"], "Bearer synthetic-test-key")
                    value = json.loads(request.content)
                    self.assertEqual(value["model"], model)
                    self.assertEqual(value["thinking"]["type"], thinking)
                    part = value["messages"][1]["content"][1]
                    self.assertEqual(part["image_url"]["url"], "data:image/jpeg;base64,/9j/2Q==")
                    return httpx.Response(200, json={"choices": [{"message": {"content": "测试观察"}}]})

                settings = {"values": {"CHINA_SEARCH_VISION_API_PROVIDER": provider,
                                       "CHINA_SEARCH_VISION_API_KEY": "synthetic-test-key"}}
                frame = Path(directory) / "sample.jpg"
                frame.write_bytes(b"\xff\xd8\xff\xd9")
                with patch.object(local_video, "load_settings", return_value=settings), \
                     patch.object(local_video.httpx, "Client",
                                  side_effect=lambda **kwargs: client(transport=httpx.MockTransport(reply), **kwargs)):
                    with local_video.api_model() as (describe, info):
                        self.assertEqual(describe(local_video.frame_messages("测试", frame)), "测试观察")
                self.assertEqual(info["api_requests"], 1)
                self.assertNotIn("synthetic-test-key", json.dumps(info))

    def test_missing_api_key_does_not_fall_back_to_local_model(self):
        with patch.object(local_video, "load_settings", return_value={"values": {}}), \
             patch.object(local_video, "local_model") as fallback:
            with self.assertRaises(SearchError) as error:
                with local_video.video_model("api"):
                    self.fail("A key is required before opening the API client")
        self.assertEqual(error.exception.code, "configuration_required")
        fallback.assert_not_called()

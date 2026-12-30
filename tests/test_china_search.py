"""Deterministic synthetic fixtures and mocked transports; no live-platform claims."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import socket
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import httpx
from china_search import fetch, search
from china_search.core import SearchError, check_public_dns, count, deduplicate, new_item, timestamp, validate_url
from china_search.transport import PublicReader
from china_search.extract import extract_page, extract_search
from china_search.workflow import ingest, plan, tavily_search
from china_search.captions import parse_captions, transcript_result
from china_search.browser import search_url
from china_search.cli import main

BILI = "https://www.bilibili.com/video/BV14k4y1G7bW/"
CTRIP = "https://you.ctrip.com/travels/huangshan19/4032520.html"
XHS = "https://www.xiaohongshu.com/explore/64abcd000000000000000001?xsec_token=public-link-token"
DP = "https://www.dianping.com/shop/abc123"


def html_schema(data, body=""):
    return '<html><head><script type="application/ld+json">' + json.dumps(data, ensure_ascii=False) + '</script></head><body>' + body + '</body></html>'


class UrlTests(unittest.TestCase):
    def test_only_platform_https_urls(self):
        for url in ("http://www.ctrip.com/", "https://ctrip.com.evil.test/", "https://127.0.0.1/",
                    "https://user:pass@www.ctrip.com/", "https://www.ctrip.com:8080/",
                    "file:///etc/passwd", "https://www.ctrip.com/?access_token=secret", "https://www.ctrip.com\\@evil.test/"):
            with self.subTest(url=url), self.assertRaises(SearchError):
                validate_url(url)

    def test_public_share_parameter_preserved(self):
        self.assertIn("xsec_token=", new_item(XHS, "test")["original_url"])
        self.assertNotIn("xsec_token=", new_item(XHS, "test")["canonical_url"])

    def test_dns_private_and_failed(self):
        with patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("127.0.0.1", 443))]):
            with self.assertRaises(SearchError) as caught:
                check_public_dns("www.ctrip.com")
            self.assertEqual(caught.exception.code, "permission_denied")
        with patch("socket.getaddrinfo", side_effect=socket.gaierror()):
            with self.assertRaises(SearchError) as caught:
                check_public_dns("www.ctrip.com")
            self.assertEqual(caught.exception.code, "network_unavailable")

    def test_canonical_same_shop_and_distinct_resources(self):
        self.assertEqual(new_item(DP, "test")["canonical_url"], new_item("https://m.dianping.com/shop/abc123", "test")["canonical_url"])
        items = [new_item(BILI + "?p=1", "test"), new_item(BILI + "?p=2", "test"),
                 new_item("https://hotels.ctrip.com/hotels/123.html", "test"),
                 new_item("https://you.ctrip.com/sight/city/123.html", "test")]
        self.assertEqual(len(deduplicate(items)), 4)

    def test_unknown_query_identifiers_not_collapsed(self):
        items = [new_item("https://you.ctrip.com/note?articleId=" + str(x), "test") for x in (1, 2)]
        self.assertEqual(len(deduplicate(items)), 2)

    def test_no_invented_timezone_or_fractional_counts(self):
        self.assertIsNone(timestamp("2026-11-01 12:00:00"))
        self.assertIsNotNone(timestamp(1700000000))
        self.assertEqual(count("0")["value"], 0)
        self.assertTrue(count("1.2万")["approximate"])
        self.assertIsNone(count("4.5"))


class HttpTests(unittest.TestCase):
    def make_reader(self, handler):
        return PublicReader(client=httpx.Client(transport=httpx.MockTransport(handler)), resolver=lambda host: None, interval=0)

    def test_public_page(self):
        reader = self.make_reader(lambda request: httpx.Response(200, headers={"content-type": "text/html"}, text="<article>synthetic article</article>"))
        body, url, status = reader.get(CTRIP)
        self.assertEqual(status, 200)
        self.assertIn(b"synthetic", body)

    def test_restricted_status_stops_without_retry(self):
        for status, code in ((403, "permission_denied"), (429, "rate_limited")):
            calls = []
            def handler(request):
                calls.append(request)
                return httpx.Response(status)
            with self.subTest(status=status), self.assertRaises(SearchError) as caught:
                self.make_reader(handler).get(CTRIP)
            self.assertEqual(caught.exception.code, code)
            self.assertEqual(len(calls), 1)

    def test_redirect_revalidated_before_following(self):
        calls = []
        def handler(request):
            calls.append(request)
            return httpx.Response(302, headers={"location": "https://127.0.0.1/private"})
        with self.assertRaises(SearchError):
            self.make_reader(handler).get(CTRIP)
        self.assertEqual(len(calls), 1)

    def test_response_size_and_media_type(self):
        for response in (httpx.Response(200, headers={"content-type": "text/html"}, content=b"x" * 2_000_001),
                         httpx.Response(200, headers={"content-type": "video/mp4"}, content=b"video")):
            with self.subTest(headers=response.headers), self.assertRaises(SearchError):
                self.make_reader(lambda request: response).get(BILI)


class ExtractionTests(unittest.TestCase):
    def test_bili_metadata_is_not_transcript(self):
        state = {"videoData": {"bvid": "BV14k4y1G7bW", "title": "合成测试视频", "desc": "测试简介",
                               "owner": {"name": "测试作者"}, "pubdate": 1700000000,
                               "stat": {"view": 0, "favorite": 12}}}
        html = '<title>测试视频</title><script>window.__INITIAL_STATE__=' + json.dumps(state) + ';</script><p>9999 8888</p>'
        item = extract_page(html, BILI)["items"][0]
        self.assertEqual(item["description"], "测试简介")
        self.assertIsNone(item["body_text"])
        self.assertIsNone(item["transcript"])
        self.assertEqual(item["metrics"]["view"]["value"], 0)
        self.assertEqual(item["author"], "测试作者")

    def test_related_video_state_not_used(self):
        html = '<script>window.__INITIAL_STATE__={"videoData":{"bvid":"BV0000000000","desc":"unrelated"}};</script><title>shell</title>'
        item = extract_page(html, BILI)["items"][0]
        self.assertIsNone(item["description"])
        self.assertIsNone(item["metrics"])

    def test_ctrip_article_and_partial_reviews(self):
        data = {"@type": "Article", "headline": "合成黄山游记", "articleBody": "合成测试正文" * 50,
                "author": {"name": "合成作者"}, "datePublished": "2021-09-18",
                "review": [{"reviewBody": "合成评价", "author": {"name": "读者"}, "reviewRating": {"ratingValue": 2}}]}
        item = extract_page(html_schema(data), CTRIP, body_limit=100)["items"][0]
        self.assertEqual(item["body_scope"], "article_excerpt")
        self.assertEqual(len(item["body_text"]), 100)
        self.assertEqual(item["reviews_status"], "partial")
        self.assertIsNone(item["published_at"])
        self.assertIsNone(item["origin_observed_at"])

    def test_unknown_reviews_are_null_not_empty(self):
        for limit in (0, 5):
            item = extract_page(html_schema({"@type": "Hotel", "name": "合成酒店", "description": "仅简介"}), "https://hotels.ctrip.com/hotels/123.html", comment_limit=limit)["items"][0]
            self.assertIsNone(item["reviews"])
            self.assertEqual(item["reviews_status"], "not_observed")
            self.assertFalse(any("price" in key.lower() for key in item["facts"]))

    def test_dianping_schema_no_zero_default_for_rating(self):
        item = extract_page(html_schema({"@type": "Restaurant", "name": "合成餐厅", "address": {"streetAddress": "合成地址"}}), DP)["items"][0]
        self.assertNotIn("rating", item["facts"])
        self.assertEqual(item["facts"]["address"], "合成地址")

    def test_xhs_matches_note_id_and_approximate_count(self):
        state = {"note": {"noteDetailMap": {"64abcd000000000000000001": {"note": {"title": "测试", "desc": "合成笔记正文", "interactInfo": {"likedCount": "1.2万"}}}}}}
        html = '<script>window.__INITIAL_STATE__=' + json.dumps(state) + ';</script>'
        item = extract_page(html, XHS)["items"][0]
        self.assertEqual(item["body_text"], "合成笔记正文")
        self.assertTrue(item["metrics"]["likedCount"]["approximate"])

    def test_non_json_javascript_is_not_evaluated(self):
        html = '<title>shell</title><script>window.__INITIAL_STATE__={foo:undefined};throw "do not execute";</script>'
        item = extract_page(html, XHS)["items"][0]
        self.assertIsNone(item["body_text"])

    def test_malformed_state_is_a_gap_not_traceback(self):
        item = extract_page('<script>window.__INITIAL_STATE__={"note":null}</script>', XHS)["items"][0]
        self.assertIsNone(item["body_text"])

    def test_login_and_captcha_stop_but_login_header_is_not_gate(self):
        for html, code in (("<title>安全验证</title><p>继续</p>", "verification_required"),
                           ("<p>请先登录后查看</p>", "login_required")):
            with self.subTest(code=code), self.assertRaises(SearchError) as caught:
                extract_page(html, CTRIP)
            self.assertEqual(caught.exception.code, code)
        item = extract_page("<nav>登录 注册</nav><article>测试可读正文</article>", CTRIP)["items"][0]
        self.assertEqual(item["body_text"], "测试可读正文")

    def test_search_links_scope_and_no_match_ambiguity(self):
        html = f'<a href="{BILI}">合成视频</a><a href="{CTRIP}">外站链接</a>'
        result = extract_search(html, "https://search.bilibili.com/all?keyword=STM", "bilibili")
        self.assertEqual(len(result["items"]), 1)
        empty = extract_search("<p>empty shell</p>", "https://search.bilibili.com/all?keyword=STM", "bilibili")
        self.assertEqual(empty["status"], "parser_changed")


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        # Without this, a computer that has OpenCLI would run the search for real.
        for started in (patch("china_search.config.configuration_paths", return_value=[]),
                        patch("china_search.opencli.command_prefix", return_value=None),
                        patch("china_search.store.load", return_value=None)):
            started.start()
            self.addCleanup(started.stop)

    def test_programmatic_api_handoff_and_argument_validation(self):
        from china_search import search
        self.assertEqual(search("STM", platform="bilibili")["status"], "handoff_required")
        for kwargs in ({"platform": "wrong"}, {"limit": 0}, {"provider": "wrong"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(SearchError):
                search("STM", **kwargs)

    def test_malformed_jsonld_type_is_ignored(self):
        html = html_schema({"@type": {"bad": "type"}, "name": "bad"}, "<article>实际可读测试正文</article>")
        item = extract_page(html, CTRIP)["items"][0]
        self.assertEqual(item["body_text"], "实际可读测试正文")

    def test_nonfinite_json_metadata_does_not_break_output(self):
        html = '<script type="application/ld+json">{"@type":"Restaurant","priceRange":NaN}</script><article>正常测试正文</article>'
        result = extract_page(html, DP)
        self.assertEqual(result["items"][0]["facts"], {})
        json.dumps(result, allow_nan=False)
        with self.assertRaises(SearchError):
            ingest({"query": float("nan"), "results": []})

    def test_query_routes_to_relevant_platforms(self):
        self.assertEqual(plan("STM 教程")["platforms"], ["bilibili", "zhihu"])
        self.assertEqual(plan("高分科幻小说")["platforms"], ["douban", "zhihu"])
        self.assertEqual(plan("知乎 机械键盘")["platforms"], ["zhihu"])
        self.assertEqual(plan("合肥餐厅差评")["platforms"], ["dianping", "xiaohongshu"])
        self.assertEqual(len(plan("黄山", "all")["platforms"]), 10)
        self.assertEqual(plan("iPhone 15 多少钱")["platforms"], ["jd", "taobao", "xianyu"])
        self.assertEqual(plan("京东 显示器")["platforms"], ["jd"])

    def test_no_silent_shanghai_default(self):
        with self.assertRaises(SearchError):
            search_url("dianping", "餐厅")
        self.assertIn("/110/", search_url("dianping", "土耳其餐厅", "合肥"))

    def test_ingest_provenance_and_duplicate(self):
        result = ingest({"results": [{"url": BILI, "title": "测试", "snippet": "摘要"},
                                     {"url": BILI, "title": "测试", "body_text": "调用者提供正文"},
                                     {"url": "https://evil.test/", "title": "bad"}]})
        self.assertEqual(result["status"], "partial")
        self.assertEqual(len(result["items"]), 1)
        item = result["items"][0]
        self.assertEqual(item["body_scope"], "supplied_text")
        self.assertEqual(item["field_provenance"]["body_text"]["method"], "host_supplied")
        self.assertIsNone(item["transcript"])

    def test_native_search_exit_is_handoff_not_success(self):
        output = io.StringIO()
        with redirect_stdout(output):
            code = main(["search", "合肥 周末约会", "--platform", "xiaohongshu"])
        result = json.loads(output.getvalue())
        self.assertEqual(code, 20)
        self.assertEqual(result["items"], [])
        self.assertEqual(result["status"], "handoff_required")

    def test_tavily_explicit_key_required(self):
        with patch.dict("os.environ", {"TAVILY_API_KEY": ""}):
            with self.assertRaises(SearchError):
                tavily_search(plan("STM", "bilibili"))

    def test_provider_uses_scoped_results_as_snippets_only(self):
        calls = []
        def handler(request):
            calls.append(request)
            self.assertEqual(request.headers["Authorization"], "Bearer synthetic-test-key")
            self.assertEqual(json.loads(request.content)["include_domains"], ["bilibili.com"])
            return httpx.Response(200, json={"results": [{"url": BILI, "title": "测试", "content": "服务摘要"},
                                                         {"url": CTRIP, "title": "错误平台"}]})
        client = httpx.Client(transport=httpx.MockTransport(handler))
        with patch.dict("os.environ", {"TAVILY_API_KEY": "synthetic-test-key"}), patch("httpx.Client", return_value=client):
            result = tavily_search(plan("STM", "bilibili"))
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["items"][0]["snippet"], "服务摘要")
        self.assertIsNone(result["items"][0]["body_text"])

    def test_provider_denial_stops_other_platforms(self):
        calls = []
        def handler(request):
            calls.append(request)
            return httpx.Response(429)
        client = httpx.Client(transport=httpx.MockTransport(handler))
        with patch.dict("os.environ", {"TAVILY_API_KEY": "synthetic-test-key"}), patch("httpx.Client", return_value=client):
            result = tavily_search(plan("黄山", "all"))
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["status"], "rate_limited")


class CaptionTests(unittest.TestCase):
    def test_srt_vtt_json(self):
        for text in ('1\n00:00:01,000 --> 00:00:02,500\n合成字幕\n',
                     'WEBVTT\n\n00:01.000 --> 00:02.500 align:start\n<b>合成字幕</b>\n',
                     '{"body":[{"from":1,"to":2.5,"content":"合成字幕"}]}'):
            cues = parse_captions(text)
            self.assertEqual(cues[0], {"start": 1.0, "end": 2.5, "text": "合成字幕"})

    def test_invalid_caption_ranges_and_nonfinite_values(self):
        for text in ('00:00:05 --> 00:00:04\nwrong', '{"body":[{"from":1,"to":1e999,"content":"bad"}]}', 'description only'):
            with self.subTest(text=text), self.assertRaises(SearchError):
                parse_captions(text)

    def test_supplied_transcript_is_explicit(self):
        result = transcript_result(BILI, '00:00:01 --> 00:00:02\nsynthetic')
        self.assertEqual(result["items"][0]["transcript_status"], "provided")
        self.assertIsNone(result["items"][0]["description"])


class OpenCLITests(unittest.TestCase):
    @staticmethod
    def process(data=None, *, error=None, exit_code=0):
        payload = {"ok": True, "data": data} if error is None else {"ok": False, "error": error}
        return subprocess.CompletedProcess([], exit_code, json.dumps(payload).encode())

    def test_default_fetch_preserves_video_part_and_provenance(self):
        video = {"bvid": "BV14k4y1r76V", "title": "合成分集", "author": "作者", "description": "简介，非字幕",
                 "parts": [{"page": 1, "title": "一", "duration": 60}, {"page": 2, "title": "二", "duration": 61}]}
        url = "https://www.bilibili.com/video/BV14k4y1r76V/?p=2"
        with patch("china_search.opencli.command_prefix", return_value=["opencli"]), \
             patch("china_search.pages.read_page", return_value={"ready": True, "video": video}) as page:
            result = fetch(url)
        self.assertEqual(page.call_args.args[0], url)
        self.assertEqual(result["request"]["backend"], "opencli")
        item = result["items"][0]
        self.assertEqual(item["canonical_url"], url)
        self.assertEqual(item["author"], "作者")
        self.assertEqual(item["description"], video["description"])
        self.assertEqual(item["field_provenance"]["description"]["method"], "opencli")
        self.assertIsNone(item["body_text"])
        self.assertIsNone(item["transcript"])

    def test_unavailable_auto_falls_back_but_explicit_does_not(self):
        html = "<article>携程测试正文</article>"
        with patch("china_search.opencli.command_prefix", return_value=None), \
             patch("china_search.transport.PublicReader.get", return_value=(html, CTRIP, 200)) as http:
            self.assertEqual(fetch(CTRIP)["request"]["fallback_reason"], "dependency_missing")
            with self.assertRaisesRegex(SearchError, "找不到 OpenCLI"):
                fetch(CTRIP, backend="opencli")
        http.assert_called_once_with(CTRIP)

    def test_disconnected_bridge_hands_off_search(self):
        proc = self.process(error={"code": "BROWSER_CONNECT", "message": "extension disconnected"},
                            exit_code=69)
        with patch("china_search.opencli.command_prefix", return_value=["opencli"]), \
             patch("china_search.opencli.diagnostic_process", return_value=proc):
            result = search("粤菜", "dianping", city="合肥")
        self.assertEqual(result["status"], "handoff_required")
        self.assertEqual(result["fallback_reason"], "opencli_unavailable")
        self.assertEqual(result["items"], [])

    def test_verification_stops_auto_routes_without_leaking_child_error(self):
        proc = self.process(error={"code": "AUTH_REQUIRED", "message": "blocked by captcha TOKEN"},
                            exit_code=77)
        with patch("china_search.opencli.command_prefix", return_value=["opencli"]), \
             patch("china_search.opencli.diagnostic_process", return_value=proc), \
             patch("china_search.transport.PublicReader.get") as http:
            for operation in (lambda: fetch(DP), lambda: search("餐厅", "dianping", city="合肥")):
                with self.assertRaises(SearchError) as ctx:
                    operation()
                self.assertEqual(ctx.exception.code, "verification_required")
                self.assertNotIn("TOKEN", str(ctx.exception))
        http.assert_not_called()

    def test_ctrip_rejects_redirect_and_closes_owned_session(self):
        page = {"ready": True, "url": CTRIP.replace("4032520", "9999999"), "title": "其他游记", "body": "不应混入结果"}
        replies = [self.process("navigating"), self.process(page), self.process("Browser session tab lease released")]
        with patch("china_search.opencli.command_prefix", return_value=["opencli"]), \
             patch("china_search.opencli.diagnostic_process", side_effect=replies) as invoke:
            with self.assertRaises(SearchError) as ctx:
                fetch(CTRIP, backend="opencli")
        self.assertEqual(ctx.exception.code, "permission_denied")
        commands = [call.args[0] for call in invoke.call_args_list]
        self.assertEqual([command[3] for command in commands], [commands[0][3]] * 3)
        self.assertEqual(commands[-1][-1], "close")

    def test_search_requires_city_and_keeps_only_search_card_fields(self):
        proc = self.process([{"shop_id": "abc123", "name": "测试分店", "rating": 4.2,
                              "reviews": 44, "price": 48}])
        with patch("china_search.opencli.command_prefix", return_value=["opencli"]), \
             patch("china_search.opencli.diagnostic_process", return_value=proc) as invoke:
            self.assertEqual(search("餐厅", "dianping")["status"], "handoff_required")
            result = search("--help", "dianping", city_id=110)
        invoke.assert_called_once()
        self.assertEqual(invoke.call_args.args[0][-6:], ["--city", "110", "--limit", "15", "--", "--help"])
        self.assertEqual(result["provider"], "opencli")
        item = result["items"][0]
        self.assertEqual(item["original_url"], DP)
        self.assertEqual(item["facts"]["rating"]["review_count"]["value"], 44)
        self.assertIsNone(item["facts"]["rating"]["review_count"]["approximate"])
        self.assertEqual(item["facts"]["price_per_person"], {"value": 48, "currency": "CNY"})
        self.assertIsNone(item["reviews"])


if __name__ == "__main__":
    unittest.main()

"""Cache, cooldown, queue, partial coverage and the new site readers."""
import contextlib
import io
import json
import threading
import time
import unittest
from unittest.mock import patch

from support import OfflineRuntime
from china_search import cli, douban, opencli, pages, service, store, tieba, zhihu
from china_search.core import SearchError, batch, new_item, validate_url, identity

ANSWER = "https://www.zhihu.com/question/19922076/answer/16757866"


def answer(title="示例回答"):
    item = new_item(ANSWER, "opencli_browser_search")
    item["title"] = title
    return batch([item], "ok")


class ServiceTests(OfflineRuntime, unittest.TestCase):
    def test_repeat_is_answered_from_cache_and_refresh_reads_again(self):
        with patch.object(zhihu, "search", side_effect=lambda *a, **k: answer()) as live:
            first = service.search("zhihu", "合肥 书店")
            second = service.search("zhihu", " 合肥 书店 ")
            self.assertEqual(live.call_count, 1)
            service.search("zhihu", "合肥 书店", refresh=True)
            self.assertEqual(live.call_count, 2)
        self.assertNotIn("cache", first)
        self.assertTrue(second["cache"]["hit"])
        self.assertEqual(first["items"], second["items"])

    def test_cached_search_still_validates_parameters(self):
        with patch.object(zhihu, "search", return_value=answer()) as live:
            self.assertEqual(service.search("zhihu", "合肥 书店")["status"], "ok")
            self.assertEqual(service.search("zhihu", "合肥 书店", near="地标")["status"], "invalid_input")
        live.assert_called_once()

    def test_failed_read_returns_the_earlier_result_with_a_clear_mark(self):
        with patch.object(zhihu, "search", return_value=answer()):
            service.search("zhihu", "合肥 书店")
        with patch.object(zhihu, "search", side_effect=SearchError("opencli_timeout", "页面没有打开。")):
            result = service.search("zhihu", "合肥 书店", refresh=True)
            unknown = service.search("zhihu", "没有搜过")
        self.assertEqual(result["status"], "partial")
        self.assertTrue(result["cache"]["stale"])
        self.assertEqual(result["reason_codes"][0], "stale_cache")
        self.assertEqual(result["errors"][0]["code"], "opencli_timeout")
        self.assertIn("实时读取失败", result["limitations"][0])
        self.assertEqual((unknown["status"], unknown["items"]), ("opencli_timeout", []))
        self.assertTrue(unknown["errors"][0]["suggestion"])

    def test_old_results_expire(self):
        with patch.object(zhihu, "search", return_value=answer()):
            service.search("zhihu", "合肥 书店")
        later = time.time() + store.STALE_S + 5
        with patch.object(store.time, "time", return_value=later), \
             patch.object(zhihu, "search", side_effect=SearchError("opencli_timeout", "x")):
            self.assertEqual(service.search("zhihu", "合肥 书店")["status"], "opencli_timeout")

    def test_empty_and_failed_results_are_not_kept(self):
        with patch.object(zhihu, "search", side_effect=[batch([], "no_match"), answer()]) as live:
            self.assertEqual(service.search("zhihu", "合肥 书店")["status"], "no_match")
            self.assertEqual(service.search("zhihu", "合肥 书店")["status"], "ok")
        self.assertEqual(live.call_count, 2)

    def test_rate_limit_pauses_only_that_site(self):
        with patch.object(zhihu, "search", side_effect=SearchError("rate_limited", "太频繁")) as limited, \
             patch.object(tieba, "search", return_value=batch([], "no_match")):
            service.search("zhihu", "一")
            blocked = service.search("zhihu", "二")
            self.assertEqual(service.search("tieba", "二")["status"], "no_match")
        self.assertEqual(limited.call_count, 1)
        self.assertEqual(blocked["status"], "rate_limited")
        self.assertEqual(blocked["reason_codes"], ["local_cooldown"])
        self.assertGreater(blocked["errors"][0]["retry_after_s"], 100)

    def test_storage_fault_never_fails_a_search(self):
        with patch.object(store, "connect", side_effect=OSError("disk")), patch.object(zhihu, "search", return_value=answer()), \
             self.assertLogs(store.logger):
            self.assertEqual(service.search("zhihu", "合肥 书店")["status"], "ok")

    def test_overlapping_same_question_reads_the_site_once(self):
        entered, release = threading.Event(), threading.Event()

        def slow(*args, **kwargs):
            entered.set()
            release.wait(3)
            return answer()
        results = []
        with patch.object(zhihu, "search", side_effect=slow) as live:
            workers = [threading.Thread(target=lambda: results.append(service.search("zhihu", "合肥 书店"))) for _ in range(2)]
            workers[0].start()
            entered.wait(3)
            workers[1].start()
            time.sleep(0.4)
            release.set()
            for worker in workers:
                worker.join(5)
        self.assertEqual(live.call_count, 1)
        self.assertEqual([result["status"] for result in results], ["ok", "ok"])

    def test_bad_input_never_reaches_the_browser(self):
        with patch.object(service.bridge, "ensure_ready", side_effect=AssertionError("browser used")):
            self.assertEqual(service.search("dianping", "粤菜")["reason_codes"], ["city_required"])
            self.assertEqual(service.search("zhihu", "x", near="地标")["status"], "invalid_input")
            self.assertEqual(service.fetch("https://example.com/")["status"], "invalid_url")
            self.assertEqual(service.price_sample("watch_missing")["status"], "invalid_input")

    def test_many_sites_keep_results_when_one_fails(self):
        with patch.object(zhihu, "search", return_value=answer()), \
             patch.object(tieba, "search", side_effect=SearchError("login_required", "需要登录")):
            result = service.search_many("合肥 书店", ["zhihu", "tieba"])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual([(entry["platform"], entry["status"]) for entry in result["coverage"]],
                         [("zhihu", "ok"), ("tieba", "login_required")])
        self.assertIn("Edge", result["coverage"][1]["error"]["suggestion"])

    def test_many_sites_report_what_was_not_reached(self):
        with patch.object(zhihu, "search", return_value=answer()), patch.object(tieba, "search") as skipped:
            result = service.search_many("合肥 书店", ["zhihu", "tieba"], start_before=-1)
        skipped.assert_not_called()
        self.assertEqual(result["remaining_platforms"], ["tieba"])
        self.assertEqual(result["status"], "partial")


class CliTests(OfflineRuntime, unittest.TestCase):
    def command(self, *arguments):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = cli.main(list(arguments))
        return code, json.loads(output.getvalue())

    def test_search_reads_the_site_and_hands_off_only_without_opencli(self):
        with patch.object(zhihu, "search", return_value=answer()):
            code, result = self.command("search", "合肥 书店", "--platform", "zhihu")
        self.assertEqual((code, result["items"][0]["platform"]), (0, "zhihu"))
        with patch.object(opencli, "command_prefix", return_value=None):
            code, result = self.command("search", "合肥 咖啡", "--platform", "zhihu")
        self.assertEqual((code, result["status"], result["fallback_reason"]), (20, "handoff_required", "dependency_missing"))
        self.assertIn("site:zhihu.com", result["search_plan"]["searches"][0]["query"])


class SiteReaderTests(unittest.TestCase):
    def test_links_have_stable_identities(self):
        for url, expected in {
            ANSWER + "?utm_source=x": ("zhihu", "16757866", ANSWER),
            "https://zhuanlan.zhihu.com/p/123?share=1": ("zhihu", "123", "https://zhuanlan.zhihu.com/p/123"),
            "https://tieba.baidu.com/p/5252655260?pn=2": ("tieba", "5252655260", "https://tieba.baidu.com/p/5252655260"),
            "https://book.douban.com/subject/2567698/?from=x": ("douban", "2567698", "https://book.douban.com/subject/2567698"),
        }.items():
            with self.subTest(url=url):
                checked, platform = validate_url(url)
                self.assertEqual((platform, *identity(checked, platform)), expected)
        with self.assertRaises(SearchError):
            validate_url("https://www.baidu.com/s?wd=x")

    def test_zhihu_search_keeps_votes_and_skips_unreadable_links(self):
        rows = [{"title": "付费专栏", "url": "https://www.zhihu.com/market/paid_column/1"},
                {"title": "合肥有哪些特色书店？", "url": ANSWER, "snippet": "摘要", "author": "作者", "votes": "1.2 万", "date": "2020-04-17"}]
        with patch.object(pages, "read_page", return_value={"rows": rows}):
            result = zhihu.search("合肥 书店", 5)
        item, = result["items"]
        self.assertEqual((item["kind"], item["metrics"]["upvote"]["value"], item["published_at_raw"]), ("answer", 12000, "2020-04-17"))
        self.assertIsNone(item["body_text"])

    def test_zhihu_question_and_missing_answer(self):
        rows = [{"id": "1", "author": "甲", "content": "长" * 5000, "votes": "3", "created": "2014-08-04T05:59:39.000Z"}]
        page = {"title": "问题", "total": "51", "answers": rows}
        with patch.object(pages, "read_page", return_value=page):
            result = zhihu.fetch("https://www.zhihu.com/question/9")
        self.assertEqual([item["kind"] for item in result["items"]], ["question", "answer"])
        self.assertEqual(result["items"][1]["body_scope"], "article_excerpt")
        self.assertEqual(result["reason_codes"], ["visible_answers_only"])
        with patch.object(pages, "read_page", return_value={**page, "answers": []}), self.assertRaises(SearchError):
            zhihu.fetch(ANSWER)

    def test_douban_rating_details_and_category(self):
        page = {"title": "三体", "rating": "8.9", "votes": "520166", "info": "作者: 刘慈欣\nISBN: 9787536692930", "intro": "简介",
                "comments": [{"text": "短评", "author": "读者", "rating": "力荐"}]}
        with patch.object(pages, "read_page", return_value=page):
            result = douban.fetch("https://book.douban.com/subject/2567698/")
        facts = result["items"][0]["facts"]
        self.assertEqual((facts["rating"]["raw"], facts["rating"]["scale_raw"]), ("8.9", "10"))
        self.assertEqual(facts["details"]["ISBN"], "9787536692930")
        self.assertEqual(result["items"][0]["reviews"][0]["rating_raw"], "力荐")
        self.assertEqual([douban.choose_kind(q) for q in ("三体", "三体 小说", "周杰伦 专辑")], ["movie", "book", "music"])
        self.assertEqual(douban.search_word("豆瓣 三体 图书"), "三体")

    def test_tieba_thread_without_text_says_so(self):
        page = {"title": "帖子", "content": "", "floors": [{"content": "二楼", "floor": "2"}], "total": "11"}
        with patch.object(pages, "read_page", return_value=page):
            item, = tieba.fetch("https://tieba.baidu.com/p/5252655260")["items"]
        self.assertIsNone(item["body_text"])
        self.assertIn("首楼没有可读文字，可能只有图片。", item["limitations"])
        self.assertEqual(item["reviews"][0]["floor"], "2")


if __name__ == "__main__":
    unittest.main()

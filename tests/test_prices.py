"""Regressions for product identity, price semantics and durable sampling."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from china_search import api, marketplace, opencli, pages, prices
from china_search.core import SearchError

ROW = {"item_id": "1234567890123", "title": "PS5 艾尔登法环 中文光盘", "price": "¥180",
       "url": "https://www.goofish.com/item?id=1234567890123"}


class ProductTests(unittest.TestCase):
    def test_routes_reject_untrusted_hosts_and_duplicate_ids(self):
        for url in ("https://www.goofish.com.evil.test/item?id=123", "https://localhost/item?id=123",
                    "http://127.0.0.1/item?id=123", "https://www.goofish.com/personal?id=123",
                    "https://www.goofish.com/item?id=123&id=456", "https://s.taobao.com/item.htm?id=123"):
            with self.subTest(url=url), self.assertRaises(SearchError):
                marketplace.product_route(url)

    def test_amount_requires_unambiguous_full_string(self):
        for raw in ("1??9.??", "100-200", "99起", "定金20", "¥20/月", "nan", 0, float("inf"), True):
            self.assertIsNone(marketplace.price(raw, "search_card")["amount"], raw)
        self.assertEqual(marketplace.price("¥129.90", "search_card")["amount"], 129.9)

    def test_public_api_search_and_fetch_read_one_page_each(self):
        row = {"id": ROW["item_id"], "text": ROW["title"], "price": "180", "seller": "private-test-user"}
        with patch.object(pages, "read_page", return_value={"rows": [row], "filtered": [row]}) as run:
            result = api.search("PS5 艾尔登法环", "xianyu")
        self.assertEqual(result["items"][0]["facts"]["display_price"]["amount"], 180)
        self.assertNotIn("private-test-user", str(result))
        run.assert_called_once()
        detail = {**row, "title": ROW["title"], "description": "光盘正常", "seller_id": "private-test-user", "status": "已售出"}
        with patch.object(pages, "read_page", return_value={"item": detail}):
            item = api.fetch(ROW["url"])["items"][0]
        self.assertIsNone(item["facts"]["display_price"]["amount"])
        self.assertNotIn("private-test-user", str(item))
        wrong = {**ROW, "item_id": "9999999999"}
        with self.assertRaises(SearchError):
            marketplace.product_item(wrong, "xianyu", "item_detail", requested_url=ROW["url"])

    def test_detail_keeps_identity_and_marks_an_unread_price(self):
        url = "https://detail.tmall.com/item.htm?id=1234567890123"
        page = {"item": {"id": "1234567890123", "title": "重力星球 K98 键盘", "price": "705", "shop": "重力星球旗舰店", "variants": ["K98", "K98 PRO"]}}
        with patch.object(pages, "read_page", return_value=page):
            item = marketplace.fetch_product(url)["items"][0]
        self.assertEqual((item["facts"]["display_price"]["amount"], item["facts"]["display_price"]["sku_verified"]), (705, False))
        self.assertIn("品牌旗舰店", item["assessment"]["reasons"])
        self.assertTrue(any("多个规格" in text for text in item["limitations"]))
        with patch.object(pages, "read_page", return_value={"item": {**page["item"], "price": ""}}):
            self.assertIsNone(marketplace.fetch_product(url)["items"][0]["facts"]["display_price"]["amount"])
        with patch.object(pages, "read_page", return_value={"item": {**page["item"], "id": "9"}}), self.assertRaises(SearchError):
            marketplace.fetch_product(url)

    def test_verification_never_becomes_no_match(self):
        self.assertEqual(opencli.command_error("EMPTY_RESULT", "blocked by verification or risk control", 66).code,
                         "verification_required")


class PriceHistoryTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "prices.sqlite3"
        created = prices.watch("create", query="PS5 艾尔登法环", required_terms=["PS5", "中文"],
                               excluded_terms=["空盒", "租赁"], interval_minutes=60, path=self.path)
        self.watch_id = created["watches"][0]["watch_id"]

    def response(self, amount="¥180", extra=None):
        items = [marketplace.product_item({**ROW, "price": amount}, "xianyu", "search_card")]
        if extra:
            items.append(marketplace.product_item(extra, "xianyu", "search_card"))
        return {"status": "partial", "items": items}

    def test_failed_run_can_be_repeated_before_the_next_interval(self):
        start = 1800000000
        failing = patch.object(marketplace, "search_products", side_effect=SearchError("login_required", "需要登录"))
        with patch.object(prices.time, "time", return_value=start), failing:
            prices.sample(self.watch_id, path=self.path)
        with patch.object(prices.time, "time", return_value=start + 30), failing as upstream:
            self.assertTrue(prices.sample(self.watch_id, path=self.path)["cached"])
        upstream.assert_not_called()
        with patch.object(prices.time, "time", return_value=start + 180), \
             patch.object(marketplace, "search_products", return_value=self.response()):
            self.assertEqual(prices.sample(self.watch_id, path=self.path)["status"], "partial")
        self.assertEqual(len(prices.history(self.watch_id, path=self.path)["runs"]), 1)

    def test_retry_is_idempotent_and_failures_remain_gaps(self):
        start = 1800000000
        with patch.object(prices.time, "time", return_value=start), \
             patch.object(marketplace, "search_products", return_value=self.response()) as upstream:
            first = prices.sample(self.watch_id, path=self.path)
            retry = prices.sample(self.watch_id, path=self.path)
        upstream.assert_called_once()
        self.assertTrue(retry["cached"])
        self.assertEqual(first["snapshot_id"], retry["snapshot_id"])
        error = SearchError("verification_required", "需要验证")
        with patch.object(prices.time, "time", return_value=start + 3601), \
             patch.object(marketplace, "search_products", side_effect=error):
            failure = prices.sample(self.watch_id, path=self.path)
        self.assertEqual(failure["status"], "verification_required")
        with patch.object(prices.time, "time", return_value=start + 7202), \
             patch.object(marketplace, "search_products", return_value=self.response("¥160")):
            third = prices.sample(self.watch_id, path=self.path)
        self.assertEqual(third["comparison"]["same_listing_changes"][0]["delta"], -20)
        self.assertEqual(third["comparison"]["previous_observed_at"], first["observed_at"])
        runs = prices.history(self.watch_id, path=self.path)["runs"]
        self.assertEqual(len(runs), 3)
        self.assertEqual(runs[1]["status"], "verification_required")
        self.assertEqual(third["statistics"]["median"], 160)

    def test_filters_and_sample_changes_are_not_same_listing_changes(self):
        excluded = {**ROW, "item_id": "9999999999999", "url": "https://www.goofish.com/item?id=9999999999999",
                    "title": "PS5 中文空盒", "price": "¥10"}
        with patch.object(marketplace, "search_products", return_value=self.response(extra=excluded)):
            result = prices.sample(self.watch_id, path=self.path)
        self.assertEqual(result["statistics"]["sample_size"], 1)
        self.assertEqual(result["excluded"][0]["reason"], "excluded_term")
        self.assertEqual(result["comparison"]["same_listing_changes"], [])

    def test_watch_identity_pause_resume_and_invalid_bounds(self):
        again = prices.watch("create", query="PS5 艾尔登法环", required_terms=["中文", "PS5"],
                             excluded_terms=["租赁", "空盒"], interval_minutes=60, path=self.path)
        self.assertEqual(again["watches"][0]["watch_id"], self.watch_id)
        prices.watch("pause", watch_id=self.watch_id, path=self.path)
        with self.assertRaises(SearchError) as captured:
            prices.sample(self.watch_id, path=self.path)
        self.assertEqual(captured.exception.code, "watch_paused")
        prices.watch("resume", watch_id=self.watch_id, path=self.path)
        self.assertTrue(prices.history(self.watch_id, path=self.path)["active"])
        with self.assertRaises(SearchError):
            prices.watch("create", query="phone", min_price=float("nan"), path=self.path)

    def test_earlier_watch_keeps_its_id_and_way_of_sampling(self):
        common = {"platform": "xianyu", "query": "旧监控", "url": None, "required_terms": [], "excluded_terms": [], "min_price": None, "max_price": None,
                  "target_price": None, "city": None, "sample_limit": 10, "interval_minutes": 1440}
        encoded, earlier = prices.definition(common)
        with closing(prices.connect(self.path)) as db:
            db.execute("INSERT INTO price_watches(id, config, created_at) VALUES (?, ?, ?)", (earlier, encoded, "2026-12-01T00:00:00+00:00"))
        self.assertEqual(prices.watch("create", query="旧监控", path=self.path)["watches"][0]["watch_id"], earlier)
        with patch.object(marketplace, "search_products", return_value=self.response()) as upstream:
            prices.sample(earlier, path=self.path)
            prices.sample(self.watch_id, path=self.path)
        old, new = [call.kwargs["prefs"] for call in upstream.call_args_list]
        self.assertEqual((old.sort, old.seller, new.sort, new.seller), ("site", "any", "best", "personal"))
        official = prices.watch("create", platform="jd", query="显示器", seller="self_operated", path=self.path)["watches"][0]
        self.assertEqual((official["platform"], official["seller"]), ("jd", "self_operated"))
        with self.assertRaises(SearchError):
            prices.watch("create", platform="taobao", query="显示器", seller="personal", path=self.path)

    def test_suspicious_listings_stay_out_of_the_statistics(self):
        response = self.response()
        response["items"][0]["assessment"] = {"suspicious": "price_outlier", "relevance": 1}
        with patch.object(marketplace, "search_products", return_value=response):
            result = prices.sample(self.watch_id, path=self.path)
        self.assertEqual((result["status"], result["excluded"][0]["reason"]), ("insufficient_samples", "price_outlier"))

    def test_concurrent_sampling_reserves_before_external_call(self):
        entered, release = threading.Event(), threading.Event()
        def delayed(*args, **kwargs):
            entered.set()
            release.wait(5)
            return self.response()
        with patch.object(marketplace, "search_products", side_effect=delayed) as upstream, ThreadPoolExecutor(2) as pool:
            first = pool.submit(prices.sample, self.watch_id, path=self.path)
            self.assertTrue(entered.wait(5))
            try:
                with self.assertRaises(SearchError) as captured:
                    prices.sample(self.watch_id, path=self.path)
                self.assertEqual(captured.exception.code, "busy")
            finally:
                release.set()
            self.assertEqual(first.result()["statistics"]["sample_size"], 1)
        upstream.assert_called_once()

    def test_abandoned_run_has_bounded_recovery(self):
        start = 1800000000
        with closing(prices.connect(self.path)) as db:
            db.execute("INSERT INTO price_runs(watch_id,slot,started_at) VALUES (?,?,?)",
                       (self.watch_id, start // 3600, "2027-01-15T08:00:00+00:00"))
        # More than one interval after that exact UTC start.
        with patch.object(prices.time, "time", return_value=1800007200), \
             patch.object(marketplace, "search_products", return_value=self.response()):
            result = prices.sample(self.watch_id, path=self.path)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(prices.history(self.watch_id, path=self.path)["runs"][1]["status"], "interrupted")


if __name__ == "__main__":
    unittest.main()

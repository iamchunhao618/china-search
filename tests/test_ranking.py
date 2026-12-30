"""Ordering by evidence: relevance, advertising, sellers, prices and what the user asked for."""
import unittest
from unittest.mock import patch

from support import OfflineRuntime
from china_search import content_quality, goods_quality, marketplace, pages, ratings, service, zhihu
from china_search.content_quality import Document
from china_search.core import SearchError, new_item
from china_search.goods_quality import Offer
from china_search.ranking import Preferences, Query, preferences, relevance

NOW = 1_798_000_000
LIVED = "我自己用了八个月，周末都在用。低温煎鱼会粘，清洗有点麻烦，299 元买的，5 升容量够三个人。"
ADVERT = "国货之光，专利技术，0涂层，食品级材质，高颜值！闭眼入，橱窗下单领优惠券，私信我进群。"


def note(name, body, **values):
    return Document({"id": name}, values.pop("title", "空气炸锅推荐"), body, author=name, created=NOW - 86400, likes=100, saves=40, **values)


def names(entries):
    return [entry.item["id"] for entry in entries]


class ContentTests(unittest.TestCase):
    def rank(self, *documents, **options):
        return content_quality.rank(list(documents), "空气炸锅 推荐", moment=NOW, **options)

    def test_lived_experience_leads_and_the_advertisement_names_its_signs(self):
        ranked = self.rank(note("advert", ADVERT), note("lived", LIVED))
        self.assertEqual(names(ranked), ["lived", "advert"])
        advert = ranked[1].assessment()
        self.assertEqual(advert["commercial"], "likely")
        self.assertTrue(advert["commercial_signs"])
        self.assertNotIn("commercial", ranked[0].assessment())

    def test_claiming_no_advertising_earns_nothing(self):
        plain, denied = self.rank(note("a", ADVERT)), self.rank(note("a", ADVERT + "纯分享无广。"))
        self.assertLessEqual(denied[0].score, plain[0].score + 1)
        self.assertIn("作者自称无广告，无法核实", denied[0].assessment()["commercial_signs"])

    def test_user_decides_what_happens_to_promotions(self):
        documents = lambda: (note("advert", ADVERT), note("lived", LIVED))
        self.assertEqual(names(self.rank(*documents(), promotions="hide")), ["lived"])
        kept = {entry.item["id"]: entry for entry in self.rank(*documents(), promotions="keep")}
        self.assertNotIn("commercial", kept["advert"].families)
        self.assertEqual(kept["advert"].assessment()["commercial"], "likely")

    def test_popularity_cannot_make_up_for_being_off_topic(self):
        other = Document({"id": "other"}, "周末去哪玩", "公园散步", author="x", likes=900000, saves=500000, created=NOW)
        self.assertEqual(names(self.rank(other, note("lived", LIVED), note("b", "空气炸锅尺寸说明"))) [-1], "other")

    def test_views_without_any_talk_look_bought(self):
        videos = [Document({"id": str(index)}, "空气炸锅推荐", "空气炸锅横评", author=str(index), media="video", views=200000, likes=6000, saves=2000, replies=300, talk=1200, created=NOW) for index in range(5)]
        videos.append(Document({"id": "bought"}, "空气炸锅推荐", "空气炸锅横评", author="z", media="video", views=1056000, likes=188656, saves=7806, replies=20, talk=20, created=NOW))
        ranked = self.rank(*videos)
        self.assertEqual(names(ranked)[-1], "bought")
        self.assertIn("投放流量", "".join(ranked[-1].assessment()["commercial_signs"]))

    def test_copy_that_sells_the_one_product_it_talks_about(self):
        copy = "前段时间我入手了一款漫游 H20Pro，用了一个月。H20 Pro 的油炸效果不错，H20 清洗也方便。总之漫游 H20Pro 值得考虑。"
        review = "我自费买了 15 款，用了两年。K5 容量够但清洗麻烦，K5 会粘；M7 安静，M7 偏贵；T9 坏了，T9 已经退了。"
        documents = lambda: (note("copy", copy, goods=3, read=True), note("review", review, goods=3, read=True))
        copied, reviewed = (next(entry for entry in self.rank(*documents()) if entry.author == name) for name in ("copy", "review"))
        self.assertIn("带商品卡，全文基本只推一款产品", copied.assessment()["commercial_signs"])
        self.assertLessEqual(copied.families.get("experience", 0), 0)
        self.assertNotIn("只推一款", "".join(reviewed.assessment()["commercial_signs"]))
        self.assertEqual(names(self.rank(*documents())), ["review", "copy"])
        # The same words without anything for sale are an ordinary review of one product.
        self.assertNotIn("commercial", self.rank(note("copy", copy, read=True))[0].assessment())

    def test_what_counts_as_one_product(self):
        self.assertEqual(content_quality.one_product("Thor 降噪好，Thor 续航长，推荐 Thor，支持 LDAC、LDAC 和 52dB"), "thor")
        self.assertIsNone(content_quality.one_product("每天背 list 1，复习 list 2，再背 list 3，list 都要打勾"))
        self.assertIsNone(content_quality.one_product("K5 好，K5 贵，K5 重；M7 轻，M7 吵，M7 便宜"))
        self.assertIsNone(content_quality.one_product("Thor，Thor，Thor。" + "这里在讲别的事情。" * 400))

    def test_a_long_first_hand_article_is_recognised(self):
        article = "我花了一年，自费实测了 15 把，退了 6 把。" + "这里写参数和结构。" * 600 + "我用了大半年 A2，后来又退了。去年买了 B3，坐过两款旧的。"
        remarks, weight = content_quality.lived_through(article)
        self.assertGreaterEqual(remarks, 4)
        self.assertGreater(weight, 0)
        self.assertLess(content_quality.lived_through("这里写参数和结构。" * 600)[1], 0)

    def test_another_everyday_name_counts_as_the_subject(self):
        titles = ["减肥的尽头是什么", "怎么迈出减肥的第一步", "减肥总是坚持不了", "减脂餐怎么做", "健身一年没效果", "周末去哪玩"]
        fields = [((title, 1.0),) for title in titles]
        learnt = relevance(Query.parse("减脂 经验"), fields, learn_names=True)
        self.assertGreater(min(learnt[:3]), 0.5)
        self.assertGreater(learnt[3], learnt[0])
        self.assertEqual(learnt[5], 0)
        self.assertEqual(relevance(Query.parse("减脂 经验"), fields)[0], 0)  # Goods keep to the exact word.

    def test_explicit_sorts_are_followed(self):
        old = note("old", LIVED)
        old.created, old.likes = NOW - 9e7, 5000
        self.assertEqual(names(self.rank(old, note("new", ADVERT), sort="latest")), ["new", "old"])
        self.assertEqual(names(self.rank(note("new", ADVERT), old, sort="popular")), ["old", "new"])
        self.assertEqual(names(self.rank(note("new", ADVERT), old, sort="site")), ["new", "old"])

    def test_zhihu_answers_and_articles_both_carry_the_notice(self):
        answer = {"title": "怎么选空气炸锅？", "answers": [{"id": "5", "author": "甲", "content": "推荐这几款。" * 40, "goods": 4}]}
        article = {"title": "空气炸锅选购", "author": "乙", "content": "推荐这几款。" * 40, "goods": 9, "promoted": True}
        for url, page in (("https://www.zhihu.com/question/9/answer/5", answer), ("https://zhuanlan.zhihu.com/p/7", article)):
            with self.subTest(url=url), patch.object(pages, "read_page", return_value=page):
                item = zhihu.fetch(url)["items"][0]
            self.assertIn(item["assessment"]["commercial"], ("possible", "likely"))
            self.assertTrue(item["limitations"][0].startswith("提示："))
            self.assertIn("个商品卡", "".join(item["assessment"]["commercial_signs"]))
        clean = {"title": "问题", "answers": [{"id": "5", "author": "甲", "content": LIVED}]}
        with patch.object(pages, "read_page", return_value=clean):
            item = zhihu.fetch("https://www.zhihu.com/question/9/answer/5")["items"][0]
        self.assertFalse(any(text.startswith("提示：") for text in item["limitations"]))


class QueryTests(unittest.TestCase):
    def test_models_match_whole_and_short_forms_count(self):
        phone = Query.parse("iPhone 15 256G", goods=True)
        right, wrong = relevance(phone, [(("苹果 iPhone 15 256GB 黑色", 1.0),), (("iPhone 150 手机支架", 1.0),)])
        self.assertGreater(right, 0.95)
        self.assertLess(wrong, right - 0.3)
        self.assertGreater(relevance(Query.parse("敏感肌 防晒"), [(("敏肌防晒合集", 1.0),)])[0], 0.7)

    def test_the_asked_model_is_a_condition_and_not_a_matter_of_degree(self):
        query = Query.parse("罗技 G304 鼠标", goods=True)
        for title, lacking in (("罗技G502 HERO 游戏鼠标", True), ("罗技 M196 无线鼠标", True), ("罗技304无线鼠标", False), ("罗技G304无线鼠标", False)):
            with self.subTest(title=title):
                self.assertEqual(goods_quality.lacks_model(Offer({}, title), query), lacking)
        self.assertFalse(goods_quality.lacks_model(Offer({}, "苹果 iPhone15 国行"), Query.parse("iPhone 15 128G", goods=True)))

    def test_one_letter_makes_another_model(self):
        cases = {("罗技 G304 鼠标", "罗技 G304 X无线鼠标"): "x", ("罗技 G304 鼠标", "罗技G304无线鼠标 g304x秒鲨"): None, ("罗技 G304X", "罗技 G304 X无线鼠标"): None,
                 ("iPhone 16", "苹果iPhone 16e 128G"): "e", ("iPhone 16", "iPhone16Pro 256G"): "pro", ("iPhone 16", "iPhone16 128G"): None,
                 ("RTX 4060", "七彩虹RTX4060Ti 显卡"): "ti", ("海报 60", "海报 60 x 90"): None, ("小米 14", "小米14 全网通"): None}
        for (query, title), expected in cases.items():
            with self.subTest(query=query, title=title):
                self.assertEqual(goods_quality.wrong_variant(title, Query.parse(query, goods=True)), expected)
        found = lambda query, title: relevance(Query.parse(query, goods=True), [((title, 1.0),)])[0]
        self.assertEqual(found("iPhone 16", "苹果 iPhone16 128G"), 1.0)
        self.assertEqual(found("罗技 G304X", "罗技 G304 X无线鼠标"), 1.0)
        self.assertLess(found("iPhone 15", "iPhone 13 A15芯片"), 0.6)
        self.assertEqual(found("iPhone 15", "mbp15寸笔记本"), 0)

    def test_wording_in_the_query_becomes_a_setting_and_arguments_win(self):
        query, prefs = preferences("罗技 G304 鼠标 200元以内 按销量", "taobao")
        self.assertEqual((query, prefs.sort, prefs.max_price), ("罗技 G304 鼠标", "sales", 200))
        self.assertEqual(preferences("机械键盘 100-300元", "xianyu")[1].key(), {"sort": "best", "seller": "personal", "min_price": 100, "max_price": 300, "promotions": "demote"})
        self.assertEqual(preferences("显示器 自营 最便宜", "jd", sort="sales")[1].sort, "sales")
        # A model number or a book title is not a price, and other sites have no sellers.
        self.assertEqual(preferences("RTX 4060-4070 对比", "taobao")[1].max_price, None)
        self.assertEqual(preferences("旗舰店 探店", "xiaohongshu")[0], "旗舰店 探店")

    def test_unsupported_preferences_are_named(self):
        for platform, options in (("zhihu", {"sort": "sales"}), ("taobao", {"seller": "personal"}), ("zhihu", {"min_price": 3}), ("jd", {"min_price": 9, "max_price": 3})):
            with self.subTest(platform=platform, options=options), self.assertRaises(SearchError):
                preferences("x", platform, **options)


class GoodsTests(unittest.TestCase):
    def offers(self, *rows):
        return [Offer({"id": name}, title, price, **values) for name, title, price, values in rows]

    def usual(self, count=6, title="罗技 G304 无线鼠标"):
        return [(f"u{index}", title, 150 + index * 5, {"sales": 500, "seller": f"s{index}"}) for index in range(count)]

    def test_accessories_lures_and_other_models_go_last(self):
        rows = [("cheap", "罗技 G304 无线鼠标", 9.9, {}), ("feet", "适用罗技 G304 鼠标脚贴", 12, {}), ("lure", "罗技 G304 无线鼠标 标价不是实价 私聊", 150, {}), *self.usual()]
        ranked = goods_quality.rank(self.offers(*rows), "罗技 G304 鼠标", "taobao", moment=NOW)
        self.assertEqual(set(names(ranked)[-3:]), {"cheap", "feet", "lure"})
        found = {entry.item["id"]: entry.assessment().get("suspicious") for entry in ranked}
        self.assertEqual((found["cheap"], found["feet"], found["lure"], found["u0"]), ("price_outlier", "accessory", "lure", None))
        phones = goods_quality.rank(self.offers(("max", "iPhone 15 Pro Max 256G", 5000, {}), ("plain", "iPhone 15 256G", 3000, {})), "iPhone 15 256G", "jd", moment=NOW)
        self.assertEqual((names(phones), phones[1].assessment()["variant"]), (["plain", "max"], "promax"))

    def test_lowest_price_sort_skips_the_bait(self):
        rows = [("bait", "罗技 G304 无线鼠标", 1, {}), *self.usual()]
        ranked = goods_quality.rank(self.offers(*rows), "罗技 G304 鼠标", "taobao", Preferences(sort="price_asc"), moment=NOW)
        self.assertEqual((names(ranked)[0], names(ranked)[-1]), ("u0", "bait"))

    def test_retail_prefers_demand_and_the_brand_shop_but_not_an_advert(self):
        rows = [("ad", "罗技 G304 无线鼠标", 160, {"advert": True, "sales": 30}), ("flag", "罗技 G304 无线鼠标", 165, {"flagship": True, "sales": 20000, "sales_text": "2万+人付款"}), *self.usual()]
        ranked = goods_quality.rank(self.offers(*rows), "罗技 G304 鼠标", "taobao", moment=NOW)
        self.assertEqual(names(ranked)[0], "flag")
        self.assertIn("品牌旗舰店", ranked[0].assessment()["reasons"])
        self.assertGreater(names(ranked).index("ad"), 4)
        self.assertNotIn("ad", names(goods_quality.rank(self.offers(*rows), "罗技 G304 鼠标", "taobao", Preferences(promotions="hide"), moment=NOW)))

    def test_a_shop_habit_never_speaks_for_a_private_seller(self):
        # In this search the site's personal pool happens to be full of shops.
        offers = [Offer({"id": str(index)}, "罗技G304鼠标", 80 + index, "罗技G304鼠标", str(index), pro_shop=index < 10, personal_pool=index < 12)
                  for index in range(24)]
        chances = goods_quality.private_sellers(offers)
        self.assertNotIn("鱼小铺卖家", [note for _, note in chances[0][1]])
        self.assertLessEqual(chances[0][0], chances[11][0])

    def test_personal_sellers_lead_on_xianyu_until_the_user_says_otherwise(self):
        dealer = {"description": "全新库存 大量现货 支持批发 多色可选", "wanted": 2000, "pro_shop": True, "seller_reviews": 3852, "good_rate": 99.0, "personal_pool": False}
        private = {"description": "个人自用闲置，23年5月淘宝买的，用了一年，可自提", "wanted": 3, "personal_pool": True}
        rows = [(f"d{index}", "狼蛛机械键盘", 70 + index, {**dealer, "seller": f"d{index}"}) for index in range(4)] + [(f"p{index}", "狼蛛机械键盘", 72 + index, {**private, "seller": f"p{index}"}) for index in range(4)]
        personal = goods_quality.rank(self.offers(*rows), "机械键盘", "xianyu", Preferences(seller="personal"), moment=NOW)
        self.assertTrue(all(name.startswith("p") for name in names(personal)[:4]))
        self.assertEqual((personal[0].assessment()["seller_type"], personal[-1].assessment()["seller_type"]), ("personal_likely", "dealer_likely"))
        everyone = goods_quality.rank(self.offers(*rows), "机械键盘", "xianyu", Preferences(seller="any"), moment=NOW)
        self.assertTrue(names(everyone)[0].startswith("d"))


class MarketTests(OfflineRuntime, unittest.TestCase):
    TAOBAO = {"id": "123456", "title": "重力星球K98幽夜无线机械键盘", "price": "599", "price_note": "券后价", "sales": "1000+人付款", "shop": "重力星球旗舰店",
              "shop_tags": ["品牌旗舰", "回头客3万"], "remarks": ["63人评价“外形外观好看”", "RGB"], "tmall": True}

    def taobao(self, rows, **prefs):
        page = {"rows": [{"id": str(100 + index), "tmall": True, "price": str(price), "sales": sales, "shop": shop, "title": title, **more}
                         for index, (price, sales, shop, title, more) in enumerate(rows)]}
        with patch.object(marketplace.pages, "read_page", return_value=page):
            return marketplace.search_products("罗技 G304 鼠标", "taobao", limit=10, prefs=Preferences(**prefs))

    def test_the_order_is_called_the_sites_only_when_the_site_kept_to_it(self):
        rows = [(price, "100+人付款", f"数码店{index}", "罗技G304无线鼠标", {}) for index, price in enumerate((149, 90, 199, 120, 139, 99, 180))]
        ignored = self.taobao(rows, sort="price_asc")
        self.assertEqual(ignored["ranking"]["scope"], "candidates")
        self.assertIn("淘宝没有按这个顺序返回", "".join(ignored["limitations"]))
        self.assertEqual([item["facts"]["display_price"]["amount"] for item in ignored["items"]], [90, 99, 120, 139, 149, 180, 199])
        kept = self.taobao(sorted(rows), sort="price_asc")
        self.assertEqual(kept["ranking"]["scope"], "site")
        self.assertNotIn("没有按这个顺序返回", "".join(kept["limitations"]))
        self.assertIn("淘宝没有按价格筛选", "".join(self.taobao(rows, min_price=100, max_price=150)["limitations"]))

    def test_a_sort_by_number_keeps_other_models_and_shops_behind(self):
        rows = [(179, "9000+人付款", "罗技G官方旗舰店", "罗技 G304 X无线鼠标", {}), (110, "8000+人付款", "外设店", "罗技G502 HERO 鼠标", {}),
                (125, "6000+人付款", "外设自营店", "罗技G304无线鼠标", {}), (149, "3000+人付款", "罗技官方旗舰店", "罗技 G304无线鼠标", {})]
        titles = lambda **prefs: [item["title"] for item in self.taobao(rows, **prefs)["items"]]
        self.assertEqual(titles(sort="sales")[:2], ["罗技G304无线鼠标", "罗技 G304无线鼠标"])
        self.assertEqual(titles(sort="sales", seller="official")[0], "罗技 G304无线鼠标")

    def test_a_list_price_is_not_mistaken_for_the_price_after_coupons(self):
        def fetch(**row):
            page = {"item": {"id": "100", "title": "罗技 G304无线鼠标", "shop": "罗技官方旗舰店", **row}}
            with patch.object(marketplace.pages, "read_page", return_value=page):
                return marketplace.fetch_product("https://item.taobao.com/item.htm?id=100")["items"][0]
        listed, paid = fetch(price="299", price_note="页面标价", list_price_only=True), fetch(price="149", price_note="券后", original_price="299")
        self.assertEqual(listed["facts"]["display_price"]["basis"], "item_list_price")
        self.assertIn("可能不含优惠券", listed["limitations"][0])
        self.assertEqual((paid["facts"]["display_price"]["basis"], paid["facts"]["original_price"]), ("item_detail", "299"))

    def test_a_jd_discount_is_not_the_price(self):
        def card(*words):
            return marketplace.jd_offer({"id": "7571300", "title": "罗技（G）G304 无线电竞游戏鼠标", "marks": [], "leaves": [["", word] for word in words]}).item["facts"]
        facts = card("政府补贴 已减￥14.69", "¥", "1,132", ".", "23", "政府补贴价", "¥", "1146", ".", "92", "券满499享9.5折", "200万+条评价", "罗技G京东自营旗舰店", "搜同款", "对比")
        self.assertEqual((facts["display_price"]["amount"], facts["price_note"], facts["original_price"]), (1132.23, "政府补贴价", "1146.92"))
        self.assertTrue(facts["flagship"] and facts["self_operated"])
        self.assertEqual(facts["sales"], "200万+条评价")
        self.assertIsNone(card("已减￥14.69", "某某店")["display_price"]["amount"])
        self.assertEqual(card("¥149.00", "罗g游戏电竞经营部", "搜同款")["shop"], "罗g游戏电竞经营部")

    def test_a_used_item_does_not_set_the_price_of_a_new_one(self):
        rows = [(104, "100+人付款", "二手外设专营店", "罗技G304无线鼠标", {}), (105, "5000+人付款", "外设店", "罗技G304二手鼠标", {}), (149, "3000+人付款", "罗技官方旗舰店", "罗技G304无线鼠标 2026新款", {})]
        found = self.taobao(rows, sort="price_asc")["items"]
        self.assertEqual([item["assessment"].get("variant") for item in found], [None, "二手", "二手"])
        self.assertIsNone(goods_quality.second_hand(Offer({"facts": {"market": "retail"}}, "罗技G304二手鼠标"), Query.parse("二手 罗技 G304", goods=True)))
        for title, used in (("罗技G304 拆封可保", "二手"), ("罗技G304 全新未拆封", None)):
            self.assertEqual(goods_quality.second_hand(Offer({"facts": {"market": "retail"}}, title), Query.parse("罗技 G304", goods=True)), used)

    def test_taobao_card(self):
        with patch.object(pages, "read_page", return_value={"rows": [self.TAOBAO]}) as read:
            result = service.search("taobao", "机械键盘 100-800元 按销量")
        self.assertIn("&sort=sale-desc", read.call_args.args[0])
        self.assertIn("reserve_price", read.call_args.args[0])
        item, = result["items"]
        self.assertEqual(item["canonical_url"], "https://detail.tmall.com/item.htm?id=123456")
        self.assertEqual((item["facts"]["sales"], item["facts"]["flagship"], item["facts"]["remarks"]), ("1000+人付款", True, ["63人评价“外形外观好看”"]))
        self.assertEqual((result["ranking"]["sort"], result["ranking"]["price_range"]), ("sales", [100, 800]))

    def test_partner_shops_are_not_called_the_brand_shop(self):
        self.assertTrue(marketplace.is_flagship("狼蛛官方旗舰店", "狼蛛S98机械键盘"))
        self.assertFalse(marketplace.is_flagship("狼蛛魔镜旗舰店", "狼蛛F108pro机械键盘"))
        self.assertTrue(marketplace.is_flagship("罗技（Logitech）京东自营旗舰店", "罗技（Logitech）G304 鼠标"))
        self.assertFalse(marketplace.is_flagship("某某数码专营店", "某某数码键盘"))

    def test_jd_card_and_item(self):
        leaves = [["_text", "罗技（Logitech）G304 无线鼠标 游戏鼠标"], ["_price", "¥"], ["_price", "189"], ["_price", ".00"], ["_vol", "已售100万+"], ["_tag", "自营"], ["_shop", "罗技（Logitech）京东自营旗舰店"]]
        with patch.object(pages, "read_page", return_value={"rows": [{"id": "100000", "title": "罗技（Logitech）G304 无线鼠标 游戏鼠标", "leaves": leaves, "marks": []}]}):
            item, = service.search("jd", "罗技 G304 鼠标", seller="self_operated")["items"]
        self.assertEqual((item["platform"], item["canonical_url"]), ("jd", "https://item.jd.com/100000.html"))
        self.assertEqual((item["facts"]["display_price"]["amount"], item["facts"]["sales"], item["facts"]["self_operated"]), (189, "已售100万+", True))
        self.assertIn("京东自营", item["assessment"]["reasons"])
        page = {"item": {"id": "100000", "title": "罗技 G304", "price": "189.00", "shop": "罗技京东自营旗舰店", "self_operated": True, "reviews": "200万+", "good_rate": "98"}}
        with patch.object(pages, "read_page", return_value=page):
            item, = service.fetch("https://item.jd.com/100000.html?from=x")["items"]
        self.assertEqual((item["facts"]["display_price"]["amount"], item["facts"]["sales"], item["facts"]["good_rate"]), (189, "200万+条评价", "98"))

    def test_xianyu_asks_the_site_once_and_survives_a_missing_filter(self):
        row = {"id": "1", "text": "狼蛛机械键盘 自用闲置\n用了一年", "price": "59", "created": NOW * 1000, "labels": ["3人想要"], "seller": "secret-seller"}
        other = {**row, "id": "2", "text": "狼蛛机械键盘 现货批发", "seller": "secret-shop"}
        with patch.object(pages, "read_page", return_value={"rows": [other], "filtered": [row]}) as read:
            result = service.search("xianyu", "机械键盘", max_price=100)
        self.assertIn("filterPersonal;priceRange:0,100;", read.call_args.args[1])
        self.assertEqual([item["platform_id"] for item in result["items"]], ["1", "2"])
        self.assertEqual((result["items"][0]["title"], result["items"][0]["facts"]["wanted"]), ("狼蛛机械键盘 自用闲置", "3"))
        self.assertNotIn("secret", str(result))
        with patch.object(pages, "read_page", return_value={"rows": [other], "filtered": None, "filter_error": "timeout"}):
            result = service.search("xianyu", "显示器键盘")
        self.assertTrue(any("个人闲置筛选这次没有返回" in text for text in result["limitations"]))
        with patch.object(pages, "read_page", return_value={"rows": [other], "filtered": None, "filter_error": "timeout"}):
            self.assertEqual(service.search("xianyu", "键盘", city="合肥")["status"], "opencli_timeout")

    def test_comparison_uses_believable_prices_and_reports_blocked_sites(self):
        cards = [{**self.TAOBAO, "id": str(index), "price": str(600 + index)} for index in range(1, 7)] + [{**self.TAOBAO, "id": "99", "price": "20"}]

        def read(url, reader, *, operation, **_):
            if operation.startswith("jd"):
                raise SearchError("login_required", "站点要求登录，已停止读取。")
            return {"rows": cards}
        with patch.object(pages, "read_page", side_effect=read):
            result = service.compare("重力星球 K98 键盘", ["jd", "taobao"], limit=2)
        jd, taobao = result["markets"]
        self.assertEqual((result["status"], jd["status"], taobao["min"], taobao["sample_size"], taobao["excluded"]), ("partial", "login_required", 601, 6, 1))
        self.assertEqual((len(result["items"]), jd["error"]["code"]), (2, "login_required"))
        self.assertEqual(service.compare("x", ["zhihu"])["status"], "invalid_input")


class RatingTests(unittest.TestCase):
    def test_a_few_perfect_scores_do_not_beat_thousands_of_good_ones(self):
        def shop(name, score, votes):
            item = new_item("https://www.dianping.com/shop/" + name, "test")
            item["title"], item["facts"] = "火锅", {"rating": {"raw": score, "scale_raw": "5", "review_count": {"value": votes}}}
            return item
        items = [shop("few", "5.0", 3), shop("many", "4.7", 8000), *(shop(f"s{index}", "4.2", 900) for index in range(4))]
        ordered, _ = ratings.order(items, "火锅", 6, Preferences(), usual=8.0, floor=0.6)
        self.assertEqual(ordered[0]["platform_id"], "many")
        few = next(item for item in ordered if item["platform_id"] == "few")
        self.assertIn("只有 3 人评价", few["assessment"]["cautions"][0])


if __name__ == "__main__":
    unittest.main()

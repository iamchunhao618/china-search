"""Judge product listings: is it the product asked for, who sells it, and is the price believable.

Prices, sales and seller habits are compared within the candidates of the same search, so a
cheap keyboard among cheap keyboards is normal while one iPhone at a tenth of the others is not.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import math
import re
from statistics import median
from time import time

from .ranking import Entry, Preferences, Query, arrange, clamp, has_model, model_start, normal, relevance, shingles, sigmoid, standing

ACCESSORY = re.compile(r"(?:手机|保护|防摔|硅胶|透明)?壳(?!体)|保护套|钢化膜|贴膜|水凝膜|屏保|贴纸|挂绳|支架|收纳[包袋盒]|配件|键帽|轴体|脚贴|防尘罩|后盖|屏幕总成|包装盒|空盒|说明书|模型机|机模|炸篮|烤盘|锡纸|油纸|纸垫|硅胶垫|"
                       r"替换装?|转接线|数据线|充电[器线头]|表带|镜头圈|滤网|滤芯|遥控器|底座|背带|清洁套装")
GIFT = re.compile(r"(?:赠送?|送|附|含|带|配|另有|加购|换|套|侧刻|正刻|拼色|pbt|abs|透光|双色|注塑|升降|内置|可换|支持|优质|磨砂|[和及与、])[^，。,\s]{0,5}$")
FITS = re.compile(r"^\W*(?:【[^】]{0,12}】)?\s*(?:适用于?|适配|兼容|通用于?|for\s)")
SERVICE = re.compile(r"回收|求购|收购|高价收|代(?:下单|拍|购)|租(?:赁|机|用)|出租|维修服务|上门(?:维修|安装)|代练")
VARIANT = r"(?:pro\s?max|promax|pro|max|plus|ultra|mini|air|se|lite|青春版|至尊版|白色家电)"
USED = re.compile(r"二手|(?<!未)(?<!没)(?<!不)拆封|拍拍|官翻|翻新机|[89]\d?成新|[九八]五?成新|(?<!\d)9\d新(?!款|品)")
SUFFIX = r"(?:ti|v\d|[xsre])"  # G304X, 4060Ti and 16e are models of their own.
LURE = re.compile(r"(?:价格|标价|此价|价钱|报价)[^，。]{0,8}(?:私聊|详聊|面议|非实价|不是实价|随便标|乱标|咨询)|非实价|(?:不要|别|勿)直接拍|拍下(?:改价|不发)|(?:拍前|先)(?:私聊|联系|咨询|问)|看(?:我)?主页|加(?:v|微|薇)|vx|"
                  r"(?:多|各种)(?:规格|型号|配置)[^，。]{0,6}(?:价格|价钱)不(?:同|一)|\d+元?起(?:步)?(?:价)?", re.I)
FAULT = re.compile(r"报废|不开机|故障|失灵|配件机|尸体|进水|维修过|有维修|拆修|按键丢失|当(?:废品|配件)|零件机|功能未知|未测试|不(?:能|可)(?:用|充电)")
STORY = re.compile(r"自用|个人(?:自用)?闲置|闲置(?:出|在家|转)|(?:淘宝|京东|拼多多|天猫|官网|官旗|实体店|专卖店)[^，。]{0,6}(?:买|购|入)|(?:买的|买了|入手|购入|用了|没用几次|只用过)|换(?:了|新)|搬家|毕业|离职|朋友送|公司发|年会|抽奖|吃灰|懒得|用不(?:上|到)|"
                   r"(?:可|支持|同城)?自提|小刀|可刀|出(?:个|一)|我(?:想要)?和我私聊|不退不?换|女生自用|学生党|\d{2,4}年\d{1,2}月(?:买|淘|入|购)?")
STOCK = re.compile(r"现\s?货|库存|批发|批量|随机发|大量|量大|(?:多色|多款|颜色)可选|各种(?:颜色|配色|型号|主题|款式)|(?<![\d.])(?:[2-9]\d|\d{3,}|[2-9])\s?(?:套|台|把|批|箱)(?!轴|键)|一批|官旗|厂家|工厂|源头|一件代发|支持定制|质保|售后|正品保证|假一赔|仓库|清仓|"
                   r"网咖|网吧|(?:电竞)?酒店(?:倒闭|拆)|长期(?:有|供)|诚信经营|回血价|二手商|专业(?:出|卖)|下单备注|拍下备注|欢迎(?:咨询|选购)|支持(?:验机|验货宝)|全国联保")


@dataclass
class Offer:
    """What the result page says about one listing. Missing values stay None."""
    item: dict
    title: str
    price: float | None = None
    description: str = ""
    seller: str = ""                # an opaque key or a shop name
    sales: int | None = None        # people who paid, or reviews where only those are shown
    sales_text: str = ""
    advert: bool = False
    self_operated: bool = False
    flagship: bool = False
    authorised: bool = False
    returning: int | None = None    # returning customers
    rating: float | None = None     # shop rating out of 5
    good_rate: float | None = None  # share of good reviews, 0 to 100
    created: float | None = None
    wanted: int | None = None       # Xianyu: people who asked for it
    seller_reviews: int | None = None
    pro_shop: bool = False          # Xianyu: the seller runs a marked shop
    resold: bool = False            # Xianyu: relisted from the owner's own Taobao order
    personal_pool: bool | None = None  # Xianyu: returned under the site's own personal-seller filter
    notes: tuple = ()


def accessory(offer, query):
    """'case' when the listing is a part, or 'service' when it sells no product at all."""
    title = normal(offer.title)
    if SERVICE.search(title) and not SERVICE.search(query.text):
        return "service"
    if FITS.search(title):
        return "part"
    for match in ACCESSORY.finditer(title):
        # The accessory may be what was asked for, or only come with the product.
        if match.group(0) in query.text or any(word in match.group(0) or match.group(0) in word for word in query.words):
            return None
        if not GIFT.search(title[max(0, match.start() - 9):match.start()]):
            return "maybe"
    return None


def wrong_variant(title, query):
    """A Pro is not the plain model, and a listing for many models rarely has one price."""
    text = normal(title)
    asked = set(re.findall(VARIANT, query.text.replace(" ", "")))
    for model in query.models:
        if not any(character.isdigit() for character in model) or re.fullmatch(r"\d+(?:g|gb|t|tb)", model):
            continue
        match = re.search(rf"{model_start(model, query.name_of(model))}{re.escape(model)}\s*(?:系列)?\s*({VARIANT})(?![a-z])", text)
        if match and match[1].replace(" ", "") not in asked:
            return match[1].replace(" ", "")
        # Later mentions are often search words, so one letter counts only where the model is first named.
        gap = "" if model.isdigit() else r"\s?"
        first = re.search(rf"{model_start(model, query.name_of(model))}{re.escape(model)}(?![0-9])(?:{gap}({SUFFIX})(?![a-z0-9]))?", text)
        if first and first[1] and not re.search(rf"{re.escape(model)}\s?{first[1]}(?![a-z0-9])", query.text):
            return first[1]
    return None


def second_hand(offer, query):
    """A used item in a shop for new goods. Its price says nothing about the new one."""
    if (offer.item.get("facts") or {}).get("market") != "retail" or USED.search(query.text):
        return None
    return "二手" if USED.search(offer.title) or USED.search(offer.seller) else None


def lacks_model(offer, query):
    """The listing never names a model that was asked for. 罗技304 is accepted for G304."""
    text = normal(offer.title + " " + offer.description[:600])
    for model in query.models:
        digits = re.search(r"\d+", model)
        if digits and not re.fullmatch(r"\d+(?:g|gb|t|tb)", model) and not has_model(text, model, query.name_of(model)):
            if len(digits[0]) < 3 or not re.search(rf"(?<![a-z0-9]){digits[0]}(?![0-9])", text):
                return True
    return False


def matching(offers, query):
    """Candidates that are plainly the product asked for: not a part, a service or another model."""
    matches = relevance(query, [((offer.title, 1.0), (offer.description[:600], 0.7)) for offer in offers])
    parts = [accessory(offer, query) for offer in offers]
    good = [match >= 0.6 and part not in ("part", "service") and not wrong_variant(offer.title, query) and not lacks_model(offer, query) and not second_hand(offer, query) for offer, match, part in zip(offers, matches, parts)]
    return matches, parts, good


def price_level(offers, raw_query):
    """The usual asking price among matching candidates, for a reader who has no other reference."""
    _, _, good = matching(offers, Query.parse(raw_query, goods=True))
    scale = price_scale(offers, good)
    return {"median": round(math.exp(scale[0]), 2), "sample_size": sum(1 for offer, fits in zip(offers, good) if fits and offer.price and offer.price > 1)} if scale else None


def price_scale(offers, matched):
    """Median and spread of believable prices on a log scale, or None when there are too few."""
    logs = [math.log(offer.price) for offer, good in zip(offers, matched) if good and offer.price and offer.price > 1]
    if len(logs) < 5:
        return None
    middle = median(logs)
    # Half a doubling is ordinary variety, even when most sellers ask the same.
    return middle, max(1.4826 * median(abs(value - middle) for value in logs), 0.22)


# How often each habit is expected from a private seller and from a dealer, before looking at this search.
HABITS = {
    "story": (0.70, 0.25, lambda offer, seen: bool(STORY.search(offer.title + offer.description)), "写了自用、购买时间或自提等个人信息"),
    "stock": (0.10, 0.55, lambda offer, seen: bool(STOCK.search(offer.title + offer.description)), "有现货、多件或售后等经营用语"),
    "resold": (0.22, 0.05, lambda offer, seen: offer.resold, "从本人淘宝订单转卖"),
    "pro_shop": (0.03, 0.30, lambda offer, seen: offer.pro_shop, "鱼小铺卖家"),
    "many_reviews": (0.06, 0.45, lambda offer, seen: None if offer.seller_reviews is None else offer.seller_reviews >= 150, "卖家成交评价很多"),
    "wanted": (0.04, 0.30, lambda offer, seen: None if offer.wanted is None else offer.wanted >= 200, "想要人数很多，像长期在卖"),
    "repeated": (0.05, 0.30, lambda offer, seen: None if not offer.seller else seen[offer.seller] >= 2, "同一卖家在本次结果里有多件"),
}


def private_sellers(offers):
    """Probability that each Xianyu listing comes from a private person.

    The site's own personal-seller filter gives two groups. They are not pure, but they show how
    sellers of this very product write, so the expected habits are adjusted towards them.
    """
    seen = Counter(offer.seller for offer in offers if offer.seller)
    groups = {True: [offer for offer in offers if offer.personal_pool], False: [offer for offer in offers if offer.personal_pool is False]}
    weights = {}
    for name, (private, dealer, check, _) in HABITS.items():
        rates = []
        for expected, group in ((private, groups[True]), (dealer, groups[False])):
            answers = [answer for offer in group if (answer := check(offer, seen)) is not None]
            rates.append(clamp((expected * 24 + sum(answers)) / (24 + len(answers)), 0.02, 0.98))
        # This search may show that a habit says little. It cannot turn a shop's habit into a private one.
        if (rates[0] - rates[1]) * (private - dealer) < 0:
            rates = [sum(rates) / 2] * 2
        weights[name] = (math.log(rates[0] / rates[1]), math.log((1 - rates[0]) / (1 - rates[1])))
    results = []
    for offer in offers:
        logit = 0.0 if offer.personal_pool is None else 1.3 if offer.personal_pool else -0.7
        notes = [(1.3, "在闲鱼“个人闲置”筛选结果中")] if offer.personal_pool else []
        for name, (_, _, check, note) in HABITS.items():
            answer = check(offer, seen)
            if answer is None:
                continue
            weight = weights[name][0 if answer else 1]
            logit += weight
            if answer and abs(weight) > 0.05:
                notes.append((weight, note))
        results.append((sigmoid(logit), notes))
    return results


def judge(offer: Offer, query, entry: Entry, kind, scale, demand, private, prefs: Preferences, moment, market):
    text = offer.title + " " + offer.description
    if kind == "service":
        entry.add("match", -2.5, low=-3, caution="像是回收、代购或维修服务，不是在卖商品")
        entry.facts["suspicious"] = "service"
    variant = wrong_variant(offer.title, query)
    if lacks_model(offer, query):
        entry.add("match", -1.2, low=-3, caution="没有写明搜索的型号")
    if second_hand(offer, query):
        entry.add("match", -1.6, low=-3, caution="二手或拆封商品，价格不能和新品比较")
        entry.facts["variant"] = "二手"
    elif variant:
        entry.add("match", -1.6, low=-3, caution=f"型号含 {variant}，与搜索词不完全相同")
        entry.facts["variant"] = variant

    distance = (math.log(offer.price) - scale[0]) / scale[1] if scale and offer.price else None
    usual = math.exp(scale[0]) if scale else None
    if kind == "part" or (kind == "maybe" and usual and offer.price and offer.price < 0.4 * usual):
        entry.add("match", -2.5, low=-3, caution="像是配件，不是商品本身")
        entry.facts["suspicious"] = "accessory"
    elif offer.price is not None and (offer.price <= 1 or str(int(offer.price)) in ("9999", "99999", "8888", "88888", "999999")):
        entry.add("price", -2.0, caution="标价像占位数字，不是实际售价")
        entry.facts["suspicious"] = "placeholder_price"
    elif distance is not None and distance < -2.2 and offer.price < 0.55 * usual:
        entry.add("price", clamp(0.55 * (distance + 1.2), -2.2, -0.5), low=-2.2,
                  caution=f"价格明显低于同批结果（中位约 ¥{usual:.0f}），可能是低配、配件或引流价")
        entry.facts["suspicious"] = "price_outlier"
    elif distance is not None:
        entry.add("price", clamp(-0.22 * distance, -0.6, 0.35),
                  caution=f"价格明显高于同批结果（中位约 ¥{usual:.0f}）" if distance > 3 else None)
    if LURE.search(text):
        entry.add("price", -1.2, low=-3, caution="描述要求先私聊或标价并非实价")
        entry.facts.setdefault("suspicious", "lure")
    if FAULT.search(text) and not FAULT.search(query.text):
        entry.add("condition", -1.0, caution="描述提到故障、缺件或维修")

    if private is not None:
        chance, notes = private
        signs = [note for weight, note in sorted(notes, key=lambda row: -abs(row[0])) if (weight > 0) == (chance >= 0.5)]
        entry.facts["seller_type"] = "personal_likely" if chance >= 0.7 else "dealer_likely" if chance <= 0.3 else "unclear"
        if signs:
            entry.facts["seller_signs"] = signs[:3]
        if prefs.seller == "personal":
            entry.add("seller", 3.2 * (chance - 0.5), reason="更像个人卖家：" + signs[0] if chance >= 0.7 and signs else None,
                      caution="更像职业商家：" + signs[0] if chance <= 0.3 and signs else None)
        if offer.good_rate is not None and (offer.seller_reviews or 0) >= 10:
            entry.add("trust", clamp((offer.good_rate - 92) / 12, -1.0, 0.5), reason=f"卖家好评率 {offer.good_rate:g}%" if offer.good_rate >= 97 else None,
                      caution=f"卖家好评率只有 {offer.good_rate:g}%" if offer.good_rate < 90 else None)
        if offer.created:
            days = max(0.0, (moment - offer.created) / 86400)
            entry.add("freshness", 0.8 * 2 ** (-days / 25) - 0.35, reason="近几天发布" if days <= 3 else None,
                      caution=f"约 {days / 30:.0f} 个月前发布，可能已售或无人维护" if days > 120 else None)
    else:
        boost = 1.8 if prefs.seller in ("official", "self_operated") else 1.0
        if offer.self_operated:
            entry.add("shop", 1.1 * boost, reason="京东自营", high=2.4)
        if offer.flagship:
            entry.add("shop", (0.9 if prefs.seller != "self_operated" else 0.4) * boost, reason="品牌旗舰店", high=2.4)
        elif offer.authorised:
            entry.add("shop", 0.45, reason="品牌授权店")
        wanted = {"official": offer.flagship or offer.self_operated, "self_operated": offer.self_operated}.get(prefs.seller, True)
        if not wanted:
            entry.other_seller = True
            entry.add("shop", -1.6, low=-2.2, caution="不是" + ("京东自营" if prefs.seller == "self_operated" else "品牌官方店"))
        if offer.returning:
            entry.add("trust", clamp(0.22 * (math.log10(offer.returning) - 2.3), 0.0, 0.6),
                      reason=f"回头客约 {offer.returning if offer.returning < 10000 else f'{offer.returning / 10000:g} 万'}" if offer.returning >= 5000 else None)
        if offer.rating is not None:
            entry.add("trust", clamp((offer.rating - 4.6) * 1.6, -1.0, 0.6), reason=f"店铺评分 {offer.rating:g}" if offer.rating >= 4.8 else None,
                      caution=f"店铺评分偏低（{offer.rating:g}）" if offer.rating < 4.4 else None)
        if offer.good_rate is not None:
            entry.add("trust", clamp((offer.good_rate - 93) / 10, -1.0, 0.5), reason=f"好评率 {offer.good_rate:g}%" if offer.good_rate >= 97 else None,
                      caution=f"好评率只有 {offer.good_rate:g}%" if offer.good_rate < 90 else None)
        if demand is not None:
            entry.add("demand", 1.0 * demand, reason=f"{'评价多' if '评' in offer.sales_text else '购买的人多'}（{offer.sales_text or offer.sales}）" if demand >= 0.35 else None,
                      caution="购买记录很少" if demand <= -0.7 else None)
        elif offer.sales is None:
            entry.add("demand", -0.4, caution="没有显示销量")
    if offer.advert:
        entry.facts["advert"] = True
        entry.add("advert", 0.0 if prefs.promotions == "keep" else -0.35, caution="平台广告位")
        if prefs.promotions == "hide":
            entry.hidden = "advert"


def rank(offers: list[Offer], raw_query, market, prefs: Preferences = Preferences(), *, moment=None) -> list[Entry]:
    query, moment = Query.parse(raw_query, goods=True), moment or time()
    matches, parts, good = matching(offers, query)
    scale = price_scale(offers, good)
    demands = standing([offer.sales for offer in offers], 1.1)
    private = private_sellers(offers) if market == "xianyu" else [None] * len(offers)
    organic, entries = 0, []
    for index, offer in enumerate(offers):
        entry = Entry(offer.item, index + 1, matches[index], offer.seller,
                      {"latest": offer.created, "popular": offer.wanted, "sales": offer.sales, "price_asc": offer.price, "price_desc": offer.price})
        entry.fingerprint, entry.other_product = shingles(offer.title, 4), not good[index]
        judge(offer, query, entry, parts[index], scale, demands[index], private[index], prefs, moment, market)
        if not offer.advert:
            # A paid position says nothing about quality, so only ordinary places earn this.
            entry.add("site", 0.6 * (1 - 2 * organic / max(12, len(offers))), low=-0.6, high=0.6)
            organic += 1
        if offer.price is not None and ((prefs.min_price is not None and offer.price < prefs.min_price) or
                                        (prefs.max_price is not None and offer.price > prefs.max_price)):
            entry.hidden = "price_range"
        entries.append(entry)
    return arrange([entry for entry in entries if not entry.hidden], prefs.sort)


def inspect(offer: Offer, market) -> dict:
    """What one opened listing shows about its seller, without other candidates to compare it with."""
    text, cautions, notes = offer.title + " " + offer.description, [], {}
    if market == "xianyu":
        chance, signs = private_sellers([offer])[0]
        notes["seller_type"] = "personal_likely" if chance >= 0.7 else "dealer_likely" if chance <= 0.3 else "unclear"
        if signs := [note for weight, note in signs if (weight > 0) == (chance >= 0.5)]:
            notes["seller_signs"] = signs[:3]
    if LURE.search(text):
        cautions.append("描述要求先私聊或标价并非实价")
        notes["suspicious"] = "lure"
    if SERVICE.search(offer.title):
        cautions.append("像是回收、代购或维修服务，不是在卖商品")
        notes["suspicious"] = "service"
    if FAULT.search(text):
        cautions.append("描述提到故障、缺件或维修")
    if cautions:
        notes["cautions"] = cautions
    reasons = [label for value, label in ((offer.self_operated, "京东自营"), (offer.flagship, "品牌旗舰店")) if value]
    return {**notes, **({"reasons": reasons} if reasons else {})}

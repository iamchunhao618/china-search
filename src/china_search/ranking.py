"""Order results by evidence instead of repeating the site's own order.

Each signal is a log-likelihood ratio: how much more often a useful result shows it than a
poor one. Signals of one family share a cap, so a single habit of writing cannot decide the
outcome. A signal that was not observed adds nothing. Where the candidates of this very search
can tell what is normal (prices, save rates, sales), they are compared with each other.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from functools import partial
import math
import re
from statistics import median
import unicodedata

from .core import SearchError

GOODS = ("xianyu", "taobao", "jd")
SORT_NAMES = {"best": "综合质量", "site": "站点原序", "latest": "最新", "popular": "热度", "sales": "销量", "price_asc": "价格从低到高",
              "price_desc": "价格从高到低"}
SELLER_NAMES = {"any": "不限", "personal": "个人卖家", "official": "品牌官方店", "self_operated": "平台自营"}
SORTS = {"xianyu": ("best", "site", "latest", "popular", "price_asc", "price_desc"),
         "taobao": ("best", "site", "sales", "price_asc", "price_desc"), "jd": ("best", "site", "sales", "price_asc", "price_desc"),
         "douban": ("best", "site", "popular"), "dianping": ("best", "site", "popular", "price_asc", "price_desc"),
         **{name: ("best", "site", "latest", "popular") for name in ("xiaohongshu", "zhihu", "bilibili", "tieba")}}
SELLERS = {"xianyu": ("any", "personal"), "taobao": ("any", "official"), "jd": ("any", "official", "self_operated")}
# Words that say what kind of answer is wanted. They matter less than the subject itself.
ASPECT = re.compile(r"求?推荐|攻略|测评|评测|(?:应该)?(?:怎么|如何)(?:选购?|挑选?|买)|选购|指南|哪个(?:牌子)?好用?|哪款好|好用的?|有没有|值得买吗?|避坑|"
                    r"入门|教程|经验|分享|对比|排行榜?|体验|种草|的")
DIGITS = {"一": "1", "二": "2", "两": "2", "三": "3", "四": "4", "五": "5", "六": "6", "七": "7", "八": "8", "九": "9"}


def normal(text) -> str:
    """Lower case, half width, and one spelling for counted days so 两日游 matches 2天1夜."""
    text = unicodedata.normalize("NFKC", str(text or "")).lower()
    text = re.sub(r"([一二两三四五六七八九])(?=[天日晚夜人居])", lambda match: DIGITS[match[1]], text)
    return re.sub(r"(?<![\d月/.-])(\d)日", r"\1天", text)


def clamp(value, low, high):
    return max(low, min(high, value))


def sigmoid(value):
    return 1 / (1 + math.exp(-clamp(value, -30, 30)))


@dataclass(frozen=True)
class Query:
    text: str
    words: tuple[str, ...]      # Chinese subject words
    models: tuple[str, ...]     # Latin words and numbers, matched whole
    aspects: tuple[str, ...]
    intent: str

    def name_of(self, model):
        """The name a plain number belongs to: iphone for 16 in "iPhone 16"."""
        found = model.isdigit() and re.search(rf"(?<![a-z])([a-z]{{2,}})\s*{model}(?![0-9])", self.text)
        return found[1] if found else None

    @classmethod
    def parse(cls, raw, *, goods=False):
        text = normal(raw)
        aspects = tuple(dict.fromkeys(match for match in ASPECT.findall(text) if len(match) > 1))
        subject = ASPECT.sub(" ", text)
        models = tuple(dict.fromkeys(re.sub(r"(?<=\d)gb$", "g", word) for word in re.findall(r"[a-z0-9]+(?:\.\d+)?", subject)))
        words = tuple(dict.fromkeys(re.findall(r"[\u4e00-\u9fff]+", re.sub(r"\d天游?|\d(?=[晚夜人])", " ", subject))))
        days = tuple(re.findall(r"\d天", subject))
        if goods or re.search(r"推荐|怎么选|如何选|选购|哪个好|哪款|牌子|值得买|平替|测评|评测", text):
            intent = "product"
        elif re.search(r"攻略|\d天|旅行|旅游|自驾|景点|民宿|酒店|周末|约会|遛娃", text):
            intent = "travel"
        elif re.search(r"教程|入门|原理|怎么做|如何|教学|课程|学习", text):
            intent = "howto"
        else:
            intent = "general"
        return cls(text, words + days, tuple(word for word in models if not (days and word.isdigit() and any(day[0] == word for day in days))),
                   aspects, intent)


def model_start(word, name=None):
    """What may stand before a model. A number may follow its own name, as in iPhone16, but no other letters."""
    apart = r"(?<![a-z0-9.])"
    return rf"(?:(?<={name})|{apart})" if name else apart


def has_model(text, word, name=None):
    """Match a model or number as a whole: 15 is not 150, G304 is not G3040. G304X may be written G304 X."""
    spelled = re.sub(r"(?<=\d)(?=[a-z])", r"\\s?", re.escape(word))
    return re.search(rf"{model_start(word, name)}{spelled}(?:gb?|b)?(?![0-9])" if word[-1].isdigit() or word[-1] == "g" else
                     rf"(?<![a-z]){spelled}(?![a-z])", text) is not None


def word_match(text, word):
    if word in text:
        return 1.0
    if len(word) < 3:
        return 0.0
    if len(word) == 3 and word[0] + word[2] in text:
        return 0.8  # The usual short form, such as 敏肌 for 敏感肌.
    if len(word) == 4 and word[:2] + word[3] in text:
        return 0.85  # 婴儿车 for 婴儿推车.
    pairs = [word[index:index + 2] for index in range(len(word) - 1)]
    share = 0.85 * sum(pair in text for pair in pairs) / len(pairs)
    # In a Chinese compound the last word is the thing itself: 键盘 answers most of 机械键盘.
    return max(share, 0.55) if len(word) >= 4 and word[-2:] in text else share


def near_names(word, titles):
    """Other everyday names of a two-character subject, learnt from the candidates: 减肥 for 减脂.

    The site knows that both mean the same and returns them together. A name counts when it starts
    with the same character and is common in the titles that do not use the searched word.
    """
    if len(word) != 2 or not re.fullmatch(r"[\u4e00-\u9fff]{2}", word):
        return []
    others = [set(re.findall(rf"(?={word[0]}([\u4e00-\u9fff]))", title)) for title in titles if word not in title]
    counts = Counter(last for found in others for last in found)
    return [word[0] + last for last, times in counts.items() if times >= max(3, 0.2 * len(titles))]


def relevance(query: Query, documents: list[tuple[tuple[str, float], ...]], *, learn_names=False) -> list[float]:
    """Share of the query each document answers, 0 to 1.

    A document is a tuple of (text, field weight), the title first. Words few candidates contain
    count more, because those are what separates an answer from a neighbour of the topic.
    """
    fields = [[(normal(text), weight) for text, weight in document if text] for document in documents]
    terms = [(word, word_match, 1.0) for word in query.words] + [(word, partial(has_model, name=query.name_of(word)), 1.2) for word in query.models] + [
        (word, word_match, 0.25) for word in query.aspects]
    if not terms:
        return [1.0] * len(documents)
    totals, best = [0.0] * len(documents), 0.0
    for word, matcher, base in terms:
        hits = [max((weight * float(matcher(text, word)) for text, weight in document), default=0.0) for document in fields]
        if learn_names and matcher is word_match:
            for name in near_names(word, [normal(document[0][0]) for document in documents]):
                hits = [max(hit, max((0.85 * weight * (name in text) for text, weight in document), default=0.0)) for hit, document in zip(hits, fields)]
        found = sum(hit > 0.3 for hit in hits)
        weight = base * (1 + math.log((len(documents) + 1) / (found + 1)) / 2)
        best += weight
        totals = [total + weight * hit for total, hit in zip(totals, hits)]
    return [min(1.0, total / best) for total in totals]


def standing(values, step=1.2):
    """How far each count lies from the candidates' median, -1 to 1, on a scale of powers of ten."""
    known = [math.log10(value + 1) for value in values if value is not None]
    if len(known) < 3:
        return [None] * len(values)
    middle = median(known)
    return [None if value is None else math.tanh((math.log10(value + 1) - middle) / step) for value in values]


def shrunk_rates(pairs):
    """Compare rates such as saves per like with the candidates' median, trusting small counts less."""
    known = [(part, whole) for part, whole in pairs if part is not None and whole]
    if len(known) < 3:
        return [None] * len(pairs)
    usual = median(part / whole for part, whole in known) or 0.01
    prior = max(20.0, median(whole for _, whole in known) / 4)
    return [None if part is None or not whole else math.log(max(1e-4, (part + prior * usual) / (whole + prior)) / usual) for part, whole in pairs]


def shingles(text, size=6):
    text = re.sub(r"[\W_]+", "", normal(text))
    return {text[index:index + size] for index in range(len(text) - size + 1)}


@dataclass
class Entry:
    """One candidate while it is being judged."""
    item: dict
    site_rank: int
    relevance: float = 1.0
    author: str = ""
    keys: dict = field(default_factory=dict)       # values for the sorts a user may ask for
    families: dict = field(default_factory=dict)
    reasons: list = field(default_factory=list)    # (weight, text)
    cautions: list = field(default_factory=list)
    facts: dict = field(default_factory=dict)      # extra fields for the assessment, such as commercial
    hidden: str = ""
    other_product: bool = False                    # a part, a service or another model
    other_seller: bool = False                     # not the kind of seller the user asked for
    fingerprint: set = field(default_factory=set)

    def add(self, family, value, *, low=-2.0, high=2.0, reason=None, caution=None):
        self.families[family] = clamp(self.families.get(family, 0.0) + value, low, high)
        if reason:
            self.reasons.append((abs(value), reason))
        if caution:
            self.cautions.append((abs(value), caution))

    @property
    def score(self):
        # Being on topic is a condition, not one more advantage that good looks could outweigh.
        gate = clamp((self.relevance - 0.12) / 0.6, 0.0, 1.0)
        return 100 * sigmoid(sum(self.families.values()) / 1.3) * gate

    def assessment(self):
        score = self.score
        unique = lambda rows, most: list(dict.fromkeys(text for _, text in sorted(rows, key=lambda row: -row[0])))[:most]
        cautions = unique(self.cautions, 3)
        if self.relevance < 0.45:
            cautions.insert(0, "与搜索词只有部分相符")
        level = "high" if score >= 62 and self.relevance >= 0.6 else "medium" if score >= 38 else "low"
        return {"score": round(score), "level": level, "relevance": round(self.relevance, 2), "reasons": unique(self.reasons, 3),
                "cautions": cautions[:3], **self.facts}


def similar(one: set, other: set) -> float:
    return len(one & other) / min(len(one), len(other)) if len(one) >= 12 and len(other) >= 12 else 0.0


def arrange(entries: list[Entry], sort="best") -> list[Entry]:
    """Put the entries in order. Off-topic results, other models and other sellers never lead a sort by number."""
    if sort == "site":
        return sorted(entries, key=lambda entry: entry.site_rank)
    if sort != "best":
        def place(entry):
            value = entry.keys.get(sort)
            return (entry.relevance < 0.4 or entry.other_product or bool(entry.facts.get("suspicious")), entry.other_seller, value is None,
                    (value if sort == "price_asc" else -value) if value is not None else 0, entry.site_rank)
        return sorted(entries, key=place)
    left, chosen = sorted(entries, key=lambda entry: (-entry.score, entry.site_rank)), []
    authors: dict[str, int] = {}
    while left:
        def value(entry):
            repeat = 0.82 ** authors.get(entry.author, 0) if entry.author else 1.0
            copied = any(similar(entry.fingerprint, other.fingerprint) > 0.7 for other in chosen[-12:])
            return entry.score * repeat * (0.75 if copied else 1.0)
        following = max(left, key=lambda entry: (value(entry), -entry.site_rank))
        left.remove(following)
        chosen.append(following)
        if following.author:
            authors[following.author] = authors.get(following.author, 0) + 1
    return chosen


@dataclass(frozen=True)
class Preferences:
    sort: str = "best"
    seller: str = "any"
    min_price: float | None = None
    max_price: float | None = None
    promotions: str = "demote"
    understood: tuple[str, ...] = ()

    def key(self):
        """Everything that changes the result, for the cache."""
        return {"sort": self.sort, "seller": self.seller, "min_price": self.min_price, "max_price": self.max_price, "promotions": self.promotions}


NUMBER = r"(\d{1,7}(?:\.\d{1,2})?)"
YUAN = r"\s*(?:元|块钱?|rmb)"


def preferences(query, platform, *, sort=None, seller=None, min_price=None, max_price=None, promotions=None, latest=False):
    """Settle what the user asked for. Explicit arguments win over wording in the query.

    Returns the query without the phrases that were understood as settings, and the settings.
    """
    understood, text = [], query
    goods = platform in GOODS

    def take(pattern, name):
        nonlocal text
        match = re.search(pattern, text, re.I)
        if match:
            text = (text[:match.start()] + " " + text[match.end():])
            understood.append(name)
        return match

    if sort is None and latest:
        sort = "latest"
    if sort is None:
        for pattern, value in ((r"(?:按|以)销量(?:排序|排)?|销量(?:最高|优先|排序)", "sales"), (r"(?:按|以)?价格从低到高|(?:按|以)?低价优先|最便宜的?", "price_asc"),
                               (r"(?:按|以)?价格从高到低", "price_desc"), (r"按(?:时间|最新|发布时间)(?:排序|排)?|最新发布的?", "latest"),
                               (r"按(?:热度|点赞)(?:排序|排)?", "popular")):
            if value in SORTS.get(platform, ()) and take(pattern, "排序：" + SORT_NAMES[value]):
                sort = value
                break
    if goods:
        if min_price is None and max_price is None:
            if match := take(rf"{NUMBER}{YUAN[:-1]}|)\s*[-~－—到至]\s*{NUMBER}{YUAN}(?:之间|左右)?", "价格区间"):
                min_price, max_price = sorted((float(match[1]), float(match[2])))
            elif match := take(rf"(?:不超过|低于)\s*{NUMBER}{YUAN}|{NUMBER}{YUAN}\s*(?:以内|以下|之内|内)", "价格上限"):
                max_price = float(match[1] or match[2])
            elif match := take(rf"(?:不低于|高于)\s*{NUMBER}{YUAN}|{NUMBER}{YUAN}\s*以上", "价格下限"):
                min_price = float(match[1] or match[2])
        if seller is None:
            for pattern, value in ((r"(?:只要|只看)?个人(?:闲置|卖家|自用)", "personal"), (r"(?:京东)?自营", "self_operated"),
                                   (r"(?:品牌|官方)*(?:旗舰店|官方店)", "official")):
                if value in SELLERS[platform] and take(pattern, "卖家：" + SELLER_NAMES[value]):
                    seller = value
                    break
    sort, promotions = sort or "best", promotions or "demote"
    if sort not in SORTS.get(platform, ("best", "site")):
        raise SearchError("invalid_input", f"该平台支持的排序：{'、'.join(f'{name}（{SORT_NAMES[name]}）' for name in SORTS.get(platform, ('best', 'site')))}。",
                          reason_code="unsupported_sort")
    if seller is not None and seller not in SELLERS.get(platform, ("any",)):
        raise SearchError("invalid_input", "该平台支持的卖家类型：" + "、".join(SELLERS.get(platform, ("any",))) + "。", reason_code="unsupported_seller")
    if promotions not in ("demote", "hide", "keep"):
        raise SearchError("invalid_input", "promotions 应为 demote（靠后）、hide（隐藏）或 keep（不处理）。")
    for value in (min_price, max_price):
        if value is not None and (not goods or type(value) not in (int, float) or not 0 <= value <= 1e8):
            raise SearchError("invalid_input", "价格范围仅适用于商品平台，且须为非负金额。")
    if min_price is not None and max_price is not None and min_price > max_price:
        raise SearchError("invalid_input", "最低价不能高于最高价。")
    seller = seller or ("personal" if platform == "xianyu" else "any")
    text = re.sub(r"\s+", " ", text).strip()
    # A query made only of settings still needs its subject.
    return text or query.strip(), Preferences(sort, seller, min_price, max_price, promotions, tuple(understood) if text else ())


def present(entries: list[Entry], limit, prefs: Preferences, *, candidates, scope="candidates", read=None):
    """The items to return, each with its assessment, and how this order came about."""
    items = []
    for entry in entries[:limit]:
        entry.item["site_rank"] = entry.site_rank
        entry.item["assessment"] = entry.assessment()
        items.append(entry.item)
    ranking = {"sort": prefs.sort, "sort_name": SORT_NAMES[prefs.sort], "scope": scope, "candidates": candidates}
    if read is not None:
        ranking["read_in_full"] = read
    if prefs.seller != "any":
        ranking["seller"] = prefs.seller
    if prefs.promotions != "demote":
        ranking["promotions"] = prefs.promotions
    if prefs.min_price is not None or prefs.max_price is not None:
        ranking["price_range"] = [prefs.min_price, prefs.max_price]
    if removed := candidates - len(entries):
        ranking["filtered_out"] = removed
    if prefs.understood:
        ranking["understood_from_query"] = list(prefs.understood)
    return items, ranking

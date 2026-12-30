"""Judge notes, answers, videos and threads by what they show, not by how loud they are.

Wording alone never proves an advertisement. Several independent observations have to agree
before a result is called likely commercial, and the assessment always says what was seen.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import math
import re
from time import time

from .ranking import Entry, Query, arrange, clamp, present, relevance, shingles, shrunk_rates, sigmoid, similar, standing

# First-hand use. Words like 实测 or 到手 are left out: sales copy is full of them.
FIRST_HAND = re.compile(
    r"用了(?:快|差不多|将近|大概|有|大|小)?(?:\d+|[一二两三四五六七八九十几半]+)(?:多|来)?(?:个)?(?:年|月|周|星期|天|次)|(?:回购|空瓶)(?:了|过)?|自用(?:了|的|分享|款)?|自掏腰包|"
    r"我(?:们|家|自己|本人|当时|后来|之前|一直|现在|是|也|就|又|都|在|刚|已经|特意|果断|直接|最后|第一次|真的)*(?:用的?(?:是|了)?|买(?:的|了|来)|入手|下单|选(?:的|了)|去(?:的|了)|住(?:的|了)|换(?:了|的)|试(?:了|过)|体验|坐(?:的|了)|吃(?:的|了)|"
    r"爬(?:的|了)|觉得|感觉|发现|皮肤|脸|当天|那天|这次)|自己的(?:能力|体力|皮肤|脸)|我(?:个人|自己)?(?:还是)?感觉|我家(?:宝宝|孩子|娃|猫|狗|小朋友|儿子|女儿|老人|爸|妈)|(?:吃|去|用|住|买|试|玩)过(?!的人|程)|(?:今天|昨天|上周|上个月|去年|前年|这次)[^，。！？\n]{0,8}(?:买|去|到|用|涂|试|吃|住|爬|排队|出发|下山|上山)了?|被我退|自购|(?:买|购买|入手|试|试坐|实测|测评|体验|坐|穿|换)(?:了|过)?\s*(?:将近|近|大概|超过?)?\s*(?:\d+|[两三四五六七八九十几]+)\s*(?:多|余|来)?\s*(?:把|款|台|双|支|瓶|件|辆)(?!装)|(?:又|都|全|就|直接|最后|果断|，|。)退(?:了|掉了|货了)|我自己的|(?:朋友|同事|家人|对象|老公|老婆|爸妈)送(?:的|我)|(?:反复)?踩(?:过|了)(?:不少|很多|好多|几个|好几个)?坑|"
    r"(?:目前|已经|前后|总共|一共|累计)[^，。！\n]{0,10}\d+\s*(?:次|晚|个月|年|天)|\d+\s*(?:次|晚|个月|年)[^，。！\n]{0,8}(?:还没|没有|都没|下来)|"
    r"和(?:朋友|对象|家人|老公|老婆|男朋友|女朋友|同学|室友|闺蜜|爸妈|孩子)|拿到(?:货|手)[^，。\n]{0,8}(?:发现|就|看)|(?:耗时|排队|走了|爬了|坐了|等了)[^，。\n]{0,6}(?:分钟|小时|h)|\d{1,2}[:：]\d{2}[^，。\n]{0,4}(?:到达|抵达|出发|起床|入住|开始|下山|上山|出站)", re.I)
DOWNSIDE = re.compile(r"缺点|不足之处|不方便|可惜|后悔|避雷|踩雷|失望|不推荐|不适合|不建议|过敏|刺痛|有点(?:贵|重|吵|油|粘|小|大|累|坑|难)|太(?:贵|重|吵|油|小|累|坑)|会有点|就是(?:有点|会)|翻车|难(?:清洗|涂|推)|假白|没(?:那么|想象)|坏了")
FACT = re.compile(r"\d+(?:\.\d+)?\s*(?:元|块|r\b|rmb|km|公里|米|cm|mm|分钟|小时|min|ml|毫升|g\b|kg|克|斤|℃|°c|度|w\b|hz|db|分贝|mah|%|人|层|级|l\b|升|寸|键)|[¥￥💰]\s*\d+|\d{1,2}[:：]\d{2}|[gdck]\d{2,4}\b", re.I)
SOLICIT = {
    "引导到评论区或私信": r"评论区(?:置顶|领取|见|有|拿|自取)|私(?:信|我|聊|戳)|后台(?:回复|私)|滴滴我",
    "引导下单": r"橱窗|点击(?:下面|下方|卡片|链接)|(?:领|用)(?:券|优惠)|优惠券|(?:赶紧|立即|直接|快去?|可以)下单|冲就(?:完|对)|购买链接|小黄车|左下角",
    "引导联系或预约": r"加(?:v|微|薇|我)|vx|欢迎咨询|(?:可|提前|欢迎|直接)预约|报名(?:方式|链接)|进群|联系方式",
    "以资料换互动": r"一键三连.{0,14}(?:领|送|获取)|(?:资料|源码|文档).{0,10}(?:领取|自取|免费送)|领取方式",
}
# What a shop writes about itself: opening hours, member prices, how to claim a gift.
SHOP = re.compile(r"营业(?:时间)?|到店(?:福利|领|送|出示|报|即|咨询)|会员价|报(?:小红书|暗号|我(?:的)?名)|欢迎(?:到店|来店|光临|咨询)|(?:本|我们)店|门店(?:地址|活动|当天)|留位|预约(?:可|请|制)|限时(?:优惠|活动)|(?:新店|开业)(?:福利|活动|优惠)")
PRAISE = re.compile(r"老板(?:人|娘)?(?:特别|超级?|很|真的)?(?:好|nice|热情|耐心)|环境(?:收拾得|也|很|超级?|特别)*(?:干净|优雅|安静|舒服|温馨)|谁(?:能拒绝|懂)|(?:幸福|氛围|仪式)感(?:直接)?(?:拉满|满满|绝了)|太?治愈|宝藏|惊艳|轻轻松松|都很合适|"
                    r"超(?:级)?(?:耐心|好吃|好看|好用|推荐)|绝绝子|爱(?:了|住)|狠狠|快乐|无限(?:回购|循环)", re.I)
SELLING = re.compile(r"专利|黑科技|科技加持|研发|王牌|核心技术|0(?:添加|涂层|氟|酒精|负担)|零(?:添加|涂层|氟)|食品级|国货之光|明星(?:产品|单品)|源头|匠心|品质保障|行业(?:领先|标杆)|一(?:次性|台|瓶|款)(?:搞定|解决)|"
                     r"彻底(?:解决|告别)|认准|轻松(?:拿捏|搞定|hold)|全方位|无死角|高颜值|性价比(?:之王|天花板)|安心(?:吃|用)|外酥里嫩|焦脆")
HYPE = re.compile(r"闭眼(?:入|选|买|冲|抄|可)|天花板|封神|无敌|绝绝子|yyds|神仙(?:单品|好物)|必(?:入|买|冲)|全网(?:最|都|第一)|史上最|没有之一|按头|(?:直接|照着)?抄作业|杀疯|零差评|"
                  r"(?:\d+|[一二三七])天(?:从|就能|学完|精通|速成)|从入门到精通|小白(?:到|就能).{0,4}大神|少走.{0,6}弯路|存下吧|白嫖|绝对是|最全最细|不花冤枉钱|保姆级|(?:强烈|强力)推荐|必看|买前必看", re.I)
DISCLOSED = re.compile(r"联合(?:知乎|小红书|抖音|b站|平台|品牌)|(?:品牌方?|商家|店家|官方).{0,6}(?:赞助|合作|寄送|寄来|提供|邀请|送测)|感谢.{0,14}(?:赞助|邀请|寄|送测|提供的)|(?:本文|本期|内容)(?:含|为|是|有)(?:广告|商务|推广|赞助)|#(?:广告|推广|合作)\b|(?:体验|试用|推广)官")
DENIED = re.compile(r"(?:无|非|不是|没有|没收|拒绝)(?:任何)?(?:广告?|推广|商务|恰饭)|绿色无广|纯分享")
BUSINESS = re.compile(r"酒店|民宿|旅行社|旅游(?:咨询|定制)|包车|导游|旗舰|官方|专卖|工厂|厂家|医美|门诊|诊所|医院|主任$|公司|(?:教育|培训)机构|门店|经销|商贸")
RECOMMENDER = re.compile(r"好物|种草|推荐|买手|严选|选购|测评|评测|猎人|研究所|别乱买")
WANTS_LINK = re.compile(r"(?:求|有没有|发|要)(?:个)?(?:链接|牌子|型号|店|同款)|(?:什么|啥|哪个|哪款|哪家)(?:牌子?|型号|款|店|酒店)|(?:怎么|哪里|哪儿)(?:买|约|订|报名)|多少(?:钱|米)|@点点")
LIVED = re.compile(r"我(?:也|家|自己|是|就|之前|一直|现在)?.{0,8}(?:用|买|去|吃|住|过敏|闷|试)|用了|买了|回购|亲测|去过")
ASKING = re.compile(r"求(?:推荐|助|问|指|大神|大佬|各位)|(?:推荐|选|买|好用|好看|可以|区别|合适|值得|怎么样|能用|靠谱|机会)[^。！]{0,6}(?:吗|嘛|么|呢|啊|呀|哪(?:个|款|一))[？?]*|"
                    r"二选一|2选1|到底(?:买|选)哪|选哪(?:个|款|一)|哪个好用|帮(?:我|忙)(?:选|看|想)|有没有.{0,12}(?:推荐|建议|好用)|想买.{0,12}(?:推荐|建议|哪)|投个?票")
HALF_LIFE = {"product": 420, "travel": 540, "howto": 2200, "general": 1000}


@dataclass
class Document:
    """What a reader could see of one candidate. Missing values stay None."""
    item: dict
    title: str = ""
    body: str = ""
    tags: tuple = ()
    author: str = ""
    media: str = "text"             # text, image or video
    read: bool = False              # the body itself was read, not only its card
    length: int | None = None       # length of the whole body when `body` is an excerpt
    images: int = 0
    comments: list = field(default_factory=list)
    likes: int | None = None
    saves: int | None = None
    replies: int | None = None
    views: int | None = None
    followers: int | None = None
    created: float | None = None
    updated: float | None = None
    goods: int = 0                  # product cards that can earn the author a commission
    promoted: bool = False          # the site itself marks the item as promoted
    talk: int | None = None         # videos: live comments and replies together


def plain_body(text):
    """Split hashtags from the words around them."""
    text = str(text or "")
    tags = re.findall(r"#([^#\n]{1,30}?)(?:\[话题\])?#|#([\w·]{2,30})", text)
    body = re.sub(r"#[^#\n]{1,30}?(?:\[话题\])?#|#[\w·]{2,30}", " ", text)
    body = re.sub(r"\[[^\[\]]{1,8}R\]", "", body)
    return re.sub(r"[ \t\u3000]+", " ", body).strip(), tuple(one or two for one, two in tags)


def lived_through(text):
    """Log-likelihood that the writer was there, from distinct first-hand remarks against the length.

    A long article meets a few such words by chance, so it has to show more of them than a note. The
    cost levels off, because even an honest long review spends most of its length on facts.
    """
    remarks = {match.group(0) for match in FIRST_HAND.finditer(text)}
    length = len(text) / 1000
    return len(remarks), 1.5 * len(remarks) - 2.4 * min(length, 1.0) - 0.5 * max(0.0, length - 1.0) - 0.6


# Letters that name a technique, a unit or a certificate, not a product.
TECHNICAL = frozenset("""aac abs anc app aptx bass bluetooth cnas cpu diy dps dsp eco eda enc eva fda gpu hdc hdr hifi hires
ipx kol lcd ldac led nfc ntc nvh oem pcb pga pet plus pro ptc pvc ram res rgb sbc sgs spa spf ssd tpe tpu tuv tws type uva uvb
usb wifi wireless audio com http https html link video www zhihu the and for""".split())
NAME = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[ -]?\d+[A-Za-z]*)?|\d+[A-Za-z]{2,}\d*")
MEASURE = re.compile(r"\d+(?:mm|cm|db|kg|hz|khz|ml|ms|mah|gb|tb|pa|kpa|wh|min|rpm)|(?:ipx?|spf)\d+")


def one_product(text):
    """The product name that a text keeps repeating while it names hardly any other, or None.

    A long article that uses a name now and then is not about it, so the name also has to be dense.
    """
    counts, numbered = {}, {}
    for word in NAME.findall(text):
        name = re.sub(r"[ -]", "", word).lower()
        if part := re.fullmatch(r"([a-z]+)(\d+)", name):
            numbered.setdefault(part[1], set()).add(part[2])
        if len(name) >= 3 and name not in TECHNICAL and not MEASURE.fullmatch(name):
            counts[name] = counts.get(name, 0) + 1
    # "List 1", "List 2", "List 3" count the parts of a book or a plan.
    counts = {name: times for name, times in counts.items() if len(numbered.get(re.sub(r"\d+$", "", name), ())) < 3}
    # "H20", "H20Pro" and "H20 Pro" are one product.
    for name in sorted(counts, key=len, reverse=True):
        short = next((other for other in counts if other != name and name.startswith(other)), None)
        if short:
            counts[short] += counts.pop(name)
    repeated = sorted(((times, name) for name, times in counts.items() if times >= 2), reverse=True)
    if repeated and repeated[0][0] >= max(3, len(text) / 700) and repeated[0][0] >= 0.7 * sum(times for times, _ in repeated):
        return repeated[0][1]
    return None


def kinds(patterns, text):
    return [name for name, pattern in patterns.items() if re.search(pattern, text, re.I)]


def commercial(doc: Document, text, entry: Entry, experience, downsides, intent, pitch=None):
    """Probability that the item mainly serves a sale, with the observations behind it."""
    logit, tone, seen = -1.7, 0.0, []

    def sign(weight, note, *, wording=False):
        nonlocal logit, tone
        if wording:
            tone += weight
        else:
            logit += weight
        seen.append((weight, note, wording))

    if doc.promoted:
        sign(4.5, "平台标注为推广内容")
    if entry.facts.get("silent_views"):
        sign(1.3, "播放量很高，弹幕和评论却异常少，像投放流量")
    if doc.goods:
        sign(0.9 + 0.35 * math.log2(doc.goods), f"文中带 {doc.goods} 个商品卡，作者可能获得佣金")
    if pitch:
        sign(1.8, "带商品卡，全文基本只推一款产品")
    if match := DISCLOSED.search(text):
        if not DENIED.search(text[max(0, match.start() - 6):match.end() + 4]):
            sign(2.6, "文中提到品牌合作、赠送或邀请")
    # Course authors keep their files in the comments, and a maker's own tutorial is a good source.
    teaching = intent == "howto"
    for note in kinds(SOLICIT, text):
        # In a long article these words may be about something else. A real invitation comes last.
        near_end = re.search(SOLICIT[note], text[-500:], re.I)
        sign(0.4 if teaching else 1.0 if near_end or len(text) < 1200 else 0.4, note)
    own_words = text + " ".join(row["text"] for row in doc.comments if row.get("by_author"))
    shop = set(SHOP.findall(own_words))
    if len(shop) >= 2:
        sign(min(3.2, 1.1 * len(shop)), "内容像门店自己发布的介绍")
    praise = len(set(PRAISE.findall(text)))
    if praise >= 3 and not downsides and not teaching and len(re.findall(r"📍|👉|[①-⑳]|\d\ufe0f?\u20e3|\bP\d", text)) < 4:
        sign(min(1.6, 0.45 * praise), "通篇只有夸赞，没有写不足", wording=True)
    per_hundred = 100 / max(100, len(text))
    selling = len(set(SELLING.findall(text)))
    if selling >= 2:
        sign(clamp(0.45 * selling * max(0.35, per_hundred), 0.3, 1.8), "卖点式描述较多", wording=True)
    hype = len(set(HYPE.findall(text[:3000])))
    if hype and not teaching:
        sign(min(1.3, 0.45 * hype), "用语偏营销", wording=True)
    if BUSINESS.search(doc.author) and not teaching:
        sign(2.0, "作者名称像商家或机构")
    elif RECOMMENDER.search(doc.author):
        sign(0.5, "作者名称像推荐号")
    asked = [row for row in doc.comments if WANTS_LINK.search(row["text"])]
    if asked and len(asked) >= 0.4 * len(doc.comments):
        sign(0.4, "评论多在问链接、型号或价格")
    if any(re.search(r"怎么约|怎么报名|已私|私你", row["text"]) for row in doc.comments):
        sign(1.4, "评论里有人在联系购买或预约")
    if not doc.read and not seen:
        return 0.0, []
    # Lived detail and honest drawbacks are what sales copy usually lacks. Copy that sells the one
    # product it talks about writes "I have used it for 30 days" as well, so there they prove nothing.
    if not pitch:
        logit -= clamp(0.3 * experience, 0.0, 1.2) + (0.4 if downsides and experience > 0 else 0.0)
    # Tone can raise a doubt. It takes something concrete to call an item an advertisement.
    probability = sigmoid(logit + min(tone, 1.6))
    notes = [note for _, note, _ in sorted(seen, key=lambda row: -row[0])]
    concrete = any(weight >= 0.8 for weight, _, wording in seen if not wording)
    if notes and DENIED.search(text):
        notes.insert(3, "作者自称无广告，无法核实")  # Always within the four signs that are shown.
    if probability >= 0.7 and concrete:
        entry.facts["commercial"] = "likely"
    elif probability >= 0.4 or doc.goods:
        entry.facts["commercial"] = "possible"
    if entry.facts.get("commercial"):
        entry.facts["commercial_signs"] = notes[:4]
    return probability, notes


def judge(doc: Document, query: Query, entry: Entry, compared, promotions, moment):
    text = f"{doc.title}\n{doc.body}"
    size = doc.length or len(doc.body)
    asking = doc.media != "video" and bool(ASKING.search(doc.title) or (size < 160 and ASKING.search(doc.body))) and size < 260
    remarks, experience = lived_through(text) if doc.read else (0, 0.0)
    pitch = one_product(text) if doc.goods and doc.read else None
    if pitch:
        experience = min(experience, 0.0)
    downsides = set(DOWNSIDE.findall(doc.body))
    facts = len(set(FACT.findall(doc.body)))

    if doc.read and doc.media != "video":
        if not asking and size >= 60:
            entry.add("experience", 1.3 * math.tanh(experience / 3), low=-0.45, high=1.3,
                      reason="有作者自己的使用或行程经历" if experience >= 1.5 else None,
                      caution="未发现作者亲身经历的描述" if not remarks and size >= 120 else None)
        if size < 25:
            entry.add("substance", -0.7, caution=None if asking else "正文很短，信息主要在图片里")
        else:
            entry.add("substance", clamp(-0.45 + 0.24 * math.log2(1 + size / 60) + 0.12 * math.log2(1 + facts), -0.6, 0.85),
                      reason="有时间、价格或参数等具体信息" if facts >= 5 else None)
        if downsides and not asking and experience > 0:
            entry.add("balance", 0.3 if len(downsides) == 1 else 0.5, reason="同时写了缺点或不足")
    elif doc.read:
        entry.add("substance", 0.15 * math.log2(1 + facts) - (0.35 if size < 40 else 0.0),
                  caution="视频内容未观看，正文几乎只有话题标签" if size < 40 and doc.views is None else None)
    else:
        entry.add("substance", -0.3)

    probability, notes = commercial(doc, text, entry, experience, downsides, query.intent, pitch)
    if promotions != "keep" and probability > 0.2:
        entry.add("commercial", -2.6 * (probability - 0.2), caution="；".join(notes[:2]) if entry.facts.get("commercial") else None)
    elif entry.facts.get("commercial"):
        entry.cautions.append((0.5, "；".join(notes[:2])))
    if promotions == "hide" and entry.facts.get("commercial") == "likely":
        entry.hidden = "commercial"
    title_hype = set(HYPE.findall(doc.title))
    stuffed = len(re.findall(r"[?？!！]", doc.title)) >= 3 or len(re.findall(r"[/、]", doc.title)) >= 4
    if title_hype or stuffed:
        entry.add("title", -0.35 * min(3, len(title_hype) + stuffed), low=-0.9, caution="标题夸张或堆砌关键词" if len(title_hype) + stuffed >= 2 else None)

    # Comments are the one part the author does not write.
    others = [row for row in doc.comments if not row.get("by_author")]
    lived = [row for row in others if len(row["text"]) >= 10 and LIVED.search(row["text"]) and not WANTS_LINK.search(row["text"])]
    if others:
        entry.add("discussion", min(0.9, 0.3 * math.log2(1 + len(lived))), reason=f"评论里有 {len(lived)} 条他人的实际经历" if len(lived) >= 2 else None)
        doubts = [row for row in others if re.search(r"过敏|避雷|踩雷|难用|后悔|假的|广告|托[吧儿]?$|品控|智商税|不好用", row["text"]) and (row.get("likes") or 0) >= 3]
        if doubts and not asking:
            entry.add("discussion", -0.15, caution="评论里有人反馈问题：" + max(doubts, key=lambda row: row.get("likes") or 0)["text"][:40])
    if asking:
        entry.facts["question"] = True
        count = doc.replies or 0
        entry.add("question", -0.75 + min(0.55, 0.09 * math.log2(1 + count)), reason=f"求助帖，参考价值在 {count} 条回复里" if count >= 5 else None,
                  caution="求助帖，回复很少" if count < 5 else None)

    volume, rate = compared
    if entry.facts.pop("silent_views", None) and volume:
        volume = min(volume, 0.0)  # Views that were bought say nothing about reception.
    if volume is not None:
        # Popularity speaks loudest when nothing else could be read. It is never proof of quality.
        strength = 1.2 if doc.views is not None else 0.9 if not doc.read or doc.media == "text" else 0.6
        entry.add("reception", strength * volume, low=-0.9, high=1.2, reason="在同批结果里反响较好" if volume >= 0.4 else None)
    if rate is not None:
        entry.add("reception", 0.5 * math.tanh(rate / 0.7), low=-1.3, high=1.3, reason="收藏比例高于同批结果" if rate > 0.45 else None)
    written = max(filter(None, (doc.created, doc.updated)), default=None)
    if written:
        age = max(0.0, (moment - written) / 86400)
        weight = 0.5 if query.intent == "howto" else 1.0
        # Explanations age more slowly than product lists, and a text site is mostly explanations.
        entry.add("freshness", weight * (1.25 * 2 ** (-age / HALF_LIFE[query.intent]) - 0.75), low=-0.4 if doc.media == "text" else -0.75, caution=f"内容较旧，约 {age / 365:.0f} 年前" if age > 3 * 365 and query.intent != "howto" else None)


def rank(documents: list[Document], raw_query, *, sort="best", promotions="demote", moment=None) -> list[Entry]:
    """Judge the candidates against each other and return them in the order asked for."""
    query, moment = Query.parse(raw_query), moment or time()
    for doc in documents:
        doc.body, tags = plain_body(doc.body)
        doc.tags = (*doc.tags, *tags)
    matches = relevance(query, [((doc.title, 1.0), (doc.body[:3000], 0.8), (" ".join(doc.tags), 0.85),
                                 (" ".join(row["text"] for row in doc.comments), 0.3)) for doc in documents], learn_names=True)
    volumes = standing([None if doc.likes is None and doc.views is None else
                        (doc.likes or 0) + (doc.saves or 0) + (doc.views or 0) / 50 + (doc.replies or 0) for doc in documents])
    rates = shrunk_rates([(doc.saves, doc.views or doc.likes) if doc.saves is not None else (None, None) for doc in documents])
    # A card that was not opened may simply have a short title. The site did find it for this query.
    talks = shrunk_rates([(doc.talk, doc.views) for doc in documents])
    matches = [match if doc.read else max(match, 0.35 if doc.title else 0.5) for doc, match in zip(documents, matches)]
    entries = []
    for index, doc in enumerate(documents):
        popular = doc.views if doc.views is not None else None if doc.likes is None else doc.likes + (doc.saves or 0)
        entry = Entry(doc.item, index + 1, matches[index], doc.author, {"latest": doc.created, "popular": popular})
        entry.fingerprint = shingles(doc.body[:1500]) if doc.read else set()
        if talks[index] is not None and talks[index] < -2 and doc.views > 100_000:
            entry.facts["silent_views"] = True
        judge(doc, query, entry, (volumes[index], rates[index]), promotions, moment)
        # The site knows the topic well, so its order keeps a small say.
        entry.add("site", (0.45 if doc.read else 0.8) * (1 - 2 * index / max(10, len(documents))), low=-0.8, high=0.8)
        entries.append(entry)
    posted = Counter(entry.author for entry in entries if entry.author)
    for index, (doc, entry) in enumerate(zip(documents, entries)):
        # Several generic answers from one account in one search is how answer farms look.
        if posted[entry.author] >= 3 and doc.media == "text" and entry.families.get("experience", 0) <= 0:
            entry.add("originality", -0.4, caution=f"同一作者在本次结果里有 {posted[entry.author]} 条")
        twin = next((other for other in entries[:index] if other.author != entry.author and similar(entry.fingerprint, other.fingerprint) > 0.45), None)
        if twin:
            entry.add("originality", -0.8, caution="与另一位作者的内容高度雷同")
    return arrange([entry for entry in entries if not entry.hidden], sort)


def order(documents: list[Document], query, prefs, limit, *, scope="candidates", read=None):
    """Rank the candidates and return the items to show with an account of the ranking."""
    entries = rank(documents, query, sort=prefs.sort, promotions=prefs.promotions)
    if prefs.sort == "best" and read is not None:
        # What was actually read comes before cards that only promise something.
        opened = {id(doc.item) for doc in documents if doc.read}
        entries.sort(key=lambda entry: id(entry.item) not in opened)
    items, ranking = present(entries, limit, prefs, candidates=len(documents), scope=scope, read=read)
    for item in items:
        warn(item)
    return items, ranking


def warn(item):
    """Say plainly in the result's own notes when it may serve a sale."""
    assessment = item.get("assessment") or {}
    if level := assessment.get("commercial"):
        signs = "；".join(assessment.get("commercial_signs", [])[:3])
        item["limitations"].insert(0, ("提示：很可能是商业推广（" if level == "likely" else "提示：可能带有商业利益（") + signs + "）。这是依据可见文字的推断，请自行判断。")


def inspect(item, doc: Document, query=""):
    """Judge one opened page. Without other candidates there is no score, only observations."""
    parsed, entry = Query.parse(query or doc.title), Entry(item, 1)
    doc.body, _ = plain_body(doc.body)
    text = f"{doc.title}\n{doc.body}"
    remarks, experience = lived_through(text)
    downsides = set(DOWNSIDE.findall(doc.body))
    pitch = one_product(text) if doc.goods else None
    commercial(doc, text, entry, experience, downsides, parsed.intent, pitch)
    reasons = [label for found, label in ((experience >= 1.5 and not pitch, "有作者自己的使用或行程经历"), (downsides and experience > 0, "同时写了缺点或不足")) if found]
    cautions = ["未发现作者亲身经历的描述"] if not remarks and len(doc.body) >= 200 and doc.media != "video" else []
    found = {**entry.facts, **({"reasons": reasons} if reasons else {}), **({"cautions": cautions} if cautions else {})}
    if found:
        item["assessment"] = found
        warn(item)

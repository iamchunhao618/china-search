from __future__ import annotations

import json
import re
from urllib.parse import urljoin
from bs4 import BeautifulSoup

from .core import SearchError, batch, clean, count, new_item, put, reject_constant, timestamp, validate_url


def node_text(node) -> str | None:
    if node is None:
        return None
    return clean(node.get_text(" ", strip=True))


def meta(soup, *names):
    for name in names:
        node = soup.find("meta", attrs={"property": name}) or soup.find("meta", attrs={"name": name}) or soup.find("meta", attrs={"itemprop": name})
        if node and clean(node.get("content")):
            return clean(node["content"])
    return None


def gate_status(soup, url: str) -> None:
    for node in soup.select("script,style,noscript"):
        node.decompose()
    visible = node_text(soup.body or soup) or ""
    title = node_text(soup.title) or ""
    short = len(visible) < 1800
    if re.search(r"captcha|人机验证|安全验证|访问验证", title, re.I) or (
        short and re.search(r"请完成(?:安全|滑块|人机)?验证|访问过于频繁|请拖动滑块|验证后继续访问", visible)
    ):
        raise SearchError("verification_required", "页面要求人工验证；已停止，不自动处理。")
    if ("login." in url or "passport." in url) or (
        short and re.search(r"请(?:先)?登录后(?:查看|继续|访问)|登录后才能(?:查看|访问)|扫码登录后继续", visible)
    ):
        raise SearchError("login_required", "页面要求登录；使用已授权会话或由用户提供内容。")


def jsonld(soup) -> list[dict]:
    nodes = []

    def walk(value, depth=0):
        if depth > 15:
            return
        if isinstance(value, dict):
            if "@type" in value:
                nodes.append(value)
            for key in ("@graph", "mainEntity", "mainEntityOfPage"):
                walk(value.get(key), depth + 1)
        elif isinstance(value, list):
            for child in value[:100]:
                walk(child, depth + 1)

    for script in soup.find_all("script", type="application/ld+json")[:20]:
        try:
            walk(json.loads(script.string or script.get_text(), parse_constant=reject_constant))
        except (ValueError, TypeError, RecursionError):
            continue
    return nodes


def has_type(node: dict, names) -> bool:
    types = node.get("@type", [])
    return any(isinstance(t, str) and t in names for t in (types if isinstance(types, list) else [types]))


def state_json(soup, name="__INITIAL_STATE__") -> dict:
    # Parse JSON only; never eval JavaScript or rewrite text containing 'undefined'.
    for script in soup.find_all("script")[:200]:
        text = script.string or ""
        match = re.search(r"(?:window\.)?" + re.escape(name) + r"\s*=\s*", text)
        if match:
            try:
                value, _ = json.JSONDecoder(parse_constant=reject_constant).raw_decode(text[match.end():])
                if isinstance(value, dict):
                    return value
            except (ValueError, RecursionError):
                pass
    return {}


def mapping(value) -> dict:
    return value if isinstance(value, dict) else {}


def author_name(value) -> str | None:
    if isinstance(value, str):
        return clean(value)
    if isinstance(value, dict):
        return clean(value.get("name"))
    if isinstance(value, list) and value:
        return author_name(value[0])
    return None


def schema_reviews(schema, limit) -> list:
    rows = schema.get("review", [])
    if isinstance(rows, dict):
        rows = [rows]
    output = []
    if not isinstance(rows, list):
        return output
    for row in rows[:limit]:
        if not isinstance(row, dict) or not clean(row.get("reviewBody")):
            continue
        rating = row.get("reviewRating") or {}
        output.append({"text": clean(row["reviewBody"])[:4000], "author": author_name(row.get("author")),
                       "published_at_raw": clean(row.get("datePublished")),
                       "rating_raw": clean(rating.get("ratingValue")) if isinstance(rating, dict) else None,
                       "source_location": "jsonld.review"})
    return output


def extract_page(html: bytes | str, url: str, *, method="local_html", captured_at=None,
                 body_limit=12000, comment_limit=5) -> dict:
    if not 100 <= body_limit <= 50000 or not 0 <= comment_limit <= 20:
        raise SearchError("invalid_input", "正文上限应为 100–50000，评论上限为 0–20。")
    item = new_item(url, method)
    soup = BeautifulSoup(html, "html.parser")
    # Use a separate tree for gate detection: structured scripts are data below.
    gate_status(BeautifulSoup(html, "html.parser"), url)
    nodes = jsonld(soup)
    wanted = {"VideoObject"} if item["platform"] == "bilibili" else {
        "Article", "BlogPosting", "SocialMediaPosting", "TouristAttraction", "Hotel", "Restaurant", "LocalBusiness"}
    schema = next((node for node in nodes if has_type(node, wanted)), {})
    item["origin_observed_at"] = timestamp(captured_at)
    title = clean(schema.get("headline")) or clean(schema.get("name")) or meta(soup, "og:title") or node_text(soup.h1) or node_text(soup.title)
    put(item, "title", title, "jsonld.headline/name|meta.og:title|h1|title")
    put(item, "author", author_name(schema.get("author")) or meta(soup, "author"), "jsonld.author|meta.author")
    put(item, "description", clean(schema.get("description")) or meta(soup, "og:description", "description"), "jsonld.description|meta.description")
    raw_time = schema.get("datePublished") or schema.get("uploadDate") or meta(soup, "article:published_time", "datePublished", "uploadDate")
    put(item, "published_at_raw", clean(raw_time), "jsonld.datePublished/uploadDate|meta")
    put(item, "published_at", timestamp(raw_time), "jsonld.datePublished/uploadDate|meta")
    if item["platform"] == "bilibili":
        data = state_json(soup).get("videoData", {})
        if isinstance(data, dict) and data.get("bvid") == item["platform_id"]:
            put(item, "title", clean(data.get("title")), "__INITIAL_STATE__.videoData.title")
            put(item, "description", clean(data.get("desc")), "__INITIAL_STATE__.videoData.desc")
            owner = data.get("owner") or {}
            put(item, "author", clean(owner.get("name")) if isinstance(owner, dict) else None, "__INITIAL_STATE__.videoData.owner.name")
            put(item, "published_at", timestamp(data.get("pubdate")), "__INITIAL_STATE__.videoData.pubdate")
            put(item, "published_at_raw", clean(data.get("pubdate")), "__INITIAL_STATE__.videoData.pubdate")
            stat = data.get("stat") or {}
            if isinstance(stat, dict):
                metrics = {k: count(stat[k]) for k in ("view", "like", "favorite", "reply", "danmaku", "coin", "share") if k in stat and count(stat[k]) is not None}
                put(item, "metrics", metrics, "__INITIAL_STATE__.videoData.stat")
        item["limitations"].append("视频简介和元数据不是字幕；本次未读取视频、弹幕或字幕。")
    elif item["platform"] == "xiaohongshu":
        note_map = mapping(state_json(soup).get("note")).get("noteDetailMap", {})
        entry = note_map.get(item["platform_id"], {}) if isinstance(note_map, dict) else {}
        note = entry.get("note", {}) if isinstance(entry, dict) else {}
        if isinstance(note, dict) and note:
            put(item, "title", clean(note.get("title")), "__INITIAL_STATE__.note.noteDetailMap.note.title")
            put(item, "body_text", clean(note.get("desc")), "__INITIAL_STATE__.note.noteDetailMap.note.desc")
            user = note.get("user") or {}
            put(item, "author", clean(user.get("nickname")) if isinstance(user, dict) else None, "note.user.nickname")
            put(item, "published_at_raw", clean(note.get("time")), "note.time")
            put(item, "published_at", timestamp(note.get("time")), "note.time")
            metrics = note.get("interactInfo") or {}
            if isinstance(metrics, dict):
                put(item, "metrics", {k: count(v) for k, v in metrics.items()
                                      if k in {"likedCount", "collectedCount", "commentCount", "shareCount"} and count(v) is not None}, "note.interactInfo")
        if not item["body_text"]:
            put(item, "body_text", node_text(soup.select_one("#detail-desc, .note-content .desc")), "#detail-desc|.note-content .desc")
    else:
        facts = {}
        address = schema.get("address")
        if isinstance(address, dict):
            facts["address"] = " ".join(str(address[k]) for k in ("addressRegion", "addressLocality", "streetAddress") if address.get(k)) or None
        elif isinstance(address, str):
            facts["address"] = clean(address)
        for key in ("telephone", "priceRange", "openingHours", "servesCuisine"):
            if schema.get(key):
                facts[key] = schema[key]
        rating = schema.get("aggregateRating") or {}
        if isinstance(rating, dict) and rating.get("ratingValue") is not None:
            facts["rating"] = {"raw": str(rating["ratingValue"]), "scale_raw": clean(rating.get("bestRating")),
                               "review_count": count(rating.get("reviewCount"))}
        put(item, "facts", facts, "jsonld.address/telephone/priceRange/openingHours/aggregateRating")
        body = clean(schema.get("articleBody"))
        location = "jsonld.articleBody"
        # Never use the whole body (navigation/recommendations) as an article.
        if not body:
            article = soup.select_one("#ctd_content, .ctd_content, .gs-detail-content, article")
            if article:
                for node in article.select("script,style,nav,footer"):
                    node.decompose()
                body = node_text(article)
                location = "article|.ctd_content|.gs-detail-content"
        put(item, "body_text", body, location)
        if item["platform"] == "ctrip" and ("/hotels/" in url or has_type(schema, {"Hotel"})):
            item["limitations"].append("未取得绑定入住日期、人数、房型和税费的当前房价。")
    if item["body_text"]:
        truncated = len(item["body_text"]) > body_limit
        item["body_text"] = item["body_text"][:body_limit]
        item["body_scope"] = "article_excerpt" if truncated else "visible_article"
    if comment_limit:
        reviews = schema_reviews(schema, comment_limit)
        if not reviews:
            for block in soup.select(".parent-comment, .commentItem, .comment-item, .review-item, [itemprop='review']")[:comment_limit]:
                text = node_text(block.select_one("[itemprop='reviewBody'], .commentDetail, .review-words, .comment-content, .content"))
                if text:
                    reviews.append({"text": text[:4000], "author": node_text(block.select_one(".name, .user-name")),
                                    "published_at_raw": node_text(block.select_one("time, .time, .date")),
                                    "rating_raw": None, "source_location": "visible_review_node"})
        if reviews:
            put(item, "reviews", reviews, "jsonld.review|visible_review_nodes")
            item["reviews_status"] = "partial"
            item["limitations"].append("仅当前页面可读取的评论样本，不代表全部评论或差评比例。")
    if not item["body_text"] and item["platform"] != "bilibili":
        item["limitations"].append("未可靠提取文章正文；标题/简介不能替代正文。")
    substantive = any(item[k] for k in ("description", "body_text", "author", "metrics", "facts", "reviews"))
    status = "partial" if substantive else "parser_changed"
    return batch([item], status, limitations=["公开页解析采用保守选择器；网站集成可用性需单独实测。"])


def extract_search(html: bytes | str, url: str, platform: str, limit=3, captured_at=None) -> dict:
    validate_url(url, platform)
    soup = BeautifulSoup(html, "html.parser")
    gate_status(BeautifulSoup(html, "html.parser"), url)
    items = []
    for link in soup.select("a[href]"):
        target = urljoin(url, link["href"])
        try:
            target, _ = validate_url(target, platform)
            item = new_item(target, "browser_search")
        except SearchError:
            continue
        if not item["platform_id"]:
            continue
        title = clean(link.get("title")) or node_text(link)
        if not title or title in {"详情", "查看详情", "更多", "展开"}:
            continue
        item["origin_observed_at"] = timestamp(captured_at)
        put(item, "title", title[:500], "search_page.a[href]")
        item["limitations"].append("仅当前已加载页面的链接元数据；相关性、城市和分店须核对详情。")
        items.append(item)
    result = batch(items, "partial" if items else "parser_changed")
    result["items"] = result["items"][:limit]
    if not result["items"]:
        result["errors"] = [{"code": "parser_changed", "message": "未发现可确认的结果卡片；不能据此声称站内无结果。"}]
    return result

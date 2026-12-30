"""Read visible Douban book, film and music entries."""
from __future__ import annotations

import json
import re
from urllib.parse import quote, urlsplit

from . import pages, ratings
from .core import SearchError, batch, clean, count, new_item, now, put, validate_url
from .ranking import Preferences

GATE_JS = r"""
  const text = (element) => (element?.innerText || '').trim();
  const body = text(document.body);
  if (!/(^|\.)douban\.com$/.test(location.hostname)) return {gate: 'permission_denied'};
  if (location.hostname === 'sec.douban.com' || /^\/misc\/sorry/.test(location.pathname) || /禁止访问|安全验证/.test(document.title))
    return {gate: 'verification_required'};
  if (location.hostname === 'accounts.douban.com') return {gate: 'login_required'};
  if (/搜索访问太频繁|访问过于频繁|检测到有异常请求/.test(body.slice(0, 3000))) return {gate: 'rate_limited'};
"""

SEARCH_JS = "() => {" + GATE_JS + r"""
  const rows = [];
  for (const card of document.querySelectorAll('.item-root')) {
    const link = card.querySelector('a.title-text');
    if (!link || !/\/subject\/\d+/.test(link.href)) continue;
    rows.push({title: text(link).replace(/[\u200e\u200b]/g, ''), url: link.href, rating: text(card.querySelector('.rating_nums')),
               votes: /\(([\d,]+)人评价\)/.exec(text(card.querySelector('.rating')))?.[1], abstract: text(card.querySelector('.abstract')),
               credits: text(card.querySelector('.abstract_2')), labels: [...card.querySelectorAll('.label')].map(text)});
  }
  const noMatch = !rows.length && /没有找到|暂无搜索结果/.test(body);
  return {ready: rows.length > 0 || noMatch, rows, page_kind: 'search'};
}"""

SUBJECT_JS = "() => {" + GATE_JS + r"""
  if (/页面不存在|条目不存在/.test(document.title + body.slice(0, 500))) return {gate: 'no_match'};
  if (/\/subject\/(\d+)/.exec(location.pathname)?.[1] !== SUBJECT_ID) return {gate: 'permission_denied'};
  const title = text(document.querySelector('h1'));
  if (!title || !document.querySelector('#interest_sectl, #info')) return {ready: false, page_kind: 'subject'};
  const intros = [...document.querySelectorAll('#link-report .all, #link-report-intra .all, #link-report .intro, #link-report-intra [property="v:summary"], #link-report [property="v:summary"]')]
    .map(e => (e.textContent || '').replace(/[ \t\u3000]+/g, ' ').replace(/\s*\n\s*/g, '\n').trim()).sort((a, b) => b.length - a.length);
  const comments = [...document.querySelectorAll('#hot-comments .comment-item, #comments .comment-item, .comment-list .comment-item')].slice(0, 5).map(item => ({
    text: text(item.querySelector('.short, .comment-content')).slice(0, 2000), author: text(item.querySelector('.comment-info a')),
    rating: item.querySelector('.comment-info .rating, .comment-info [class*="allstar"]')?.getAttribute('title'), date: text(item.querySelector('.comment-time')),
    votes: text(item.querySelector('.votes, .vote-count'))})).filter(row => row.text);
  return {ready: true, title, rating: text(document.querySelector('strong.rating_num')), votes: text(document.querySelector('.rating_people span, a.rating_people span')),
          info: text(document.querySelector('#info')).slice(0, 2000), intro: (intros[0] || '').slice(0, 8000), comments, page_kind: 'subject'};
}"""
KINDS = {"book": "图书", "movie": "影视", "music": "音乐"}


def choose_kind(query):
    """Pick one category. Douban limits signed-out searches after a handful of requests."""
    if re.search(r"专辑|歌曲|唱片|歌手|乐队|音乐", query):
        return "music"
    if re.search(r"书|小说|作者|出版|读物|教材|绘本", query):
        return "book"
    return "movie"


def search_word(query):
    """Douban matches titles, so words that only name the category hurt recall."""
    word = re.sub(r"豆瓣|评分|影评|书评|推荐|(?:^|\s)(?:图书|书籍|电影|小说|电视剧|剧集|专辑)(?=\s|$)", " ", query)
    return re.sub(r"\s+", " ", word).strip() or query


def subject_route(url):
    checked, _ = validate_url(url, "douban")
    part = urlsplit(checked)
    kind = (part.hostname or "").split(".")[0]
    match = re.fullmatch(r"/subject/(\d{1,12})/?", part.path)
    if kind not in KINDS or not match:
        raise SearchError("invalid_url", "请使用豆瓣图书、影视或音乐条目链接。")
    return kind, match[1]


def rating_fact(rating, votes):
    if not re.fullmatch(r"(?:10(?:\.0)?|\d(?:\.\d)?)", rating or "") or float(rating) == 0:
        return None
    return {"raw": rating, "scale_raw": "10", "review_count": count(votes)}


def search(query, limit=5, diagnostic=None, *, prefs=None):
    kind = choose_kind(query)
    url = f"https://search.douban.com/{kind}/subject_search?search_text=" + quote(search_word(query), safe="")
    page = pages.read_page(url, SEARCH_JS, operation="douban.search", diagnostic=diagnostic, subject=query)
    items = []
    for row in page.get("rows") or []:
        try:
            row_kind, resource = subject_route(row.get("url"))
        except SearchError:
            continue
        item = new_item(f"https://{row_kind}.douban.com/subject/{resource}/", "opencli_browser_search")
        item.update(kind=row_kind, origin_observed_at=now(), source_scope="card_only")
        put(item, "title", clean(row.get("title")), "douban.search.title")
        put(item, "snippet", clean(" · ".join(part for part in (row.get("abstract"), row.get("credits")) if part)), "douban.search.abstract")
        facts = {"category": KINDS[row_kind]}
        if rating := rating_fact(row.get("rating"), row.get("votes")):
            facts["rating"] = rating
        put(item, "facts", facts, "douban.search.card")
        items.append(item)
    items, ranking = ratings.order(items, search_word(query), limit, prefs or Preferences(), usual=7.2, floor=0.35)
    others = "、".join(label for name, label in KINDS.items() if name != kind)
    return batch(items, "ok" if items else "no_match", provider="opencli", ranking=ranking,
                 limitations=[f"本次只搜索{KINDS[kind]}分类。查{others}时，请在搜索词里写明类别。"])


def fetch(url, body_limit=8000, diagnostic=None):
    kind, resource = subject_route(url)
    canonical = f"https://{kind}.douban.com/subject/{resource}/"
    page = pages.read_page(canonical, SUBJECT_JS.replace("SUBJECT_ID", json.dumps(resource)), operation="douban.subject",
                           diagnostic=diagnostic)
    item = new_item(canonical, "opencli")
    item.update(kind=kind, origin_observed_at=now())
    put(item, "title", clean(page.get("title")), "douban.subject.title")
    intro = (page.get("intro") or "").strip()
    if intro:
        put(item, "description", intro[:body_limit], "douban.subject.summary")
    facts = {"category": KINDS[kind]}
    if rating := rating_fact(page.get("rating"), page.get("votes")):
        facts["rating"] = rating
    details = {}
    for line in (page.get("info") or "").splitlines():
        name, mark, value = line.partition(":")
        if mark and 0 < len(name.strip()) <= 12 and value.strip():
            details[name.strip()] = value.strip()[:300]
    if details:
        facts["details"] = details
    put(item, "facts", facts, "douban.subject.info")
    comments = [{"text": row["text"], "author": clean(row.get("author")), "rating_raw": clean(row.get("rating")),
                 "published_at_raw": clean(row.get("date")), "source_location": "douban.hot_comments"}
                for row in page.get("comments") or [] if isinstance(row, dict) and row.get("text")]
    if comments:
        put(item, "reviews", comments, "douban.hot_comments")
        item["reviews_status"] = "partial"
        item["limitations"].append("仅含页面展示的热门短评，不代表全部评价。")
    return batch([item], "partial" if comments else "ok", provider="opencli",
                 **({"reason_codes": ["hot_comments_only"]} if comments else {}))

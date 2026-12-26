"""Read visible Xiaohongshu search cards, notes and first comments."""
from __future__ import annotations

from collections import OrderedDict
import json
import re
from time import monotonic
from urllib.parse import parse_qsl, quote, urlsplit

from . import pages, store
from .core import SearchError, batch, clean, count, identity, new_item, now, put, validate_url
from .workflow import ingest

NOTE_HOST = "www.xiaohongshu.com"
NOTE_PATH = re.compile(r"/(?:explore|search_result|discovery/item)/[0-9a-f]{24}/?", re.I)
# Signed note links stay in this process. Results and local storage only hold canonical links.
note_links: OrderedDict[str, tuple[str, float]] = OrderedDict()

GATE_JS = r"""
  const text = (element) => (element?.innerText || '').trim();
  const body = text(document.body);
  const path = location.pathname;
  if (!['www.xiaohongshu.com', 'xiaohongshu.com'].includes(location.hostname)) return {gate: 'permission_denied'};
  if (/^\/website-login\/(?:captcha|error)/.test(path) || /captcha|安全验证|人机验证|身份核实/i.test(document.title))
    return {gate: 'verification_required'};
  if (/\/login(?:\/|$)/.test(path)) return {gate: 'login_required'};
  if (/Access Denied|Forbidden/i.test(document.title)) return {gate: 'permission_denied'};
"""

# Only publicly visible card fields leave the page. Signed links are retained
# in memory by the service layer, then stripped from the returned result.
CARDS_JS = "() => {" + GATE_JS + r"""
  const rows = [];
  const seen = new Set();
  for (const a of document.querySelectorAll('a[href^="/search_result/"], a[href^="/explore/"]')) {
    const card = a.closest('section');
    if (!card || card.classList.contains('query-note-item') || !a.getClientRects().length) continue;
    const title = text(card.querySelector('.title, .note-title, a.title')) || text(a);
    const id = a.pathname.split('/').pop();
    if (!title || seen.has(id)) continue;
    seen.add(id);
    rows.push({title: title.slice(0, 300), url: a.href,
               author: text(card.querySelector('.author .name, .author-name')),
               published_at: text(card.querySelector('.time, .publish-time')),
               likes: text(card.querySelector('.like-wrapper .count, .count'))});
    if (rows.length >= 20) break;
  }
  if (!rows.length) {
    if (/请完成.{0,8}验证|安全限制|Scan with logged-in/i.test(body.slice(0, 1600))) return {gate: 'verification_required'};
    if (/访问过于频繁|请求太频繁|访问频次异常|Requests too frequent/i.test(body.slice(0, 1600))) return {gate: 'rate_limited'};
    if (body.length < 1800 && /请(?:先)?登录后(?:继续|查看|搜索)|扫码登录后继续|登录后查看搜索结果/.test(body))
      return {gate: 'login_required'};
  }
  const noMatch = !rows.length && /没有找到相关|暂无相关笔记|未找到相关/.test(body);
  return {ready: rows.length > 0 || noMatch, rows, page_kind: path.slice(1)};
}"""

NOTE_JS = r"""() => {
  const noteId = NOTE_ID;""" + GATE_JS + r"""
  const panel = document.querySelector('#noteContainer');
  if (!panel) {
    if (/安全限制|访问链接异常|请完成.{0,8}验证/.test(body.slice(0, 1600))) return {gate: 'verification_required'};
    if (/访问过于频繁/.test(body.slice(0, 1600))) return {gate: 'rate_limited'};
    if (/登录后查看|请先登录/.test(body.slice(0, 1600))) return {gate: 'login_required'};
    if (/页面不见了|笔记不存在|无法浏览/.test(body)) return {gate: 'no_match'};
  }
  if (/^\/404/.test(path)) return {gate: 'no_match'};
  const id = /^\/(?:explore|search_result|discovery\/item)\/([0-9a-f]{24})\/?$/i.exec(path)?.[1];
  if (!id || id.toLowerCase() !== noteId.toLowerCase()) return {gate: 'permission_denied'};
  const commentLimit = NOTE_COMMENT_LIMIT;
  const comments = commentLimit ? document.querySelector('.comments-container') : null;
  const rows = [];
  for (const root of comments?.querySelectorAll('.parent-comment') || []) {
    const item = root.querySelector('.comment-item') || root;
    const content = text(item.querySelector('.content, .note-text'));
    if (!content || !item.getClientRects().length) continue;
    rows.push({text: content.slice(0, 4000), author: text(item.querySelector('.author-wrapper .name, .user-name')),
               time: text(item.querySelector('.date, .time')), likes: text(item.querySelector('.like .count'))});
    if (rows.length >= commentLimit) break;
  }
  const count = (name) => text(panel?.querySelector(`.interact-container .${name}-wrapper .count`));
  const page = {
    title: text(document.querySelector('#detail-title') || panel?.querySelector('.title')),
    content: text(document.querySelector('#detail-desc') || panel?.querySelector('.desc, .note-text')),
    author: text(panel?.querySelector('.author-wrapper .username, .username, .author-wrapper .name')),
    published_at: text(panel?.querySelector('.bottom-container .date, .date')),
    likes: count('like'), collects: count('collect'), comments: count('chat'), rows, page_kind: 'note',
  };
  if (!page.title && !page.content) return {ready: false, page_kind: 'note'};
  // The note text appears first. Give the comments a short, separate chance to load.
  window.__chinaSearchSeen ??= Date.now();
  if (!window.__chinaSearchScrolled) {
    window.__chinaSearchScrolled = true;
    comments?.scrollIntoView({block: 'center'});
  }
  page.ready = rows.length >= Math.min(3, commentLimit) || Date.now() - window.__chinaSearchSeen > 2500;
  return page;
}"""


def search_urls(query):
    """Two routes for the same visible search. The second serves the retry."""
    encoded = quote(query, safe="")
    return ["https://www.xiaohongshu.com/search_result?keyword=" + encoded + "&source=web_search_result_notes",
            "https://www.xiaohongshu.com/search_result_ai?keyword=" + quote(encoded, safe="")]


def search_page(query, limit=8, diagnostic=None):
    page = pages.read_page(search_urls(query), CARDS_JS, operation="xiaohongshu.search", diagnostic=diagnostic,
                           subject=query)
    rows = page.get("rows")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise SearchError("parser_changed", "小红书搜索页面未返回卡片数组。", failure_stage="parsing")
    return rows[:limit]


def read_note_page(url, note_id, diagnostic=None, *, comment_limit=5):
    reader = NOTE_JS.replace("NOTE_ID", json.dumps(note_id)).replace("NOTE_COMMENT_LIMIT", str(comment_limit))
    page = pages.read_page(url, reader, operation="xiaohongshu.note",
                           diagnostic=diagnostic, seconds=12, budget=28)
    if not isinstance(page.get("rows"), list) or not any(page.get(key) for key in ("title", "content")):
        raise SearchError("parser_changed", "小红书笔记页未读到标题或正文。", failure_stage="parsing")
    return page


def note_url(url):
    normalized, _ = validate_url(url, "xiaohongshu")
    parts = urlsplit(normalized)
    if parts.hostname not in (NOTE_HOST, "xiaohongshu.com") or not NOTE_PATH.fullmatch(parts.path):
        raise SearchError("invalid_url", "请使用小红书原站笔记链接。")
    note_id, canonical = identity(normalized, "xiaohongshu")
    return note_id, canonical, normalized


def has_note_access(url):
    return any(key == "xsec_token" and value for key, value in parse_qsl(urlsplit(url).query))


def remember_link(note_id, url):
    note_links[note_id] = (url, monotonic() + 1800)
    note_links.move_to_end(note_id)
    while len(note_links) > 256:
        note_links.popitem(last=False)


def known_link(note_id):
    cached = note_links.get(note_id)
    return cached[0] if cached and cached[1] > monotonic() else None


def metrics(**values):
    return {key: value for key, raw in values.items() if (value := count(raw)) is not None}


def search(query, limit=5, latest=False, diagnostic=None):
    diagnostic = diagnostic if diagnostic is not None else {}
    diagnostic.update(limit=limit, latest=latest)
    rows = search_page(query, 20, diagnostic=diagnostic)
    hits, extras = {}, {}
    for row in rows:
        try:
            note_id, canonical, original = note_url(row.get("url"))
        except SearchError:
            continue
        if has_note_access(original):
            remember_link(note_id, original)
        title = clean(row.get("title"))
        if title and note_id not in hits and len(hits) < limit:
            hits[note_id] = {"url": canonical, "title": title, "author": clean(row.get("author")),
                             "published_at_raw": clean(row.get("published_at")), "captured_at": now()}
            extras[note_id] = metrics(like=row.get("likes"))
    if rows and not hits:
        raise SearchError("parser_changed", "小红书结果缺少可用的原帖链接或标题。", failure_stage="parsing")
    store.remember_notes(hits, query)
    result = ingest({"query": query, "results": list(hits.values())}, method="opencli_browser_search")
    for item in result["items"]:
        item["kind"] = "note"
        put(item, "metrics", extras.get(item["platform_id"]), "xiaohongshu.search.like")
    result.update(requested_sort="latest" if latest else "comprehensive", applied_sort=None, sort_verified=False,
                  original_query=query, effective_query=query)
    result["limitations"] = ["仅搜索卡片，打开原帖确认正文与日期。"]
    if latest:
        result["limitations"].append("最新排序未核实。缺少年份的日期保持原样。")
        if result["items"]:
            result["status"] = "partial"
            result["reason_codes"] = ["sort_unverified"]
    if diagnostic.get("cleanup_warning"):
        result["status"] = "partial"
        result.setdefault("reason_codes", []).append(diagnostic["cleanup_warning"])
    return result


def access_link(note_id, diagnostic):
    """Find a signed link again by repeating the search that first showed the note."""
    if link := known_link(note_id):
        return link
    query = store.note_query(note_id)
    if query:
        record = diagnostic["link_lookup"] = {}
        for row in search_page(query, 20, diagnostic=record):
            try:
                found, _, original = note_url(row.get("url"))
            except SearchError:
                continue
            if has_note_access(original):
                remember_link(found, original)
    if link := known_link(note_id):
        return link
    raise SearchError("access_link_expired", "这条笔记的访问链接已失效。请重新搜索，再从新结果中打开。",
                      failure_stage="platform", next_action="search_again")


def fetch(url, body_limit=8000, diagnostic=None, *, comment_limit=5):
    diagnostic = diagnostic if diagnostic is not None else {}
    note_id, canonical, original = note_url(url)
    if not has_note_access(original):
        original = access_link(note_id, diagnostic)
    comment_limit = min(comment_limit, 5)
    fields = read_note_page(original, note_id, diagnostic=diagnostic, comment_limit=comment_limit)
    content = (fields.get("content") or "").strip()
    item = new_item(canonical, "opencli")
    item.update(kind="note", origin_observed_at=now())
    put(item, "title", clean(fields.get("title")), "xiaohongshu.note.title")
    put(item, "author", clean(fields.get("author")), "xiaohongshu.note.author")
    put(item, "published_at_raw", clean(fields.get("published_at")), "xiaohongshu.note.date")
    put(item, "metrics", metrics(like=fields.get("likes"), collect=fields.get("collects"), comment=fields.get("comments")),
        "xiaohongshu.note.interactions")
    if content:
        put(item, "body_text", content[:body_limit], "xiaohongshu.note.content")
        item["body_scope"] = "article_excerpt" if len(content) > body_limit else "visible_article"
    item["limitations"].append("未读取笔记和评论中的图片内容。")
    reviews = []
    for row in fields["rows"][:comment_limit]:
        if isinstance(row, dict) and (text := clean(row.get("text"))):
            reviews.append({"text": text[:4000], "author": clean(row.get("author")),
                            "published_at_raw": clean(row.get("time")), "rating_raw": None,
                            "source_location": "xiaohongshu.comments"})
    reasons = []
    if not comment_limit:
        item["reviews_status"] = "not_requested"
    elif reviews:
        put(item, "reviews", reviews, "xiaohongshu.comments")
        item["reviews_status"] = "partial"
        item["limitations"].append("仅采样可见的一级文字评论，不代表全部评论。")
    else:
        item["limitations"].append("未观察到可读文字评论，实际评论数未知。")
        reasons.append("comments_not_observed")
    if not diagnostic.get("cleanup_succeeded"):
        reasons.append("browser_lease_cleanup_unconfirmed")
    return batch([item], "partial", provider="opencli", reason_codes=reasons or ["incomplete_evidence"])

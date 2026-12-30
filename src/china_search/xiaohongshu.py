"""Read visible Xiaohongshu search cards, notes and first comments."""
from __future__ import annotations

from collections import OrderedDict
import json
import re
from time import monotonic
from urllib.parse import parse_qsl, quote, urlsplit

from . import content_quality, pages, store
from .content_quality import Document
from .core import SearchError, batch, clean, count, identity, new_item, now, put, timestamp, validate_url
from .ranking import Preferences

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
  // The page's own search data also holds saves, comments and the note type.
  const plain = (value) => value?._rawValue ?? value?._value ?? value;
  const known = new Map();
  try {
    for (const feed of plain(window.__INITIAL_STATE__?.search?.feeds) || []) if (feed?.id) known.set(feed.id, feed.noteCard);
  } catch {}
  for (const a of document.querySelectorAll('a[href^="/search_result/"], a[href^="/explore/"]')) {
    const card = a.closest('section');
    if (!card || card.classList.contains('query-note-item') || !a.getClientRects().length) continue;
    const id = a.pathname.split('/').pop();
    const note = known.get(id), counts = note?.interactInfo || {};
    const title = text(card.querySelector('.title, .note-title, a.title')) || text(a);
    if (!(title || note) || seen.has(id)) continue;
    seen.add(id);
    rows.push({title: title.slice(0, 300), url: a.href, type: note?.type || (card.querySelector('.play-icon') ? 'video' : ''),
               collects: counts.collectedCount, comments: counts.commentCount, shares: counts.sharedCount,
               author: text(card.querySelector('.author .name, .author-name')),
               published_at: text(card.querySelector('.time, .publish-time')),
               likes: text(card.querySelector('.like-wrapper .count, .count'))});
    if (rows.length >= 30) break;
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

# Opens chosen cards over the search page, as a reader would, and closes each one again.
# One note takes under a second this way. A separate page load takes several.
NOTES_JS = r"""() => {
  const wanted = NOTE_IDS;
  const path = location.pathname;
  if (/^\/website-login\/(?:captcha|error)/.test(path) || /captcha|安全验证|人机验证/i.test(document.title)) return {gate: 'verification_required'};
  const plain = (value) => value?._rawValue ?? value?._value ?? value;
  const state = window.__chinaSearchNotes ??= {started: Date.now(), index: 0, current: null, notes: []};
  const spent = Date.now() - state.started;
  const finish = () => ({ready: true, notes: state.notes, page_kind: 'notes'});
  if (!state.current) {
    if (state.index >= wanted.length || spent > TIME_LIMIT) return finish();
    const id = wanted[state.index];
    const card = document.querySelector(`section[data-note-id="${id}"]`) || [...document.querySelectorAll('section')].find(s => s.querySelector(`a[href*="${id}"]`));
    const cover = card?.querySelector('a.cover');
    if (!cover) {
      // The list may still be coming back after the previous note was closed.
      if (Date.now() - (state.closed || 0) > 1500) state.index++;
      return {ready: false, page_kind: 'notes'};
    }
    state.current = {id, opened: Date.now()};
    cover.click();
    return {ready: false, page_kind: 'notes'};
  }
  const {id, opened} = state.current, age = Date.now() - opened;
  const entry = plain(plain(window.__INITIAL_STATE__?.note?.noteDetailMap)?.[id]);
  const note = plain(entry?.note), comments = plain(entry?.comments);
  // Until the note arrives the page shows the card's own title and cover. Only a real note has a time.
  const loaded = !!(note?.noteId && note.time), list = comments?.list || [];
  const settled = list.length > 0 || comments?.firstRequestFinish || !Number(String(note?.interactInfo?.commentCount || 0).replace(/\D/g, ''));
  if (!(loaded && settled) && age < (loaded ? 2000 : 4000)) return {ready: false, page_kind: 'notes'};
  if (loaded) {
    const counts = note.interactInfo || {}, author = note.user?.userId;
    state.notes.push({id, title: note.title, content: (note.desc || '').slice(0, 6000), type: note.type, author: note.user?.nickname,
      tags: (note.tagList || []).map(tag => tag.name).slice(0, 20), time: note.time, region: note.ipLocation, images: (note.imageList || []).length,
      likes: counts.likedCount, collects: counts.collectedCount, comments: counts.commentCount, shares: counts.shareCount,
      label: (document.querySelector('#noteContainer [class*="cooperat"], #noteContainer [class*="sponsor"], #noteContainer [class*="goods-card"]')?.innerText || '').slice(0, 60),
      rows: list.slice(0, 12).map(c => ({text: (c.content || '').slice(0, 400), author: c.userInfo?.nickname, by_author: c.userInfo?.userId === author,
                                         likes: c.likeCount, replies: c.subCommentCount, region: c.ipLocation, time: c.createTime}))});
  }
  state.current = null; state.index++; state.closed = Date.now();
  if (/^\/explore\//.test(path)) history.back();
  return {ready: false, page_kind: 'notes'};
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


def checked_rows(page):
    rows = page.get("rows")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise SearchError("parser_changed", "小红书搜索页面未返回卡片数组。", failure_stage="parsing")
    return rows


def search_page(query, diagnostic=None, follow=None):
    """Return the visible cards, and whatever `follow` read from the same tab."""
    page = pages.read_page(search_urls(query), CARDS_JS, operation="xiaohongshu.search", diagnostic=diagnostic,
                           subject=query, follow=follow, budget=36 if follow else 32)
    return checked_rows(page), page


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


def number(raw):
    return (count(raw) or {}).get("value")


def note_document(note_id, card, note=None):
    """One candidate, from its card alone or with the note that was opened."""
    note = note or {}
    body = (note.get("content") or "").strip()
    title = clean(note.get("title")) or clean(card.get("title")) or (clean(content_quality.plain_body(body)[0]) or "")[:40]
    item = new_item("https://www.xiaohongshu.com/explore/" + note_id, "opencli_browser_search")
    item.update(kind="note", origin_observed_at=now(), source_scope="note_opened" if note else "card_only")
    # A note ID starts with the second it was created, which the card itself often shortens to 3天前.
    created = note["time"] / 1000 if type(note.get("time")) in (int, float) else int(note_id[:8], 16)
    created = created if 1.3e9 < created < 4e9 else None
    where = "xiaohongshu.note" if note else "xiaohongshu.search"
    put(item, "title", title, where + ".title")
    put(item, "author", clean(note.get("author")) or clean(card.get("author")), where + ".author")
    put(item, "published_at", timestamp(created), "xiaohongshu.note.time" if note else "xiaohongshu.note_id.time")
    put(item, "published_at_raw", clean(card.get("published_at")), "xiaohongshu.search.date")
    put(item, "snippet", clean(body)[:400] if body else None, "xiaohongshu.note.content")
    put(item, "metrics", metrics(like=note.get("likes") or card.get("likes"), collect=note.get("collects") or card.get("collects"),
                                 comment=note.get("comments") or card.get("comments")), where + ".interactions")
    media = "video" if (note.get("type") or card.get("type")) == "video" else "image"
    put(item, "facts", {"note_type": media, **({"image_count": note["images"]} if note.get("images") else {})}, where + ".type")
    item["limitations"].append("摘要取自正文开头，图片和视频内容未读。打开原帖查看全文和评论。" if note else "仅搜索卡片，打开原帖确认正文与日期。")
    comments = [{"text": row.get("text") or "", "likes": number(row.get("likes")) or 0, "by_author": bool(row.get("by_author"))}
                for row in note.get("rows") or [] if isinstance(row, dict)]
    return Document(item, title, body, tuple(note.get("tags") or ()), item["author"] or "", media, bool(note), None, note.get("images") or 0, comments,
                    number(note.get("likes") or card.get("likes")), number(note.get("collects") or card.get("collects")),
                    number(note.get("comments") or card.get("comments")), created=created, promoted=bool(note.get("label")))


def candidates(rows):
    """Unique readable cards by note ID, in the site's order."""
    found = {}
    for row in rows:
        try:
            note_id, _, original = note_url(row.get("url"))
        except SearchError:
            continue
        if has_note_access(original):
            remember_link(note_id, original)
        found.setdefault(note_id.lower(), row)
    return found


def search(query, limit=5, latest=False, diagnostic=None, *, prefs=None, depth=10):
    """Search, open the most promising notes over the result page, and order them by what they say.

    `depth` is how many notes may be opened. With 0 only the cards are judged.
    """
    prefs = prefs or Preferences(sort="latest" if latest else "best")
    diagnostic = diagnostic if diagnostic is not None else {}
    diagnostic.update(limit=limit, sort=prefs.sort, depth=depth)

    def open_notes(tab, page):
        cards = candidates(checked_rows(page))
        likely = content_quality.rank([note_document(*pair) for pair in cards.items()], query, sort=prefs.sort, promotions=prefs.promotions)
        wanted = [entry.item["platform_id"] for entry in likely[:max(limit, min(depth, limit + 5))]]
        seconds = min(17.0, 1.8 * len(wanted) + 3, tab.remaining() - 4)
        if not wanted or seconds < 3:
            return []
        reader = NOTES_JS.replace("NOTE_IDS", json.dumps(wanted)).replace("TIME_LIMIT", str(int(seconds * 1000)))
        return tab.read(reader, seconds + 3.5, phase="notes").get("notes") or []

    rows, page = search_page(query, diagnostic, open_notes if depth else None)
    cards = candidates(rows)
    if rows and not cards:
        raise SearchError("parser_changed", "小红书结果缺少可用的原帖链接。", failure_stage="parsing")
    store.remember_notes(cards, query)
    notes = {note["id"]: note for note in page.get("followed") or [] if isinstance(note, dict) and note.get("id")}
    documents = [doc for note_id, card in cards.items() if (doc := note_document(note_id, card, notes.get(note_id))).title]
    items, ranking = content_quality.order(documents, query, prefs, limit, read=len(notes) if depth else None)
    result = batch(items, "ok" if items else "no_match", provider="opencli_browser_search", query=query, ranking=ranking)
    result["limitations"] = ["排序和推广判断依据可见文字与互动数据，图片和视频内容未读。"]
    if prefs.sort in ("latest", "popular"):
        result["limitations"].append(f"只在本次读到的 {len(documents)} 条候选内排序，不是全站排序。")
    if page.get("follow_error"):
        result["follow_error"] = page["follow_error"]
        result["limitations"].append("本次没有读到笔记正文，只按搜索卡片排序。")
    if diagnostic.get("cleanup_warning"):
        result["status"] = "partial"
        result["reason_codes"] = [diagnostic["cleanup_warning"]]
    return result


def access_link(note_id, diagnostic):
    """Find a signed link again by repeating the search that first showed the note."""
    if link := known_link(note_id):
        return link
    query = store.note_query(note_id)
    if query:
        record = diagnostic["link_lookup"] = {}
        for row in search_page(query, diagnostic=record)[0]:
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
    content_quality.inspect(item, Document(item, item["title"] or "", content, author=item["author"] or "", media="image",
                                           comments=[{"text": clean(row.get("text")) or "", "likes": 0} for row in fields["rows"] if isinstance(row, dict)]))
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

"""Read visible Baidu Tieba search results and the first floors of a thread."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import re
from urllib.parse import quote, urlsplit

from . import content_quality, pages
from .content_quality import Document
from .core import SearchError, batch, clean, count, new_item, now, put, validate_url
from .ranking import Preferences

GATE_JS = r"""
  const text = (element) => (element?.innerText || '').trim();
  const body = text(document.body);
  if (/(^|\.)(?:wappass|passport)\.baidu\.com$/.test(location.hostname))
    return {gate: /captcha|verify/i.test(location.pathname) ? 'verification_required' : 'login_required'};
  if (location.hostname !== 'tieba.baidu.com') return {gate: 'permission_denied'};
  if (/安全验证|人机验证/.test(document.title) || (body.length < 1200 && /百度安全验证|请完成.{0,8}验证/.test(body)))
    return {gate: 'verification_required'};
"""

SEARCH_JS = "() => {" + GATE_JS + r"""
  const rows = [];
  for (const card of document.querySelectorAll('.threadcardclass')) {
    const id = [...card.querySelectorAll('a[href*="/p/"]')].map(a => /\/p\/(\d+)/.exec(a.href)?.[1]).find(Boolean);
    const title = text(card.querySelector('.title-wrap'));
    const snippet = text(card.querySelector('.abstract-wrap'));
    if (!id || !(title || snippet)) continue;
    const top = text(card.querySelector('.top-title'));
    const numbers = [...card.querySelectorAll('.action-number')].map(text);
    rows.push({id, title: title.slice(0, 300), snippet: snippet.slice(0, 600), forum: text(card.querySelector('.forum-name-text')),
               author: text(card.querySelector('.forum-attention')), date: /发布于\s*([\d-]+)/.exec(top)?.[1], replies: numbers[1], likes: numbers[2]});
  }
  const noMatch = !rows.length && /没有找到|暂无相关|抱歉/.test(body);
  return {ready: rows.length > 0 || noMatch, rows, page_kind: 'search'};
}"""

THREAD_JS = "() => {" + GATE_JS + r"""
  if (/该贴已被删除|贴子不存在|帖子不存在|页面不存在/.test(body.slice(0, 1500))) return {gate: 'no_match'};
  if (/^\/p\/(\d+)/.exec(location.pathname)?.[1] !== THREAD_ID) return {gate: 'permission_denied'};
  const title = text(document.querySelector('.pb-title'));
  if (!title) return {ready: false, page_kind: 'thread'};
  const first = document.querySelector('.image-text') || document;
  const head = first.querySelector('.head-line');
  const parts = (root) => [...(root?.querySelectorAll('.pb-text-wrapper') || [])].map(text).filter(Boolean).join('\n');
  const floors = [];
  for (const item of document.querySelectorAll('.pb-comment-item')) {
    const content = parts(item.querySelector('.comment-content'));
    if (!content) continue;
    const meta = text(item.querySelector('.comment-desc-left'));
    floors.push({author: text(item.querySelector('.head-name')), content: content.slice(0, 4000),
                 floor: /第?\s*(\d+)\s*楼/.exec(meta)?.[1], date: /\d{4}-\d{2}-\d{2}|\d{2}-\d{2}/.exec(meta)?.[0]});
    if (floors.length === 10) break;
  }
  const total = /全部回复\s*\((\d+)\)/.exec(body)?.[1];
  window.__chinaSearchSeen ??= Date.now();
  return {ready: floors.length >= 5 || Date.now() - window.__chinaSearchSeen > 1500, title, forum: text(document.querySelector('.forum-name')).replace(/\s+/g, ''),
          author: text(head?.querySelector('.head-name')), date: /\d{4}-\d{2}-\d{2}|\d{2}-\d{2}/.exec(text(head?.querySelector('.desc-info')))?.[0],
          content: parts(first.querySelector('.pb-content-wrap')).slice(0, 20000), total, floors, page_kind: 'thread'};
}"""


def thread_id(url):
    checked, _ = validate_url(url, "tieba")
    match = re.fullmatch(r"/p/(\d{1,20})/?", urlsplit(checked).path)
    if not match:
        raise SearchError("invalid_url", "请使用贴吧主题帖链接，例如 https://tieba.baidu.com/p/数字。")
    return match[1]


def metrics(**values):
    return {key: value for key, raw in values.items() if (value := count(raw)) is not None}


def day(raw):
    """The start of a full date in China, as an epoch. Dates without a year stay unknown."""
    try:
        return datetime.strptime(raw or "", "%Y-%m-%d").replace(tzinfo=timezone(timedelta(hours=8))).timestamp()
    except ValueError:
        return None


def search(query, limit=5, diagnostic=None, *, prefs=None):
    prefs = prefs or Preferences()
    page = pages.read_page("https://tieba.baidu.com/f/search/res?ie=utf-8&qw=" + quote(query, safe=""), SEARCH_JS,
                           operation="tieba.search", diagnostic=diagnostic, subject=query)
    documents = []
    for row in page.get("rows") or []:
        title = clean(row.get("title")) or (clean(row.get("snippet")) or "")[:60]
        item = new_item(f"https://tieba.baidu.com/p/{row['id']}", "opencli_browser_search")
        item.update(kind="thread", origin_observed_at=now(), source_scope="card_only")
        put(item, "title", title, "tieba.search.title")
        put(item, "snippet", clean(row.get("snippet")), "tieba.search.abstract")
        put(item, "author", clean(row.get("author")), "tieba.search.author")
        put(item, "published_at_raw", clean(row.get("date")), "tieba.search.date")
        put(item, "metrics", metrics(reply=row.get("replies"), like=row.get("likes")), "tieba.search.actions")
        put(item, "facts", {"forum": clean(row.get("forum"))} if clean(row.get("forum")) else {}, "tieba.search.forum")
        item["limitations"].append("仅为搜索卡片摘要，打开原帖核对内容与日期。")
        documents.append(Document(item, title, row.get("snippet") or "", (), item["author"] or "", "text", True, None, 0, [], (count(row.get("likes")) or {}).get("value", 0), None,
                                  (count(row.get("replies")) or {}).get("value", 0), created=day(row.get("date"))))
    items, ranking = content_quality.order(documents, query, prefs, limit)
    return batch(items, "ok" if items else "no_match", provider="opencli", ranking=ranking)


def fetch(url, body_limit=8000, diagnostic=None):
    resource = thread_id(url)
    canonical = "https://tieba.baidu.com/p/" + resource
    page = pages.read_page(canonical, THREAD_JS.replace("THREAD_ID", json.dumps(resource)), operation="tieba.thread",
                           diagnostic=diagnostic)
    item = new_item(canonical, "opencli")
    item.update(kind="thread", origin_observed_at=now())
    put(item, "title", clean(page.get("title")), "tieba.thread.title")
    put(item, "author", clean(page.get("author")), "tieba.thread.author")
    put(item, "published_at_raw", clean(page.get("date")), "tieba.thread.date")
    content = (page.get("content") or "").strip()
    if content:
        put(item, "body_text", content[:body_limit], "tieba.thread.first_floor")
        item["body_scope"] = "article_excerpt" if len(content) > body_limit else "visible_article"
    else:
        item["limitations"].append("首楼没有可读文字，可能只有图片。")
    put(item, "metrics", metrics(reply=page.get("total")), "tieba.thread.replies")
    put(item, "facts", {"forum": clean(page.get("forum"))} if clean(page.get("forum")) else {}, "tieba.thread.forum")
    replies = [{"text": row["content"], "author": clean(row.get("author")), "published_at_raw": clean(row.get("date")),
                "floor": clean(row.get("floor")), "rating_raw": None, "source_location": "tieba.floors"}
               for row in page.get("floors") or [] if isinstance(row, dict) and row.get("content")]
    if replies:
        put(item, "reviews", replies, "tieba.floors")
        item["reviews_status"] = "partial"
        item["limitations"].append("仅含首屏楼层，未读取楼中楼、图片和后续分页。")
    return batch([item], "partial", provider="opencli", reason_codes=["first_floors_only"])

"""Read visible Zhihu search results, questions, answers and articles."""
from __future__ import annotations

import json
import re
from urllib.parse import quote, urlsplit

from . import content_quality, pages
from .content_quality import Document
from .core import SearchError, batch, clean, count, new_item, now, put, timestamp, validate_url
from .ranking import Preferences

GOODS_JS = r"""
  // Product cards pay the author a commission. The page draws them as cards, its data marks them as links.
  const GOODS_LINK = 'a[data-draft-type="mcn-link-card"], [data-mcn-id], a[href*="u.jd.com"], a[href*="s.click.taobao"]';
  const source = (element) => {
    const key = Object.keys(element).find(name => name.startsWith('__reactFiber$'));
    for (let fiber = key && element[key], depth = 0; fiber && depth < 25; fiber = fiber.return, depth++) {
      const found = Object.values(fiber.memoizedProps || {}).find(value => value?.voteupCount !== undefined && typeof value.content === 'string' || value?.object?.voteupCount !== undefined);
      if (found) return found.object || found;
    }
  };
  const goodsIn = (element) => {
    let count = element.querySelectorAll('[class*="MCNLinkCardContainer"]').length || element.querySelectorAll(GOODS_LINK).length, promoted = false;
    try {
      const data = source(element);
      if (data?.content) count = Math.max(count, new DOMParser().parseFromString(data.content, 'text/html').querySelectorAll(GOODS_LINK).length);
      promoted = !!(data?.isZhiPlus || data?.isZhiPlusContent);
    } catch {}
    return {goods: count, promoted};
  };
"""

GATE_JS = r"""
  const text = (element) => (element?.innerText || '').replace(/[\u200b\u200e]/g, '').trim();
  const body = text(document.body);
  const path = location.pathname;
  if (!/(^|\.)zhihu\.com$/.test(location.hostname)) return {gate: 'permission_denied'};
  if (/^\/account\/unhuman/.test(path) || /安全验证|人机验证/.test(document.title) ||
      (body.length < 1500 && /网络环境存在异常|请完成.{0,8}验证|点击下方验证按钮/.test(body))) return {gate: 'verification_required'};
  if (/^\/(?:signin|signup)/.test(path)) return {gate: 'login_required'};
  if (/没有知识存在的荒原|页面不存在/.test(body.slice(0, 1200))) return {gate: 'no_match'};
  if (body.length < 400 && /请求存在异常|暂时限制/.test(body)) return {gate: 'rate_limited'};
"""

SEARCH_JS = "() => {" + GATE_JS + GOODS_JS + r"""
  const rows = [];
  // The page already holds the whole text and the author's record for every card.
  const readable = (html) => { const page = new DOMParser().parseFromString(html || '', 'text/html'); page.querySelectorAll('style, script, noscript').forEach(e => e.remove()); return page; };
  for (const card of document.querySelectorAll('.SearchResult-Card .ContentItem')) {
    const link = card.querySelector('.ContentItem-title a[href]');
    if (!link) continue;
    const excerpt = card.querySelector('.RichContent-inner .RichText');
    const lead = text(excerpt?.querySelector('b'));
    let snippet = text(excerpt), author = '';
    if (lead && /^[：:]/.test(snippet.slice(lead.length))) { author = lead; snippet = snippet.slice(lead.length + 1).trim(); }
    const actions = text(card.querySelector('.ContentItem-actions'));
    let more = {};
    try {
      const object = source(card);
      if (object) {
        const page = readable(object.content), whole = (page.body.textContent || '').replace(/\s+/g, ' ').trim();
        more = {content: whole.slice(0, 6000), length: whole.length, images: page.querySelectorAll('img').length,
                goods: page.querySelectorAll(GOODS_LINK).length,
                links: [...page.querySelectorAll('a[href]')].filter(a => !/zhihu\.com/.test(a.href)).length,
                promoted: !!(object.isZhiPlus || object.isZhiPlusContent), favorites: object.zfavCount, created: object.createdTime, updated: object.updatedTime,
                followers: object.author?.followerCount, author_votes: object.author?.voteupCount, headline: (object.author?.headline || '').slice(0, 120),
                badge: object.author?.badgeV2String ? (/"title":"([^"]*)"/.exec(object.author.badgeV2String)?.[1] || '') : ''};
      }
    } catch {}
    rows.push({...more, title: text(link), url: new URL(link.getAttribute('href'), location.href).href, snippet: snippet.slice(0, 600),
               author, votes: /赞同\s*([\d.,]+\s*[万亿]?)/.exec(actions)?.[1], comments: /([\d.,]+\s*[万亿]?)\s*条评论/.exec(actions)?.[1],
               date: text(card.querySelector('.SearchItem-time'))});
  }
  const noMatch = !rows.length && /没有找到相关|暂无搜索结果|未找到相关内容/.test(body);
  return {ready: rows.length > 0 || noMatch, rows, page_kind: 'search'};
}"""

ANSWERS_JS = "() => {" + GATE_JS + GOODS_JS + r"""
  const wanted = ANSWER_ID;
  const number = (item, name) => item.querySelector(`meta[itemprop="${name}"]`)?.content;
  const title = text(document.querySelector('h1.QuestionHeader-title'));
  if (!title) return {ready: false, page_kind: 'question'};
  const answers = [];
  for (const item of document.querySelectorAll('.AnswerItem')) {
    let zop = {};
    try { zop = JSON.parse(item.getAttribute('data-zop') || '{}'); } catch {}
    const id = String(zop.itemId || item.getAttribute('name') || '');
    const content = text(item.querySelector('.RichContent-inner'));
    if (!/^\d+$/.test(id) || !content || (wanted && id !== wanted)) continue;
    answers.push({...goodsIn(item), id, author: zop.authorName, content: content.slice(0, 20000), votes: number(item, 'upvoteCount'),
                  comments: number(item, 'commentCount'), created: number(item, 'dateCreated'), modified: number(item, 'dateModified'),
                  paid: !!item.querySelector('[class*="KfeCollection"]')});
    if (answers.length === 5) break;
  }
  const board = [...document.querySelectorAll('.NumberBoard-itemValue')].map(e => e.getAttribute('title') || text(e));
  const total = /([\d,]+)\s*个回答/.exec(body)?.[1];
  window.__chinaSearchSeen ??= Date.now();
  const settled = Date.now() - window.__chinaSearchSeen > 1500;
  return {ready: wanted ? answers.length > 0 : answers.length >= 5 || settled && (answers.length > 0 || /暂时还没有回答/.test(body)),
          title, detail: text(document.querySelector('.QuestionRichText')).slice(0, 8000), followers: board[0], views: board[1],
          total, answers, page_kind: wanted ? 'answer' : 'question'};
}"""

ARTICLE_JS = "() => {" + GATE_JS + GOODS_JS + r"""
  const content = text(document.querySelector('.Post-RichTextContainer .RichText, .Post-RichText'));
  const title = text(document.querySelector('h1.Post-Title'));
  const votes = /赞同\s*([\d.,]+\s*[万亿]?)/.exec(text(document.querySelector('.Post-SideActions, .RichContent-actions, .ContentItem-actions')))?.[1];
  const article = document.querySelector('.Post-RichTextContainer, .Post-content');
  return {...(article ? goodsIn(article) : {}), ready: !!title && !!content, title, content: content.slice(0, 50000), votes, author: text(document.querySelector('.Post-Header .AuthorInfo-name, .AuthorInfo-name')),
          date: text(document.querySelector('.ContentItem-time')), paid: !!document.querySelector('[class*="KfeCollection"]'), page_kind: 'article'};
}"""


def parse_url(url):
    """Return (kind, question or article id, answer id) for a readable Zhihu page."""
    checked, _ = validate_url(url, "zhihu")
    part = urlsplit(checked)
    if part.hostname == "zhuanlan.zhihu.com" and (match := re.fullmatch(r"/p/(\d+)/?", part.path)):
        return "article", match[1], None
    if match := re.fullmatch(r"/question/(\d+)(?:/answer/(\d+)|/answers/\w+)?/?", part.path):
        return ("answer" if match[2] else "question"), match[1], match[2]
    raise SearchError("invalid_url", "请使用知乎问题、回答或专栏文章链接。")


def metrics(**values):
    return {key: value for key, raw in values.items() if (value := count(raw)) is not None}


def number(raw):
    return (count(re.sub(r"[\s\u200b]", "", str(raw))) or {}).get("value") if raw not in (None, "") else None


def search(query, limit=5, diagnostic=None, *, prefs=None):
    prefs = prefs or Preferences()
    page = pages.read_page("https://www.zhihu.com/search?type=content&q=" + quote(query, safe=""), SEARCH_JS,
                           operation="zhihu.search", diagnostic=diagnostic, subject=query)
    documents = []
    for row in page.get("rows") or []:
        try:
            kind, *_ = parse_url(row.get("url"))
        except SearchError:
            continue  # Paid columns, topics and promotions are not readable sources here.
        title = clean(row.get("title"))
        if not title:
            continue
        item = new_item(row["url"], "opencli_browser_search")
        item.update(kind=kind, origin_observed_at=now(), source_scope="card_only")
        put(item, "title", title, "zhihu.search.title")
        put(item, "snippet", clean(row.get("snippet")), "zhihu.search.excerpt")
        put(item, "author", clean(row.get("author")), "zhihu.search.author")
        put(item, "published_at_raw", clean(row.get("date")), "zhihu.search.date")
        put(item, "published_at", timestamp(row.get("created")), "zhihu.search.created")
        put(item, "metrics", metrics(upvote=number(row.get("votes")), collect=row.get("favorites"), comment=number(row.get("comments"))), "zhihu.search.actions")
        facts = {name: value for name, value in (("author_headline", clean(row.get("headline"))), ("author_badge", clean(row.get("badge"))),
                                                 ("length", row.get("length")), ("product_cards", row.get("goods"))) if value}
        put(item, "facts", facts, "zhihu.search.card")
        item["limitations"].append("仅为搜索卡片摘要，打开原文核对完整回答。")
        documents.append(Document(item, title, row.get("content") or row.get("snippet") or "", (), item["author"] or "", "text", bool(row.get("content")), row.get("length"),
                                  row.get("images") or 0, [], number(row.get("votes")) or 0, row.get("favorites"), number(row.get("comments")), None, row.get("followers"),
                                  row.get("created"), row.get("updated"), row.get("goods") or 0, bool(row.get("promoted"))))
    if page.get("rows") and not documents:
        raise SearchError("parser_changed", "知乎搜索结果缺少可读取的链接。", failure_stage="parsing")
    items, ranking = content_quality.order(documents, query, prefs, limit)
    return batch(items, "ok" if items else "no_match", provider="opencli", ranking=ranking)


def answer_item(question_id, title, row, body_limit):
    item = new_item(f"https://www.zhihu.com/question/{question_id}/answer/{row['id']}", "opencli")
    item.update(kind="answer", origin_observed_at=now())
    put(item, "title", title, "zhihu.question.title")
    put(item, "author", clean(row.get("author")), "zhihu.answer.author")
    put(item, "body_text", row["content"][:body_limit], "zhihu.answer.visible_text")
    item["body_scope"] = "article_excerpt" if len(row["content"]) > body_limit else "visible_article"
    put(item, "published_at", timestamp(row.get("created")), "zhihu.answer.dateCreated")
    put(item, "metrics", metrics(upvote=row.get("votes"), comment=row.get("comments")), "zhihu.answer.meta")
    if modified := timestamp(row.get("modified")):
        item["facts"]["modified_at"] = modified
    if row.get("paid"):
        item["body_scope"] = "article_excerpt"
        item["limitations"].append("该回答含付费内容，只读到公开部分。")
    judge_text(item, title, row)
    return item


def judge_text(item, title, page):
    """Answers and articles get the same check for product cards, paid promotion and sales talk."""
    if goods := page.get("goods"):
        item["facts"]["product_cards"] = goods
    content_quality.inspect(item, Document(item, title or "", page["content"], author=item["author"] or "", media="text", goods=goods or 0, promoted=bool(page.get("promoted"))))


def fetch(url, body_limit=8000, diagnostic=None):
    kind, resource, answer_id = parse_url(url)
    if kind == "article":
        canonical = "https://zhuanlan.zhihu.com/p/" + resource
        page = pages.read_page(canonical, ARTICLE_JS, operation="zhihu.article", diagnostic=diagnostic)
        item = new_item(canonical, "opencli")
        item.update(kind="article", origin_observed_at=now())
        put(item, "title", clean(page.get("title")), "zhihu.article.title")
        put(item, "author", clean(page.get("author")), "zhihu.article.author")
        put(item, "body_text", page["content"][:body_limit], "zhihu.article.visible_text")
        item["body_scope"] = "article_excerpt" if len(page["content"]) > body_limit or page.get("paid") else "visible_article"
        put(item, "published_at_raw", clean(page.get("date")), "zhihu.article.date")
        put(item, "metrics", metrics(upvote=page.get("votes")), "zhihu.article.actions")
        judge_text(item, item["title"], page)
        return batch([item], "ok", provider="opencli")
    canonical = "https://www.zhihu.com/question/" + resource + (f"/answer/{answer_id}" if answer_id else "")
    page = pages.read_page(canonical, ANSWERS_JS.replace("ANSWER_ID", json.dumps(answer_id)),
                           operation="zhihu." + kind, diagnostic=diagnostic)
    title = clean(page.get("title"))
    rows = [row for row in page.get("answers") or [] if isinstance(row, dict) and row.get("content")]
    # Several long answers together would drown the caller. A single answer gets the full allowance.
    answers = [answer_item(resource, title, row, body_limit if answer_id else min(body_limit, 3000)) for row in rows]
    if answer_id:
        if not answers:
            raise SearchError("parser_changed", "知乎页面未显示指定的回答。", failure_stage="parsing")
        return batch(answers[:1], "ok", provider="opencli")
    question = new_item(canonical, "opencli")
    question.update(kind="question", origin_observed_at=now())
    put(question, "title", title, "zhihu.question.title")
    put(question, "description", page.get("detail"), "zhihu.question.detail")
    put(question, "metrics", metrics(answer=page.get("total"), follower=page.get("followers"), view=page.get("views")),
        "zhihu.question.board")
    question["limitations"].append(f"只读取页面首屏的 {len(answers)} 个回答，按知乎默认排序，不代表全部观点。")
    return batch([question, *answers], "partial" if answers else "ok", provider="opencli",
                 reason_codes=["visible_answers_only"] if answers else ["no_answers_yet"])

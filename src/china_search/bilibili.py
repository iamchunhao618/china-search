"""Read Bilibili search cards, public video metadata and timestamped player preview frames."""
from __future__ import annotations

import base64
import binascii
import json
import re
from urllib.parse import parse_qs, quote, urlsplit

from . import content_quality, opencli, pages
from .content_quality import Document
from .core import SearchError, batch, clean, count, new_item, now, put, timestamp
from .ranking import Preferences


API_JS = r"""
  const get = (url) => fetch(url, {
    credentials: 'omit', redirect: 'error', signal: AbortSignal.timeout(4500),
  });
  const httpError = (status) => {
    if (status === 401) throw 'login_required';
    if (status === 403) throw 'permission_denied';
    if (status === 412) throw 'verification_required';
    if (status === 429) throw 'rate_limited';
    if (status === 404) throw 'no_match';
    if (status < 200 || status >= 300) throw 'network_unavailable';
  };
  const api = async (path, params) => {
    const response = await get('https://api.bilibili.com' + path + '?' + new URLSearchParams(params));
    httpError(response.status);
    const result = await response.json();
    if (result.code === -101) throw 'login_required';
    if ([-352, -412].includes(result.code)) throw 'verification_required';
    if ([-403, -10403].includes(result.code)) throw 'permission_denied';
    if (result.code === -404) throw 'no_match';
    if (result.code !== 0 || !result.data) throw 'parser_changed';
    return result.data;
  };
"""

PREVIEW_JS = r"""(async (request) => {
  const error = (status) => ({status});
  if (/^https:\/\/(?:www\.)?bilibili\.com\/$/.test(location.href))
    return error('page_unavailable');
  if (/安全验证|验证码|captcha|^412\b/i.test(document.title))
    return error('verification_required');
  if (location.hostname === 'passport.bilibili.com') return error('login_required');
  if (location.origin !== 'https://www.bilibili.com' ||
      location.pathname.replace(/\/$/, '') !== '/video/' + request.bvid)
    return error('page_unavailable');

API_HELPERS
  try {
    const meta = await api('/x/web-interface/view', {bvid: request.bvid});
    if (meta.bvid !== request.bvid || !Array.isArray(meta.pages)) return error('parser_changed');
    if (meta.rights?.pay || meta.rights?.ugc_pay || meta.rights?.arc_pay ||
        meta.is_upower_exclusive || meta.is_upower_play) return error('permission_denied');
    const part = meta.pages.find(info => info.page === request.part);
    if (!part || !Number.isFinite(part.duration)) return error('invalid_input');
    const seconds = request.seconds || [0, Math.floor(part.duration / 2), Math.max(0, part.duration - 1)];
    if (seconds.some(t => t >= part.duration)) return error('invalid_input');
    const p = await api('/x/player/videoshot', {bvid: request.bvid, cid: part.cid, index: 1});
    if (!p.image?.length || !p.index?.length) return error('no_match');
    const {img_x_len: cols, img_y_len: rows, img_x_size: width, img_y_size: height} = p;
    if (![cols, rows, width, height].every(n => Number.isInteger(n) && n > 0) ||
        cols * width > 6000 || rows * height > 6000 ||
        !Array.isArray(p.image) || !Array.isArray(p.index) || p.index.length > 10000 ||
        p.index[0] !== 0 || p.index[1] !== 0) return error('parser_changed');
    // Bilibili's timeline index starts with a sentinel, then one timestamp per tile.
    const times = p.index.slice(1);
    if (times.some((t, i) => !Number.isFinite(t) || (i > 0 && t < times[i - 1])) ||
        times.length > p.image.length * cols * rows) return error('parser_changed');
    const tiles = new Map();
    for (const second of seconds) {
      const tile = times.reduce((best, t, i) =>
        Math.abs(second - t) < Math.abs(second - times[best]) ? i : best, 0);
      if (!tiles.has(tile)) tiles.set(tile, []);
      tiles.get(tile).push(second);
    }
    const perSheet = cols * rows;
    const cdn = /^https:\/\/(?:bimp|i[0-3])\.hdslb\.com\/[a-zA-Z0-9/_!@.~-]+$/;
    const loadSheet = async (sheet) => {
      const url = new URL(p.image[sheet], location.origin).href;
      if (!cdn.test(url)) throw 'permission_denied';
      const response = await get(url);
      httpError(response.status);
      if (!/^image\/(jpeg|png|webp)(?:;|$)/i.test(response.headers.get('content-type') || ''))
        throw 'parser_changed';
      const blob = await response.blob();
      if (blob.size > 2 * 1024 * 1024) throw 'response_too_large';
      return createImageBitmap(blob);
    };
    const sheets = new Map();
    try {
      for (const tile of tiles.keys()) {
        const sheet = Math.floor(tile / perSheet);
        if (!sheets.has(sheet)) sheets.set(sheet, await loadSheet(sheet));
      }
      const canvas = document.createElement('canvas');
      const scale = Math.min(1, 480 / Math.max(width, height));
      canvas.width = Math.max(1, Math.round(width * scale));
      canvas.height = Math.max(1, Math.round(height * scale));
      const ctx = canvas.getContext('2d');
      const frames = [];
      for (const [tile, requested] of tiles) {
        const cell = tile % perSheet;
        const image = sheets.get(Math.floor(tile / perSheet));
        const x = (cell % cols) * width, y = Math.floor(cell / cols) * height;
        if (x + width > image.width || y + height > image.height) return error('parser_changed');
        ctx.drawImage(image, x, y, width, height, 0, 0, canvas.width, canvas.height);
        frames.push({seconds: times[tile], requested_seconds: requested,
                     width: canvas.width, height: canvas.height, jpeg: canvas.toDataURL('image/jpeg', 0.8).split(',')[1]});
      }
      return {status: 'ok', title: meta.title, duration_s: part.duration, frames};
    } finally {
      for (const image of sheets.values()) image.close();
    }
  } catch (e) {
    return error(typeof e === 'string' ? e :
      (e?.name === 'TimeoutError' ? 'opencli_timeout' : 'network_unavailable'));
  }
})""".replace("API_HELPERS\n", API_JS)

DETAIL_JS = r"""async () => {
  if (location.hostname === 'passport.bilibili.com') return {gate: 'login_required'};
  if (/安全验证|验证码|captcha|^412\b/i.test(document.title)) return {gate: 'verification_required'};
  if (location.origin !== 'https://www.bilibili.com') return {gate: 'permission_denied'};
API_HELPERS
  try {
    const meta = await api('/x/web-interface/view', {bvid: VIDEO_ID});
    return {ready: true, video: {bvid: meta.bvid, title: meta.title, author: meta.owner?.name, description: meta.desc, published: meta.pubdate,
      stats: meta.stat, category: meta.tname, parts: (meta.pages || []).map(p => ({page: p.page, title: p.part, duration: p.duration})).slice(0, 200)}};
  } catch (e) {
    if (e === 'parser_changed') return {ready: true, video: null};
    if (typeof e === 'string') return {gate: e};
    return {ready: false, page_kind: 'video'};
  }
}""".replace("API_HELPERS\n", API_JS)

SEARCH_JS = r"""() => {
  if (location.hostname === 'passport.bilibili.com') return {gate: 'login_required'};
  if (location.origin !== 'https://search.bilibili.com') return {gate: 'permission_denied'};
  const text = (element) => (element?.innerText || '').trim();
  const body = text(document.body);
  if (/安全验证|验证码|captcha|^412\b/i.test(document.title) || /错误号[:：]\s*412|安全风控策略/.test(body.slice(0, 2000))) return {gate: 'verification_required'};
  const rows = [];
  // The page is delivered with its search data, which has more than the card shows.
  const known = new Map((window.__pinia?.searchTypeResponse?.searchTypeResponse?.result || []).map(row => [row.bvid, row]));
  for (const card of document.querySelectorAll('.bili-video-card')) {
    // Ads and paid courses use the same card without a video link.
    const id = [...card.querySelectorAll('a[href]')].map(a => /^https:\/\/www\.bilibili\.com\/video\/(BV[A-Za-z0-9]{10})/.exec(a.href)?.[1]).find(Boolean);
    const heading = card.querySelector('h3'), title = heading?.getAttribute('title') || text(heading);
    if (!id || !title || rows.some(row => row.id === id)) continue;
    const [view, danmaku] = [...card.querySelectorAll('.bili-video-card__stats--item')].map(text);
    const more = known.get(id) || {};
    rows.push({id, title, view, danmaku, likes: more.like, favorites: more.favorites, comments: more.review, published: more.pubdate,
               description: (more.description || '').slice(0, 1500), tags: more.tag, category: more.typename, paid: !!(more.is_pay || more.is_charge_video), duration: text(card.querySelector('.bili-video-card__stats__duration')),
               author: text(card.querySelector('.bili-video-card__info--author')), date: text(card.querySelector('.bili-video-card__info--date')).replace(/^[·\s]+/, '')});
  }
  const noMatch = !rows.length && /没有相关数据|没有找到相关/.test(body);
  return {ready: rows.length > 0 || noMatch, rows, page_kind: 'search'};
}"""


def video_part(url: str) -> tuple[str, str, int]:
    route = opencli.detail_route(url)
    if not route or route[1] != "bilibili":
        raise SearchError("invalid_url", "请提供 B 站 BV 视频原链接。")
    parts = parse_qs(urlsplit(route[0]).query, keep_blank_values=True).get("p", ["1"])
    if len(parts) != 1 or not re.fullmatch(r"[1-9][0-9]{0,5}", parts[0]):
        raise SearchError("invalid_input", "B 站分 P 必须是一个正整数。")
    resource = route[2]
    canonical = f"https://www.bilibili.com/video/{resource}/"
    if int(parts[0]) != 1:
        canonical += f"?p={parts[0]}"
    return resource, canonical, int(parts[0])


def preview_frames(url, seconds, diagnostic=None):
    bvid, canonical, part = video_part(url)
    request = json.dumps({"bvid": bvid, "part": part, "seconds": seconds}, allow_nan=False)
    diagnostic = diagnostic if diagnostic is not None else {}
    # The page only has to reach the right origin. Its own player does not need to finish loading.
    reader = ("async () => { const result = await " + PREVIEW_JS + "(" + request + ");"
              " return {ready: result.status !== 'page_unavailable', result}; }")
    page = pages.read_page(canonical, reader, operation="bilibili.frames", diagnostic=diagnostic, seconds=12, grace=13)
    result, cleaned = page.get("result"), diagnostic.get("cleanup_succeeded", False)
    if not isinstance(result, dict):
        raise SearchError("parser_changed", "未收到可用的 B 站预览帧结果。")
    status = result.get("status")
    if status != "ok":
        messages = {"invalid_input": "分 P 或时间点不在视频范围内。", "no_match": "B 站没有返回这段视频的预览帧。"}
        safe_codes = ("page_unavailable", "login_required", "permission_denied", "verification_required",
                      "rate_limited", "invalid_input", "no_match", "opencli_timeout", "network_unavailable",
                      "parser_changed", "response_too_large")
        raise SearchError(status if status in safe_codes else "parser_changed",
                          messages.get(status, "未能读取 B 站公开的预览帧。"), failure_stage="preview_frames")
    frames = result.get("frames")
    if not isinstance(frames, list) or not 1 <= len(frames) <= 4:
        raise SearchError("parser_changed", "B 站未返回有效预览帧。")
    images = []
    for frame in frames:
        data = frame.pop("jpeg", None) if isinstance(frame, dict) else None
        try:
            if not isinstance(data, str) or len(data) > 220000 or not base64.b64decode(data, validate=True).startswith(b"\xff\xd8\xff"):
                raise ValueError()
        except (ValueError, binascii.Error):
            raise SearchError("parser_changed", "B 站返回的预览图不是有效的 JPEG。") from None
        images.append(data)
    return batch(status="partial", provider="bilibili_player_preview", canonical_url=canonical, part=part,
                 title=result.get("title"), duration_s=result.get("duration_s"), frames=frames, images=images,
                 cleanup_succeeded=cleaned,
                 limitations=["B 站官方预览帧为分段抽样，按实际帧时间解读。", "本次未读音轨，画面之间的内容未知。"])


def search(phrase, limit=8, diagnostic=None, *, prefs=None):
    prefs = prefs or Preferences()
    # The site itself can sort all matching videos by date or views.
    url = "https://search.bilibili.com/video?keyword=" + quote(phrase, safe="") + {"latest": "&order=pubdate", "popular": "&order=click"}.get(prefs.sort, "")
    page = pages.read_page(url, SEARCH_JS, operation="bilibili.search", diagnostic=diagnostic, subject=phrase)
    documents = []
    for row in page.get("rows") or []:
        if not re.fullmatch(r"BV[A-Za-z0-9]{10}", str(row.get("id"))):
            continue
        item = new_item(f"https://www.bilibili.com/video/{row['id']}/", "opencli_browser_search")
        item.update(kind="video", origin_observed_at=now(), source_scope="card_only")
        put(item, "title", clean(row.get("title")), "bilibili.search.title")
        put(item, "author", clean(row.get("author")), "bilibili.search.author")
        put(item, "published_at_raw", clean(row.get("date")), "bilibili.search.date")
        put(item, "published_at", timestamp(row.get("published")), "bilibili.search.pubdate")
        put(item, "snippet", (clean(row.get("description")) or "")[:300], "bilibili.search.description")
        values = {"view": row.get("view"), "danmaku": row.get("danmaku"), "like": row.get("likes"), "favorite": row.get("favorites"), "reply": row.get("comments")}
        put(item, "metrics", {name: value for name, raw in values.items() if (value := count(raw)) is not None}, "bilibili.search.stats")
        if duration := clean(row.get("duration")):
            put(item, "facts", {"duration": duration, **({"paid": True} if row.get("paid") else {})}, "bilibili.search.duration")
        documents.append(Document(item, item["title"] or "", row.get("description") or "", tuple(filter(None, str(row.get("tags") or "").split(","))), item["author"] or "", "video", True, None, 0, [],
                                  row.get("likes"), row.get("favorites"), row.get("comments"), (count(row.get("view")) or {}).get("value"), None, row.get("published"),
                                  talk=(count(row.get("danmaku")) or {}).get("value", 0) + (row.get("comments") or 0)))
    items, ranking = content_quality.order(documents, phrase, prefs, limit, scope="site" if prefs.sort in ("latest", "popular") else "candidates")
    return batch(items, "ok" if items else "no_match", provider="opencli", ranking=ranking)


def clock(seconds):
    minutes, second = divmod(int(seconds), 60)
    hours, minute = divmod(minutes, 60)
    return f"{hours}:{minute:02}:{second:02}" if hours else f"{minute:02}:{second:02}"


def fetch(url, body_limit=8000, diagnostic=None):
    """Read one video's public metadata from the site's own API, inside its page."""
    bvid, canonical, part = video_part(url)
    page = pages.read_page(canonical, DETAIL_JS.replace("VIDEO_ID", json.dumps(bvid)), operation="bilibili.video",
                           diagnostic=diagnostic, grace=9)
    video = page.get("video")
    if not isinstance(video, dict) or video.get("bvid") != bvid or not clean(video.get("title")):
        raise SearchError("parser_changed", "B 站未返回该 BV 的有效视频详情。", failure_stage="parsing")
    parts = [row for row in video.get("parts") or [] if isinstance(row, dict)]
    current = next((row for row in parts if row.get("page") == part), None)
    if parts and not current:
        raise SearchError("invalid_input", f"这个视频只有 {len(parts)} 个分 P。")
    item = new_item(canonical, "opencli")
    item.update(kind="video", origin_observed_at=now())
    location = "bilibili.video"
    put(item, "title", clean(video["title"]), location + ".title")
    put(item, "author", clean(video.get("author")), location + ".author")
    put(item, "description", (video.get("description") or "").strip()[:body_limit], location + ".description")
    if type(video.get("published")) is int:
        put(item, "published_at_raw", str(video["published"]), location + ".pubdate")
        put(item, "published_at", timestamp(video["published"]), location + ".pubdate")
    stats = video.get("stats") if isinstance(video.get("stats"), dict) else {}
    put(item, "metrics", {name: value for name in ("view", "like", "favorite", "reply", "danmaku", "coin", "share")
                          if (value := count(stats.get(name))) is not None}, location + ".stats")
    facts = {}
    if category := clean(video.get("category")):
        facts["category"] = category
    if current and type(current.get("duration")) in (int, float):
        facts["duration"] = clock(current["duration"])
    if len(parts) > 1:
        facts["parts"] = [{"page": row.get("page"), "title": clean(row.get("title"))} for row in parts[:50]]
    put(item, "facts", facts, location + ".pages")
    item["limitations"].append("已读取视频元数据和简介，未读取字幕或视频内容。")
    return batch([item], "partial", provider="opencli", request={"requested_url": url, "backend": "opencli"})

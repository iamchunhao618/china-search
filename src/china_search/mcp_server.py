"""Private, read-only MCP interface for the local China Search runtime."""
from __future__ import annotations

import argparse
from collections import OrderedDict
import logging
import re
from threading import Lock
from time import monotonic, sleep
from typing import Annotated, Any, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from . import api, ctrip, opencli, prices
from .config import get_setting
from .core import SearchError, batch, clean, identity, new_item, now, put, timestamp, validate_url
from .workflow import ingest, plan
from .xiaohongshu import search_page as xhs_page_rows

server = FastMCP("China Search", host="127.0.0.1", port=8765, stateless_http=True, json_response=True,
                 log_level="WARNING")
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True)
Query = Annotated[str, Field(min_length=1, max_length=250)]
Limit = Annotated[int, Field(ge=1, le=8)]
BROWSER_LOCK = Lock()
RUNTIME_REVISION = "0.2.1"
LOCAL_WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True)
# Only used inside the serialized browser operations. Signed note links stay here.
note_links: OrderedDict[str, tuple[str, float]] = OrderedDict()
NOTE_HOST = "www.xiaohongshu.com"
NOTE_PATH = re.compile(r"/(?:explore|search_result|discovery/item)/[0-9a-f]{24}/?", re.I)
PRIVATE_PARAM = re.compile(r"token|cookie|password|authorization|api.?key|session|^key$|^sign(?:ature)?$", re.I)
logger = logging.getLogger(__name__)


def public_result(value):
    """Keep source links while dropping signed access parameters from the wire result."""
    if isinstance(value, dict):
        return {key: public_result(item) for key, item in value.items() if not PRIVATE_PARAM.search(key)}
    if isinstance(value, list):
        return [public_result(item) for item in value]
    if isinstance(value, str) and value.startswith("https://") and not any(c.isspace() for c in value):
        url = urlsplit(value)
        query = [(key, item) for key, item in parse_qsl(url.query) if not PRIVATE_PARAM.search(key)]
        return urlunsplit((url.scheme, url.netloc, url.path, urlencode(query), ""))
    return value


def execute(operation, *args, browser=False, **kwargs):
    if browser and not BROWSER_LOCK.acquire(blocking=False):
        return batch(status="busy", reason_codes=["browser_busy"],
                     message="本机浏览器正在处理另一条查询，请在其完成后再试。")
    try:
        result = operation(*args, **kwargs)
        result_status = result["status"]
        if result_status != "ok":
            result.setdefault("reason_codes", ["incomplete_evidence" if result_status == "partial" else result_status])
        return public_result(result)
    except SearchError as error:
        return public_result(batch(status=error.code, reason_codes=[error.details.get("reason_code", error.code)],
                                   errors=[{"code": error.code, "message": error.message, **error.details}]))
    finally:
        if browser:
            BROWSER_LOCK.release()


def prefix():
    command = opencli.command_prefix()
    if not command:
        raise SearchError("dependency_missing", "本机未找到 OpenCLI。")
    return command


def adapter_rows(site, command, *arguments, options=(), timeout=35):
    # Ctrip destination suggestions use a public HTTP adapter with no browser flags.
    session_options = () if (site, command) == ("ctrip", "search") else ("--site-session", "ephemeral")
    data = opencli.run_command(prefix(), [site, command, *session_options, "--trace", "off",
                                          "-f", "json", *options, "--", *arguments], timeout=timeout)
    if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
        raise SearchError("parser_changed", "OpenCLI 返回了无法识别的结果结构。", failure_stage="parsing")
    return data



def note_url(url):
    normalized, _ = validate_url(url, "xiaohongshu")
    parts = urlsplit(normalized)
    if parts.hostname not in (NOTE_HOST, "xiaohongshu.com") or not NOTE_PATH.fullmatch(parts.path):
        raise SearchError("invalid_url", "请使用小红书原站笔记链接。")
    note_id, canonical = identity(normalized, "xiaohongshu")
    return note_id, canonical, normalized


def has_note_access(url):
    return any(key == "xsec_token" and value for key, value in parse_qsl(urlsplit(url).query))


def xhs_search(query, limit, latest):
    sort = "latest" if latest else "comprehensive"
    diagnostic = {"runtime_revision": RUNTIME_REVISION, "limit": limit, "latest": latest}
    rows = xhs_page_rows(query, limit, diagnostic=diagnostic)
    method = "opencli_browser_search"
    hits = {}
    for row in rows:
        try:
            note_id, canonical, original = note_url(row.get("url"))
        except SearchError:
            continue
        if has_note_access(original):
            note_links[note_id] = (original, monotonic() + 1800)
            note_links.move_to_end(note_id)
            if len(note_links) > 128:
                note_links.popitem(last=False)
        title = clean(row.get("title"))
        if title and note_id not in hits:
            hits[note_id] = {"url": canonical, "title": title, "author": clean(row.get("author")),
                             "published_at_raw": clean(row.get("published_at")), "captured_at": now()}
        if len(hits) >= limit:
            break
    if rows and not hits:
        raise SearchError("parser_changed", "小红书结果缺少可用的原帖链接或标题。")
    result = ingest({"query": query, "results": list(hits.values())}, method=method)
    result.update(requested_sort=sort, applied_sort=None, sort_verified=False,
                  original_query=query, effective_query=query, diagnostics=diagnostic)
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


def read_note(url):
    note_id, canonical, original = note_url(url)
    if not has_note_access(original):
        cached = note_links.get(note_id)
        if cached and cached[1] > monotonic():
            original = cached[0]
        else:
            # A canonical link can still be independently readable without browser access.
            return api.fetch(canonical, backend="http", body_limit=8000, comment_limit=0)
    fields = opencli.detail_fields(opencli.run_adapter(prefix(), "xiaohongshu", "note", original))
    title, content = clean(fields.get("title")), clean(fields.get("content"))
    if not title:
        raise SearchError("parser_changed", "小红书未返回笔记标题。")
    item = new_item(canonical, "opencli")
    item["origin_observed_at"] = now()
    put(item, "title", title, "xiaohongshu.note.title")
    put(item, "author", clean(fields.get("author")), "xiaohongshu.note.author")
    if content:
        put(item, "body_text", content[:8000], "xiaohongshu.note.content")
        item["body_scope"] = "article_excerpt" if len(content) > 8000 else "visible_article"
    item["limitations"].append("未读取图片内容及逐条评论。")
    return batch([item], "partial", provider="opencli")


def ctrip_results(command, arguments, limit, *, context, options):
    reason = None
    try:
        rows = adapter_rows("ctrip", command, *arguments, options=options)
    except SearchError as error:
        if error.code != "no_match":
            raise
        rows = []
        reason = error.details.get("reason_code")
    result = ctrip.normalize_rows(rows, command, limit, context=context)
    if reason:
        result["reason_codes"].append(reason)
    return result


def bilibili_search(query, phrase, limit):
    started = monotonic()
    diagnostic_id = uuid4().hex[:12]
    for attempt in (1, 2):
        try:
            rows = adapter_rows("bilibili", "search", phrase, options=("--limit", str(limit), "--type", "video"),
                                timeout=22)
            break
        except SearchError as error:
            elapsed_ms = round((monotonic() - started) * 1000)
            logger.warning("bilibili.search id=%s attempt=%d code=%s elapsed_ms=%d", diagnostic_id, attempt,
                           error.code, elapsed_ms)
            if attempt == 2 or error.code not in ("opencli_transient", "opencli_timeout"):
                error.details.update(diagnostic_id=diagnostic_id, attempts=attempt, elapsed_ms=elapsed_ms)
                raise
            sleep(0.5)
    hits = [{"url": row.get("url"), "title": title, "author": clean(row.get("author")),
             "snippet": clean(row.get("desc")), "published_at_raw": timestamp(row.get("pubdate_ts")),
             "captured_at": now()} for row in rows[:limit] if (title := clean(row.get("title")))]
    result = ingest({"query": query, "results": hits}, method="opencli_search")
    if rows and not result["items"]:
        raise SearchError("parser_changed", "B 站搜索结果缺少有效链接或标题。", failure_stage="parsing",
                          diagnostic_id=diagnostic_id)
    if not rows:
        # This adapter does not surface an upstream Bilibili error when the
        # response is JSON but lacks a result array.
        result.update(status="partial", reason_codes=["empty_search_unverified"],
                      limitations=["上游未返回视频，无法确认是无匹配还是站点未返回可用结果。"])
    result["diagnostics"] = {"attempts": attempt, "elapsed_ms": round((monotonic() - started) * 1000)}
    if attempt > 1:
        result["diagnostics"]["diagnostic_id"] = diagnostic_id
    return result


@server.tool(annotations=READ_ONLY)
def status() -> dict[str, Any]:
    """Check the private server, local OpenCLI bridge and whether a map key is configured."""
    def check():
        result = {"status": "ok", "runtime_revision": RUNTIME_REVISION, "amap_key_configured": bool(get_setting("AMAP_API_KEY")),
                  "opencli_installed": opencli.command_prefix() is not None, "browser_connected": False}
        if result["opencli_installed"]:
            reply = opencli.run_command(prefix(), ["doctor"], timeout=12)
            result["browser_connected"] = isinstance(reply, dict) and reply.get("extensionConnected") is True
        return result
    return execute(check, browser=True)


@server.tool(annotations=READ_ONLY)
def search(platform: Literal["xiaohongshu", "dianping", "ctrip", "bilibili", "amap", "xianyu", "taobao"], query: Query,
           city: Query | None = None, near: Query | None = None, location: str | None = None,
           radius: Annotated[int, Field(ge=1, le=50000)] = 3000, limit: Limit = 5,
           latest: bool = False, poi_types: str | None = None) -> dict[str, Any]:
    """Search note cards, stores, Ctrip place suggestions, videos, AMap POIs or Xianyu/Taobao products.

    AMap accepts city, near or GCJ-02 location, radius in meters and optional six-digit poi_types
    separated by |. Resolve location_candidates before searching nearby. latest applies to Xiaohongshu.
    Open the actual source before reporting detailed facts. Ctrip suggestions do not contain quotes.
    """
    def run():
        if platform in ("xianyu", "taobao"):
            if latest:
                raise SearchError("invalid_input", "商品搜索尚未验证最新排序。")
            return api.search(query, platform, limit=limit, city=city, near=near, location=location, poi_types=poi_types)
        if platform == "amap":
            result = api.search(query, "amap", city=city, near=near, location=location, radius=radius, limit=limit,
                                poi_types=poi_types)
            if result["status"] == "ambiguous_location":
                result["location_candidates"], result["items"] = result["items"], []
            return result
        if near is not None or location is not None or poi_types is not None:
            raise SearchError("invalid_input", "周边地标、坐标和 POI 类型仅适用于高德。")
        search_plan = plan(query, platform, city, limit)
        keyword = search_plan["query"]
        phrase = f"{city} {keyword}" if city and city not in keyword else keyword
        if platform == "dianping":
            return api.search(keyword, "dianping", city=city, provider="opencli", limit=limit)
        if platform == "xiaohongshu":
            return xhs_search(phrase, limit, latest)
        if platform == "ctrip":
            return ctrip_results("search", (phrase,), limit, context={"query": phrase, "city": city},
                                 options=("--limit", str(limit)))
        return bilibili_search(query, phrase, limit)
    return execute(run, browser=platform not in ("amap", "ctrip"))


@server.tool(annotations=READ_ONLY)
def fetch(url: Annotated[str, Field(min_length=10, max_length=8192)], from_open_tab: bool = False) -> dict[str, Any]:
    """Read an original note, shop, Ctrip page, Bilibili video or Xianyu/Taobao product.

    For a Dianping shop, set from_open_tab only when the user says to read their already-open
    shop detail. Keep that exact shop tab selected in the connected Edge. This mode does not navigate.
    """
    def run():
        checked, platform = validate_url(url)
        try:
            if from_open_tab:
                return opencli.fetch_open_dianping_tab(checked)
            if platform == "xiaohongshu" and identity(checked, platform)[0]:
                return read_note(checked)
            return api.fetch(checked, body_limit=8000, comment_limit=3)
        except SearchError as error:
            if platform == "dianping" and error.code in ("verification_required", "login_required", "rate_limited"):
                error.details.update(source_url=checked, next_action="use_search_cards_or_open_source_manually")
                if error.code != "rate_limited":
                    error.details["can_resume_from_open_tab"] = True
            if platform == "ctrip" and error.details.get("failure_stage") == "dns_validation":
                error.details.update(source_url=checked, next_action="open_source_manually")
            raise
    return execute(run, browser=True)


@server.tool(annotations=LOCAL_WRITE)
def price_watch(action: Literal["create", "list", "pause", "resume"], platform: Literal["xianyu", "taobao"] = "xianyu",
                query: Query | None = None, url: str | None = None, watch_id: str | None = None,
                required_terms: list[str] | None = None, excluded_terms: list[str] | None = None,
                min_price: float | None = None, max_price: float | None = None, target_price: float | None = None,
                city: Query | None = None, sample_limit: Annotated[int, Field(ge=1, le=20)] = 10,
                interval_minutes: Annotated[int, Field(ge=60, le=10080)] = 1440) -> dict[str, Any]:
    """Save/list/pause/resume a local price watch, not a schedule. Choose a keyword OR one product URL.

    Define exact model, edition, capacity or condition using required/excluded title terms.
    interval_minutes is a minimum collection interval. Schedule price_sample in a supported host task
    after the user specifies when. Identical definitions return the same watch_id.
    """
    return execute(prices.safe_store, prices.watch, action, platform=platform, query=query, url=url, watch_id=watch_id,
                   required_terms=required_terms, excluded_terms=excluded_terms, min_price=min_price,
                   max_price=max_price, target_price=target_price, city=city, sample_limit=sample_limit,
                   interval_minutes=interval_minutes)


@server.tool(annotations=LOCAL_WRITE)
def price_sample(watch_id: str) -> dict[str, Any]:
    """Collect and persist one bounded listing-price sample. Repeated calls within the interval reuse the result.

    Requires the local tunnel, logged-in Edge and OpenCLI. Reports sample statistics, same-listing
    changes and target hits. A keyword sample is asking prices, not completed-sale prices.
    """
    return execute(prices.safe_store, prices.sample, watch_id, browser=True)


@server.tool(annotations=READ_ONLY)
def price_history(watch_id: str, limit: Annotated[int, Field(ge=1, le=100)] = 30) -> dict[str, Any]:
    """Read locally collected price snapshots, including failed-run gaps. Does not fetch current prices."""
    return execute(prices.safe_store, prices.history, watch_id, limit=limit)


@server.tool(annotations=READ_ONLY)
def amap_route(origin: str, destination: str, mode: Literal["walking", "transit", "driving"] = "walking",
               city: Query | None = None, departure_date: str | None = None, departure_time: str | None = None) -> dict[str, Any]:
    """Estimate a route from confirmed GCJ-02 longitude,latitude endpoints. Transit needs city.

    Transit accepts an optional YYYY-MM-DD and HH:MM pair. Driving is an estimate at query time.
    """
    return execute(api.route, origin, destination, mode=mode, city=city, date=departure_date, time=departure_time)


@server.tool(annotations=READ_ONLY)
def ctrip_train(origin: Query, destination: Query, departure_date: str, limit: Limit = 5,
                departure_after: str | None = None, departure_before: str | None = None) -> dict[str, Any]:
    """Read a bounded sample of Ctrip trains for a date. Optional inclusive departure window in HH:MM.

    An empty time-window sample does not establish that there are no trains. List prices and seats
    are not verified bookable. Use items as the primary result array.
    """
    def run():
        ctrip.booking_date(departure_date, ctrip.booking_today())
        start, end = origin.strip(), destination.strip()
        if not start or not end or start.casefold() == end.casefold():
            raise SearchError("invalid_input", "请指定不同的起终车站或城市。")
        if any(value is not None and not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value)
               for value in (departure_after, departure_before)):
            raise SearchError("invalid_input", "火车出发时段须使用 HH:MM。")
        if departure_after and departure_before and departure_after > departure_before:
            raise SearchError("invalid_input", "时段结束不能早于开始。跨日请分日期查询。")
        sample_limit = 50 if departure_after or departure_before else limit
        return ctrip_results("train", (start, end), limit,
                             context={"origin": start, "destination": end, "departure_date": departure_date,
                                      "departure_after": departure_after, "departure_before": departure_before,
                                      "upstream_limit": sample_limit},
                             options=("--date", departure_date, "--limit", str(sample_limit)))
    return execute(run, browser=True)


@server.tool(annotations=READ_ONLY)
def ctrip_flight_round(origin: str, destination: str, departure_date: str, return_date: str, limit: Limit = 5) -> dict[str, Any]:
    """Read outbound candidates from a Ctrip round-trip search. No verified return leg, fare basis or availability."""
    def run():
        if not all(re.fullmatch(r"[A-Z]{3}", code) for code in (origin, destination)):
            raise SearchError("invalid_input", "请提供已核对的三个大写字母 IATA 代码。")
        if origin == destination:
            raise SearchError("invalid_input", "起终 IATA 代码须不同。")
        today = ctrip.booking_today()
        if ctrip.booking_date(return_date, today) < ctrip.booking_date(departure_date, today):
            raise SearchError("invalid_input", "回程日期不能早于去程日期。")
        return ctrip_results("flight-round", (origin, destination), limit,
                             context={"origin": origin, "destination": destination, "departure_date": departure_date,
                                      "return_date": return_date},
                             options=("--depart", departure_date, "--return", return_date, "--limit", str(limit)))
    return execute(run, browser=True)


@server.tool(annotations=READ_ONLY)
def ctrip_hotels(city_id: Annotated[int, Field(ge=1, le=999999)], checkin: str, checkout: str, limit: Limit = 5) -> dict[str, Any]:
    """Read Ctrip hotel candidates for a date query. List prices are unverified display values."""
    def run():
        today = ctrip.booking_today()
        if ctrip.booking_date(checkout, today) <= ctrip.booking_date(checkin, today):
            raise SearchError("invalid_input", "退房日期必须晚于入住日期。")
        return ctrip_results("hotel-search", (str(city_id),), limit,
                             context={"city_id": city_id, "checkin": checkin, "checkout": checkout},
                             options=("--checkin", checkin, "--checkout", checkout, "--limit", str(limit)))
    return execute(run, browser=True)


def main():
    parser = argparse.ArgumentParser(description="Run the private China Search MCP server.")
    parser.add_argument("--transport", choices=("stdio", "streamable-http"), default="stdio")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("--port must be 1024–65535")
    # HTTPX INFO logs contain the full request URL, including the AMap query key.
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    server.settings.port = args.port
    server.run(transport=args.transport)

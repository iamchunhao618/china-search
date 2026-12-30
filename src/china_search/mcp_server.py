"""Private, read-only MCP interface for the local China Search runtime."""
from __future__ import annotations

import argparse
from functools import partial, wraps
import json
import logging
import re
from typing import Annotated, Any, Literal

from anyio import to_thread
from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, ImageContent, TextContent, ToolAnnotations
from pydantic import Field

from . import api, bilibili, ctrip, frame_widget, local_video, prices, service
from .core import SearchError

INSTRUCTIONS = """Read Chinese sites through the user's own signed-in browser. Use search_many when the user has not
named a site, search for one site, then fetch the sources you rely on. Results with a cache field were read earlier.
When cache.stale is true, say so. Login and verification must be completed by the user in Edge.
Results are ordered by evidence. Each item's assessment lists what was observed. Pass its commercial notice, cautions
and suspicious flag on to the user as a judgement from visible text, not as a fact."""
server = FastMCP("China Search", instructions=INSTRUCTIONS, host="127.0.0.1", port=8765, stateless_http=True,
                 json_response=True, log_level="WARNING")
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True)
LOCAL_WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True)
Query = Annotated[str, Field(min_length=1, max_length=250)]
Limit = Annotated[int, Field(ge=1, le=8)]
Platform = Literal["xiaohongshu", "zhihu", "douban", "tieba", "bilibili", "dianping", "ctrip", "amap", "xianyu", "taobao", "jd"]
Market = Literal["xianyu", "taobao", "jd"]
Sort = Literal["best", "site", "latest", "popular", "sales", "price_asc", "price_desc"]
Seller = Literal["any", "personal", "official", "self_operated"]
Promotions = Literal["demote", "hide", "keep"]
Money = Annotated[float, Field(ge=0, le=100000000, allow_inf_nan=False)]


def tool(annotations, *, meta=None):
    """Register a blocking tool so its subprocess and network waits run on a worker thread.

    FastMCP calls sync tools inline on its event loop. One browser search would then hold
    every other HTTP request, including the busy reply, until it ends. Local callers keep
    the plain function.
    """
    def register(function):
        @wraps(function)
        async def worker(**arguments):
            return await to_thread.run_sync(partial(function, **arguments))
        server.tool(annotations=annotations, meta=meta)(worker)
        return function
    return register


@tool(READ_ONLY)
def status() -> dict[str, Any]:
    """Check the server, the local browser bridge and whether a map key is configured. Returns at once.

    A disconnected browser is started automatically by the next search, so this is for diagnosis only.
    """
    return service.status()


@tool(READ_ONLY)
def search(platform: Platform, query: Query, city: Query | None = None, near: Query | None = None, location: str | None = None,
           radius: Annotated[int, Field(ge=1, le=50000)] = 3000, limit: Limit = 5,
           latest: bool = False, poi_types: str | None = None, refresh: bool = False, sort: Sort | None = None,
           seller: Seller | None = None, min_price: Money | None = None, max_price: Money | None = None,
           promotions: Promotions | None = None) -> dict[str, Any]:
    """Search one site: Xiaohongshu notes, Zhihu answers and articles, Douban books, films and music, Tieba threads,
    Bilibili videos, Dianping shops (city required), Ctrip place suggestions, AMap POIs, or Xianyu, Taobao and JD products.

    AMap accepts city, near or GCJ-02 location, radius in meters and optional six-digit poi_types
    separated by |. Resolve location_candidates before searching nearby.
    The default order weighs relevance, first-hand detail, reception and signs of advertising. Set a preference only when
    the user states one: sort (latest and popular for content sites; sales, price_asc and price_desc for shops; site keeps
    the site's order), seller (Xianyu personal by default or any; Taobao official; JD official or self_operated),
    min_price and max_price in yuan, promotions (demote by default, hide or keep). latest is an older form of sort=latest.
    ranking.scope tells whether a sort covers the whole site or only the candidates read.
    Open the actual source before reporting detailed facts. Ctrip suggestions do not contain quotes.
    Results up to 10 minutes old may be reused. Set refresh only when the user needs a new read.
    """
    return service.search(platform, query, city=city, near=near, location=location, radius=radius, limit=limit,
                          latest=latest, poi_types=poi_types, refresh=refresh, sort=sort, seller=seller, min_price=min_price,
                          max_price=max_price, promotions=promotions)


@tool(READ_ONLY)
def search_many(query: Query, platforms: Annotated[list[Platform], Field(min_length=1, max_length=5)] | None = None,
                city: Query | None = None, limit: Annotated[int, Field(ge=1, le=5)] = 3,
                sort: Literal["best", "site", "latest", "popular"] | None = None, promotions: Promotions | None = None) -> dict[str, Any]:
    """Search several sites for one question. Without platforms, suitable sites are chosen from the query.

    Sites run one after another, about 5 seconds each. coverage lists what every site returned, including failures.
    Do not present missing sites as having no results. Call again for remaining_platforms when it is present.
    """
    return service.search_many(query, platforms, city=city, limit=limit, sort=sort, promotions=promotions)


@tool(READ_ONLY)
def compare_products(query: Query, platforms: Annotated[list[Market], Field(min_length=1, max_length=3)] | None = None, city: Query | None = None,
                     seller: Seller | None = None, min_price: Money | None = None, max_price: Money | None = None,
                     limit: Annotated[int, Field(ge=1, le=8)] = 4) -> dict[str, Any]:
    """Compare one product across JD, Taobao and Xianyu. Give the exact model, edition and capacity in query.

    markets holds the lowest, median and highest believable price of each site. Accessories, other models, placeholder
    prices and unusually low prices are left out and counted in excluded. Keep new retail prices apart from Xianyu's
    second-hand asking prices, and report sites that failed. To follow a price over time, use price_watch.
    """
    return service.compare(query, platforms, limit=limit, city=city, seller=seller, min_price=min_price, max_price=max_price)


@tool(READ_ONLY)
def fetch(url: Annotated[str, Field(min_length=10, max_length=8192)], from_open_tab: bool = False,
          refresh: bool = False) -> dict[str, Any]:
    """Read an original note, Zhihu question, answer or article, Douban entry, Tieba thread, shop, Ctrip page,
    Bilibili video or Xianyu, Taobao or JD product. assessment.commercial marks a page that may serve a sale.

    Xiaohongshu reads up to five visible top-level text comments when available. A Zhihu question returns its first
    visible answers. Check reviews and reviews_status separately from the main text.
    For a Dianping shop, set from_open_tab only when the user says to read their already-open
    shop detail. Keep that exact shop tab selected in the connected Edge. This mode does not navigate.
    """
    return service.fetch(url, from_open_tab=from_open_tab, refresh=refresh)


@server.resource(frame_widget.URI, mime_type="text/html;profile=mcp-app")
def bilibili_frames_widget() -> str:
    return frame_widget.HTML


@tool(READ_ONLY, meta={"ui": {"resourceUri": frame_widget.URI}, "openai/outputTemplate": frame_widget.URI})
def bilibili_video_frames(
    url: Annotated[str, Field(min_length=10, max_length=8192)],
    seconds: Annotated[list[Annotated[float, Field(ge=0, allow_inf_nan=False)]], Field(min_length=1, max_length=4)] | None = None,
) -> CallToolResult:
    """Sample actual visual frames from a public Bilibili video or part.

    Provide up to four time points in seconds. With no time points, sample the
    beginning, middle and end. Interpret each image at its actual frame timestamp.
    Frames are from Bilibili's timeline preview and contain no audio or evidence
    of what happens between the images. In ChatGPT, show the frame card. If the
    model does not receive images, use the card's analysis button to attach them.
    """
    result = service.run(lambda diagnostic: bilibili.preview_frames(url, seconds, diagnostic), platform="bilibili", browser=True)
    frames_jpeg = result.pop("images", [])
    images = [ImageContent(type="image", mimeType="image/jpeg", data=jpeg) for jpeg in frames_jpeg]
    content = [TextContent(type="text", text=json.dumps(result, ensure_ascii=False)), *images]
    return CallToolResult(content=content, structuredContent=result, _meta={"frames_jpeg": frames_jpeg})


@tool(READ_ONLY)
def local_video_report(report_id: Annotated[str, Field(pattern=r"^video_[a-f0-9]{32}$")]) -> dict[str, Any]:
    """Read a finished, text-only local video report by its explicit report ID.

    Use this when the user supplies a video_ report ID from the local analyze-video
    command. The returned observations describe sampled frames, with coverage
    counts and timestamps. Prefer exact frame_evidence when it conflicts with a
    generated summary. No image, audio, local path or video file is returned.
    """
    return service.run(lambda _: local_video.read_report(report_id))


@tool(LOCAL_WRITE)
def price_watch(action: Literal["create", "list", "pause", "resume"], platform: Market = "xianyu",
                query: Query | None = None, url: str | None = None, watch_id: str | None = None,
                required_terms: list[str] | None = None, excluded_terms: list[str] | None = None,
                min_price: float | None = None, max_price: float | None = None, target_price: float | None = None,
                city: Query | None = None, sample_limit: Annotated[int, Field(ge=1, le=20)] = 10,
                interval_minutes: Annotated[int, Field(ge=60, le=10080)] = 1440, seller: Seller | None = None) -> dict[str, Any]:
    """Save/list/pause/resume a local price watch, not a schedule. Choose a keyword OR one product URL.

    Define exact model, edition, capacity or condition using required/excluded title terms.
    interval_minutes is a minimum collection interval. Schedule price_sample in a supported host task
    after the user specifies when. Identical definitions return the same watch_id. seller works as in search.
    """
    return service.run(lambda _: prices.safe_store(
        prices.watch, action, platform=platform, query=query, url=url, watch_id=watch_id, required_terms=required_terms,
        excluded_terms=excluded_terms, min_price=min_price, max_price=max_price, target_price=target_price, city=city,
        sample_limit=sample_limit, interval_minutes=interval_minutes, seller=seller))


@tool(LOCAL_WRITE)
def price_sample(watch_id: str) -> dict[str, Any]:
    """Collect and persist one bounded listing-price sample. Repeated calls within the interval reuse the result.

    Requires the local tunnel, logged-in Edge and OpenCLI. Reports sample statistics, same-listing
    changes and target hits. A keyword sample is asking prices, not completed-sale prices.
    """
    return service.price_sample(watch_id)


@tool(READ_ONLY)
def price_history(watch_id: str, limit: Annotated[int, Field(ge=1, le=100)] = 30) -> dict[str, Any]:
    """Read locally collected price snapshots, including failed-run gaps. Does not fetch current prices."""
    return service.run(lambda _: prices.safe_store(prices.history, watch_id, limit=limit))


@tool(READ_ONLY)
def amap_route(origin: str, destination: str, mode: Literal["walking", "transit", "driving"] = "walking",
               city: Query | None = None, departure_date: str | None = None, departure_time: str | None = None) -> dict[str, Any]:
    """Estimate a route from confirmed GCJ-02 longitude,latitude endpoints. Transit needs city.

    Transit accepts an optional YYYY-MM-DD and HH:MM pair. Driving is an estimate at query time.
    """
    return service.run(lambda _: api.route(origin, destination, mode=mode, city=city, date=departure_date, time=departure_time))


@tool(READ_ONLY)
def ctrip_train(origin: Query, destination: Query, departure_date: str, limit: Limit = 5,
                departure_after: str | None = None, departure_before: str | None = None) -> dict[str, Any]:
    """Read a bounded sample of Ctrip trains for a date. Optional inclusive departure window in HH:MM.

    An empty time-window sample does not establish that there are no trains. List prices and seats
    are not verified bookable. Use items as the primary result array.
    """
    start, end = origin.strip(), destination.strip()
    window = (departure_after, departure_before)

    def check():
        ctrip.booking_date(departure_date, ctrip.booking_today())
        if not start or not end or start.casefold() == end.casefold():
            raise SearchError("invalid_input", "请指定不同的起终车站或城市。")
        if any(value is not None and not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value) for value in window):
            raise SearchError("invalid_input", "火车出发时段须使用 HH:MM。")
        if all(window) and departure_after > departure_before:
            raise SearchError("invalid_input", "时段结束不能早于开始。跨日请分日期查询。")

    def read(diagnostic):
        sample_limit = 50 if any(window) else limit
        context = {"origin": start, "destination": end, "departure_date": departure_date,
                   "departure_after": departure_after, "departure_before": departure_before, "upstream_limit": sample_limit}
        return ctrip.read("train", (start, end), limit, context=context, diagnostic=diagnostic,
                          options=("--date", departure_date, "--limit", str(sample_limit)))
    return service.run(read, check=check, platform="ctrip", browser=True)


@tool(READ_ONLY)
def ctrip_flight_round(origin: str, destination: str, departure_date: str, return_date: str, limit: Limit = 5) -> dict[str, Any]:
    """Read outbound candidates from a Ctrip round-trip search. No verified return leg, fare basis or availability."""
    def check():
        if not all(re.fullmatch(r"[A-Z]{3}", code) for code in (origin, destination)):
            raise SearchError("invalid_input", "请提供已核对的三个大写字母 IATA 代码。")
        if origin == destination:
            raise SearchError("invalid_input", "起终 IATA 代码须不同。")
        today = ctrip.booking_today()
        if ctrip.booking_date(return_date, today) < ctrip.booking_date(departure_date, today):
            raise SearchError("invalid_input", "回程日期不能早于去程日期。")

    def read(diagnostic):
        context = {"origin": origin, "destination": destination, "departure_date": departure_date, "return_date": return_date}
        return ctrip.read("flight-round", (origin, destination), limit, context=context, diagnostic=diagnostic,
                          options=("--depart", departure_date, "--return", return_date, "--limit", str(limit)))
    return service.run(read, check=check, platform="ctrip", browser=True)


@tool(READ_ONLY)
def ctrip_hotels(city_id: Annotated[int, Field(ge=1, le=999999)], checkin: str, checkout: str, limit: Limit = 5) -> dict[str, Any]:
    """Read Ctrip hotel candidates for a date query. List prices are unverified display values."""
    def check():
        today = ctrip.booking_today()
        if ctrip.booking_date(checkout, today) <= ctrip.booking_date(checkin, today):
            raise SearchError("invalid_input", "退房日期必须晚于入住日期。")

    def read(diagnostic):
        return ctrip.read("hotel-search", (str(city_id),), limit, diagnostic=diagnostic,
                          context={"city_id": city_id, "checkin": checkin, "checkout": checkout},
                          options=("--checkin", checkin, "--checkout", checkout, "--limit", str(limit)))
    return service.run(read, check=check, platform="ctrip", browser=True)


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

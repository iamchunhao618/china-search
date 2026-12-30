"""Programmatic API. The native provider returns a handoff, not search hits."""
from __future__ import annotations

from .core import SearchError, batch, now
from .ranking import GOODS


def route(origin, destination, *, mode="walking", city=None, destination_city=None,
          date=None, time=None, limit=3):
    from .amap import plan_route
    return plan_route(origin, destination, mode=mode, city=city, destination_city=destination_city,
                      date=date, time=time, limit=limit)


def search(query: str, platform="auto", *, provider="auto", limit=3, city=None, city_id=None, headful=False,
           near=None, location=None, radius=3000, poi_types=None, diagnostic=None, prefs=None):
    if platform in GOODS:
        if provider not in ("auto", "opencli") or any(value is not None for value in (city_id, near, location, poi_types)):
            raise SearchError("invalid_input", "商品搜索使用 OpenCLI，位置坐标参数不适用。")
        from .marketplace import search_products
        return search_products(query, platform, limit=limit, city=city, diagnostic=diagnostic, prefs=prefs)
    if platform == "amap" or provider == "amap":
        if platform not in ("auto", "amap") or provider not in ("auto", "amap") or city_id is not None:
            raise SearchError("invalid_input", "高德搜索请指定 platform=amap，城市使用 city 参数。")
        from .amap import search_places
        return search_places(query, city=city, near=near, location=location, radius=radius,
                             limit=limit, poi_types=poi_types)
    if near is not None or location is not None or poi_types is not None:
        raise SearchError("invalid_input", "地标、坐标和 POI 类型参数仅适用于高德搜索。")
    from .workflow import plan, tavily_search
    search_plan = plan(query, platform, city, limit)
    fallback_reason = None
    if provider in ("auto", "opencli"):
        target_city = city.strip() if city else None
        if city_id is not None:
            if type(city_id) is not int or not 1 <= city_id <= 99999:
                raise SearchError("invalid_input", "city_id 应为 1–99999 的整数。")
            target_city = city_id
        if search_plan["platforms"] == ["dianping"] and target_city:
            from .opencli import FALLBACK_CODES, search_dianping
            try:
                return search_dianping(search_plan, target_city, limit, diagnostic, prefs)
            except SearchError as error:
                if provider == "opencli" or error.code not in FALLBACK_CODES:
                    raise
                fallback_reason = error.code
        elif provider == "opencli":
            raise SearchError("invalid_input", "OpenCLI 搜索需指定大众点评和城市（--city 或 --city-id）。")
    if provider in ("native", "auto"):
        return batch(status="handoff_required", search_plan=search_plan,
                     **({"fallback_reason": fallback_reason} if fallback_reason else {}),
                     message="请由 Agent 执行宿主真实搜索，再用 ingest 处理实际结果；此调用未联网搜索。")
    if provider == "tavily":
        return tavily_search(search_plan)
    if provider == "browser":
        from .browser import browser_search
        return browser_search(search_plan, headful=headful, city=city, city_id=city_id)
    raise SearchError("invalid_input", "未知搜索 provider。")


def fetch(url: str, *, backend="auto", headful=False, body_limit=12000, comment_limit=5, diagnostic=None):
    from .core import validate_url
    checked, platform = validate_url(url)
    if platform in GOODS:
        if backend not in ("auto", "opencli"):
            raise SearchError("invalid_input", "商品详情请使用 OpenCLI 后端。")
        from .marketplace import fetch_product
        return fetch_product(checked, diagnostic)
    if backend == "browser":
        from .browser import browser_fetch
        return browser_fetch(url, headful=headful, body_limit=body_limit, comment_limit=comment_limit)
    if backend not in ("auto", "opencli", "http"):
        raise SearchError("invalid_input", "未知读取 backend。")
    if not 100 <= body_limit <= 50000 or not 0 <= comment_limit <= 20:
        raise SearchError("invalid_input", "正文上限应为 100–50000，评论上限为 0–20。")
    fallback_reason = None
    if backend in ("auto", "opencli"):
        from .opencli import FALLBACK_CODES, detail_route, fetch_detail
        route = detail_route(url)
        if route:
            try:
                return fetch_detail(route, body_limit=body_limit, diagnostic=diagnostic)
            except SearchError as error:
                if backend == "opencli" or error.code not in FALLBACK_CODES:
                    raise
                fallback_reason = error.code
        elif backend == "opencli":
            raise SearchError("unsupported", "OpenCLI 当前支持大众点评商家、B 站 BV 视频和携程游记详情。")
    from .transport import PublicReader
    from .extract import extract_page
    html, final_url, status = PublicReader().get(url)
    result = extract_page(html, final_url, method="public_http", captured_at=now(),
                          body_limit=body_limit, comment_limit=comment_limit)
    result["request"] = {"requested_url": url, "final_url": final_url, "http_status": status, "backend": "http"}
    if fallback_reason:
        result["request"]["fallback_reason"] = fallback_reason
    return result

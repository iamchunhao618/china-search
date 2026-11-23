"""AMap Web Service v3 places and routes; keys never enter result payloads."""
from __future__ import annotations

import json
import math
import re
from datetime import date as calendar_date

import httpx

from .core import SearchError, batch, clean, new_item, now, put, reject_constant
from .config import get_setting
from .transport import MAX_BYTES, http_status

def coordinates(value):
    if not isinstance(value, str) or not re.fullmatch(r"-?\d{1,3}(?:\.\d{1,6})?,-?\d{1,2}(?:\.\d{1,6})?", value):
        raise SearchError("invalid_input", "坐标须为 GCJ-02 经度,纬度，小数点后最多六位。")
    longitude, latitude = map(float, value.split(","))
    if not -180 <= longitude <= 180 or not -90 <= latitude <= 90:
        raise SearchError("invalid_input", "经纬度超出有效范围。")
    return {"longitude": longitude, "latitude": latitude, "coordinate_system": "GCJ-02"}


def numeric(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and number >= 0 else None


def request_amap(client, endpoint, params):
    if endpoint not in ("place/text", "place/around", "direction/walking", "direction/driving",
                         "direction/transit/integrated"):
        raise SearchError("invalid_input", "不支持的高德接口。")
    key = get_setting("AMAP_API_KEY")
    if not key:
        raise SearchError("configuration_required", "请在项目或技能目录的 .env 中填写 AMAP_API_KEY（高德 Web 服务 Key），也可设置环境变量。")
    try:
        with client.stream("GET", "https://restapi.amap.com/v3/" + endpoint,
                           params={**params, "key": key, "output": "JSON"}) as response:
            http_status(response.status_code)
            if response.status_code != 200:
                raise SearchError("provider_error", "高德 API 返回非成功 HTTP 响应，已停止。")
            chunks, size = [], 0
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > MAX_BYTES:
                    raise SearchError("response_too_large", "高德 API 响应超过 2 MB。")
                chunks.append(chunk)
            data = json.loads(b"".join(chunks), parse_constant=reject_constant)
    except httpx.RequestError:
        # httpx exception strings contain the request URL, including the API key.
        raise SearchError("network_unavailable", "无法连接高德 API，已停止。") from None
    except (ValueError, RecursionError, UnicodeError):
        raise SearchError("provider_error", "高德 API 返回了无效 JSON。") from None
    if not isinstance(data, dict):
        raise SearchError("provider_error", "高德 API 响应结构无效。")
    code = data.get("infocode")
    if str(data.get("status")) != "1" or str(code) != "10000":
        if str(code) in ("10003", "10004", "10019", "10020", "10021", "10044"):
            raise SearchError("rate_limited", "高德 API 调用配额或频率受限，已停止。")
        if str(code) in ("10001", "10002", "10005", "10006", "10007", "10008", "10009", "10010",
                         "10011", "10012", "10013"):
            raise SearchError("configuration_required", "高德 Key 无效、权限类型不符或访问配置受限，请检查控制台。")
        raise SearchError("provider_error", "高德 API 拒绝请求，请检查控制台和查询参数。")
    return data


def request_pois(client, endpoint, params):
    rows = request_amap(client, "place/" + endpoint, params).get("pois")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise SearchError("provider_error", "高德 API 未返回有效 POI 数组。")
    return rows


def place_item(row):
    poi_id, name = row.get("id"), clean(row.get("name"))
    if not isinstance(poi_id, str) or not re.fullmatch(r"[A-Za-z0-9]{1,64}", poi_id) or not name:
        return None
    item = new_item("https://www.amap.com/place/" + poi_id, "amap_api", expected="amap")
    item["kind"] = "place"
    item["origin_observed_at"] = now()
    put(item, "title", name, "amap.poi.name")
    facts = {}
    for key, field in (("address", "address"), ("province", "pname"), ("city", "cityname"),
                       ("district", "adname"), ("category", "type")):
        value = clean(row.get(field))
        if value:
            facts[key] = value
    if row.get("location"):
        try:
            facts["location"] = coordinates(row["location"])
        except SearchError:
            pass
    distance = numeric(row.get("distance"))
    if distance is not None:
        facts["distance_m"] = distance
        facts["distance_kind"] = "straight_line"
    extra = row.get("biz_ext")
    if isinstance(extra, dict):
        rating, cost = numeric(extra.get("rating")), numeric(extra.get("cost"))
        if rating is not None and rating > 0:
            facts["rating"] = {"raw": clean(extra["rating"]), "scale_raw": None, "review_count": None}
        if cost is not None and cost > 0:
            facts["price_per_person"] = {"value": cost, "currency": "CNY"}
    put(item, "facts", facts, "amap.poi")
    item["limitations"].append("高德地点数据及可选评分不代表大众点评评价；缺失字段保留未知。")
    return item


def search_places(query, *, city=None, near=None, location=None, radius=3000, limit=5, poi_types=None):
    if not isinstance(query, str) or not query.strip() or len(query) > 500:
        raise SearchError("invalid_input", "搜索词长度应为 1–500 个字符。")
    if type(limit) is not int or not 1 <= limit <= 10 or type(radius) is not int or not 1 <= radius <= 50000:
        raise SearchError("invalid_input", "limit 应为 1–10，radius 应为 1–50000 米。")
    if city is not None and (not isinstance(city, str) or not city.strip() or len(city) > 100):
        raise SearchError("invalid_input", "城市须为有效城市名或高德 adcode。")
    if near is not None and (not isinstance(near, str) or not near.strip() or len(near) > 200):
        raise SearchError("invalid_input", "地标名称长度应为 1–200 个字符。")
    if near is not None and location is not None:
        raise SearchError("invalid_input", "near 和 location 请选择一个。")
    if location is None and city is None:
        raise SearchError("invalid_input", "按关键字或地标搜索须指定城市。")
    if poi_types is not None and (not isinstance(poi_types, str) or
                                  not re.fullmatch(r"\d{6}(?:\|\d{6}){0,19}", poi_types)):
        raise SearchError("invalid_input", "高德 POI 类型须为六位数字，多个类型用 | 分隔。")
    point = coordinates(location) if location is not None else None
    query = query.strip()
    context = {"city": city, "near": near, "coordinate_system": "GCJ-02", "page": 1}
    params = {"keywords": query, "offset": limit, "page": 1, "extensions": "all"}
    if city is not None:
        params.update(city=city.strip(), citylimit="true")
    if poi_types is not None:
        params["types"] = poi_types
    with httpx.Client(timeout=15, follow_redirects=False, verify=True) as client:
        if near is not None:
            centers = request_pois(client, "text", {"keywords": near.strip(), "city": city.strip(),
                                                 "citylimit": "true", "offset": 5, "page": 1,
                                                 "extensions": "base"})
            candidates = [item for row in centers if (item := place_item(row)) is not None]
            exact = [item for item in candidates if item["title"] == near.strip()]
            chosen = exact if len(exact) == 1 else candidates
            if len(chosen) != 1:
                context["stage"] = "resolve_center"
                return batch(candidates, "ambiguous_location" if candidates else "no_match",
                             provider="amap", query=query, search_context=context,
                             message="请选择具体校区、门店或地点，再用其坐标执行周边搜索。")
            center = chosen[0]
            point = center["facts"].get("location")
            if point is None:
                raise SearchError("provider_error", "高德地标没有有效坐标，无法执行周边搜索。")
            context["center"] = {"name": center["title"], "url": center["original_url"], **point}
        endpoint = "text"
        if point is not None:
            endpoint = "around"
            params.pop("citylimit", None)
            params.update(location=f'{point["longitude"]:.6f},{point["latitude"]:.6f}',
                          radius=radius, sortrule="distance")
            context.update(location=point, radius_m=radius, sort_scope="returned_page")
        rows = request_pois(client, endpoint, params)
    items = [item for row in rows[:limit] if (item := place_item(row)) is not None]
    if rows and not items:
        raise SearchError("provider_error", "高德结果缺少有效地点 ID 或名称。")
    if point is not None:
        items.sort(key=lambda item: item["facts"].get("distance_m", math.inf))
    return batch(items, "partial" if items else "no_match", provider="amap", query=query,
                 search_context=context, limitations=["仅返回首批候选；距离是中心点直线距离，不是步行路程或时间。"])


def plan_route(origin, destination, *, mode="walking", city=None, destination_city=None,
               date=None, time=None, limit=3):
    """One route request using already resolved GCJ-02 endpoints; no geocoding or retries."""
    start, end = coordinates(origin), coordinates(destination)
    if mode not in ("walking", "driving", "transit") or type(limit) is not int or not 1 <= limit <= 3:
        raise SearchError("invalid_input", "方式应为 walking/transit/driving，limit 应为 1–3。")
    for value in (city, destination_city):
        if value is not None and (not isinstance(value, str) or not value.strip() or len(value) > 100):
            raise SearchError("invalid_input", "公交城市须为有效城市名称或高德 citycode。")
    if mode == "transit" and not city:
        raise SearchError("invalid_input", "公交路线必须指定起点城市 city，跨城时另指定 destination_city。")
    if mode != "transit" and any(value is not None for value in (city, destination_city, date, time)):
        raise SearchError("invalid_input", "城市和计划出发日期/时间参数仅适用于公交路线。")
    if (date is None) != (time is None):
        raise SearchError("invalid_input", "公交计划出发日期和时间须一起提供。")
    if date is not None:
        try:
            if not isinstance(date, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
                raise ValueError()
            calendar_date.fromisoformat(date)
            if not isinstance(time, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", time):
                raise ValueError()
        except ValueError:
            raise SearchError("invalid_input", "出发日期须为有效 YYYY-MM-DD，时间须为 HH:MM（起点当地时间）。") from None
    params = {"origin": origin, "destination": destination}
    endpoint = "direction/" + ("transit/integrated" if mode == "transit" else mode)
    if mode in ("transit", "driving"):
        params.update(strategy=0, extensions="base")
    if mode == "transit":
        params["city"] = city.strip()
        if destination_city is not None:
            params["cityd"] = destination_city.strip()
        if date is not None:
            params.update(date=date, time=time)
    same_point = start == end
    if same_point:
        rows = [{"distance": 0, "duration": 0}]
    else:
        with httpx.Client(timeout=15, follow_redirects=False, verify=True) as client:
            data = request_amap(client, endpoint, params)
        route = data.get("route")
        if not isinstance(route, dict):
            raise SearchError("provider_error", "高德未返回有效路线结构。")
        rows = route.get("transits" if mode == "transit" else "paths")
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise SearchError("provider_error", "高德路线方案格式无效。")
    routes = []
    for row in rows[:limit]:
        lines = []
        segments = row.get("segments")
        if isinstance(segments, list):
            for segment in segments:
                if not isinstance(segment, dict):
                    continue
                bus = segment.get("bus")
                buslines = bus.get("buslines") if isinstance(bus, dict) else None
                # Buslines within a segment can be alternatives, not sequential transfers.
                if isinstance(buslines, list):
                    names = [name for line in buslines if isinstance(line, dict) and (name := clean(line.get("name")))]
                    if names:
                        lines.append({"kind": "bus_or_subway", "alternatives": names})
                railway = segment.get("railway")
                if isinstance(railway, dict) and (name := clean(railway.get("name"))):
                    lines.append({"kind": "railway", "alternatives": [name]})
        routes.append({"rank": len(routes) + 1, "mode": mode,
                       "distance_m": numeric(row.get("distance")),
                       "duration_s": numeric(row.get("duration")),
                       "duration_kind": "identical_coordinates" if same_point else "estimated",
                       "walking_distance_m": numeric(row.get("walking_distance")) if mode == "transit" else None,
                       "cost_cny": numeric(row.get("cost")) if mode == "transit" else None,
                       "tolls_cny": numeric(row.get("tolls")) if mode == "driving" else None,
                       "transit_segments": lines or None})
    if rows and not any(row["distance_m"] is not None or row["duration_s"] is not None for row in routes):
        raise SearchError("provider_error", "高德路线缺少可用的距离或预计时间。")
    observed_at = now()
    return batch(status="ok" if routes else "no_match", provider="amap", routes=routes,
                 request={"origin": start, "destination": end, "mode": mode, "city": city,
                          "destination_city": destination_city, "departure_date": date,
                          "departure_time": time, "departure_time_basis": "origin_local" if date else None},
                 source={"platform": "amap", "method": "identical_coordinates" if same_point else "amap_api",
                         "observed_at": observed_at,
                         "endpoint": None if same_point else "https://restapi.amap.com/v3/" + endpoint},
                 limitations=["起终坐标一致，无需行程。"] if same_point else
                 ["时间为指定方式下的预计值，未包含游览、用餐、排队和额外缓冲。",
                              "驾车结果是查询时估计，不是未来时刻的路况预测；公交日期按起点当地时间。",
                              "保留API方案顺序，仅返回有限方案；境外覆盖和实际运营状态须另行核实。"])

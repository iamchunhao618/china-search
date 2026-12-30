from __future__ import annotations

import re

from .core import DOMAINS, PLATFORMS, SearchError, batch, new_item, put, timestamp


def choose_platforms(query: str, requested: str) -> list[str]:
    if requested == "all":
        return list(PLATFORMS)
    if requested != "auto":
        return [requested]
    explicit = [p for p, pattern in {
        "xiaohongshu": r"小红书|xiaohongshu|rednote", "zhihu": r"知乎|zhihu",
        "douban": r"豆瓣|douban", "tieba": r"贴吧|tieba",
        "dianping": r"点评|dianping", "ctrip": r"携程|ctrip|trip\.com",
        "bilibili": r"b站|bilibili|哔哩",
        "xianyu": r"闲鱼|xianyu|goofish", "taobao": r"淘宝|天猫|taobao|tmall", "jd": r"京东|(?<![a-z])jd(?![a-z])",
    }.items() if re.search(pattern, query, re.I)]
    if explicit:
        return explicit
    if re.search(r"比价|多少钱|哪里买|哪家便宜|旗舰店|二手", query):
        return ["jd", "taobao", "xianyu"] if "二手" not in query else ["xianyu"]
    if re.search(r"教程|视频|字幕|STM|显微镜|原理", query, re.I):
        return ["bilibili", "zhihu"]
    if re.search(r"餐厅|餐馆|吃饭|差评|人均|探店", query):
        return ["dianping", "xiaohongshu"]
    if re.search(r"攻略|景点|酒店|旅行|旅游|黄山|日游", query):
        return ["ctrip", "xiaohongshu"]
    if re.search(r"书评|影评|电影|电视剧|剧集|小说|专辑|番剧|纪录片|读后感|好看的书", query):
        return ["douban", "zhihu"]
    return ["xiaohongshu", "zhihu", "bilibili"]


def plan(query: str, requested="auto", city=None, limit=3) -> dict:
    if not isinstance(query, str) or requested not in ("auto", "all", *PLATFORMS):
        raise SearchError("invalid_input", "搜索词需为字符串，平台需为 auto/all 或受支持的平台。")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 10:
        raise SearchError("invalid_input", "limit 应为 1–10 的整数。")
    if city is not None and (not isinstance(city, str) or len(city) > 100):
        raise SearchError("invalid_input", "city 应为不超过100字符的字符串。")
    query = query.strip()
    if not query or len(query) > 500:
        raise SearchError("invalid_input", "搜索词长度应为 1–500 个字符。")
    platforms = choose_platforms(query, requested)
    searches = []
    for platform in platforms:
        phrase = f"{city} {query}" if city and city not in query else query
        domain = DOMAINS[platform][0]
        searches.append({"platform": platform, "query": f"site:{domain} {phrase}",
                         "allowed_domains": [domain], "max_results": limit,
                         "next_action": "用宿主搜索执行，再打开真实详情；不要把此计划当搜索结果。"})
    return {"query": query, "platforms": platforms, "searches": searches,
            "budget_per_platform": {"searches": 1, "details": 3, "review_pages": 1},
            "requested_sort": "relevance", "applied_sort": None,
            "limitations": ["搜索引擎排序不是平台站内排序；最新内容需核对原页日期。"]}


def ingest(payload: dict, *, method="host_supplied") -> dict:
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise SearchError("invalid_input", "输入必须是含 results 数组的 JSON 对象。")
    if len(payload["results"]) > 50:
        raise SearchError("invalid_input", "单次最多导入 50 条结果。")
    if payload.get("query") is not None and not isinstance(payload["query"], str):
        raise SearchError("invalid_input", "query 必须是字符串或 null。")
    items, errors = [], []
    for index, row in enumerate(payload["results"]):
        try:
            if not isinstance(row, dict):
                raise SearchError("invalid_input", "结果应为 JSON 对象。")
            item = new_item(row.get("url"), method)
            item["origin_observed_at"] = timestamp(row.get("captured_at"))
            for field in ("title", "author", "snippet", "description", "body_text", "published_at_raw"):
                value = row.get(field)
                if value is not None and not isinstance(value, str):
                    raise SearchError("invalid_input", f"{field} 必须是字符串或 null。")
                put(item, field, value[:20000] if value else None, "supplied." + field)
            put(item, "published_at", timestamp(row.get("published_at_raw")), "supplied.published_at_raw")
            if item["body_text"]:
                item["body_scope"] = "supplied_text"
                item["limitations"].append("正文由宿主/调用者提供，脚本未独立回源验证。")
            else:
                item["limitations"].append("仅有搜索元数据或摘要，尚未取得正文。")
            items.append(item)
        except SearchError as error:
            errors.append({"index": index, "code": error.code, "message": error.message})
    status = "partial" if items and errors else "invalid_input" if errors else "ok" if items else "no_match"
    return batch(items, status, errors, query=payload.get("query"), provider=method)


def tavily_search(search_plan: dict) -> dict:
    import httpx
    from .transport import MAX_BYTES, http_status
    from .config import get_setting
    key = get_setting("TAVILY_API_KEY")
    if not key:
        raise SearchError("configuration_required", "Tavily 需要在 .env 或环境变量中配置 TAVILY_API_KEY；或改用原生搜索交接。")
    rows, errors = [], []
    # Explicit opt-in only. Never auto-fallback to a billable provider.
    with httpx.Client(timeout=20, verify=True, follow_redirects=False) as client:
        for request in search_plan["searches"]:
            try:
                with client.stream("POST", "https://api.tavily.com/search",
                                   headers={"Authorization": "Bearer " + key},
                                   json={"query": request["query"], "include_domains": request["allowed_domains"],
                                         "search_depth": "basic", "max_results": request["max_results"],
                                         "include_answer": False, "include_raw_content": False}) as response:
                    http_status(response.status_code)
                    if response.status_code != 200:
                        raise SearchError("provider_error", "搜索服务返回非成功响应。")
                    parts, size = [], 0
                    for part in response.iter_bytes():
                        size += len(part)
                        if size > MAX_BYTES:
                            raise SearchError("response_too_large", "搜索响应过大。")
                        parts.append(part)
                    import json
                    data = json.loads(b"".join(parts))
                if not isinstance(data, dict) or not isinstance(data.get("results"), list):
                    raise SearchError("provider_error", "搜索服务结果结构不符合预期。")
                for hit in data["results"][:request["max_results"]]:
                    if not isinstance(hit, dict):
                        continue
                    from .core import validate_url
                    try:
                        validate_url(hit.get("url"), request["platform"])
                    except SearchError:
                        continue
                    rows.append({"url": hit["url"], "title": hit.get("title"), "snippet": hit.get("content")})
            except SearchError as error:
                errors.append({"platform": request["platform"], "code": error.code, "message": error.message})
                break  # Do not continue other entry points after an explicit restriction.
            except (httpx.RequestError, ValueError):
                errors.append({"platform": request["platform"], "code": "provider_error", "message": "服务请求或解析失败；已停止。"})
                break
    result = ingest({"query": search_plan["query"], "results": rows}, method="tavily_search")
    result["errors"].extend(errors)
    if errors:
        result["status"] = "partial" if result["items"] else errors[0]["code"]
    result["limitations"] = ["仅搜索结果摘要，未独立读取正文；可能消耗服务商额度。"]
    return result

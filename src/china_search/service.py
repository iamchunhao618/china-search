"""One entry point for live reads, shared by the MCP server, the CLI and the local web page.

Every browser read goes through `run`: cache, cooldown, a single browser queue, a bridge
check, then the site reader. A failure keeps its real reason and, when available, returns
an earlier result marked as such.
"""
from __future__ import annotations

from collections.abc import Callable
import re
from statistics import median
from threading import Lock
from time import monotonic
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from . import api, bilibili, bridge, ctrip, douban, opencli, store, tieba, xiaohongshu, zhihu
from .config import get_setting
from .core import SearchError, batch, identity, validate_url
from .ranking import GOODS, SELLERS, SORTS, preferences
from .workflow import choose_platforms, plan

RUNTIME_REVISION = "0.4.0"
SITES = {"xiaohongshu": "小红书", "zhihu": "知乎", "douban": "豆瓣", "tieba": "贴吧", "bilibili": "B 站", "dianping": "大众点评",
         "ctrip": "携程", "amap": "高德地图", "xianyu": "闲鱼", "taobao": "淘宝", "jd": "京东"}
HOMES = {"xiaohongshu": "https://www.xiaohongshu.com/", "zhihu": "https://www.zhihu.com/", "douban": "https://www.douban.com/",
         "tieba": "https://tieba.baidu.com/", "bilibili": "https://www.bilibili.com/", "dianping": "https://www.dianping.com/",
         "ctrip": "https://www.ctrip.com/", "xianyu": "https://www.goofish.com/", "taobao": "https://www.taobao.com/", "jd": "https://www.jd.com/"}
# One page at a time keeps the sites and the user's browser calm. Callers wait instead of failing.
BROWSER_LOCK = Lock()
QUEUE_WAIT_S = 25
COOLDOWN_S = {"rate_limited": 180, "verification_required": 30}
STALE_CODES = {"opencli_timeout", "opencli_transient", "opencli_unavailable", "network_unavailable", "rate_limited",
               "verification_required", "login_required", "parser_changed", "opencli_error", "busy", "access_link_expired"}
PRIVATE_PARAM = re.compile(r"token|cookie|password|authorization|api.?key|session|^key$|^sign(?:ature)?$", re.I)
GUIDANCE = {
    "login_required": "在 Edge 中登录该站点，然后重试。",
    "verification_required": "在 Edge 中打开该站点完成人工验证，约 30 秒后重试。",
    "rate_limited": "站点限制了访问频率，请等几分钟再试。",
    "permission_denied": "可以在 Edge 中直接打开原链接查看。",
    "opencli_timeout": "站点响应过慢或结构有变化，请稍后重试，或先用其他平台。",
    "opencli_transient": "短暂的连接问题，直接重试即可。",
    "opencli_unavailable": "请确认 Edge 已打开，并且 OpenCLI 扩展已启用。",
    "dependency_missing": "请先安装 Node.js，再运行 npm install -g @jackwener/opencli，并在 Edge 中启用其扩展。",
    "network_unavailable": "请检查网络或代理设置。",
    "parser_changed": "站点页面可能已改版，可在 Edge 中打开原页查看。",
    "configuration_required": "请按提示补充参数或本机配置。",
    "city_required": "填写城市后重试。",
    "browser_profile_required": "请先关闭不用的那个 Edge 用户配置，再搜索一次。程序会记住留下的这个，以后同时打开也不受影响。",
    "browser_profile_offline": "请打开该用户配置的 Edge 窗口，或修改 .env 里的 CHINA_SEARCH_BROWSER_PROFILE。",
    "busy": "前面的查询还没结束，请稍后重试。",
}
_cooldowns: dict[str, tuple[float, str]] = {}


def public_result(value):
    """Keep source links while dropping signed access parameters."""
    if isinstance(value, dict):
        return {key: public_result(item) for key, item in value.items() if not PRIVATE_PARAM.search(key)}
    if isinstance(value, list):
        return [public_result(item) for item in value]
    if isinstance(value, str) and value.startswith("https://") and not any(c.isspace() for c in value):
        url = urlsplit(value)
        query = [(key, item) for key, item in parse_qsl(url.query) if not PRIVATE_PARAM.search(key)]
        return urlunsplit((url.scheme, url.netloc, url.path, urlencode(query), ""))
    return value


def failure(error, platform=None):
    entry = {"code": error.code, "message": error.message, **error.details}
    if hint := GUIDANCE.get(error.details.get("reason_code")) or GUIDANCE.get(error.code):
        entry.setdefault("suggestion", hint)
    if platform:
        entry.setdefault("platform", platform)
    return public_result(batch(status=error.code, reason_codes=[error.details.get("reason_code", error.code)], errors=[entry]))


def check_cooldown(platform):
    until, code = _cooldowns.get(platform, (0, ""))
    left = until - monotonic()
    if left > 0:
        raise SearchError(code, f"{SITES.get(platform, platform)}刚刚返回了限制，本机暂停访问该站点，请在 {round(left) + 1} 秒后再试。",
                          reason_code="local_cooldown", retry_after_s=round(left) + 1, failure_stage="platform")


def cool_down(platform, code):
    if platform and code in COOLDOWN_S:
        _cooldowns[platform] = (monotonic() + COOLDOWN_S[code], code)


def cached_answer(found, **extra):
    result, age = found
    result["cache"] = {"hit": True, "age_s": age, **extra}
    return result


def run(operation: Callable[[dict], dict], *, platform=None, browser=False, cache=None, label="", refresh=False,
        check=None):
    """Run one read. `cache` is (operation name, arguments) for results worth keeping.

    `check` rejects bad input before the queue and the browser are involved.
    """
    diagnostic = {"runtime_revision": RUNTIME_REVISION}
    key = store.cache_key(*cache) if cache else None
    locked = False
    try:
        if check:
            check()
        if key and not refresh and (found := store.load(key)):
            return cached_answer(found)
        if browser:
            if opencli.command_prefix() is None:
                raise SearchError("dependency_missing", "本机未找到 OpenCLI，无法读取站点页面。", next_action="install_opencli")
            check_cooldown(platform)
            queued = monotonic()
            locked = BROWSER_LOCK.acquire(timeout=QUEUE_WAIT_S)
            if not locked:
                raise SearchError("busy", "本机浏览器正在处理另一条查询，排队超时。", reason_code="browser_busy")
            if (waited := monotonic() - queued) > 0.2:
                diagnostic["queue_wait_ms"] = round(waited * 1000)
                # The same question may have been answered, or the site may have refused, while we waited.
                if key and not refresh and (found := store.load(key)):
                    return cached_answer(found)
                check_cooldown(platform)
            bridge.ensure_ready(diagnostic.setdefault("bridge", {}))
        result = operation(diagnostic)
        if not result.get("cached"):
            # A limit met while reading further, or during a price sample, counts like any other.
            cool_down(platform, result.get("follow_error") or result["status"])
        if result["status"] != "ok":
            result.setdefault("reason_codes", ["incomplete_evidence" if result["status"] == "partial" else result["status"]])
        if browser:
            result.setdefault("diagnostics", diagnostic)
        result = public_result(result)
        if key and result.get("items") and result["status"] in ("ok", "partial"):
            store.save(key, cache[0], platform, label, cache[1], result)
        return result
    except SearchError as error:
        if error.details.get("reason_code") != "local_cooldown":
            cool_down(platform, error.code)
        failed = failure(error, platform)
        if key and error.code in STALE_CODES and (found := store.load(key, store.STALE_S)):
            result = cached_answer(found, stale=True, live_error=error.code)
            result.update(status="partial", errors=failed["errors"],
                          reason_codes=["stale_cache", *(code for code in result.get("reason_codes", []) if code != "stale_cache")])
            result["limitations"] = [f"实时读取失败（{error.message}）以下是约 {max(1, result['cache']['age_s'] // 60)} 分钟前的结果。",
                                     *result.get("limitations", [])]
            return result
        return failed
    finally:
        if locked:
            BROWSER_LOCK.release()


def search(platform, query, *, city=None, near=None, location=None, radius=3000, limit=5, latest=False, poi_types=None,
           refresh=False, sort=None, seller=None, min_price=None, max_price=None, promotions=None, depth=10):
    """Search one site. `latest` is the older way to write sort="latest".

    `depth` limits how many Xiaohongshu notes are opened to judge them.
    """
    if platform not in SITES:
        return failure(SearchError("invalid_input", "不支持该平台。"))
    asked = query
    try:
        query, prefs = preferences(query, platform, sort=sort, seller=seller, min_price=min_price, max_price=max_price, promotions=promotions, latest=latest)
    except SearchError as error:
        return failure(error, platform)
    arguments = {"platform": platform, "query": query.strip(), "city": city, "limit": limit, **prefs.key()}
    if platform == "xiaohongshu":
        arguments["depth"] = depth

    def check():
        if platform != "amap":
            if near is not None or location is not None or poi_types is not None:
                raise SearchError("invalid_input", "周边地标、坐标和 POI 类型仅适用于高德。")
            plan(query, platform, city, limit)
        if platform == "dianping" and not city:
            raise SearchError("configuration_required", "大众点评搜索需要指定城市。", reason_code="city_required")

    def operation(diagnostic):
        if platform in GOODS:
            return api.search(query, platform, limit=limit, city=city, near=near, location=location, poi_types=poi_types, diagnostic=diagnostic, prefs=prefs)
        if platform == "amap":
            result = api.search(query, "amap", city=city, near=near, location=location, radius=radius, limit=limit,
                                poi_types=poi_types)
            if result["status"] == "ambiguous_location":
                result["location_candidates"], result["items"] = result["items"], []
            return result
        keyword = plan(query, platform, city, limit)["query"]
        phrase = f"{city} {keyword}" if city and city not in keyword else keyword
        if platform == "dianping":
            return api.search(keyword, "dianping", city=city, provider="opencli", limit=limit, diagnostic=diagnostic, prefs=prefs)
        if platform == "ctrip":
            return ctrip.read("search", (phrase,), limit, context={"query": phrase, "city": city},
                              options=("--limit", str(limit)), diagnostic=diagnostic)
        if platform == "xiaohongshu":
            return xiaohongshu.search(phrase, limit, diagnostic=diagnostic, prefs=prefs, depth=depth)
        module = {"zhihu": zhihu, "douban": douban, "tieba": tieba, "bilibili": bilibili}[platform]
        # A city narrows places and notes, but would only spoil a book or film title.
        result = module.search(keyword if platform == "douban" else phrase, limit, diagnostic=diagnostic, prefs=prefs)
        result.setdefault("query", keyword)
        return result

    browser = platform not in ("amap", "ctrip")
    return run(operation, check=check, platform=platform, browser=browser, label=asked.strip(), refresh=refresh,
               cache=("search", arguments) if browser else None)


def search_many(query, platforms=None, *, city=None, limit=3, refresh=False, start_before=26, most=5, sort=None, promotions=None):
    """Search several sites one after another. Slow or blocked sites do not hide the others."""
    chosen = list(dict.fromkeys(platforms or choose_platforms(query, "auto")))[:most]
    if unknown := [platform for platform in chosen if platform not in SITES]:
        return failure(SearchError("invalid_input", "不支持的平台：" + "、".join(map(str, unknown))))
    started, coverage, groups = monotonic(), [], []
    for platform in chosen:
        if coverage and monotonic() - started > start_before:
            coverage.append({"platform": platform, "status": "not_run", "count": 0})
            continue
        begun = monotonic()
        # A site that cannot sort this way still contributes in its best order.
        fits = sort if sort in SORTS.get(platform, ()) else None
        result = search(platform, query, city=None if platform in GOODS and platform != "xianyu" else city, limit=limit, refresh=refresh, sort=fits, promotions=promotions, depth=5)
        entry = {"platform": platform, "status": result["status"], "count": len(result.get("items", [])),
                 "elapsed_ms": round((monotonic() - begun) * 1000)}
        for name in ("reason_codes", "cache", "limitations", "ranking"):
            if result.get(name):
                entry[name] = result[name]
        if result.get("errors"):
            entry["error"] = {name: result["errors"][0].get(name) for name in ("code", "message", "suggestion")}
        coverage.append(entry)
        groups.append(result.get("items", []))
    items = [group[index] for index in range(limit) for group in groups if index < len(group)]
    remaining = [entry["platform"] for entry in coverage if entry["status"] == "not_run"]
    settled = all(entry["status"] in ("ok", "no_match") for entry in coverage)
    status = ("ok" if settled else "partial") if items else "no_match" if settled else next(
        entry["status"] for entry in coverage if entry["status"] not in ("ok", "no_match", "not_run"))
    result = batch(items, status, query=query, coverage=coverage)
    if status != "ok":
        result["reason_codes"] = ["platform_coverage_incomplete"] if not settled else [status]
    if remaining:
        result.update(remaining_platforms=remaining, message="为避免超时，部分平台尚未查询，可对 remaining_platforms 再调用一次。")
    return result


def believable(item):
    """A listing whose price may stand for the product: the right model, sold as such, at a real price."""
    notes = item.get("assessment") or {}
    return bool(((item.get("facts") or {}).get("display_price") or {}).get("amount")) and not notes.get("suspicious") and not notes.get("variant") \
        and notes.get("relevance", 1) >= 0.6


def market(platform, result):
    """What one marketplace asks for the product, from its believable listings."""
    items = result.get("items", [])
    fair = sorted((item for item in items if believable(item)), key=lambda item: item["facts"]["display_price"]["amount"])
    amounts = [item["facts"]["display_price"]["amount"] for item in fair]
    entry = {"platform": platform, "name": SITES[platform], "market": "resale" if platform == "xianyu" else "retail", "status": result["status"],
             "sample_size": len(fair), "excluded": len(items) - len(fair)}
    if amounts:
        entry.update(min=amounts[0], median=median(amounts), max=amounts[-1],
                     lowest={name: fair[0].get(name) for name in ("title", "canonical_url")} | {"price": amounts[0], "shop": fair[0]["facts"].get("shop")})
    return entry


def compare(query, platforms=None, *, limit=4, city=None, seller=None, min_price=None, max_price=None, refresh=False):
    """Search the marketplaces for one product and set their believable prices side by side."""
    chosen = list(dict.fromkeys(platforms or GOODS[::-1]))
    if any(platform not in GOODS for platform in chosen):
        return failure(SearchError("invalid_input", "比价支持京东、淘宝和闲鱼。"))
    markets, groups = [], []
    for platform in chosen:
        result = search(platform, query, city=city if platform == "xianyu" else None, limit=10, seller=seller if seller in SELLERS[platform] else None,
                        min_price=min_price, max_price=max_price, refresh=refresh)
        entry = market(platform, result)
        if result.get("errors"):
            entry["error"] = {name: result["errors"][0].get(name) for name in ("code", "message", "suggestion")}
        for name in ("cache", "ranking"):
            if result.get(name):
                entry[name] = result[name]
        markets.append(entry)
        groups.append([item for item in result.get("items", []) if believable(item)][:limit])
    priced = [entry for entry in markets if entry["sample_size"]]
    status = "no_match" if all(entry["status"] == "no_match" for entry in markets) else "partial" if priced else next(
        entry["status"] for entry in markets if entry["status"] != "no_match")
    return batch([item for group in groups for item in group], status, query=query, markets=markets,
                 reason_codes=["listing_price_unverified"] if priced else [status],
                 limitations=["各平台只比较首页中型号相符、价格可信的商品，配件、占位价和明显偏低的价格已排除。",
                              "闲鱼是二手挂牌价，与京东、淘宝的新品展示价分开看。规格、运费和优惠资格未核实。"])


def fetch(url, *, from_open_tab=False, body_limit=8000, comment_limit=5, refresh=False):
    try:
        checked, platform = validate_url(url)
        if not 100 <= body_limit <= 50000 or not 0 <= comment_limit <= 20:
            raise SearchError("invalid_input", "正文上限应为 100–50000，评论上限为 0–20。")
        canonical = identity(checked, platform)[1]
    except SearchError as error:
        return failure(error)

    def operation(diagnostic):
        try:
            if from_open_tab:
                return opencli.fetch_open_dianping_tab(checked)
            if platform == "xiaohongshu" and identity(checked, platform)[0]:
                return xiaohongshu.fetch(checked, body_limit, diagnostic=diagnostic, comment_limit=comment_limit)
            if platform in ("zhihu", "douban", "tieba"):
                return {"zhihu": zhihu, "douban": douban, "tieba": tieba}[platform].fetch(checked, body_limit, diagnostic=diagnostic)
            return api.fetch(checked, body_limit=body_limit, comment_limit=comment_limit, diagnostic=diagnostic)
        except SearchError as error:
            if platform == "dianping" and error.code in ("verification_required", "login_required", "rate_limited"):
                error.details.update(source_url=checked, next_action="use_search_cards_or_open_source_manually")
                if error.code != "rate_limited":
                    error.details["can_resume_from_open_tab"] = True
            if platform == "ctrip" and error.details.get("failure_stage") == "dns_validation":
                error.details.update(source_url=checked, next_action="open_source_manually")
            raise

    # Reading the user's own open tab does not visit the site, so a site cooldown does not apply.
    result = run(operation, platform=None if from_open_tab else platform, browser=True, label=canonical,
                 refresh=refresh or from_open_tab,
                 cache=None if from_open_tab else ("fetch", {"url": canonical, "body_limit": body_limit,
                                                            "comment_limit": comment_limit}))
    if result["status"] in opencli.FALLBACK_CODES and platform in ("bilibili", "ctrip", "dianping") and not from_open_tab:
        # These sites also serve some public HTML. It needs no browser, so it is worth one try.
        public = run(lambda _: api.fetch(checked, backend="http", body_limit=body_limit, comment_limit=comment_limit))
        if public.get("items"):
            public.setdefault("request", {})["fallback_reason"] = result["status"]
            return public
    return result


def price_sample(watch_id):
    """Collect one price sample. The watch is checked first so a wrong ID never opens the browser."""
    from . import prices
    checked = run(lambda _: prices.safe_store(prices.history, watch_id, limit=1))
    if checked["status"] != "ok":
        return checked
    return run(lambda _: prices.safe_store(prices.sample, watch_id), platform=checked["definition"]["platform"], browser=True)


def status():
    """Answer in milliseconds, without touching a page or waiting for the browser queue."""
    daemon = bridge.daemon_status()
    installed = opencli.command_prefix() is not None
    ready = bridge.connected(daemon)
    result = {"status": "ok", "runtime_revision": RUNTIME_REVISION, "opencli_installed": installed, "daemon_running": daemon is not None,
              "browser_connected": ready, "browser_busy": BROWSER_LOCK.locked(), "amap_key_configured": bool(get_setting("AMAP_API_KEY")),
              "cooldowns": {name: round(until - monotonic()) for name, (until, _) in _cooldowns.items() if until > monotonic()}}
    if not ready and (state := bridge.route(daemon)[0]).startswith("profile"):
        result.update(browser_issue=state, message=GUIDANCE["browser_" + state])
    elif not ready:
        result["message"] = "浏览器尚未连接。下一次搜索会自动启动 Edge 并连接。" if installed else GUIDANCE["dependency_missing"]
    return result


def open_site(platform):
    if platform not in HOMES:
        return failure(SearchError("invalid_input", "不支持该站点。"))
    try:
        bridge.open_visible(HOMES[platform])
    except (SearchError, OSError) as error:
        return failure(error if isinstance(error, SearchError) else SearchError("browser_not_found", "无法启动 Edge，请手动打开该站点。"))
    return {"status": "ok"}


def wake():
    try:
        bridge.ensure_ready()
    except SearchError as error:
        return failure(error)
    return status()

from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit

from .core import SearchError, check_public_dns, now, validate_url
from .transport import http_status

HOMES = {"xiaohongshu": "https://www.xiaohongshu.com/", "dianping": "https://www.dianping.com/",
         "ctrip": "https://you.ctrip.com/", "bilibili": "https://www.bilibili.com/"}


def profile_root() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    return Path(local) / "ChinaSearch" / "profiles" if local else Path.home() / ".local/share/china-search/profiles"


def search_url(platform, query, city=None, city_id=None):
    if platform in ("xianyu", "taobao"):
        raise SearchError("unsupported", "商品站内搜索使用 OpenCLI 后端。")
    if platform == "xiaohongshu":
        return "https://www.xiaohongshu.com/search_result?" + urlencode({"keyword": query})
    if platform == "bilibili":
        return "https://search.bilibili.com/all?" + urlencode({"keyword": query})
    if platform == "ctrip":
        return "https://you.ctrip.com/searchsite/?" + urlencode({"query": query})
    # No default Shanghai fallback; every Dianping query must have an explicit city.
    if city_id is None and city in ("合肥", "Hefei", "hefei"):
        city_id = 110
    if not city_id or not str(city_id).isdigit() or not 0 < int(city_id) < 100000:
        raise SearchError("configuration_required", "点评浏览器搜索需要 --city-id；合肥可传 --city 合肥。")
    return f"https://www.dianping.com/search/keyword/{int(city_id)}/0_{quote(query, safe='')}"


@contextmanager
def browser_page(platform, *, headful=False):
    try:
        from playwright.sync_api import sync_playwright, Error
    except ImportError:
        raise SearchError("dependency_missing", "浏览器功能需安装可选依赖 playwright 和 Chromium；默认公开页功能不需要它。") from None
    check_public_dns(urlsplit(HOMES[platform]).hostname)
    path = profile_root() / platform
    path.mkdir(parents=True, exist_ok=True)
    try:
        with sync_playwright() as runner:
            context = runner.chromium.launch_persistent_context(str(path), headless=not headful,
                                                                accept_downloads=False, service_workers="block")
            try:
                page = context.new_page()

                def restrict_navigation(route):
                    if route.request.is_navigation_request() and route.request.frame == page.main_frame:
                        try:
                            target, _ = validate_url(route.request.url, platform)
                            check_public_dns(urlsplit(target).hostname)
                        except SearchError:
                            route.abort()
                            return
                    route.continue_()

                page.route("**/*", restrict_navigation)
                yield page
            finally:
                context.close()
    except Error:
        raise SearchError("browser_error", "浏览器启动或页面读取失败。检查浏览器安装、网络和专用资料是否被占用；不自动重试。") from None


def navigate(page, url, platform):
    validate_url(url, platform)
    response = page.goto(url, wait_until="domcontentloaded", timeout=20000)
    if response:
        http_status(response.status)
    validate_url(page.url, platform)
    # Wait for visible content, not an unbounded 'networkidle' on analytics-heavy sites.
    try:
        page.wait_for_function("document.body && document.body.innerText.trim().length > 100", timeout=8000)
    except Exception as error:
        if type(error).__name__ != "TimeoutError":
            raise


def browser_fetch(url, *, headful=False, body_limit=12000, comment_limit=5):
    from .extract import extract_page
    url, platform = validate_url(url)
    with browser_page(platform, headful=headful) as page:
        navigate(page, url, platform)
        return extract_page(page.content(), page.url, method="authorized_browser", captured_at=now(),
                            body_limit=body_limit, comment_limit=comment_limit)


def browser_search(search_plan, *, headful=False, city=None, city_id=None):
    from .core import batch
    from .extract import extract_search
    items, errors = [], []
    for search in search_plan["searches"]:
        platform = search["platform"]
        try:
            target = search_url(platform, search_plan["query"], city, city_id)
            with browser_page(platform, headful=headful) as page:
                navigate(page, target, platform)
                found = extract_search(page.content(), page.url, platform, search["max_results"], now())
                items.extend(found["items"])
                errors.extend(found["errors"])
        except SearchError as error:
            errors.append({"platform": platform, "code": error.code, "message": error.message})
            break
    return batch(items, "partial" if items else errors[0]["code"] if errors else "parser_changed", errors,
                 query=search_plan["query"], provider="authorized_browser",
                 limitations=["实验性浏览器适配；仅当前已加载结果，不自动翻页或加载全部评论。"])


def login(platform):
    if not __import__("sys").stdin.isatty():
        raise SearchError("interaction_required", "请在自己的交互式终端运行 login，并在独立浏览器中手动登录。")
    with browser_page(platform, headful=True) as page:
        navigate(page, HOMES[platform], platform)
        print("请在浏览器中手动完成登录。不会导出 Cookie；不要让 Agent 处理密码或验证码。完成后在此按 Enter。", file=__import__("sys").stderr)
        input()
        validate_url(page.url, platform)
    return {"status": "session_saved_unverified", "platform": platform,
            "message": "专用浏览器资料已关闭；未独立证明登录成功，下一次只读请求会检查页面。"}

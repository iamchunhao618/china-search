from __future__ import annotations

import argparse
import importlib.util
from importlib import metadata
import json
from pathlib import Path
import sys

from . import __version__
from .browser import HOMES
from .core import PLATFORMS, SearchError, batch
from .ranking import GOODS, SELLER_NAMES, SORT_NAMES


def integer(low, high):
    def parse(value):
        try:
            number = int(value)
        except ValueError:
            raise argparse.ArgumentTypeError("需要整数") from None
        if not low <= number <= high:
            raise argparse.ArgumentTypeError(f"范围必须为 {low}–{high}")
        return number
    return parse


def read_file(path):
    file = Path(path)
    if file.stat().st_size > 2_000_000:
        raise SearchError("response_too_large", "输入文件超过 2 MB 上限。")
    return file.read_bytes()


def doctor():
    from .bridge import connected, daemon_status
    from .opencli import command_prefix
    from .config import load_settings
    settings = load_settings()
    daemon = daemon_status(timeout=1)
    bridge = "connected" if connected(daemon) else "browser_offline" if daemon else "daemon_not_running"
    modules = {}
    for name, package in (("httpx", "httpx"), ("bs4", "beautifulsoup4"), ("playwright", "playwright")):
        installed = importlib.util.find_spec(name) is not None
        try:
            version = metadata.version(package) if installed else None
        except metadata.PackageNotFoundError:
            version = None
        modules[name] = {"installed": installed, "version": version}
    return {"status": "ok", "version": __version__, "python": sys.version.split()[0],
            "dependencies": modules, "opencli": {"installed": command_prefix() is not None, "bridge": bridge},
            "tavily_key_configured": bool(settings["values"].get("TAVILY_API_KEY")),
            "amap_key_configured": bool(settings["values"].get("AMAP_API_KEY")),
            "configuration": {"files": settings["files"], "sources": settings["sources"]},
            "network": "not_tested", "skill_installation": "not_managed_by_this_cli",
            "capabilities": {
                "native_search_handoff": "available", "html_extraction": "implemented",
                "http_public_fetch": "implemented_network_required", "tavily_search": "explicit_opt_in_key_required",
                "opencli_detail": "preferred_when_available", "opencli_site_search": "xiaohongshu_zhihu_douban_tieba_bilibili_ctrip_dianping",
                "opencli_dianping_search": "city_required", "local_web_page": "implemented", "result_cache": "local_sqlite",
                "amap_place_search": "implemented_key_required", "amap_nearby_search": "implemented_key_required",
                "amap_route": "implemented_key_required", "scenario_orchestration": "skill_guided",
                "marketplace_search_detail": "opencli_required", "marketplace_compare": "jd_taobao_xianyu", "price_history": "local_sqlite",
                "price_monitor_schedule": "external_host_required",
                "browser_read_search": "experimental_optional_dependency", "user_caption_import": "implemented",
                "platform_subtitle_fetch": "not_implemented", "review_pagination": "not_implemented",
                "live_hotel_prices": "host_opencli_or_browser_not_python_wrapper"}}


def parser():
    root = argparse.ArgumentParser(prog="china-search", description="中国平台只读查询工具；多平台场景策略由随包 Skill 编排。")
    root.add_argument("--version", action="version", version=__version__)
    commands = root.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="检查依赖和本机浏览器桥接，不联网、不输出密钥")
    cmd = commands.add_parser("ui", help="打开本机搜索页面，仅本机可访问")
    cmd.add_argument("--port", type=integer(1024, 65535), default=8766)
    cmd.add_argument("--no-open", action="store_true", help="只启动服务，不自动打开浏览器")
    commands.add_parser("clear-cache", help="清空本机搜索记录和缓存，价格历史不受影响")
    for name in ("plan", "search"):
        cmd = commands.add_parser(name, help="制定原生搜索计划" if name == "plan" else "实时搜索站点，OpenCLI 不可用时交给宿主搜索")
        cmd.add_argument("query")
        platforms = ("auto", "all", *PLATFORMS, "amap") if name == "search" else ("auto", "all", *PLATFORMS)
        cmd.add_argument("--platform", choices=platforms, default="auto")
        cmd.add_argument("--city")
        cmd.add_argument("--limit", type=integer(1, 10), default=3)
        if name == "search":
            cmd.add_argument("--provider", choices=("auto", "opencli", "native", "tavily", "browser", "amap"), default="auto",
                             help="默认用 OpenCLI 实时搜索，本机未安装或未连通时返回宿主搜索计划")
            cmd.add_argument("--city-id", type=integer(1, 99999))
            cmd.add_argument("--headful", action="store_true")
            cmd.add_argument("--sort", choices=tuple(SORT_NAMES), help="默认综合质量。内容平台可用 latest/popular，商品可用 sales/price_asc/price_desc，site 保留站点原序")
            cmd.add_argument("--latest", action="store_true", help="等同于 --sort latest")
            cmd.add_argument("--promotions", choices=("demote", "hide", "keep"), help="疑似推广内容：靠后（默认）、隐藏或不处理")
            cmd.add_argument("--seller", choices=tuple(SELLER_NAMES), help="闲鱼默认 personal，淘宝可选 official，京东可选 official/self_operated")
            cmd.add_argument("--min-price", type=float)
            cmd.add_argument("--max-price", type=float)
            cmd.add_argument("--refresh", action="store_true", help="不使用 10 分钟内的本机缓存")
            center = cmd.add_mutually_exclusive_group()
            center.add_argument("--near", help="高德周边搜索中心地标，需指定城市")
            center.add_argument("--location", help="高德 GCJ-02 经度,纬度")
            cmd.add_argument("--radius", type=integer(1, 50000), default=3000, help="高德周边半径，单位米")
            cmd.add_argument("--types", help="高德六位 POI 分类，如餐饮 050000")
    cmd = commands.add_parser("compare", help="在京东、淘宝和闲鱼之间比较同一商品的可信价格")
    cmd.add_argument("query", help="写明型号、版本和容量")
    cmd.add_argument("--platform", action="append", choices=GOODS, help="可重复，默认三个平台都查")
    cmd.add_argument("--seller", choices=tuple(SELLER_NAMES))
    cmd.add_argument("--min-price", type=float)
    cmd.add_argument("--max-price", type=float)
    cmd.add_argument("--city", help="仅用于闲鱼")
    cmd.add_argument("--limit", type=integer(1, 10), default=4)
    cmd.add_argument("--refresh", action="store_true", help="不使用 10 分钟内的本机缓存")
    cmd = commands.add_parser("route", help="高德步行/公交/驾车路线与预计耗时，需本机 Key")
    cmd.add_argument("--origin", required=True, help="已核实起点的 GCJ-02 经度,纬度")
    cmd.add_argument("--destination", required=True, help="已核实终点的 GCJ-02 经度,纬度")
    cmd.add_argument("--mode", choices=("walking", "transit", "driving"), default="walking")
    cmd.add_argument("--city", help="公交起点城市名或高德 citycode")
    cmd.add_argument("--destination-city", help="跨城公交终点城市名或高德 citycode")
    cmd.add_argument("--date", help="公交计划出发日期 YYYY-MM-DD，与 --time 一起提供")
    cmd.add_argument("--time", help="公交计划出发时间 HH:MM，起点当地时间")
    cmd.add_argument("--limit", type=integer(1, 3), default=3)
    for name in ("fetch", "extract"):
        cmd = commands.add_parser(name, help="读取公开网页" if name == "fetch" else "解析调用者保存的真实 HTML")
        cmd.add_argument("url")
        cmd.add_argument("--body-limit", type=integer(100, 50000), default=12000)
        cmd.add_argument("--comment-limit", type=integer(0, 20), default=5)
        if name == "extract":
            cmd.add_argument("--html-file", required=True)
            cmd.add_argument("--captured-at", help="实际抓取的带时区 ISO 时间；未知则不传")
        else:
            cmd.add_argument("--backend", choices=("auto", "opencli", "http", "browser"), default="auto",
                             help="默认自动选择，已支持的详情优先用 OpenCLI")
            cmd.add_argument("--headful", action="store_true")
            cmd.add_argument("--refresh", action="store_true", help="不使用 10 分钟内的本机缓存")
    cmd = commands.add_parser("ingest", help="规范化宿主搜索/读取结果，不假装回源")
    cmd.add_argument("--input", required=True)
    cmd = commands.add_parser("transcript", help="导入用户提供的字幕，不自动下载视频或字幕")
    cmd.add_argument("url")
    cmd.add_argument("--input", required=True)
    cmd.add_argument("--language")
    cmd = commands.add_parser("analyze-video", help="本机取帧，使用视觉 API 或本地模型生成纯文字报告")
    cmd.add_argument("file", help="本地视频文件")
    cmd.add_argument("--interval", type=int, choices=(1, 2), default=2, help="取帧间隔秒数")
    cmd.add_argument("--start", type=float, default=0.0, help="开始时间，单位秒")
    cmd.add_argument("--end", type=float, help="结束时间，单位秒，默认到视频结束")
    cmd.add_argument("--focus", help="想了解的画面细节")
    cmd.add_argument("--vision-backend", choices=("api", "local"), help="覆盖 .env 的视觉后端")
    cmd.add_argument("--max-frames", type=integer(1, 1_000_000), help="超出指定帧数时在发送图片前停止")
    cmd = commands.add_parser("login", help="在专用浏览器中由用户人工登录")
    cmd.add_argument("--platform", choices=tuple(HOMES), required=True)
    cmd = commands.add_parser("price-watch", help="管理本地价格监控定义，定时运行由宿主调度")
    cmd.add_argument("action", choices=("create", "list", "pause", "resume"))
    cmd.add_argument("--platform", choices=GOODS, default="xianyu")
    cmd.add_argument("--seller", choices=tuple(SELLER_NAMES), help="关键词监控的卖家条件，闲鱼默认 personal")
    cmd.add_argument("--query")
    cmd.add_argument("--url")
    cmd.add_argument("--watch-id")
    cmd.add_argument("--require", action="append", default=[])
    cmd.add_argument("--exclude", action="append", default=[])
    cmd.add_argument("--min-price", type=float)
    cmd.add_argument("--max-price", type=float)
    cmd.add_argument("--target-price", type=float)
    cmd.add_argument("--city")
    cmd.add_argument("--limit", type=integer(1, 20), default=10)
    cmd.add_argument("--interval-minutes", type=integer(60, 10080), default=1440)
    for name in ("price-sample", "price-history"):
        cmd = commands.add_parser(name, help="采样并保存展示价" if name == "price-sample" else "读取本地历史价格样本")
        cmd.add_argument("watch_id")
        if name == "price-history":
            cmd.add_argument("--limit", type=integer(1, 100), default=30)
    return root


def live_search(args):
    """Search the sites for real. Fall back to a host search plan only when OpenCLI cannot be used."""
    from . import opencli, service
    from .api import search
    from .workflow import choose_platforms
    options = dict(provider=args.provider, limit=args.limit, city=args.city, city_id=args.city_id, headful=args.headful,
                   near=args.near, location=args.location, radius=args.radius, poi_types=args.types)
    if args.provider not in ("auto", "opencli") or args.platform == "amap" or args.city_id is not None \
            or args.near or args.location or args.types:
        return search(args.query, args.platform, **options)
    platforms = choose_platforms(args.query, args.platform)
    if len(platforms) == 1:
        result = service.search(platforms[0], args.query, city=args.city, limit=args.limit, latest=args.latest, refresh=args.refresh, sort=args.sort,
                                seller=args.seller, min_price=args.min_price, max_price=args.max_price, promotions=args.promotions)
    else:
        result = service.search_many(args.query, platforms, city=args.city, limit=args.limit, refresh=args.refresh, start_before=240,
                                     most=len(platforms), sort=args.sort or ("latest" if args.latest else None), promotions=args.promotions)
    if args.provider == "auto" and result["status"] in opencli.FALLBACK_CODES:
        return {**search(args.query, args.platform, **{**options, "provider": "native"}),
                "fallback_reason": result["status"], "errors": result.get("errors", [])}
    return result


def run(args):
    if args.command == "analyze-video":
        from .local_video import analyze_video
        return analyze_video(args.file, interval=args.interval, start=args.start, end=args.end, focus=args.focus,
                             vision_backend=args.vision_backend, max_frames=args.max_frames)
    if args.command in ("price-watch", "price-sample", "price-history"):
        from . import prices
        if args.command == "price-watch":
            return prices.safe_store(prices.watch, args.action, platform=args.platform, query=args.query, url=args.url,
                                     watch_id=args.watch_id, required_terms=args.require, excluded_terms=args.exclude,
                                     min_price=args.min_price, max_price=args.max_price, target_price=args.target_price,
                                     city=args.city, sample_limit=args.limit, interval_minutes=args.interval_minutes, seller=args.seller)
        if args.command == "price-sample":
            return prices.safe_store(prices.sample, args.watch_id)
        return prices.safe_store(prices.history, args.watch_id, limit=args.limit)
    if args.command == "compare":
        from . import service
        return service.compare(args.query, args.platform, limit=args.limit, city=args.city, seller=args.seller, min_price=args.min_price,
                               max_price=args.max_price, refresh=args.refresh)
    if args.command == "doctor":
        return doctor()
    if args.command == "ui":
        from .web import serve
        return serve(args.port, open_page=not args.no_open)
    if args.command == "clear-cache":
        from . import store
        return {"status": "ok", "removed": store.clear()}
    if args.command == "route":
        from .api import route
        return route(args.origin, args.destination, mode=args.mode, city=args.city,
                     destination_city=args.destination_city, date=args.date, time=args.time, limit=args.limit)
    if args.command in ("plan", "search"):
        from .workflow import plan
        if args.command == "plan":
            return batch(status="plan_only", search_plan=plan(args.query, args.platform, args.city, args.limit))
        return live_search(args)
    if args.command in ("fetch", "extract"):
        from .extract import extract_page
        if args.command == "extract":
            return extract_page(read_file(args.html_file), args.url, captured_at=args.captured_at,
                                body_limit=args.body_limit, comment_limit=args.comment_limit)
        if args.backend == "auto":
            from . import service
            return service.fetch(args.url, body_limit=args.body_limit, comment_limit=args.comment_limit, refresh=args.refresh)
        from .api import fetch
        return fetch(args.url, backend=args.backend, headful=args.headful,
                     body_limit=args.body_limit, comment_limit=args.comment_limit)
    if args.command == "ingest":
        from .workflow import ingest
        return ingest(json.loads(read_file(args.input)))
    if args.command == "transcript":
        from .captions import transcript_result
        return transcript_result(args.url, read_file(args.input).decode("utf-8-sig"), args.language)
    if args.command == "login":
        from .browser import login
        return login(args.platform)
    raise SearchError("unsupported", "未知命令。")


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        result = run(args)
    except SearchError as error:
        result = batch(status=error.code, errors=[{"code": error.code, "message": error.message}])
    except ModuleNotFoundError:
        result = batch(status="dependency_missing", errors=[{"code": "dependency_missing", "message": "缺少依赖；执行 python -m pip install -r requirements.txt。"}])
    except (OSError, ValueError, RecursionError, UnicodeError):
        result = batch(status="invalid_input", errors=[{"code": "invalid_input", "message": "输入文件、编码或内容格式无效。"}])
    except KeyboardInterrupt:
        result = batch(status="cancelled", message="操作已取消。")
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    status = result["status"]
    if status in ("ok", "partial", "plan_only", "session_saved_unverified"):
        return 0
    if status == "handoff_required":
        return 20
    if status in ("invalid_input", "invalid_url"):
        return 2
    if status == "cancelled":
        return 130
    return 3

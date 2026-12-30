"""Read-only OpenCLI adapters with China Search's existing result schema."""
from __future__ import annotations

import json
import logging
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
from time import monotonic, sleep
from urllib.parse import urlsplit
from uuid import uuid4

from .core import SearchError, batch, clean, count, identity, new_item, now, put, reject_constant, validate_url

FALLBACK_CODES = {"dependency_missing", "opencli_unavailable"}
logger = logging.getLogger(__name__)


def command_prefix() -> list[str] | None:
    if os.name != "nt":
        command = shutil.which("opencli")
        return [command] if command else None
    executable = shutil.which("opencli.exe")
    if executable:
        return [executable]
    # Use Node directly for npm installations so Windows never parses user arguments in cmd.exe.
    shim = shutil.which("opencli.cmd")
    node = shutil.which("node.exe")
    if shim and node:
        entry = Path(shim).parent / "node_modules" / "@jackwener" / "opencli" / "dist" / "src" / "main.js"
        if entry.is_file():
            return [node, str(entry)]
    return None


# The page moved on or the tab was briefly unavailable. Looking again is safe for reads.
TRANSIENT_CODES = {"attach_failed", "tab_gone", "target_navigated", "extension_disconnected", "extension_reconnecting",
                   "daemon_shutting_down", "command_lost", "detached_mid_command"}


def command_error(code, message, exit_code):
    error = classify_error(code, message, exit_code)
    if isinstance(code, str) and re.fullmatch(r"[A-Za-z_]{2,40}", code):
        error.details.setdefault("upstream_code", code)
    return error


def classify_error(code, message, exit_code):
    if code in TRANSIENT_CODES or re.search(r"target navigated|context was destroyed|cannot find context|detached while", message, re.I):
        return SearchError("opencli_transient", "页面正在跳转或标签页短暂不可用。", failure_stage="browser_tab")
    if code == "evaluation_failed":
        return SearchError("parser_changed", "页面读取脚本执行失败，站点结构可能已变化。", failure_stage="parsing")
    # OpenCLI also uses AUTH_REQUIRED for CAPTCHA, and some adapters use COMMAND_EXEC for HTTP failures.
    if code == "SECURITY_BLOCK" or re.search(r"captcha|验证码|安全验证|身份核实|\b412\b|verification page|blocked by verification|risk control|RGV587", message, re.I):
        return SearchError("verification_required", "OpenCLI 遇到平台验证或安全限制，已停止。", failure_stage="platform")
    if re.search(r"\b429\b|rate.limit|访问过于频繁", message, re.I):
        return SearchError("rate_limited", "平台限制访问频率，已停止。", failure_stage="platform")
    if re.search(r"\b403\b|access denied|forbidden", message, re.I):
        return SearchError("permission_denied", "平台拒绝访问，已停止。", failure_stage="platform")
    if code in ("AUTH_REQUIRED", "LOGIN_WALL") or exit_code == 77:
        return SearchError("login_required", "OpenCLI 需要已授权浏览器中的站点登录，已停止。", failure_stage="platform")
    if code == "ARGUMENT":
        return SearchError("invalid_input", "OpenCLI 不接受当前查询参数。", failure_stage="input")
    if code == "SESSION_BUSY":
        return SearchError("busy", "OpenCLI 站点会话正在处理另一项操作。", failure_stage="browser_bridge")
    if code in ("ADAPTER_LOAD", "CONFIG"):
        return SearchError("opencli_configuration_error", "OpenCLI 适配器未加载或配置不完整。", failure_stage="configuration")
    if code == "BROWSER_CONNECT" or exit_code == 69:
        return SearchError("opencli_unavailable", "OpenCLI 未连通浏览器，请检查 Browser Bridge 和选定的 profile。",
                           failure_stage="browser_bridge")
    if code in ("EMPTY_RESULT", "NOT_FOUND") or exit_code == 66:
        return SearchError("no_match", "OpenCLI 未返回可用数据。")
    if code in ("TIMEOUT", "cdp_timeout", "command_result_unknown") or exit_code == 75:
        return SearchError("opencli_timeout", "OpenCLI 读取超时，已停止。", failure_stage="adapter")
    if code == "COMMAND_EXEC" and "search_input_not_available" in message:
        return SearchError("search_input_unavailable", "OpenCLI 未找到站内搜索框。")
    if code == "COMMAND_EXEC" and re.search(r"车站不存在|未找到(?:该)?车站|unknown (?:train )?station", message, re.I):
        return SearchError("no_match", "上游未识别指定车站。", reason_code="station_not_found", failure_stage="platform")
    if code == "COMMAND_EXEC" and "Ctrip train page did not render train cards" in message:
        return SearchError("results_unverified", "携程未显示列车卡片。请核对站名和日期，当前无法确认是否有车。",
                           reason_code="train_cards_not_rendered", failure_stage="adapter")
    if code == "SELECTOR" or re.search(r"malformed rows|parser did not find|required flight anchors", message, re.I):
        return SearchError("parser_changed", "OpenCLI 未能解析站点结果。", failure_stage="parsing")
    if re.search(r"\b(?:ECONNRESET|ETIMEDOUT|EAI_AGAIN|ERR_CONNECTION_RESET)\b", message, re.I):
        return SearchError("opencli_transient", "OpenCLI 遇到短暂连接故障。", failure_stage="network")
    return SearchError("opencli_error", "OpenCLI 命令失败，未提供可识别的原因。", failure_stage="adapter")


CONNECT_TIMEOUT_S = 6
browser_profile = None  # Set by bridge.ensure_ready. None lets OpenCLI decide.


def child_environment(timeout):
    """Let OpenCLI give up on its own first, so a closed browser is named and not just timed out."""
    environment = dict(os.environ)
    environment["OPENCLI_BROWSER_CONNECT_TIMEOUT"] = str(max(1, min(CONNECT_TIMEOUT_S, int(timeout) - 1)))
    if browser_profile:
        environment["OPENCLI_PROFILE"] = browser_profile
    return environment


def stop_and_reap(process):
    """Kill one child. A grandchild holding the pipe must not block this forever."""
    if process.poll() is None:
        process.kill()
    try:
        process.communicate(timeout=3)
    except (subprocess.TimeoutExpired, ValueError, OSError):
        pass
    return process.poll() is not None


def diagnostic_process(command, timeout, diagnostic):
    """Capture one direct CLI process and reap it before returning or retrying."""
    process = None
    started = monotonic()
    try:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   env=child_environment(timeout), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        diagnostic["pid"] = process.pid
        try:
            output, _ = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            raise SearchError("opencli_timeout", "OpenCLI 读取超时，已停止。", failure_stage="subprocess",
                              process_reaped=stop_and_reap(process)) from None
        return subprocess.CompletedProcess(command, process.returncode, stdout=output)
    finally:
        if process and process.poll() is None:
            stop_and_reap(process)
        diagnostic.update(elapsed_ms=round((monotonic() - started) * 1000), timeout_s=round(timeout, 1),
                          exit_code=process.returncode if process else None,
                          process_reaped=process is not None and process.returncode is not None)


def spawn_quietly(command, timeout):
    """Run a maintenance command whose output does not matter. Return whether it succeeded."""
    try:
        return subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def run_command(prefix, args, *, timeout=35, diagnostic=None):
    try:
        process = diagnostic_process([*prefix, *args], timeout, diagnostic if diagnostic is not None else {})
    except OSError:
        raise SearchError("opencli_unavailable", "无法启动 OpenCLI。", failure_stage="subprocess") from None
    if len(process.stdout) > 2_000_000:
        raise SearchError("response_too_large", "OpenCLI 结果超过 2 MB 上限。")
    try:
        payload = json.loads(process.stdout, parse_constant=reject_constant)
    except (ValueError, UnicodeError, RecursionError):
        payload = None
    if isinstance(payload, dict):
        if payload.get("ok") is True and process.returncode == 0 and "data" in payload:
            return payload["data"]
        error = payload.get("error")
        if isinstance(error, dict):
            detail = " ".join(clean(error.get(key)) or "" for key in ("message", "cause"))
            raise command_error(error.get("code"), detail, process.returncode)
    if process.returncode == 0:
        raise SearchError("parser_changed", "OpenCLI 返回的 JSON 结构无法识别。", failure_stage="parsing")
    raise command_error(None, "", process.returncode)


def read_adapter(prefix, args, *, timeout=30, retry_timeout=30, budget=45, diagnostic=None):
    """Run one read-only adapter command. Retry a short connection fault or timeout once."""
    record = diagnostic if diagnostic is not None else {}
    record.setdefault("request_id", uuid4().hex[:16])
    record["stages"] = []
    started = monotonic()
    for attempt in (1, 2):
        record["attempts"] = attempt
        stage = {"phase": "adapter", "attempt": attempt}
        record["stages"].append(stage)
        left = budget - (monotonic() - started)
        try:
            data = run_command(prefix, args, timeout=min(timeout if attempt == 1 else retry_timeout, left), diagnostic=stage)
            stage["status"] = "ok"
            record["elapsed_ms"] = round((monotonic() - started) * 1000)
            return data
        except SearchError as error:
            stage["status"] = error.code
            elapsed = monotonic() - started
            record["elapsed_ms"] = round(elapsed * 1000)
            logger.warning("%s.%s id=%s attempt=%d code=%s elapsed_ms=%d", args[0], args[1], record["request_id"], attempt,
                           error.code, record["elapsed_ms"])
            if attempt == 2 or error.code not in ("opencli_transient", "opencli_timeout") or budget - elapsed < 12:
                error.details.update(diagnostic_id=record["request_id"], attempts=attempt, elapsed_ms=record["elapsed_ms"])
                raise
            record["recovered_from"] = {"code": error.code}
            sleep(0.5)
    raise AssertionError("unreachable")


def run_adapter(prefix, site, command, argument, *options, diagnostic=None):
    # These commands normally end within 8 s. A hung one is better started again than waited for.
    return read_adapter(prefix, [site, command, "--site-session", "ephemeral", "--trace", "off",
                                 "-f", "json", *options, "--", argument], timeout=16, diagnostic=diagnostic)


def adapter_rows(site, command, *arguments, options=(), timeout=30, diagnostic=None):
    prefix = command_prefix()
    if not prefix:
        raise SearchError("dependency_missing", "本机未找到 OpenCLI。请先安装 @jackwener/opencli。")
    # Ctrip destination suggestions use a public HTTP adapter with no browser flags.
    session_options = () if (site, command) == ("ctrip", "search") else ("--site-session", "ephemeral")
    data = read_adapter(prefix, [site, command, *session_options, "--trace", "off", "-f", "json", *options, "--", *arguments],
                        timeout=timeout, diagnostic=diagnostic)
    if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
        raise SearchError("parser_changed", "OpenCLI 返回了无法识别的结果结构。", failure_stage="parsing")
    return data


def detail_route(url):
    url, platform = validate_url(url)
    part = urlsplit(url)
    resource, _ = identity(url, platform)
    if platform == "bilibili" and part.hostname in ("bilibili.com", "www.bilibili.com", "m.bilibili.com"):
        if resource and re.fullmatch(r"/video/BV[A-Za-z0-9]{10}/?", part.path):
            return url, platform, resource
    if platform == "dianping" and part.hostname in ("dianping.com", "www.dianping.com", "m.dianping.com"):
        if resource and re.fullmatch(r"/shop/[A-Za-z0-9]+/?", part.path):
            return url, platform, resource
    if part.hostname == "you.ctrip.com" and re.fullmatch(r"/travels/[\w-]+/\d+\.html", part.path, re.ASCII):
        return url, platform, resource
    return None


def detail_fields(data):
    if not isinstance(data, list) or any(not isinstance(row, dict) or not isinstance(row.get("field"), str)
                                         for row in data):
        raise SearchError("opencli_error", "OpenCLI 详情字段格式已变化。")
    return {row["field"]: row.get("value") for row in data}


def shop_facts(fields):
    facts = {}
    for key, raw in (("address", fields.get("address")), ("servesCuisine", fields.get("cuisine")),
                     ("district", fields.get("district")), ("openingHours", fields.get("hours"))):
        value = clean(raw)
        if value:
            facts[key] = value
    rating = fields.get("rating")
    if type(rating) in (int, float) and 0 < rating <= 5:
        reviews = count(fields.get("reviews"))
        if reviews:
            # OpenCLI returns a normalized number and does not preserve the site's display precision.
            reviews["approximate"] = None
        facts["rating"] = {"raw": str(rating), "scale_raw": "5", "review_count": reviews}
    price = fields.get("price")
    if type(price) in (int, float) and 0 <= price < math.inf:
        facts["price_per_person"] = {"value": price, "currency": "CNY"}
    return facts


def dianping_detail(prefix, item, resource, diagnostic=None):
    fields = detail_fields(run_adapter(prefix, "dianping", "shop", resource, diagnostic=diagnostic))
    record_dianping_detail(item, fields, resource, "dianping.shop")


def record_dianping_detail(item, fields, resource, location):
    if fields.get("shop_id") != resource or not clean(fields.get("name")):
        raise SearchError("parser_changed", "OpenCLI 未返回该分店的有效商家详情。")
    if fields.get("url"):
        try:
            final_url, _ = validate_url(fields["url"], "dianping")
        except SearchError:
            raise SearchError("permission_denied", "大众点评详情返回了非预期地址。") from None
        if identity(final_url, "dianping")[0] != resource:
            raise SearchError("permission_denied", "大众点评详情跳转到了其他资源。")
    put(item, "title", clean(fields["name"]), location + ".name")
    put(item, "facts", shop_facts(fields), location)
    item["limitations"].append("若有评价数，其来源为详情页统计。未读取逐条评价。")


DIANPING_OPEN_TAB = r"""((shopId) => {
  const host = location.hostname;
  if (host === 'verify.meituan.com') return {gate: 'verification_required'};
  if (host === 'account.dianping.com' || host === 'login.dianping.com') return {gate: 'login_required'};
  const allowed = ['https://www.dianping.com', 'https://m.dianping.com', 'https://dianping.com'];
  const path = '/shop/' + shopId;
  if (!allowed.includes(location.origin) || (location.pathname !== path && location.pathname !== path + '/'))
    return {gate: 'open_tab_mismatch'};

  const read = (root, selector, limit = 300) => {
    for (const el of root.querySelectorAll(selector)) {
      if (!el.getClientRects().length || !el.checkVisibility({visibilityProperty: true, opacityProperty: true}))
        continue;
      const text = (el.innerText || '').trim().replace(/\s+/g, ' ').slice(0, limit);
      if (text) return text;
    }
    return '';
  };
  const dialog = read(document, 'dialog[open], [role="dialog"]');
  const heading = document.title.trim();
  if (/安全验证|人机验证|身份核实|captcha/i.test(heading + ' ' + dialog))
    return {gate: 'verification_required'};
  if (/请(?:先)?登录后(?:查看|继续|访问)|扫码登录后继续/.test(dialog))
    return {gate: 'login_required'};
  if (/Access Denied|Forbidden|访问受限|拒绝访问/i.test(heading + ' ' + dialog))
    return {gate: 'permission_denied'};

  const head = document.querySelector('.shop-head, #basic-info');
  if (!head || !head.checkVisibility({visibilityProperty: true, opacityProperty: true}))
    return {gate: 'open_tab_not_ready'};
  const name = read(head, '.shop-name, h1, h2');
  if (!name) return {gate: 'open_tab_not_ready'};
  const rating = read(head, '.star-score').match(/^(\d(?:\.\d+)?)分?$/);
  const reviews = read(head, '.reviews, .review-num, .reviewCount, .reviewCountSentence')
    .match(/^([\d,]+(?:\.\d+)?\s*万?)\s*(?:条(?:评价|点评|评论)?|人评价)?$/);
  const price = read(head, '.price, .avg-price, #avgPriceTitle, .shop-price')
    .match(/(?:人均\s*[:：]?\s*)?[¥￥]\s*(\d+(?:\.\d+)?)/);
  return {shop_id: shopId, url: location.origin + location.pathname, name,
          address: read(head, '#address, .shop-address, .desc-info'),
          rating: rating ? Number(rating[1]) : null,
          review_count_raw: reviews?.[1] || null, price: price ? Number(price[1]) : null,
          hours: read(head, '.open-hours, .shop-hours, [itemprop="openingHours"]')};
})"""

OPEN_DIANPING_GATES = {
    "open_tab_mismatch": "请在已连接的 Edge 中选中与所给链接相同的商家详情页。",
    "open_tab_not_ready": "当前页尚未显示可识别的商家详情，请确认已显示店名后再调用。",
    "verification_required": "当前页仍在等待站点人工验证。",
    "login_required": "当前页仍要求在 Edge 登录。",
    "permission_denied": "当前页明确拒绝访问。",
}


def check_bound_dianping_tab(binding, resource):
    url = binding.get("url") if isinstance(binding, dict) else None
    try:
        host = urlsplit(url).hostname if isinstance(url, str) else None
    except ValueError:
        host = None
    if host == "verify.meituan.com":
        gate = "verification_required"
    elif host in ("account.dianping.com", "login.dianping.com"):
        gate = "login_required"
    else:
        try:
            matched = detail_route(url)
        except SearchError:
            matched = None
        if matched and matched[1:] == ("dianping", resource):
            return
        gate = "open_tab_mismatch"
    raise SearchError(gate, OPEN_DIANPING_GATES[gate], failure_stage="open_tab")


def fetch_open_dianping_tab(url):
    route = detail_route(url)
    if not route or route[1] != "dianping":
        raise SearchError("invalid_url", "读取已打开页面需要指定大众点评商家原链接。")
    prefix = command_prefix()
    if not prefix:
        raise SearchError("dependency_missing", "本机未找到 OpenCLI。")
    url, _, resource = route
    session = ["browser", "--session", "china-search-dianping-tab-" + uuid4().hex]
    try:
        binding = run_command(prefix, [*session, "bind"], timeout=12)
        check_bound_dianping_tab(binding, resource)
        fields = run_command(prefix, [*session, "eval", f"{DIANPING_OPEN_TAB}({json.dumps(resource)})"], timeout=12)
    finally:
        try:
            run_command(prefix, [*session, "unbind"], timeout=5)
        except SearchError:
            pass
    if not isinstance(fields, dict):
        raise SearchError("parser_changed", "浏览器未返回可识别的商家详情。")
    gate = fields.get("gate")
    if isinstance(gate, str) and gate in OPEN_DIANPING_GATES:
        raise SearchError(gate, OPEN_DIANPING_GATES[gate], failure_stage="open_tab")
    if not fields.get("url"):
        raise SearchError("parser_changed", "当前页面未返回可核对的商家链接。")
    item = new_item(url, "opencli_open_tab")
    item["origin_observed_at"] = now()
    record_dianping_detail(item, fields, resource, "dianping.open_tab.visible_shop")
    if "rating" in item["facts"]:
        item["facts"]["rating"]["review_count"] = count(fields.get("review_count_raw"))
    item["source_scope"] = "visible_shop_detail"
    return batch([item], "partial", request={"requested_url": url, "backend": "opencli_open_tab"})


CTRIP_ARTICLE = r"""() => {
  const url = location.origin + location.pathname;
  const visible = (document.body?.innerText || '').trim();
  const title = (document.querySelector('h1')?.innerText || document.title).trim();
  if (/captcha|安全验证|人机验证|身份核实/i.test(title) ||
      (visible.length < 1800 && /请完成(?:安全|滑块|人机)?验证/.test(visible)))
    return {gate: 'verification_required'};
  if (visible.length < 1800 && /访问过于频繁/.test(visible)) return {gate: 'rate_limited'};
  if (/login|passport/.test(location.hostname) ||
      (visible.length < 1800 && /请(?:先)?登录后(?:查看|继续|访问)|扫码登录后继续/.test(visible)))
    return {gate: 'login_required'};
  if (visible.length < 1800 && /访问受限|Access Denied|Forbidden|ERR_ACCESS_DENIED/i.test(visible))
    return {gate: 'permission_denied'};
  if (location.origin !== 'https://you.ctrip.com' ||
      !/^\/travels\/[\w-]+\/\d+\.html$/.test(location.pathname))
    return {gate: 'permission_denied'};
  const article = document.querySelector('.travel-content-wrapper, #ctd_content, .ctd_content, .gs-detail-content');
  const body = (article?.innerText || '').trim();
  return {ready: !!title && body.length > 0 && document.readyState !== 'loading', url, title, body: body.slice(0, 50001)};
}"""


def ctrip_detail(item, body_limit, diagnostic=None):
    from . import pages
    url = item["canonical_url"]
    page = pages.read_page(url, CTRIP_ARTICLE, operation="ctrip.travel", diagnostic=diagnostic)
    if page.get("url") != url:
        raise SearchError("permission_denied", "携程游记跳转到了其他地址。")
    title, body = clean(page.get("title")), clean(page.get("body"))
    if not title or not body:
        raise SearchError("parser_changed", "OpenCLI 未找到携程游记正文，标题不能替代正文。")
    put(item, "title", title, "ctrip.travel.h1")
    put(item, "body_text", body[:body_limit], "ctrip.travel.visible_article")
    item["body_scope"] = "article_excerpt" if len(body) > body_limit else "visible_article"


def fetch_detail(route, *, body_limit, diagnostic=None):
    prefix = command_prefix()
    if not prefix:
        raise SearchError("dependency_missing", "找不到 OpenCLI，可安装 @jackwener/opencli 并启用 Browser Bridge。")
    url, platform, resource = route
    if platform == "bilibili":
        from . import bilibili
        return bilibili.fetch(url, body_limit, diagnostic)
    item = new_item(url, "opencli")
    item["origin_observed_at"] = now()
    if platform == "dianping":
        dianping_detail(prefix, item, resource, diagnostic)
    else:
        ctrip_detail(item, body_limit, diagnostic)
    return batch([item], "partial", request={"requested_url": url, "backend": "opencli"})


def search_dianping(search_plan, city, limit, diagnostic=None, prefs=None):
    from . import ratings
    from .ranking import Preferences
    prefix = command_prefix()
    if not prefix:
        raise SearchError("dependency_missing", "找不到 OpenCLI，可安装 @jackwener/opencli 并启用 Browser Bridge。")
    try:
        data = run_adapter(prefix, "dianping", "search", search_plan["query"],
                           "--city", str(city), "--limit", str(max(limit, 15)), diagnostic=diagnostic)
    except SearchError as error:
        if error.code != "no_match":
            raise
        return batch(status="no_match", provider="opencli", search_plan=search_plan)
    if not isinstance(data, list):
        raise SearchError("parser_changed", "OpenCLI 大众点评搜索结果格式已变化。")
    items = []
    for row in data:
        if not isinstance(row, dict):
            continue
        resource = row.get("shop_id")
        title = clean(row.get("name"))
        if not isinstance(resource, str) or not re.fullmatch(r"[A-Za-z0-9]+", resource) or not title:
            continue
        item = new_item("https://www.dianping.com/shop/" + resource, "opencli")
        item["origin_observed_at"] = now()
        put(item, "title", title, "dianping.search.name")
        put(item, "facts", shop_facts(row), "dianping.search.card")
        item["source_scope"] = "card_only"
        item["limitations"].append("字段来自站内搜索卡片，分店地址、菜系和评价仍需在详情核实。")
        items.append(item)
    if data and not items:
        raise SearchError("parser_changed", "OpenCLI 搜索结果未含有效商家 ID 和店名。")
    items, ranking = ratings.order(items, search_plan["query"], limit, prefs or Preferences(), usual=8.0, floor=0.6)
    return batch(items, "partial" if items else "no_match", provider="opencli", search_plan=search_plan, ranking=ranking)

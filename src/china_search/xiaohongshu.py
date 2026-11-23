"""Read visible search cards with bounded stages and isolated browser leases."""
from __future__ import annotations

import hashlib
import logging
from time import monotonic
from urllib.parse import quote
from uuid import uuid4

from . import opencli
from .core import SearchError

logger = logging.getLogger(__name__)

# Only publicly visible card fields leave the page. Signed links are retained
# by the MCP layer locally, then stripped from the returned result.
CARDS_JS = r"""(() => {
  const body = (document.body?.innerText || '').trim();
  const host = location.hostname;
  if (host !== 'www.xiaohongshu.com') return {gate: 'permission_denied'};
  if (/captcha|安全验证|人机验证|身份核实/i.test(document.title) ||
      location.pathname.startsWith('/website-login/captcha') ||
      /请完成.{0,8}验证|访问过于频繁|请求太频繁|访问频次异常|安全限制|Requests too frequent|Scan with logged-in/i.test(body.slice(0, 1600)))
    return {gate: 'verification_required'};
  if (/\/login/.test(location.pathname) ||
      (body.length < 1800 && /请(?:先)?登录后(?:继续|查看|搜索)|扫码登录后继续|登录后查看搜索结果/.test(body)))
    return {gate: 'login_required'};
  if (/Access Denied|Forbidden|ERR_ACCESS_DENIED/i.test(document.title))
    return {gate: 'permission_denied'};
  if (location.pathname !== '/search_result_ai' && location.pathname !== '/search_result')
    return {gate: 'permission_denied'};
  const rows = [];
  const seen = new Set();
  for (const a of document.querySelectorAll('a[href^="/search_result/"], a[href^="/explore/"]')) {
    const card = a.closest('section');
    if (!card || card.classList.contains('query-note-item') || !a.getClientRects().length) continue;
    const title = (card.querySelector('.title, .note-title, a.title')?.innerText || a.innerText || '').trim();
    if (!title || seen.has(a.href)) continue;
    seen.add(a.href);
    rows.push({title: title.slice(0, 300), url: a.href,
               author: card.querySelector('.author .name, .author-name')?.innerText?.trim(),
               published_at: card.querySelector('.time, .publish-time')?.innerText?.trim()});
    if (rows.length >= 16) break;
  }
  return {rows, noMatch: /没有找到相关|暂无相关笔记|未找到相关/.test(body),
          page_kind: location.pathname.slice(1), ready_state: document.readyState};
})()"""


def validate_page(page):
    if not isinstance(page, dict):
        raise SearchError("parser_changed", "小红书页面未返回可识别的卡片结构。")
    gate = page.get("gate")
    if gate in ("verification_required", "login_required", "permission_denied"):
        raise SearchError(gate, "小红书页面要求登录、验证或拒绝读取，已停止。", failure_stage="platform")
    if not isinstance(page.get("rows"), list) or any(not isinstance(row, dict) for row in page["rows"]):
        raise SearchError("parser_changed", "小红书搜索页面未返回卡片数组。")
    return page


class PageAttempt:
    def __init__(self, prefix, request, index, deadline):
        self.prefix = prefix
        self.request = request
        self.index = index
        self.deadline = deadline
        self.session = ["browser", "--session", "china-search-xhs-" + uuid4().hex, "--window", "background"]
        self.cleanup_ok = False
        self.page_state = {}

    def command(self, phase, args, timeout):
        diagnostic = {"phase": phase, "attempt": self.index}
        self.request["stages"].append(diagnostic)
        try:
            if phase != "cleanup":
                available = self.deadline - monotonic() - 5
                if available <= 0:
                    raise SearchError("opencli_timeout", "小红书搜索已用完本次等待预算。", reason_code="request_budget_exhausted")
                timeout = min(timeout, available)
            value = opencli.run_command(self.prefix, [*self.session, *args], timeout=timeout, diagnostic=diagnostic)
            diagnostic["status"] = "ok"
            return value
        except SearchError as error:
            diagnostic["status"] = error.code
            error.details.update(failure_stage="browser_command", command_stage=phase,
                                 stage_evidence="wrapper_command", diagnostic_id=self.request["request_id"])
            if error.code == "opencli_timeout":
                error.details["timeout_stage"] = phase
            logger.warning("xhs.search id=%s query_hash=%s attempt=%d phase=%s code=%s elapsed_ms=%s",
                           self.request["request_id"], self.request["query_hash"], self.index, phase, error.code,
                           diagnostic.get("elapsed_ms"))
            raise

    def read(self, query, limit):
        url = "https://www.xiaohongshu.com/search_result_ai?keyword=" + quote(quote(query, safe=""), safe="")
        self.command("navigation", ["open", url], 12)
        first = self.command("extract", ["eval", CARDS_JS], 4)
        page = validate_page(first)
        if not page["rows"] and not page.get("noMatch"):
            # The observer rechecks gates while waiting for a usable title.
            # A selector for a link alone can resolve before its title appears.
            wait_script = """(() => new Promise(resolve => {
              const inspect = () => """ + CARDS_JS + """;
              const done = page => page.gate || page.noMatch || page.rows.length > 0;
              const first = inspect();
              if (done(first)) return resolve(first);
              let timer;
              const finish = page => { observer.disconnect(); clearTimeout(timer); resolve(page); };
              const observer = new MutationObserver(() => {
                const page = inspect();
                if (done(page)) finish(page);
              });
              observer.observe(document, {childList:true, subtree:true, characterData:true, attributes:true});
              timer = setTimeout(() => finish(inspect()), 6000);
            }))()"""
            page = validate_page(self.command("results_wait", ["eval", wait_script], 8))
        self.page_state = {key: page.get(key) for key in ("page_kind", "ready_state")}
        self.page_state["row_count"] = len(page["rows"])
        if not page["rows"] and not page.get("noMatch"):
            self.request["stages"][-1]["result_status"] = "no_readable_cards"
            raise SearchError("opencli_timeout", "小红书页面在限定时间内未出现可读搜索卡片。",
                              timeout_stage="results_wait", failure_stage="page_readiness",
                              stage_evidence="visible_cards")
        return page["rows"][:limit]

    def cleanup(self):
        try:
            released = self.command("cleanup", ["close"], 5)
            self.cleanup_ok = released == "Browser session tab lease released"
        except SearchError:
            self.cleanup_ok = False


def search_page(query, limit=8, diagnostic=None):
    prefix = opencli.command_prefix()
    if not prefix:
        raise SearchError("dependency_missing", "本机未找到 OpenCLI。")
    started = monotonic()
    record = diagnostic if diagnostic is not None else {}
    record.update(request_id=uuid4().hex[:16], query_hash=hashlib.sha256(query.encode()).hexdigest()[:16],
                  strategy="direct_search_page", stages=[], attempts=0, total_budget_s=40)
    deadline = started + record["total_budget_s"]
    for index in (1, 2):
        attempt = PageAttempt(prefix, record, index, deadline)
        record["attempts"] = index
        error = None
        try:
            rows = attempt.read(query, limit)
        except SearchError as failure:
            error = failure
        finally:
            attempt.cleanup()
        record.update(cleanup_succeeded=attempt.cleanup_ok, page_state=attempt.page_state,
                      elapsed_ms=round((monotonic() - started) * 1000))
        if not error:
            if not attempt.cleanup_ok:
                record["cleanup_warning"] = "browser_lease_cleanup_unconfirmed"
            return rows
        error.details.update(diagnostic_id=record["request_id"], diagnostics=record)
        if (error.code not in ("opencli_timeout", "opencli_transient") or index == 2
                or not attempt.cleanup_ok or deadline - monotonic() <= 6):
            raise error
        record["recovered_from"] = {"code": error.code, "timeout_stage": error.details.get("timeout_stage")}
    raise AssertionError("unreachable")

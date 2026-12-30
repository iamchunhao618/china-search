"""One bounded, isolated browser tab: navigate, wait for readable content, release.

`opencli browser open` waits for the tab's load event for up to 15 s and then sleeps for
about 3 s more. Heavy sites often show their cards long before that. Navigation here is
started from inside the tab, and the reader polls until the content itself is readable.
"""
from __future__ import annotations

import hashlib
import json
import logging
from time import monotonic, sleep
from uuid import uuid4

from . import opencli
from .core import SearchError

logger = logging.getLogger(__name__)

RELEASED = "Browser session tab lease released"
GATES = {
    "verification_required": "站点要求人工验证，已停止读取。",
    "login_required": "站点要求登录，已停止读取。",
    "permission_denied": "站点拒绝访问或跳转到了其他页面，已停止读取。",
    "rate_limited": "站点提示访问过于频繁，已停止读取。",
    "no_match": "站点显示该内容不存在或已不可见。",
    "network_unavailable": "浏览器无法打开该站点。",
}
RETRYABLE = ("opencli_timeout", "opencli_transient", "network_unavailable")
CLEANUP_RESERVE_S = 4

# Runs in the page. `read` returns {gate}, {ready: true, ...} or {ready: false, ...}.
WAIT_JS = r"""(async (read, budget) => {
  const started = Date.now();
  let page;
  for (;;) {
    if (location.href === 'about:blank') page = {ready: false, waiting: 'navigation'};
    else if (location.protocol === 'chrome-error:') page = {gate: 'network_unavailable'};
    else {
      try { page = document.body ? await read() : {ready: false, waiting: 'document'}; }
      catch (error) { page = {ready: false, waiting: 'reader', reader_error: String(error?.message || error).slice(0, 120)}; }
    }
    page.ready_state = document.readyState;
    if (page.gate || page.ready || Date.now() - started >= budget) return page;
    // Do not hold a call open on the blank page: committing the navigation would cancel it.
    if (page.waiting === 'navigation' && Date.now() - started >= 400) return page;
    await new Promise(resolve => setTimeout(resolve, 150));
  }
})"""


def wait_script(reader, seconds):
    # OpenCLI rewrites input that does not look like a finished `(...)()` call.
    return ("(() => { const read = " + reader.strip() + ";\nreturn " + WAIT_JS
            + "(read, " + str(int(max(seconds, 0.2) * 1000)) + "); })()")


class PageTab:
    """A tab leased for one attempt. Always closed, and the release is verified."""

    def __init__(self, record, attempt, deadline):
        self.prefix = opencli.command_prefix()
        if not self.prefix:
            raise SearchError("dependency_missing", "本机未找到 OpenCLI。请先安装 @jackwener/opencli。",
                              next_action="install_opencli")
        self.record, self.attempt, self.deadline = record, attempt, deadline
        self.args = ["browser", "--session", "china-search-" + uuid4().hex, "--window", "background"]
        self.released = False

    def remaining(self):
        return self.deadline - monotonic() - CLEANUP_RESERVE_S

    def command(self, phase, args, timeout):
        stage = {"phase": phase, "attempt": self.attempt}
        self.record["stages"].append(stage)
        if phase != "cleanup":
            if self.remaining() <= 0.5:
                stage["status"] = "opencli_timeout"
                raise SearchError("opencli_timeout", "本次读取已用完等待预算。", timeout_stage=phase,
                                  reason_code="request_budget_exhausted")
            timeout = min(timeout, self.remaining())
        try:
            value = opencli.run_command(self.prefix, [*self.args, *args], timeout=timeout, diagnostic=stage)
            stage["status"] = "ok"
            return value
        except SearchError as error:
            stage["status"] = error.code
            error.details.setdefault("command_stage", phase)
            if error.code == "opencli_timeout":
                error.details.setdefault("timeout_stage", phase)
            raise

    def navigate(self, url):
        # The delay lets this call return before the document it runs in goes away.
        script = "(() => { setTimeout(() => location.replace(" + json.dumps(url) + "), 0); return 'navigating'; })()"
        self.command("navigation", ["eval", script], 10)

    def read(self, reader, seconds, *, phase="read", grace=4):
        """Poll `reader` until it reports a gate or ready content. Return its last value."""
        until = min(monotonic() + seconds, monotonic() + max(self.remaining(), 0))
        page, interrupted = None, 0
        while True:
            left = until - monotonic()
            if left <= 0.3:
                break
            window = min(left, 6)
            try:
                page = self.command(phase, ["eval", wait_script(reader, window - 1.2)], window + grace)
            except SearchError as error:
                # A redirect replaces the document mid-call. Look again within the same budget.
                if error.code != "opencli_transient" or interrupted >= 3:
                    raise
                interrupted += 1
                sleep(0.3)
                continue
            if not isinstance(page, dict):
                raise SearchError("parser_changed", "页面没有返回可识别的内容结构。", failure_stage="parsing")
            if page.get("gate"):
                gate = page["gate"] if page["gate"] in GATES else "permission_denied"
                raise SearchError(gate, GATES[gate], failure_stage="platform")
            if page.get("ready"):
                return page
        page = page or {}
        if page.get("waiting") == "navigation" or not page:
            raise SearchError("opencli_timeout", "页面在限定时间内没有打开。", timeout_stage="navigation",
                              failure_stage="page_navigation")
        if page.get("waiting") == "reader":
            raise SearchError("parser_changed", "页面已打开，但读取脚本不适用于当前页面结构。", failure_stage="parsing",
                              reader_error=page.get("reader_error"))
        raise SearchError("opencli_timeout", "页面已打开，但限定时间内没有出现可读内容。", timeout_stage="content",
                          failure_stage="page_readiness", page_state={key: page.get(key) for key in
                                                                      ("ready_state", "waiting", "page_kind")})

    def close(self):
        try:
            self.released = self.command("cleanup", ["close"], 5) == RELEASED
        except SearchError:
            self.released = False


def new_record(operation, budget, subject=None):
    record = {"request_id": uuid4().hex[:16], "operation": operation, "stages": [], "attempts": 0,
              "total_budget_s": budget}
    if subject:
        record["query_hash"] = hashlib.sha256(subject.encode()).hexdigest()[:16]
    return record


def continue_reading(tab, page, follow, record):
    """Read more in the same tab. What was already read is kept whatever happens here."""
    if tab.remaining() < 5:
        record["follow_up"] = "skipped_no_time"
        return
    try:
        page["followed"] = follow(tab, page)
        record["follow_up"] = "ok"
    except SearchError as error:
        page["follow_error"] = record["follow_up"] = error.code


def read_page(urls, reader, *, operation, budget=32, seconds=13, grace=4, diagnostic=None, subject=None, follow=None):
    """Read one page. A second URL, when given, is used for the single retry.

    `follow(tab, page)` may read more in the same tab. Its result is stored as `followed`,
    or its error code as `follow_error`.

    Gates stop at once. Only a timeout or a short connection fault is retried, and only
    after the first tab is confirmed closed. `grace` covers readers that also fetch data.
    """
    record = diagnostic if diagnostic is not None else {}
    for key, value in new_record(operation, budget, subject).items():
        record.setdefault(key, value)
    urls = [urls] if isinstance(urls, str) else list(urls)
    started = monotonic()
    try:
        deadline = monotonic() + budget
        for index in (1, 2):
            record["attempts"] = index
            tab = PageTab(record, index, deadline)
            failure = None
            try:
                tab.navigate(urls[min(index, len(urls)) - 1])
                page = tab.read(reader, seconds, grace=grace)
                if follow:
                    continue_reading(tab, page, follow, record)
            except SearchError as error:
                failure = error
            finally:
                tab.close()
            record["cleanup_succeeded"] = tab.released
            if failure is None:
                if not tab.released:
                    record["cleanup_warning"] = "browser_lease_cleanup_unconfirmed"
                return page
            logger.warning("%s id=%s attempt=%d code=%s stage=%s", operation, record["request_id"], index,
                           failure.code, failure.details.get("timeout_stage") or failure.details.get("command_stage"))
            if failure.code not in RETRYABLE or index == 2 or not tab.released or deadline - monotonic() < 10:
                raise failure
            record["recovered_from"] = {"code": failure.code, "timeout_stage": failure.details.get("timeout_stage")}
    except SearchError as error:
        error.details.update(diagnostic_id=record["request_id"], diagnostics=record)
        raise
    finally:
        record["elapsed_ms"] = round((monotonic() - started) * 1000)
    raise AssertionError("unreachable")

"""Serve the local search page on loopback. Standard library only, no account and no cloud.

Any website can send requests to a loopback port, so every call must name this host, and API
calls must also carry a header that a foreign page cannot add without a preflight we refuse.
"""
from __future__ import annotations

from http import HTTPStatus
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import sys
import webbrowser

from . import prices, service, store
from .core import SearchError
from .workflow import choose_platforms

logger = logging.getLogger(__name__)
ASSETS = Path(__file__).with_name("webui")
PAGES = {"/": ("index.html", "text/html"), "/app.css": ("app.css", "text/css"), "/app.js": ("app.js", "text/javascript"),
         "/icon.svg": ("icon.svg", "image/svg+xml")}
MARKER = "X-China-Search"
MAX_BODY = 65536
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
                               "base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
    "Cross-Origin-Resource-Policy": "same-origin",
}


def text(body, name, *, required=True, limit=250):
    value = body.get(name)
    if value is None or value == "":
        if required:
            raise SearchError("invalid_input", f"缺少参数 {name}。")
        return None
    if not isinstance(value, str) or len(value) > limit or not value.strip():
        raise SearchError("invalid_input", f"参数 {name} 无效。")
    return value.strip()


def integer(body, name, default, low, high):
    value = body.get(name, default)
    if type(value) is not int or not low <= value <= high:
        raise SearchError("invalid_input", f"参数 {name} 应为 {low}–{high} 的整数。")
    return value


def handle_status(body):
    return {**service.status(), "sites": service.SITES}


def handle_suggest(body):
    return {"status": "ok", "platforms": choose_platforms(text(body, "query"), "auto")}


def handle_search(body):
    return service.search(text(body, "platform", limit=20), text(body, "query"), city=text(body, "city", required=False, limit=100),
                          limit=integer(body, "limit", 8, 1, 10), latest=body.get("latest") is True, refresh=body.get("refresh") is True)


def handle_fetch(body):
    return service.fetch(text(body, "url", limit=8192), body_limit=20000, comment_limit=10, refresh=body.get("refresh") is True)


def handle_recall(body):
    """Show a kept result as it was, without visiting the site."""
    found = store.load(text(body, "id", limit=64), store.KEEP_S)
    if found is None:
        raise SearchError("no_match", "这条记录已被清除，请重新搜索。")
    return service.cached_answer(found)


def handle_watch(body):
    options = {name: body.get(name) for name in ("query", "url", "watch_id", "city", "min_price", "max_price", "target_price")
               if body.get(name) not in (None, "")}
    options.update({name: body[name] for name in ("required_terms", "excluded_terms") if body.get(name)})
    return service.run(lambda _: prices.safe_store(
        prices.watch, text(body, "action", limit=20), platform=body.get("platform") or "xianyu",
        interval_minutes=integer(body, "interval_minutes", 1440, 60, 10080), **options))


def handle_history(body):
    return service.run(lambda _: prices.safe_store(prices.history, text(body, "watch_id", limit=80),
                                                   limit=integer(body, "limit", 60, 1, 100)))


ACTIONS = {
    "status": handle_status, "suggest": handle_suggest, "search": handle_search, "fetch": handle_fetch, "watch": handle_watch,
    "price-history": handle_history, "wake": lambda body: service.wake(),
    "price-sample": lambda body: service.price_sample(text(body, "watch_id", limit=80)),
    "open-site": lambda body: service.open_site(text(body, "platform", limit=20)), "recall": handle_recall, "recent": lambda body: {"status": "ok", "searches": store.recent()},
    "clear": lambda body: {"status": "ok", "removed": store.clear()},
}


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version = "ChinaSearch", ""
    protocol_version = "HTTP/1.1"
    timeout = 90

    def reply(self, status, content, kind="application/json"):
        data = content if isinstance(content, bytes) else json.dumps(content, ensure_ascii=False).encode()
        self.send_response(status)
        for name, value in HEADERS.items():
            self.send_header(name, value)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def refuse(self, status):
        self.close_connection = True
        self.reply(status, {"status": "refused", "message": HTTPStatus(status).phrase})

    def own_host(self):
        port = self.server.server_address[1]
        return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def do_GET(self):
        if not self.own_host():
            return self.refuse(HTTPStatus.FORBIDDEN)
        page = PAGES.get(self.path.partition("?")[0])
        if page is None:
            return self.refuse(HTTPStatus.NOT_FOUND)
        self.reply(HTTPStatus.OK, (ASSETS / page[0]).read_bytes(), page[1])

    do_HEAD = do_GET

    def do_POST(self):
        origin = self.headers.get("Origin")
        if not self.own_host() or self.headers.get(MARKER) != "1" or origin not in (None, "http://" + self.headers["Host"]):
            return self.refuse(HTTPStatus.FORBIDDEN)
        action = ACTIONS.get(self.path.removeprefix("/api/")) if self.path.startswith("/api/") else None
        if action is None:
            return self.refuse(HTTPStatus.NOT_FOUND)
        size = self.headers.get("Content-Length", "")
        if not size.isdecimal() or int(size) > MAX_BODY:
            return self.refuse(HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        try:
            body = json.loads(self.rfile.read(int(size)) or b"{}")
            if not isinstance(body, dict):
                raise ValueError()
        except (ValueError, RecursionError):
            return self.refuse(HTTPStatus.BAD_REQUEST)
        try:
            result = service.public_result(action(body))
        except SearchError as error:
            result = service.failure(error)
        except Exception:
            logger.exception("local page action failed: %s", self.path)
            result = service.failure(SearchError("internal_error", "本机服务处理这次请求时出错，详情见启动窗口。"))
        self.reply(HTTPStatus.OK, result)

    def log_message(self, format, *args):
        pass  # Requests hold search words. Keep them out of the console.


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # Windows lets a second process share a port under SO_REUSEADDR.
    allow_reuse_address = os.name != "nt"

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            super().handle_error(request, client_address)


def already_running(port):
    connection = HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        connection.request("POST", "/api/status", b"{}", {MARKER: "1"})
        return isinstance(json.load(connection.getresponse()).get("sites"), dict)
    except (OSError, ValueError, AttributeError):
        return False
    finally:
        connection.close()


def bind(port):
    for candidate in range(port, min(port + 10, 65535)):
        try:
            return Server(("127.0.0.1", candidate), Handler)
        except OSError:
            if already_running(candidate):
                return candidate
    raise SearchError("port_unavailable", f"端口 {port}–{port + 9} 都被占用，请用 --port 指定其他端口。")


def serve(port=8766, *, open_page=True):
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s")
    server = bind(port)
    address = f"http://127.0.0.1:{server if isinstance(server, int) else server.server_address[1]}/"
    if open_page:
        webbrowser.open(address)
    if isinstance(server, int):
        return {"status": "ok", "message": "China Search 已在运行。", "address": address}
    print(f"China Search 已启动：{address}\n仅本机可以访问。关闭此窗口或按 Ctrl+C 停止。", file=sys.stderr, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return {"status": "ok", "message": "已停止。"}

from __future__ import annotations

import time
from urllib.parse import urljoin, urlsplit
import httpx

from .core import SearchError, check_public_dns, validate_url

MAX_BYTES = 2_000_000


def http_status(status: int) -> None:
    if status == 429:
        raise SearchError("rate_limited", "目标限制访问频率；已停止，不自动重试。")
    if status in (401, 403):
        raise SearchError("permission_denied", f"目标返回 HTTP {status}；已停止。")
    if status >= 400:
        raise SearchError("http_error", f"目标返回 HTTP {status}。")


class PublicReader:
    """Bounded GETs, manual same-platform redirects, TLS verification, no retries."""
    def __init__(self, *, client=None, resolver=check_public_dns, interval=3.0):
        self.client = client
        self.resolver, self.interval = resolver, interval
        self.last = {}

    def get(self, url: str) -> tuple[bytes, str, int]:
        url, platform = validate_url(url)
        with httpx.Client(timeout=15, follow_redirects=False, verify=True) if self.client is None else _borrow(self.client) as client:
            for hop in range(4):
                url, _ = validate_url(url, platform)
                host = urlsplit(url).hostname
                try:
                    self.resolver(host)
                except SearchError as error:
                    error.details.update(host=host, backend="public_http", redirect_hops=hop)
                    raise
                delay = self.interval - (time.monotonic() - self.last.get(host, 0))
                if delay > 0:
                    time.sleep(delay)
                self.last[host] = time.monotonic()
                try:
                    with client.stream("GET", url, headers={"User-Agent": "ChinaSearch/0.1 (public read-only research)",
                                                          "Accept": "text/html,application/xhtml+xml"}) as response:
                        if response.status_code in (301, 302, 303, 307, 308):
                            location = response.headers.get("location")
                            if not location:
                                raise SearchError("http_error", "重定向缺少目标。")
                            url, _ = validate_url(urljoin(url, location), platform)
                            continue
                        http_status(response.status_code)
                        mime = response.headers.get("content-type", "").split(";")[0].strip().lower()
                        if mime not in ("text/html", "application/xhtml+xml"):
                            raise SearchError("unsupported", "公开页读取只接受 HTML，不下载媒体或任意文件。")
                        chunks, size = [], 0
                        for chunk in response.iter_bytes():
                            size += len(chunk)
                            if size > MAX_BYTES:
                                raise SearchError("response_too_large", "HTML 超过 2 MB 限制。")
                            chunks.append(chunk)
                        return b"".join(chunks), url, response.status_code
                except httpx.RequestError:
                    raise SearchError("network_unavailable", "本机请求失败；未取得页面，不自动重试。") from None
            raise SearchError("http_error", "重定向次数超过限制。")


class _borrow:
    def __init__(self, client):
        self.client = client

    def __enter__(self):
        return self.client

    def __exit__(self, *args):
        return False

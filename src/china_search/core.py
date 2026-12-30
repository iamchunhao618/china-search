from __future__ import annotations

from datetime import datetime, timezone
import ipaddress
import re
import socket
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit

PLATFORMS = ("xiaohongshu", "zhihu", "douban", "tieba", "dianping", "ctrip", "bilibili", "xianyu", "taobao", "jd")
DOMAINS = {
    "xiaohongshu": ("xiaohongshu.com", "xhslink.com", "xhslink.cn"),
    "dianping": ("dianping.com",),
    "ctrip": ("ctrip.com", "trip.com"),
    "bilibili": ("bilibili.com", "b23.tv"),
    "xianyu": ("goofish.com",),
    "taobao": ("taobao.com", "tmall.com"),
    "jd": ("jd.com",),
    "zhihu": ("zhihu.com",),
    "douban": ("douban.com",),
    "tieba": ("tieba.baidu.com",),
}
SECRET_QUERY = {"access_token", "refresh_token", "api_key", "apikey", "password", "cookie", "authorization"}


class SearchError(Exception):
    def __init__(self, code: str, message: str, **details):
        self.code, self.message = code, message
        self.details = details
        super().__init__(message)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def clean(value) -> str | None:
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return None
    return re.sub(r"\s+", " ", str(value)).strip() or None


def reject_constant(value):
    raise ValueError("Non-finite JSON value")


def timestamp(value) -> str | None:
    """Normalize epochs/offset-aware ISO dates; do not invent a timezone."""
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            value = value / 1000 if value > 1e11 else value
            return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec="seconds")
        if isinstance(value, str):
            date = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return date.isoformat() if date.tzinfo else None
    except (ValueError, TypeError, OSError, OverflowError):
        pass
    return None


def validate_url(url: str, expected: str | None = None) -> tuple[str, str]:
    if not isinstance(url, str) or len(url) > 8192 or re.search(r"[\x00-\x20\\]", url):
        raise SearchError("invalid_url", "URL 必须是有效的 HTTPS 平台链接，空格请编码。")
    try:
        part = urlsplit(url)
        host = (part.hostname or "").encode("idna").decode().lower()
        if part.scheme != "https" or part.port not in (None, 443) or part.username or part.password:
            raise ValueError()
        if any(k.lower() in SECRET_QUERY for k, _ in parse_qsl(part.query)):
            raise SearchError("invalid_url", "不要把账户凭据放进 URL。")
    except (ValueError, UnicodeError):
        raise SearchError("invalid_url", "只接受无账户凭据的标准 HTTPS 链接。") from None
    domains = {"amap": ("amap.com",)} if expected == "amap" else DOMAINS
    platform = next((p for p, roots in domains.items()
                     if any(host == d or host.endswith("." + d) for d in roots)), None)
    if platform is None or (expected and expected != platform):
        raise SearchError("invalid_url", "域名不属于支持的平台。")
    return urlunsplit(("https", host, part.path or "/", part.query, "")), platform


def check_public_dns(host: str) -> None:
    try:
        addresses = {r[4][0] for r in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
    except OSError:
        raise SearchError("network_unavailable", "本机 DNS 解析失败；宿主搜索可能仍可用。",
                          reason_code="dns_resolution_failed", failure_stage="dns_validation") from None
    if not addresses:
        raise SearchError("network_unavailable", "本机 DNS 未返回地址。",
                          reason_code="dns_no_addresses", failure_stage="dns_validation")
    blocked = [address for value in addresses if not (address := ipaddress.ip_address(value)).is_global
               or address.is_multicast]
    if blocked:
        benchmark = ipaddress.ip_network("198.18.0.0/15")
        scope = "benchmark_range_present" if any(address in benchmark for address in blocked) else "non_public"
        raise SearchError("permission_denied", "禁止访问解析到私网或保留地址的目标。",
                          reason_code="dns_non_public_address", failure_stage="dns_validation",
                          address_scope=scope)


def identity(url: str, platform: str) -> tuple[str | None, str]:
    part = urlsplit(url)
    if platform in ("xianyu", "taobao"):
        values = parse_qs(part.query).get("id", [])
        resource = values[0] if len(values) == 1 and re.fullmatch(r"[0-9]{1,24}", values[0]) else None
        if resource:
            base = "https://www.goofish.com/item" if platform == "xianyu" else "https://item.taobao.com/item.htm"
            if part.hostname == "detail.tmall.com":
                base = "https://detail.tmall.com/item.htm"
            return resource, base + "?id=" + resource
        return None, url
    patterns = {
        "xiaohongshu": r"/(?:explore|discovery/item|search_result)/([a-fA-F0-9]{24})(?:/|$)",
        "dianping": r"/shop/([A-Za-z0-9]+)(?:/|$)",
        "ctrip": r"/(?:travels/[^/]+/|sight/[^/]+/|hotels/)(\d+)\.html",
        "bilibili": r"/video/(BV[A-Za-z0-9]{10})(?:/|$)",
        "amap": r"/place/([A-Za-z0-9]+)(?:/|$)",
        "zhihu": r"^/(?:p|answer|question/\d+/answer|question)/(\d+)(?:/|$)",
        "douban": r"^/subject/(\d+)(?:/|$)",
        "tieba": r"^/p/(\d+)(?:/|$)",
        "jd": r"^/(?:product/)?(\d{1,24})\.html$",
    }
    match = re.search(patterns[platform], part.path)
    resource = match.group(1) if match else None
    # A BV may have multiple parts; retain p in its identity and canonical URL.
    keep = [(k, v) for k, v in parse_qsl(part.query)
            if (platform == "bilibili" and k == "p") or
            (not resource and not k.lower().startswith("utm_") and k.lower() not in {"spm", "from", "source"})]
    canonical = urlunsplit((part.scheme, part.netloc, part.path.rstrip("/") or "/", urlencode(keep), ""))
    if platform == "xiaohongshu" and resource:
        canonical = "https://www.xiaohongshu.com/explore/" + resource
    if platform == "jd" and resource:
        canonical = "https://item.jd.com/" + resource + ".html"
    if platform == "dianping" and resource:
        canonical = "https://www.dianping.com/shop/" + resource
    if platform == "bilibili" and resource:
        canonical = "https://www.bilibili.com/video/" + resource + "/"
        if keep:
            canonical += "?" + urlencode(keep)
    return resource, canonical


def new_item(url: str, method: str, *, expected=None) -> dict:
    url, platform = validate_url(url, expected)
    resource, canonical = identity(url, platform)
    return {
        "platform": platform, "platform_id": resource, "original_url": url,
        "canonical_url": canonical, "kind": "video" if platform == "bilibili" else "page",
        "title": None, "author": None, "published_at": None, "published_at_raw": None,
        "snippet": None, "description": None, "body_text": None, "body_scope": None,
        "metrics": None, "facts": {}, "reviews": None, "reviews_status": "not_observed",
        "transcript": None, "transcript_status": "not_requested",
        "retrieved_at": now(), "origin_observed_at": None, "retrieval_method": method,
        "field_provenance": {}, "limitations": [],
    }


def put(item: dict, key: str, value, location: str) -> None:
    if value is None or value == "" or value == [] or value == {}:
        return
    item[key] = value
    item["field_provenance"][key] = {
        "url": item["original_url"], "location": location,
        "method": item["retrieval_method"], "observed_at": item["origin_observed_at"],
    }


def count(value) -> dict | None:
    if isinstance(value, bool) or value is None:
        return None
    raw = str(value).strip()
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([万亿wW]?)\s*(\+?)", raw.replace(",", ""))
    if not match:
        return None
    number, unit, plus = match.groups()
    if not unit and not float(number).is_integer():
        return None
    return {"value": int(float(number) * {"万": 10000, "w": 10000, "W": 10000, "亿": 100000000}.get(unit, 1)),
            "raw": raw, "approximate": bool(unit or plus)}


def deduplicate(items: list[dict]) -> list[dict]:
    found = {}
    for item in items:
        # Ctrip resource numbers are not globally unique across hotels/sights/travels.
        # Canonical URLs retain resource kind and Bilibili part number.
        key = (item["platform"], item["canonical_url"])
        if key not in found:
            found[key] = item
        elif bool(item.get("body_text")) > bool(found[key].get("body_text")):
            found[key] = item
    return list(found.values())


def batch(items=None, status="ok", errors=None, **extra) -> dict:
    return {"schema_version": "0.1", "status": status, "retrieved_at": now(),
            "items": deduplicate(items or []), "errors": errors or [], **extra}

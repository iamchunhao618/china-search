"""Bounded product reads using the installed OpenCLI read adapters."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import re
from urllib.parse import urlsplit

from . import opencli
from .core import SearchError, batch, clean, identity, new_item, now, put, validate_url

MARKETS = ("xianyu", "taobao")
PRODUCT_HOSTS = {
    "xianyu": {"www.goofish.com", "goofish.com"},
    "taobao": {"item.taobao.com", "detail.tmall.com"},
}


def product_route(url):
    checked, platform = validate_url(url)
    if platform not in MARKETS:
        raise SearchError("invalid_url", "请提供闲鱼或淘宝商品原链接。")
    part = urlsplit(checked)
    resource, canonical = identity(checked, platform)
    path = "/item" if platform == "xianyu" else "/item.htm"
    if part.hostname not in PRODUCT_HOSTS[platform] or part.path != path or not resource:
        raise SearchError("invalid_url", "请使用带唯一数字 id 的官方商品详情链接。")
    return canonical, platform, resource


def price(raw, scope):
    text = clean(raw)
    match = re.fullmatch(r"(?:[¥￥]\s*)?([0-9]+(?:\.[0-9]{1,2})?)", text or "")
    amount = None
    if match:
        try:
            value = Decimal(match[1])
            if 0 < value <= Decimal("100000000"):
                amount = float(value)
        except InvalidOperation:
            pass
    return {"amount": amount, "currency": "CNY", "raw": text, "basis": scope,
            "sku_verified": False, "shipping_included": None, "checkout_verified": False}


def product_item(row, platform, scope, *, requested_url=None):
    title = clean(row.get("title"))
    resource = clean(row.get("item_id"))
    if not title or not resource or not re.fullmatch(r"[0-9]{1,24}", resource):
        raise SearchError("parser_changed", "商品结果缺少有效的商品 ID 或标题。")
    base = "https://www.goofish.com/item" if platform == "xianyu" else "https://item.taobao.com/item.htm"
    url = row.get("url") or row.get("item_url") or base + "?id=" + resource
    canonical, actual_platform, actual_id = product_route(url)
    if actual_platform != platform or resource != actual_id:
        raise SearchError("permission_denied", "商品结果链接与商品 ID 不一致。")
    if requested_url and product_route(requested_url)[1:] != (platform, resource):
        raise SearchError("permission_denied", "上游返回了其他商品。")
    item = new_item(canonical, "opencli")
    item.update(kind="product", origin_observed_at=now(), source_scope=scope)
    put(item, "title", title[:500], platform + "." + scope + ".title")
    put(item, "description", (clean(row.get("description")) or "")[:8000], platform + "." + scope + ".description")
    facts = {key: clean(row.get(key)) for key in ("condition", "brand", "location", "shop", "status")
             if clean(row.get(key))}
    quote = price(row.get("price"), scope)
    # The installed Taobao detail adapter takes the minimum of arbitrary body
    # prices. Preserve its raw observation, but exclude that number from trends.
    if scope == "unverified_detail_price":
        quote["amount"] = None
    facts.update(display_price=quote, availability_verified=False, market="resale" if platform == "xianyu" else "retail")
    if re.search(r"已售|卖出|下架|sold|removed", facts.get("status", ""), re.I):
        facts["listing_unavailable"] = True
        quote["amount"] = None
    put(item, "facts", facts, platform + "." + scope)
    item["limitations"].append("展示价尚未核实规格、运费与优惠资格，挂牌价不能代表成交价。")
    if scope == "unverified_detail_price":
        item["limitations"].append("上游详情价格缺少定位依据，金额保留未知。可另查同次搜索卡片。")
    return item


def search_products(query, platform, *, limit=5, city=None, diagnostic=None):
    if platform not in MARKETS or not isinstance(query, str) or not query.strip() or len(query) > 250:
        raise SearchError("invalid_input", "请选择闲鱼或淘宝，并提供 1–250 字的商品搜索词。")
    if type(limit) is not int or not 1 <= limit <= 20:
        raise SearchError("invalid_input", "商品样本数须为 1–20。")
    if city is not None and (platform != "xianyu" or not isinstance(city, str) or not city.strip() or len(city) > 100):
        raise SearchError("invalid_input", "商品城市筛选仅支持闲鱼的明确城市名。")
    prefix = opencli.command_prefix()
    if not prefix:
        raise SearchError("dependency_missing", "本机未找到 OpenCLI。")
    options = ["--limit", str(limit)]
    if city:
        options.extend(("--city", city.strip()))
    try:
        data = opencli.run_adapter(prefix, platform, "search", query.strip(), *options, diagnostic=diagnostic)
    except SearchError as error:
        if error.code != "no_match":
            raise
        return batch(status="no_match", provider="opencli", reason_codes=["no_match"])
    if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
        raise SearchError("parser_changed", "商品搜索结果格式无法识别。")
    items = [product_item(row, platform, "search_card") for row in data[:limit]]
    return batch(items, "partial", provider="opencli", query=query.strip(),
                 reason_codes=["listing_price_unverified"] if items else ["empty_search_unverified"],
                 limitations=["只覆盖本次返回的候选，规格与成色需要核实。空样本不能证明没有商品。"])


def fetch_product(url, diagnostic=None):
    url, platform, resource = product_route(url)
    prefix = opencli.command_prefix()
    if not prefix:
        raise SearchError("dependency_missing", "本机未找到 OpenCLI。")
    command = "item" if platform == "xianyu" else "detail"
    data = opencli.run_adapter(prefix, platform, command, resource, diagnostic=diagnostic)
    if platform == "taobao":
        fields = opencli.detail_fields(data)
        row = {"item_id": clean(fields.get("ID")), "title": fields.get("商品名称"), "price": fields.get("价格"),
               "shop": fields.get("店铺"), "location": fields.get("发货地"), "url": fields.get("链接") or url}
        scope = "unverified_detail_price"
    else:
        if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
            raise SearchError("parser_changed", "闲鱼详情未返回单一商品。")
        row, scope = data[0], "item_detail"
    item = product_item(row, platform, scope, requested_url=url)
    return batch([item], "partial", provider="opencli", reason_codes=["listing_price_unverified"])

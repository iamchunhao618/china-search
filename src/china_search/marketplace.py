"""Read product listings from Xianyu, Taobao and JD, and order them by evidence.

Each site is read once per search. Xianyu may need one more request for its own filters.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import json
import re
from urllib.parse import quote, urlsplit

from . import goods_quality, pages
from .core import SearchError, batch, clean, count, identity, new_item, now, put, timestamp, validate_url
from .goods_quality import Offer
from .ranking import Preferences, normal, present

MARKETS = ("xianyu", "taobao", "jd")
MARKET_NAMES = {"xianyu": "闲鱼", "taobao": "淘宝", "jd": "京东"}
PRODUCT_HOSTS = {
    "xianyu": {"www.goofish.com", "goofish.com"},
    "taobao": {"item.taobao.com", "detail.tmall.com"},
    "jd": {"item.jd.com", "item.m.jd.com"},
}
ITEM_URLS = {"xianyu": "https://www.goofish.com/item?id={}", "taobao": "https://item.taobao.com/item.htm?id={}", "jd": "https://item.jd.com/{}.html"}

GATE_JS = r"""
  const text = (element) => (element?.innerText || '').replace(/\s+/g, ' ').trim();
  const body = document.body.innerText || '';
  const shown = (element) => !!element && element.getClientRects().length > 0;
  if (/^(?:login|passport)\./.test(location.hostname) || /\/login(?:\.|\/|$)/.test(location.pathname)) return {gate: 'login_required'};
  if (/\/punish|captcha|risk_handler/.test(location.href.split('?')[0]) || /^(?:cfe|safe)\./.test(location.hostname) || /安全验证|验证中心|京东验证|滑块/.test(document.title) ||
      [...document.querySelectorAll('.baxia-dialog, #baxia-dialog-content, iframe[src*="/punish"]')].some(shown)) return {gate: 'verification_required'};
  // The page may still show the product under this notice. Going on would only make it worse.
  if (/访问异常提示|系统检测到当前访问存在异常/.test(body)) return {gate: 'verification_required'};
  if (body.length < 1500 && /访问被拒绝|小二正忙|访问过于频繁|操作过于频繁/.test(body)) return {gate: 'rate_limited'};
"""

# The page's own request supplies the general results. The site's filters need one request more.
XIANYU_JS = "() => {" + GATE_JS + r"""
  if (!/(^|\.)goofish\.com$/.test(location.hostname)) return {gate: 'permission_denied'};
  const FILTER = FILTER_VALUE, REGION = REGION_VALUE;
  const state = window.__chinaSearchGoods ??= {started: Date.now()};
  const main = (value) => [value?.data?.item?.main, value?.item?.main, value?.main, value].find(v => v?.clickParam?.args && v?.exContent);
  const row = (source, pool) => {
    const args = source.clickParam.args, more = source.exContent, labels = [];
    for (const group of Object.values(more.fishTags || {})) for (const tag of group?.tagList || []) if (tag?.data?.content) labels.push(String(tag.data.content));
    const shop = JSON.stringify(more.userFishShopLabel || '').match(/[\d.]+万?条评价|好评率[\d.]+%/g) || [];
    return {id: String(args.item_id || args.id || ''), text: String(more.detailParams?.title || more.title || '').slice(0, 1500), price: String(args.price || args.displayPrice || ''),
            area: String(args.p_city || more.area || ''), seller: String(args.seller_id || more.userNickName || ''), created: Number(args.publishTime) || null, wanted: args.wantNum, tags: String(args.tagname || ''),
            labels: labels.slice(0, 12), shop, pro_shop: String(args.userIsUseFishShopCard ?? more.userIsUseFishShopCard) === 'true', market: String(args.is_xyMarket) === 'true', advert: String(more.isAliMaMaAD) === 'true',
            auction: String(more.isAuction) === 'true', pool};
  };
  const cards = [...document.querySelectorAll('a[class*="feeds-item-wrap"]')];
  const general = cards.map(card => {
    const key = Object.keys(card).find(name => name.startsWith('__reactFiber$'));
    for (let fiber = key && card[key], depth = 0; fiber && depth < 12; fiber = fiber.return, depth++) {
      for (const value of [fiber.memoizedProps, ...Object.values(fiber.memoizedProps || {})]) { const found = main(value); if (found) return row(found, 'general'); }
    }
    const id = /[?&]id=(\d+)/.exec(card.href)?.[1];
    return id && {id, text: text(card.querySelector('[class*="main-title"]')), price: text(card.querySelector('[class*="number--"]')) + text(card.querySelector('[class*="decimal--"]')),
                  area: text(card.querySelector('[class*="seller-text--"]')), labels: [...card.querySelectorAll('[class*="gradient-image-text"], [class*="cpv--"]')].map(text), pool: 'general'};
  }).filter(Boolean);
  const none = !cards.length && /没有找到|暂无相关|换个词试试/.test(body);
  if (!FILTER && REGION === '{}') return {ready: general.length > 0 || none, rows: general, page_kind: 'search'};
  if (!state.request) {
    // Ask only after the page has its own answer, one request at a time.
    if (!window.lib?.mtop?.request || !(cards.length || none)) return {ready: false, page_kind: 'search'};
    state.asked = Date.now();
    state.request = window.lib.mtop.request({api: 'mtop.taobao.idlemtopsearch.pc.search', type: 'POST', v: '1.0', dataType: 'json', needLogin: false, needLoginPC: false,
      sessionOption: 'AutoLoginOnly', ecode: 0, data: {pageNumber: 1, keyword: KEYWORD_VALUE, fromFilter: true, rowsPerPage: 30, sortValue: '', sortField: '', customDistance: '', gps: '',
      propValueStr: FILTER ? {searchFilter: FILTER} : {}, customGps: '', searchReqFromPage: 'pcSearch', extraFilterValue: REGION, userPositionJson: '{}'}})
      .then(reply => { state.rows = (reply?.data?.resultList || []).map(entry => main(entry)).filter(Boolean).map(source => row(source, 'filtered')); },
            error => { state.error = String(error?.ret || error?.message || error).slice(0, 160); });
  }
  if (/USER_VALIDATE|RGV587|punish/.test(state.error || '')) return {gate: 'verification_required'};
  if (/SESSION_EXPIRED|NEED_LOGIN/.test(state.error || '')) return {gate: 'login_required'};
  if (!state.rows && !state.error && Date.now() - state.asked < 7000) return {ready: false, page_kind: 'search'};
  return {ready: true, rows: general, filtered: state.rows || null, filter_error: state.rows ? null : state.error ? 'request_failed' : 'timeout', page_kind: 'search'};
}"""

XIANYU_ITEM_JS = "() => {" + GATE_JS + r"""
  if (!/(^|\.)goofish\.com$/.test(location.hostname)) return {gate: 'permission_denied'};
  const state = window.__chinaSearchGoods ??= {};
  if (!state.request) {
    if (!window.lib?.mtop?.request) return {ready: false, page_kind: 'item'};
    state.request = window.lib.mtop.request({api: 'mtop.taobao.idle.pc.detail', data: {itemId: ITEM_ID}, type: 'POST', v: '1.0', dataType: 'json', needLogin: false, needLoginPC: false,
      sessionOption: 'AutoLoginOnly', ecode: 0}).then(reply => { state.reply = reply?.data || {}; }, error => { state.error = String(error?.ret || error?.message || error).slice(0, 160); });
  }
  if (/USER_VALIDATE|RGV587|punish/.test(state.error || '')) return {gate: 'verification_required'};
  if (/SESSION_EXPIRED|NEED_LOGIN/.test(state.error || '')) return {gate: 'login_required'};
  if (/NOT_EXIST|不存在|已删除/.test(state.error || '')) return {gate: 'no_match'};
  if (!state.reply) return {ready: false, page_kind: 'item'};
  const item = state.reply.itemDO || {}, seller = state.reply.sellerDO || {};
  const label = (name) => (item.itemLabelExtList || []).find(entry => String(entry.propertyText).trim() === name)?.text;
  return {ready: true, page_kind: 'item', item: {id: String(item.itemId || ''), title: item.title, description: String(item.desc || '').slice(0, 8000), price: String(item.soldPrice || item.defaultPrice || ''),
    original_price: item.originalPrice, wanted: item.wantCnt, collected: item.collectCnt, viewed: item.browseCnt, status: item.itemStatusStr, condition: label('成色'), brand: label('品牌'),
    location: seller.publishCity || seller.city, seller_name: seller.nick || seller.uniqueName, seller_summary: seller.xianyuSummary, reply_rate: seller.replyRatio24h, sold: seller.hasSoldNumInteger,
    images: (item.imageInfos || []).length, created: item.gmtCreate || item.GMT_CREATE_DATE_KEY}};
}"""

TAOBAO_JS = "() => {" + GATE_JS + r"""
  if (!/(^|\.)(?:taobao|tmall)\.com$/.test(location.hostname)) return {gate: 'permission_denied'};
  const part = (card, name) => card.querySelector(`[class*="${name}--"]`);
  const rows = [];
  for (const card of document.querySelectorAll('a[class*="doubleCardWrapper"]')) {
    const id = card.getAttribute('data-spm-act-id') || /[?&]id=(\d+)/.exec(card.href)?.[1], heading = part(card, 'title');
    const title = heading?.getAttribute('title') || text(heading);
    if (!/^\d+$/.test(id || '') || !title || rows.some(row => row.id === id)) continue;
    const waist = [...card.querySelectorAll('[data-waist-item]')].map(text).filter(Boolean);
    rows.push({id, title: title.slice(0, 300), price: text(part(card, 'priceInt')) + text(part(card, 'priceFloat')), price_note: text(part(card, 'priceDesc')), sales: text(part(card, 'realSales')),
               shop: text(part(card, 'shopNameText')), shop_tags: [...card.querySelectorAll('[class*="shopTagText--"]')].map(text), area: [...card.querySelectorAll('[class*="procity--"]')].map(text).join(' '),
               remarks: waist.slice(0, 8), services: text(part(card, 'subIconWrapper')).slice(0, 80), tmall: /detail\.tmall\.com/.test(card.href),
               advert: /click\.simba\.taobao|mm_\d+/.test(card.href) || !!card.querySelector('[class*="mainP4pPic"]')});
  }
  const none = !rows.length && /没有找到相关|没找到/.test(body);
  return {ready: rows.length > 0 || none, rows, page_kind: 'search'};
}"""

TAOBAO_ITEM_JS = "() => {" + GATE_JS + r"""
  if (!/(^|\.)(?:taobao|tmall)\.com$/.test(location.hostname)) return {gate: 'permission_denied'};
  if (/宝贝不存在|已下架|商品已失效/.test(body.slice(0, 3000))) return {gate: 'no_match'};
  const all = (name) => [...document.querySelectorAll(`[class*="${name}--"]`)].map(text).filter(Boolean);
  const title = all('mainTitle')[0];
  // The number next to the first currency sign in the price block. Other prices on the page belong to other things.
  const unit = [...document.querySelectorAll('[class*="unit--"]')].find(e => /^[¥￥]$/.test(text(e)));
  let price = '';
  for (let next = unit?.nextElementSibling; next && /^[\d.]+$/.test(text(next)); next = next.nextElementSibling) price += text(next);
  // What a buyer pays carries a word such as 券后. It loads after the list price, and further down the page such words belong to other products.
  const head = title ? body.slice(Math.max(0, body.indexOf(title))).slice(0, 700).split(/颜色分类|保障服务|选购更多/)[0] : '';
  const offer = /(券后价?|补贴(?:后|价)|到手价?|活动价|优惠后|首单价)\s*[¥￥]\s*(\d+(?:\.\d{1,2})?)/.exec(head), before = /(?:优惠前|原价|划线价)\s*[¥￥]\s*(\d+(?:\.\d{1,2})?)/.exec(head)?.[1];
  if (!title || !offer) {
    window.__chinaSearchSeen ??= title ? Date.now() : undefined;
    if (!title || Date.now() - window.__chinaSearchSeen < 3000) return {ready: false, page_kind: 'item'};
  }
  return {ready: true, page_kind: 'item', item: {id: new URL(location.href).searchParams.get('id'), title, price: offer?.[2] || price, price_note: offer?.[1] || (price ? '页面标价' : ''), list_price_only: !offer && !!price,
    original_price: offer ? before || (price !== offer[2] ? price : '') : '',
    shop: all('shopName')[0], shop_rating: all('starNum')[0], shop_labels: all('storeLabelItem').slice(0, 5), guarantees: [...new Set(all('guaranteeText'))].slice(0, 10), variants: [...new Set(all('valueItemText'))].slice(0, 30),
    sales: /(?:已售|月销)\s*([\d.]+万?\+?)/.exec(body)?.[1], delivery: all('deliveryAddrWrap')[0]}};
}"""

JD_JS = "() => {" + GATE_JS + r"""
  if (!/(^|\.)jd\.com$/.test(location.hostname)) return {gate: 'permission_denied'};
  const rows = [];
  for (const card of document.querySelectorAll('div[data-sku], li[data-sku]')) {
    const id = card.getAttribute('data-sku');
    if (!/^\d+$/.test(id || '') || rows.some(row => row.id === id)) continue;
    const leaves = [];
    const walker = document.createTreeWalker(card, NodeFilter.SHOW_TEXT);
    while (walker.nextNode() && leaves.length < 80) {
      const value = walker.currentNode.textContent.trim(), parent = walker.currentNode.parentElement;
      if (value && !['SCRIPT', 'STYLE'].includes(parent.tagName)) leaves.push([String(parent.className?.baseVal ?? parent.className ?? '').slice(0, 60), value.slice(0, 200)]);
    }
    const named = [...card.querySelectorAll('[title]')].map(e => e.getAttribute('title').trim()).filter(value => value.length >= 8).sort((a, b) => b.length - a.length)[0];
    const heading = text(card.querySelector('.p-name em, [class*="_title_"], [class*="goods_title"], [class*="title"]'));
    if (leaves.length) rows.push({id, title: (named || heading).slice(0, 300), leaves, marks: [...card.querySelectorAll('img[alt]')].map(e => e.alt).filter(Boolean).slice(0, 8)});
  }
  if (!rows.length && body.length < 2500 && /请登录|扫码登录/.test(body)) return {gate: 'login_required'};
  const none = !rows.length && /没有找到|抱歉/.test(body);
  return {ready: rows.length > 0 || none, rows, page_kind: 'search'};
}"""

JD_ITEM_JS = "() => {" + GATE_JS + r"""
  if (!/(^|\.)jd\.com$/.test(location.hostname)) return {gate: 'permission_denied'};
  const id = /\/(\d+)\.html/.exec(location.pathname)?.[1];
  if (!id) return {gate: /(^|\.)jd\.com$/.test(location.hostname) && location.pathname.length < 2 ? 'no_match' : 'permission_denied'};
  const named = text(document.querySelector('.sku-title-name')) || text(document.querySelector('.sku-title, .product-title, .sku-name, [class*="sku-title"]')) || /^【[^】]*】(.+?)【/.exec(document.title)?.[1];
  const money = (value) => /[¥￥]?\s*(\d{1,7}(?:\.\d{1,2})?)/.exec((value || '').replace(/[\s,]/g, ''))?.[1];
  // 已减¥14.69 above the title is a discount, so only a whole line that is an amount may stand in for the price block.
  const panel = document.querySelector('.product-price--main')?.parentElement;
  const price = money(text(panel?.querySelector('.product-price--main'))) || money(text(document.querySelector(`.J-p-${id}, .p-price .price`))) || money(/^\s*[¥￥]\s*[\d,]+(?:\s*\.\s*\d{1,2})?\s*$/m.exec(body.slice(Math.max(0, body.lastIndexOf(named || ''))))?.[0]);
  if (!named || !price) {
    window.__chinaSearchSeen ??= named ? Date.now() : undefined;
    if (!named || Date.now() - window.__chinaSearchSeen < 3000) return {ready: false, page_kind: 'item'};
  }
  const lines = body.split('\n').map(line => line.trim()).filter(Boolean);
  return {ready: true, page_kind: 'item', item: {id, title: named, price, price_note: text(panel?.querySelector('.product-price--activity-item')).slice(0, 20), original_price: money(text(panel?.querySelector('.product-price--gray-line-through'))) || '', shop: lines.find(line => line.length <= 30 && /(?:旗舰店|专卖店|专营店|自营店|京东自营\S{0,8})$/.test(line)), self_operated: lines.some(line => line === '自营' || /京东自营/.test(line)),
    reviews: /(?:买家评价|商品评价|累计评价)\s*\(?\s*([\d.]+万?\+?)/.exec(body)?.[1], sales: /已售\s*([\d.]+万?\+?)/.exec(body)?.[1], good_rate: /好评(?:率|度)\s*(\d{1,3}(?:\.\d)?)\s*%/.exec(body)?.[1],
    unavailable: /该商品已下柜|商品已下架|暂无报价/.test(body), variants: [...document.querySelectorAll('.specification-item-sku, #choose-attrs .item')].map(text).filter(value => value && value !== '查看无货商品').slice(0, 30)}};
}"""


def product_route(url):
    checked, platform = validate_url(url)
    if platform not in MARKETS:
        raise SearchError("invalid_url", "请提供闲鱼、淘宝或京东的商品原链接。")
    part = urlsplit(checked)
    resource, canonical = identity(checked, platform)
    path = {"xianyu": "/item", "taobao": "/item.htm"}.get(platform)
    if part.hostname not in PRODUCT_HOSTS[platform] or (path and part.path != path) or not resource:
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


def number(raw):
    """23, 2000+ or 1.2万 inside a longer phrase."""
    match = re.search(r"\d+(?:\.\d+)?\s*万?\s*\+?", str(raw or "").replace(",", ""))
    return (count(match[0].strip()) or {}).get("value") if match else None


def product_item(row, platform, scope, *, requested_url=None):
    title = clean(row.get("title"))
    resource = clean(row.get("item_id"))
    if not title or not resource or not re.fullmatch(r"[0-9]{1,24}", resource):
        raise SearchError("parser_changed", "商品结果缺少有效的商品 ID 或标题。")
    canonical, actual_platform, actual_id = product_route(row.get("url") or ITEM_URLS[platform].format(resource))
    if actual_platform != platform or resource != actual_id:
        raise SearchError("permission_denied", "商品结果链接与商品 ID 不一致。")
    if requested_url and product_route(requested_url)[1:] != (platform, resource):
        raise SearchError("permission_denied", "上游返回了其他商品。")
    item = new_item(canonical, "opencli")
    item.update(kind="product", origin_observed_at=now(), source_scope=scope)
    put(item, "title", title[:500], platform + "." + scope + ".title")
    put(item, "description", (clean(row.get("description")) or "")[:8000], platform + "." + scope + ".description")
    put(item, "published_at", timestamp(row.get("created")), platform + "." + scope + ".publish_time")
    facts = {key: clean(row.get(key)) for key in ("condition", "brand", "location", "shop", "status", "sales", "price_note", "seller_name", "seller_summary",
                                                  "original_price", "shop_rating", "good_rate", "wanted", "viewed") if clean(row.get(key))}
    facts.update({key: row[key] for key in ("shop_labels", "remarks", "guarantees", "variants", "self_operated", "flagship", "authorised", "advert") if row.get(key)})
    quote_ = price(row.get("price"), scope)
    facts.update(display_price=quote_, availability_verified=False, market="resale" if platform == "xianyu" else "retail")
    if row.get("unavailable") or re.search(r"已售|卖出|下架|sold|removed", facts.get("status", ""), re.I):
        facts["listing_unavailable"] = True
        quote_["amount"] = None
    put(item, "facts", facts, platform + "." + scope)
    item["limitations"].append("展示价尚未核实规格、运费与优惠资格，挂牌价不能代表成交价。")
    return item


def is_flagship(shop, title, tags=()):
    """The brand's own shop. Tmall also lets partners use the word, with something added to the brand name."""
    if any(re.search(r"品牌旗舰|官方旗舰", tag) for tag in tags):
        return True
    match = re.match(r"(.{2,14}?)(?:京东自营)?(?:官方)*(?:京东自营)?旗舰店$", shop or "")
    if not match:
        return False
    names = [part for part in re.split(r"[\W_]+", normal(match[1])) if len(part) >= 2]
    written = re.sub(r"[\W_]+", "", normal(title))      # 罗技（G）G304 names the brand 罗技G
    return bool(names) and all(name in written for name in names)


def xianyu_offer(row, personal_pool):
    whole = re.sub(r"[ \t]+", " ", str(row.get("text") or "")).strip()
    # Sellers write one long text. Its first line serves as the title.
    title = re.split(r"\n", whole)[0].strip()
    title = title if len(title) <= 70 else (re.match(r".{12,70}?[，。！!,；;](?=.)", title) or re.match(r".{1,60}", title))[0].rstrip("，。,；;")
    labels, shop = [str(label) for label in row.get("labels") or []], " ".join(map(str, row.get("shop") or []))
    wanted = number(next((label for label in labels if "人想要" in label), None)) or number(row.get("wanted"))
    # Every seller has these two, a private person with "0条评价" as well. They do not mark a shop.
    reviews, rate = re.search(r"([\d.]+万?)条评价", shop), re.search(r"好评率([\d.]+)%", shop)
    if reviews and not number(reviews[1]):
        rate = None
    created = row.get("created")
    item = product_item({"title": title, "item_id": row.get("id"), "price": row.get("price"), "description": whole if whole != title else None, "location": row.get("area"),
                         "created": created, "wanted": wanted}, "xianyu", "search_card")
    if notes := [label for label in labels if not re.search(r"人想要|发布$|Icon$", label)]:
        item["facts"]["labels"] = notes[:5]
    if row.get("auction"):
        item["facts"]["auction"] = True
    return Offer(item, title, item["facts"]["display_price"]["amount"], whole, str(row.get("seller") or ""), advert=bool(row.get("advert")), created=created / 1000 if created else None, wanted=wanted,
                 seller_reviews=number(reviews[1]) if reviews else None, good_rate=float(rate[1]) if rate else None, pro_shop=bool(row.get("pro_shop")),
                 resold="转卖" in str(row.get("tags") or "") or "转卖" in labels, personal_pool=personal_pool)


def taobao_offer(row):
    title, shop, tags = clean(row.get("title")), clean(row.get("shop")) or "", [str(tag) for tag in row.get("shop_tags") or []]
    flagship = is_flagship(shop, title or "", tags)
    authorised = not flagship and (any("授权" in tag for tag in tags) or bool(re.search(r"(?:旗舰|专卖)店$", shop)))
    returning = next((number(tag) for tag in tags if "回头客" in tag), None)
    url = "https://detail.tmall.com/item.htm?id=" + str(row.get("id")) if row.get("tmall") else None
    remarks = [text for text in row.get("remarks") or [] if re.search(r"评价|榜|人(?:逛|看|加购|收藏)|[“”]", text)]
    item = product_item({"title": title, "item_id": row.get("id"), "url": url, "price": row.get("price"), "price_note": row.get("price_note"), "shop": shop, "location": row.get("area"), "sales": row.get("sales"),
                         "shop_labels": tags, "remarks": remarks[:4], "flagship": flagship, "authorised": authorised, "advert": bool(row.get("advert"))}, "taobao", "search_card")
    return Offer(item, title, item["facts"]["display_price"]["amount"], "", shop, sales=number(row.get("sales")), sales_text=clean(row.get("sales")) or "", advert=bool(row.get("advert")),
                 flagship=flagship, authorised=authorised, returning=returning)


def jd_prices(words):
    """Amounts with the words that follow them. JD writes ¥, 132, ., 23 and 政府补贴价 as separate pieces.
    Amounts inside a sentence, such as 已减￥14.69, are discounts and not prices."""
    found, index = [], 0
    while index < len(words):
        whole = re.fullmatch(r"[¥￥]\s*([\d,.\s]*)", words[index])
        index += 1
        if not whole:
            continue
        amount = whole[1]
        while index < len(words) and re.fullmatch(r"[\d,.\s]+", words[index]):
            amount += words[index]
            index += 1
        note = words[index] if index < len(words) and re.fullmatch(r"\S{0,6}价", words[index]) else None
        if re.fullmatch(r"\d+(?:\.\d{1,2})?", amount := re.sub(r"[,\s]", "", amount)):
            found.append((amount, note))
    return found


def jd_offer(row):
    leaves = [(str(name), clean(value) or "") for name, value in row.get("leaves") or []]
    words = [value for _, value in leaves]
    joined = " ".join(words)
    prices = jd_prices(words)
    amount, note = prices[0] if prices else (None, None)
    sales = re.search(r"已售\s*[\d.]+\s*万?\s*\+?|[\d.]+\s*万?\s*\+?\s*(?:条评[价论]|人(?:已)?(?:评价|付款|购买|买过))", joined)
    rate = re.search(r"([\d.]+)%\s*好评|好评率?\s*([\d.]+)%", joined)
    before = words[words.index("搜同款") - 1] if "搜同款" in words[1:] else ""
    shop = before if 2 <= len(before) <= 30 and re.search(r"[店部行司铺城]$", before) else next((value for value in reversed(words) if len(value) <= 30 and re.search(r"(?:旗舰|专卖|专营|自营|企业|京东)店?$|店$", value) and value != "自营"), "")
    self_operated = "自营" in shop or "自营" in words or any("自营" in str(mark) for mark in row.get("marks") or [])
    title = clean(row.get("title")) or max((value for value in words if "¥" not in value), key=len, default="")
    title = re.sub(r"^(?:京东超市|自营|秒杀|新品|预售|PLUS|京东国际)\s*", "", title)
    flagship = is_flagship(shop, title)
    advert = any(value in ("广告", "推广") for value in words)
    authorised = not flagship and bool(re.search(r"(?:旗舰|专卖)店$", shop))
    item = product_item({"title": title, "item_id": row.get("id"), "price": amount, "price_note": note, "original_price": prices[1][0] if len(prices) > 1 else None, "shop": shop, "sales": sales[0] if sales else None,
                         "good_rate": rate and (rate[1] or rate[2]), "self_operated": self_operated, "flagship": flagship, "authorised": authorised, "advert": advert}, "jd", "search_card")
    return Offer(item, title, item["facts"]["display_price"]["amount"], "", shop, sales=number(sales[0]) if sales else None, sales_text=sales[0] if sales else "", advert=advert,
                 self_operated=self_operated, flagship=flagship, authorised=authorised, good_rate=float(rate[1] or rate[2]) if rate else None)


def price_filter(prefs):
    if prefs.min_price is None and prefs.max_price is None:
        return None
    return f"{prefs.min_price or 0:g}", f"{prefs.max_price if prefs.max_price is not None else 99999999:.10g}"


def collect(query, platform, prefs, city, diagnostic):
    """Every listing on the first result page, as (offers, notes about the read)."""
    encoded, bounds, notes = quote(query, safe=""), price_filter(prefs), []
    options = {"operation": platform + ".search", "diagnostic": diagnostic, "subject": query}
    if platform == "xianyu":
        chosen = ("quickFilter:filterPersonal;" if prefs.seller == "personal" else "") + (f"priceRange:{bounds[0]},{bounds[1]};" if bounds else "")
        region = json.dumps({"divisionList": [{"province": "", "city": city}], "excludeMultiPlacesSellers": "0", "extraDivision": ""}, ensure_ascii=False) if city else "{}"
        reader = XIANYU_JS.replace("FILTER_VALUE", json.dumps(chosen)).replace("REGION_VALUE", json.dumps(region)).replace("KEYWORD_VALUE", json.dumps(query))
        page = pages.read_page("https://www.goofish.com/search?q=" + encoded, reader, seconds=16, **options)
        filtered = page.get("filtered")
        if page.get("filter_error"):
            if city:
                raise SearchError("opencli_timeout", "闲鱼没有返回按城市筛选的结果。", failure_stage="page_readiness")
            notes.append("闲鱼的个人闲置筛选这次没有返回，卖家类型只按商品文字判断。" if prefs.seller == "personal" else "闲鱼的价格筛选这次没有返回，只在首页结果内筛选。")
        personal = {row.get("id") for row in filtered or []} if prefs.seller == "personal" and filtered is not None else None
        # A city or price filter must hold for every listing, so the unfiltered page is then only used for its habits.
        rows = {row.get("id"): row for row in [*(filtered or []), *([] if filtered is not None and city else page.get("rows") or [])]}
        offers = [xianyu_offer(row, None if personal is None else key in personal) for key, row in rows.items() if row.get("text") and key]
        return offers, notes
    if platform == "taobao":
        url = "https://s.taobao.com/search?q=" + encoded + {"sales": "&sort=sale-desc", "price_asc": "&sort=price-asc", "price_desc": "&sort=price-desc"}.get(prefs.sort, "")
        url += "&tab=mall" if prefs.seller == "official" else ""
        url += "&filter=" + quote(f"reserve_price[{bounds[0]},{bounds[1] if prefs.max_price is not None else ''}]", safe="") if bounds else ""
        page = pages.read_page(url, TAOBAO_JS, **options)
        return [taobao_offer(row) for row in page.get("rows") or []], notes
    url = f"https://search.jd.com/Search?keyword={encoded}&enc=utf-8" + {"sales": "&psort=3", "price_asc": "&psort=2", "price_desc": "&psort=1"}.get(prefs.sort, "")
    url += "&ev=" + quote(f"exprice_{bounds[0]}-{bounds[1]}^", safe="") if bounds else ""
    page = pages.read_page(url, JD_JS, **options)
    return [jd_offer(row) for row in page.get("rows") or [] if row.get("leaves")], notes


def site_sorted(offers, sort):
    """Whether the page really came in the order asked for. Taobao ignores its old address parameters."""
    values = [value for offer in offers if not offer.advert and (value := offer.sales if sort == "sales" else offer.price) is not None]
    steps = [(after - before) * (1 if sort == "price_asc" else -1) >= 0 for before, after in zip(values, values[1:])]
    return len(steps) >= 5 and sum(steps) >= 0.85 * len(steps)


def outside(offers, prefs):
    """Share of ordinary listings beyond the price range that the site was asked for."""
    prices = [offer.price for offer in offers if not offer.advert and offer.price is not None]
    beyond = [price for price in prices if price < (prefs.min_price or 0) or price > (prefs.max_price if prefs.max_price is not None else price)]
    return len(beyond) / len(prices) if prices else 0.0


def search_products(query, platform, *, limit=5, city=None, diagnostic=None, prefs=None):
    if platform not in MARKETS or not isinstance(query, str) or not query.strip() or len(query) > 250:
        raise SearchError("invalid_input", "请选择闲鱼、淘宝或京东，并提供 1–250 字的商品搜索词。")
    if type(limit) is not int or not 1 <= limit <= 20:
        raise SearchError("invalid_input", "商品样本数须为 1–20。")
    if city is not None and (platform != "xianyu" or not isinstance(city, str) or not city.strip() or len(city) > 100):
        raise SearchError("invalid_input", "商品城市筛选仅支持闲鱼的明确城市名。")
    prefs, query = prefs or Preferences(seller="personal" if platform == "xianyu" else "any"), query.strip()
    offers, notes = collect(query, platform, prefs, city.strip() if city else None, diagnostic)
    if not offers:
        return batch(status="no_match", provider="opencli", query=query, reason_codes=["no_match"],
                     limitations=["空结果不能证明没有商品。", *notes])
    entries = goods_quality.rank(offers, query, platform, prefs)
    numbered, name = platform != "xianyu" and prefs.sort in ("sales", "price_asc", "price_desc"), MARKET_NAMES[platform]
    followed = numbered and site_sorted(offers, prefs.sort)
    if numbered and not followed:
        notes.append(f"{name}没有按这个顺序返回，只在首页的 {len(offers)} 条结果里排序，可能还有更符合的商品。")
    if platform != "xianyu" and price_filter(prefs) and outside(offers, prefs) > 0.1:
        notes.append(f"{name}没有按价格筛选，只在首页的 {len(offers)} 条结果里挑选。")
    items, ranking = present(entries, limit, prefs, candidates=len(offers), scope="site" if followed else "candidates")
    if spread := goods_quality.price_level(offers, query):
        ranking["usual_price"] = spread
    return batch(items, "partial" if items else "no_match", provider="opencli", query=query, ranking=ranking,
                 reason_codes=["listing_price_unverified"] if items else ["filtered_out"],
                 limitations=["只覆盖本次返回的候选，规格与成色需要核实。", *notes] if items else ["符合条件的商品为零，可放宽价格或卖家条件。", *notes])


def fetch_product(url, diagnostic=None):
    url, platform, resource = product_route(url)
    reader = {"xianyu": XIANYU_ITEM_JS.replace("ITEM_ID", json.dumps(resource)), "taobao": TAOBAO_ITEM_JS, "jd": JD_ITEM_JS}[platform]
    page = pages.read_page(url, reader, operation=platform + ".item", diagnostic=diagnostic)
    row = page.get("item")
    if not isinstance(row, dict) or not clean(row.get("title")):
        raise SearchError("parser_changed", f"{MARKET_NAMES[platform]}详情未返回单一商品。", failure_stage="parsing")
    title, shop = clean(row["title"]), clean(row.get("shop")) or ""
    flagship = platform != "xianyu" and is_flagship(shop, title)
    row = {**row, "item_id": clean(row.get("id")), "url": url if platform == "taobao" else None, "flagship": flagship, "sales": row.get("sales") or (f"{row['reviews']}条评价" if row.get("reviews") else None)}
    item = product_item(row, platform, "item_detail", requested_url=url)
    offer = Offer(item, title, item["facts"]["display_price"]["amount"], clean(row.get("description")) or "", shop or clean(row.get("seller_name")) or "", flagship=flagship,
                  self_operated=bool(row.get("self_operated")), wanted=number(row.get("wanted")), pro_shop=bool(re.search(r"鱼小铺", str(row.get("seller_summary") or ""))))
    if notes := goods_quality.inspect(offer, platform):
        item["assessment"] = notes
    if row.get("list_price_only"):
        # Kept apart from prices after coupons, so a price watch never takes the difference for a price change.
        item["facts"]["display_price"]["basis"] = "item_list_price"
        item["limitations"].insert(0, "只读到页面标价，可能不含优惠券和补贴，通常高于搜索结果里的券后价。")
    if item["facts"].get("variants"):
        item["limitations"].append("页面有多个规格，展示价是当前默认规格的价格。")
    return batch([item], "partial", provider="opencli", reason_codes=["listing_price_unverified"])

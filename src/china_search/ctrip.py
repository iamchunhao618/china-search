"""Normalize Ctrip adapter rows without treating list observations as bookable."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import math
import re
from urllib.parse import parse_qs, urlsplit

from . import opencli
from .core import SearchError, batch, clean, new_item, now, put, validate_url

BOOKING_TZ = timezone(timedelta(hours=8))
CLOCK = re.compile(r"(?:[01]?[0-9]|2[0-3]):[0-5][0-9]")
DAY_OFFSET = re.compile(r"\+([0-9]{1,2})\s*(?:天|days?)?", re.I)
TERMINAL = re.compile(r"(?:T|Terminal\s*)([0-9]{1,2}[A-Z]?)(?:航站楼)?$", re.I)
AIRPORT = re.compile(r"机场|機場|空港|airport|aéroport|aeropuerto|flughafen", re.I)

FIELDS = {
    "search": ("id", "type", "name", "cityId", "cityName"),
    "train": ("trainNo", "departureTime", "departureStation", "arrivalTime", "arrivalStation", "duration"),
    "flight-round": ("airline", "flightNo", "aircraft", "departureTime", "departureAirport", "arrivalTime",
                     "arrivalAirport", "terminal", "cabin"),
    "hotel-search": ("hotelId", "name", "star", "score", "reviewCount", "cityName", "district", "address"),
}
IDENTITY_FIELDS = {
    "search": ("id", "name"), "train": ("trainNo", "trainNo"),
    "flight-round": ("flightNo", "airline"), "hotel-search": ("hotelId", "name"),
}


def booking_today():
    return datetime.now(BOOKING_TZ).date()


def booking_date(value, today):
    try:
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            parsed = date.fromisoformat(value)
        else:
            raise ValueError()
    except (TypeError, ValueError):
        raise SearchError("invalid_input", "日期必须为有效 YYYY-MM-DD。") from None
    if parsed < today:
        raise SearchError("invalid_input", "预订日期不能早于北京时间今天。")
    return parsed


def clock(value):
    text = clean(value)
    return text.zfill(5) if text and CLOCK.fullmatch(text) else None


def airport_terminal(value):
    text = clean(value) or ""
    terminal = TERMINAL.search(text)
    name = text[:terminal.start()].strip() if terminal else text
    return (name if AIRPORT.search(name) and not re.search(r"[+＋<>=]|https?://", name) else None,
            "T" + terminal[1].upper() if terminal else None)


def normalize_flight(row):
    arrival_time = clean(row.get("arrivalTime")) or ""
    time_parts = re.fullmatch(r"(\d{1,2}:\d{2})\s*(\+[0-9]{1,2}\s*(?:天|days?)?)?", arrival_time, re.I)
    markers = (clean(row.get("arrivalAirport")), time_parts[2] if time_parts else None,
               clean(row.get("terminal")))
    offsets = {int(m[1]) for marker in markers if marker and (m := DAY_OFFSET.fullmatch(marker))}
    upstream_offset = row.get("arrival_day_offset")
    if type(upstream_offset) is int and 0 <= upstream_offset <= 99:
        offsets.add(upstream_offset)
    departure_airport, departure_terminal = airport_terminal(row.get("departureAirport"))
    arrival_airport, arrival_terminal = airport_terminal(row.get("arrivalAirport"))
    _, separate_terminal = airport_terminal(row.get("terminal"))
    return {
        "departureTime": clock(row.get("departureTime")),
        "arrivalTime": clock(time_parts[1]) if time_parts else None,
        "departureAirport": departure_airport, "arrivalAirport": arrival_airport,
        "terminal": arrival_terminal or separate_terminal,
        "departure_terminal": departure_terminal,
        "arrival_day_offset": offsets.pop() if len(offsets) == 1 else None,
    }


def source_url(row):
    try:
        return validate_url(row.get("url"), "ctrip")[0]
    except SearchError:
        return None


def query_url_dates_match(command, url, context):
    # OpenCLI constructs these links from arguments. They prove the requested
    # URL parameters, but provide no independent evidence of the rendered date.
    if not url or command not in ("train", "flight-round"):
        return None
    parts = urlsplit(url)
    params = parse_qs(parts.query)
    if command == "train" and parts.hostname == "trains.ctrip.com" and parts.path == "/webapp/train/list":
        return params.get("dDate") == [context["departure_date"]]
    if command == "flight-round" and parts.hostname == "flights.ctrip.com" and parts.path.startswith("/online/list/round-"):
        return params.get("depdate") == [context["departure_date"] + "_" + context["return_date"]]
    return None


def normalize_rows(rows, command, limit, *, context, observed_at=None):
    observed_at = observed_at or now()
    booking = command != "search"
    items, legacy, reasons = [], [], []
    if booking:
        reasons.extend(("date_unverified", "availability_unverified"))
    else:
        reasons.append("suggestions_only")
    if command == "flight-round":
        reasons.append("round_trip_incomplete")
    id_key, title_key = IDENTITY_FIELDS[command]
    for raw in rows:
        row = {key: raw[key] for key in FIELDS[command] if type(raw.get(key)) in (str, int, float)}
        title = clean(row.get(title_key))
        if not title or (command == "hotel-search" and not clean(row.get(id_key))):
            continue
        url = source_url(raw)
        row["url"] = url
        if booking:
            url_dates_match = query_url_dates_match(command, url, context)
            if url_dates_match is False:
                if "query_url_date_mismatch" not in reasons:
                    reasons.append("query_url_date_mismatch")
                continue
            price_key = "fromPrice" if command == "train" else "price"
            amount = raw.get(price_key)
            row.update(
                display_price={"amount": amount, "currency_raw": clean(raw.get("currency"))}
                if type(amount) in (int, float) and 0 < amount < math.inf else None,
                price_basis="unknown", availability_verified=False, effective_dates=None,
                query_url_dates_match=url_dates_match, observed_at=observed_at,
            )
            # Keep legacy names empty so older callers cannot interpret an
            # unverified display price or seat string as a current quote.
            row[price_key] = None
            row["currency"] = clean(raw.get("currency"))
        if command == "train":
            row.update(departureTime=clock(row.get("departureTime")), arrivalTime=clock(row.get("arrivalTime")), seats=None)
            if not all(row.get(key) for key in ("departureTime", "arrivalTime", "departureStation", "arrivalStation")):
                continue
            if (context.get("departure_after") or "00:00") > row["departureTime"] or \
                    row["departureTime"] > (context.get("departure_before") or "23:59"):
                continue
        elif command == "flight-round":
            row.update(normalize_flight(raw))
            row["outbound"] = {key: row.get(key) for key in (*FIELDS[command][:-1], "departure_terminal", "arrival_day_offset")}
            row.update(inbound=None, round_trip_complete=False)
            if (not all(row[key] for key in ("departureTime", "arrivalTime", "departureAirport", "arrivalAirport"))
                    and "flight_fields_unverified" not in reasons):
                reasons.append("flight_fields_unverified")
        item = new_item(url, "opencli", expected="ctrip") if url else {
            "platform": "ctrip", "original_url": None, "canonical_url": None, "retrieval_method": "opencli",
            "retrieved_at": observed_at, "field_provenance": {}, "limitations": [],
        }
        item.update(kind=command if booking else "destination_suggestion", platform_id=clean(row.get(id_key)),
                    origin_observed_at=observed_at)
        put(item, "title", title, f"ctrip.{command}.{title_key}")
        put(item, "facts", {key: value for key, value in row.items() if key != "url"}, f"ctrip.{command}.list")
        items.append(item)
        legacy.append(row)
        if len(items) == limit:
            break

    window = command == "train" and (context.get("departure_after") or context.get("departure_before"))
    if window:
        reasons.append("time_window_coverage_unverified")
    if rows and not items and not window and "query_url_date_mismatch" not in reasons:
        raise SearchError("parser_changed", "携程结果缺少有效的实体字段。")
    limitations = (
        ["列表未证实实际生效日期、可订库存或价格口径。display_price 仅为显示值，不能作为可订报价。"]
        if booking else ["仅为目的地、景点、车站或酒店联想，不含报价。"]
    )
    if command == "flight-round":
        limitations.append("仅有去程候选，返程航段与完整组合价未核实。")
    if window:
        limitations.append("只在上游有限批次内筛选时段；没有匹配时不能判定该时段无车。")
    result = batch(status="partial" if items or window or rows else "no_match", provider="opencli",
                   observed_rows=legacy, query_context=context, observed_at=observed_at,
                   limitations=limitations, reason_codes=reasons if items or window or rows else ["no_match"])
    # Distinct trains and flights legitimately share the same list URL.
    result["items"] = items
    return result


def read(command, arguments, limit, *, context, options, diagnostic=None):
    reason = None
    try:
        rows = opencli.adapter_rows("ctrip", command, *arguments, options=options, diagnostic=diagnostic)
    except SearchError as error:
        if error.code != "no_match":
            raise
        rows, reason = [], error.details.get("reason_code")
    result = normalize_rows(rows, command, limit, context=context)
    if reason:
        result["reason_codes"].append(reason)
    return result

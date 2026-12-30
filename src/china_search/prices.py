"""Local, durable listing-price samples for externally scheduled monitoring."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from statistics import median
import time

from . import marketplace
from .config import data_dir
from .core import SearchError, batch, now
from .ranking import SELLERS, Preferences

RETRY_FAILED_S = 120


def database_path():
    return data_dir() / "price-history.sqlite3"


def connect(path=None):
    path = Path(path) if path else database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS price_watches (
            id TEXT PRIMARY KEY, config TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS price_runs (
            id INTEGER PRIMARY KEY, watch_id TEXT NOT NULL, slot INTEGER NOT NULL,
            started_at TEXT NOT NULL, completed_at TEXT, result TEXT,
            UNIQUE(watch_id, slot)
        );
        CREATE INDEX IF NOT EXISTS price_run_history ON price_runs(watch_id, id DESC);
    """)
    return db


def safe_store(operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except (sqlite3.Error, OSError):
        raise SearchError("storage_unavailable", "无法读写本地价格记录，请检查本地目录权限或磁盘。") from None


def terms(values):
    if not isinstance(values, list) or len(values) > 12 or any(
        not isinstance(value, str) or not value.strip() or len(value) > 100 for value in values
    ):
        raise SearchError("invalid_input", "筛选词须为最多12项的非空字符串列表，每项最多100字。")
    return sorted({value.strip().casefold() for value in values})


def money_bound(value):
    if value is not None and (type(value) not in (int, float) or not 0 <= value <= 100000000):
        raise SearchError("invalid_input", "价格界限须为非负有限金额。")
    return value


def definition(config):
    encoded = json.dumps(config, ensure_ascii=False, sort_keys=True)
    return encoded, "watch_" + hashlib.sha256(encoded.encode()).hexdigest()[:20]


def read_market(config):
    if config["url"]:
        return marketplace.fetch_product(config["url"])
    # Watches from earlier versions took the site's first results. Changing that would look like a price change.
    prefs = Preferences(seller=config["seller"], min_price=config["min_price"], max_price=config["max_price"]) if config.get("selection") else Preferences(sort="site")
    return marketplace.search_products(config["query"], config["platform"], limit=config["sample_limit"], city=config["city"], prefs=prefs)


def watch(action, *, platform="xianyu", query=None, url=None, required_terms=None, excluded_terms=None,
          min_price=None, max_price=None, target_price=None, city=None, sample_limit=10,
          interval_minutes=1440, watch_id=None, path=None, seller=None):
    if action not in ("create", "list", "pause", "resume"):
        raise SearchError("invalid_input", "监控操作须为 create/list/pause/resume。")
    if action == "create":
        if platform not in marketplace.MARKETS or bool(query) == bool(url):
            raise SearchError("invalid_input", "请选择闲鱼、淘宝或京东，并且只提供搜索词或单一商品链接。")
        if query is not None and (not isinstance(query, str) or not query.strip() or len(query) > 250):
            raise SearchError("invalid_input", "搜索词长度须为1–250。")
        if url:
            url, actual, _ = marketplace.product_route(url)
            if actual != platform:
                raise SearchError("invalid_input", "监控平台与商品链接不一致。")
        if city is not None and (platform != "xianyu" or url or not isinstance(city, str) or not city.strip() or len(city) > 100):
            raise SearchError("invalid_input", "城市筛选仅支持闲鱼关键词监控。")
        if type(sample_limit) is not int or not 1 <= sample_limit <= 20:
            raise SearchError("invalid_input", "每次样本须为1–20条。")
        if type(interval_minutes) is not int or not 60 <= interval_minutes <= 10080:
            raise SearchError("invalid_input", "采样间隔须为60–10080分钟。")
        low, high, target = map(money_bound, (min_price, max_price, target_price))
        if low is not None and high is not None and low > high:
            raise SearchError("invalid_input", "最低价不能高于最高价。")
        config = dict(platform=platform, query=query.strip() if query else None, url=url,
                      required_terms=terms(required_terms or []), excluded_terms=terms(excluded_terms or []),
                      min_price=low, max_price=high, target_price=target, city=city.strip() if city else None,
                      sample_limit=sample_limit, interval_minutes=interval_minutes)
        if seller is not None and (url or seller not in SELLERS[platform]):
            raise SearchError("invalid_input", "卖家条件仅适用于关键词监控，该平台支持：" + "、".join(SELLERS[platform]) + "。")
        encoded, watch_id = definition(config)
        if query:
            earlier = watch_id
            encoded, watch_id = definition({**config, "seller": seller or ("personal" if platform == "xianyu" else "any"), "selection": "matched"})
    with closing(connect(path)) as db:
        if action == "create" and query and seller is None and db.execute("SELECT 1 FROM price_watches WHERE id=?", (earlier,)).fetchone():
            # The same watch from an earlier version keeps its ID, its history and its way of sampling.
            watch_id = earlier
        elif action == "create":
            db.execute("INSERT OR IGNORE INTO price_watches(id, config, created_at) VALUES (?, ?, ?)",
                       (watch_id, encoded, now()))
        elif action in ("pause", "resume"):
            if db.execute("UPDATE price_watches SET active=? WHERE id=?", (action == "resume", watch_id)).rowcount == 0:
                raise SearchError("invalid_input", "未找到该监控 ID。")
        sql = "SELECT * FROM price_watches"
        rows = db.execute(sql + " ORDER BY created_at DESC LIMIT 100" if action == "list" else sql + " WHERE id=?",
                          () if action == "list" else (watch_id,)).fetchall()
    watches = [dict(watch_id=row["id"], active=bool(row["active"]), created_at=row["created_at"],
                    **json.loads(row["config"])) for row in rows]
    return batch(watches=watches, scheduling="external_scheduler_required",
                 message="监控定义已保存在本机。实际采样由 price_sample 调用，定时运行需由宿主任务调度。")


def history(watch_id, *, limit=30, path=None):
    if type(limit) is not int or not 1 <= limit <= 100:
        raise SearchError("invalid_input", "历史条数须为1–100。")
    with closing(connect(path)) as db:
        watch = db.execute("SELECT config, active FROM price_watches WHERE id=?", (watch_id,)).fetchone()
        if watch is None:
            raise SearchError("invalid_input", "未找到该监控 ID。")
        rows = db.execute("SELECT * FROM price_runs WHERE watch_id=? ORDER BY id DESC LIMIT ?", (watch_id, limit)).fetchall()
    runs = [json.loads(row["result"]) if row["result"] else
            {"status": "running", "observed_at": row["started_at"], "snapshot_id": row["id"]} for row in rows]
    return batch(watch_id=watch_id, active=bool(watch["active"]), definition=json.loads(watch["config"]), runs=runs,
                 history_scope="collected_samples_only",
                 limitations=["历史从首次采样开始，运行失败保留缺口。挂牌价样本不等于成交行情。"])


def summarize(result, config, previous):
    included, excluded = [], []
    for item in result.get("items", []):
        title = item["title"].casefold()
        quote = item.get("facts", {}).get("display_price", {})
        value = quote.get("amount")
        reason = None
        if any(word not in title for word in config["required_terms"]):
            reason = "required_term_missing"
        elif any(word in title for word in config["excluded_terms"]):
            reason = "excluded_term"
        elif config.get("selection") and (notes := item.get("assessment") or {}) and (notes.get("suspicious") or notes.get("variant") or notes.get("relevance", 1) < 0.45):
            reason = notes.get("suspicious") or ("other_variant" if notes.get("variant") else "not_relevant")
        elif value is None:
            reason = "price_unverified"
        elif config["min_price"] is not None and value < config["min_price"]:
            reason = "below_min_price"
        elif config["max_price"] is not None and value > config["max_price"]:
            reason = "above_max_price"
        record = {"platform_id": item["platform_id"], "url": item["canonical_url"], "title": item["title"],
                  "amount": value, "currency": "CNY", "price_basis": quote.get("basis"),
                  "condition": item.get("facts", {}).get("condition")}
        if reason:
            excluded.append({**record, "reason": reason})
        else:
            included.append(record)
    amounts = [item["amount"] for item in included]
    prior = {item["platform_id"]: item for item in previous.get("observations", [])} if previous else {}
    changes = []
    for item in included:
        earlier = prior.get(item["platform_id"])
        comparable = earlier and all(earlier.get(key) == item.get(key) for key in ("title", "condition", "price_basis"))
        if comparable and earlier["amount"] != item["amount"]:
            changes.append({"url": item["url"], "platform_id": item["platform_id"], "before": earlier["amount"],
                            "after": item["amount"], "delta": round(item["amount"] - earlier["amount"], 2)})
    stats = {"sample_size": len(amounts), "min": min(amounts) if amounts else None,
             "max": max(amounts) if amounts else None, "median": median(amounts) if amounts else None}
    previous_median = previous.get("statistics", {}).get("median") if previous else None
    return {"observations": included, "excluded": excluded, "statistics": stats,
            "comparison": {"previous_observed_at": previous.get("observed_at") if previous else None,
                           "same_listing_changes": changes,
                           "sample_median_delta": round(stats["median"] - previous_median, 2)
                           if stats["median"] is not None and previous_median is not None else None,
                           "new_listing_count": sum(item["platform_id"] not in prior for item in included)},
            "target_hits": [item for item in included if config["target_price"] is not None
                            and item["amount"] <= config["target_price"]]}


def sample(watch_id, *, path=None):
    seconds = time.time()
    observed_at = datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="seconds")
    with closing(connect(path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            row = db.execute("SELECT * FROM price_watches WHERE id=?", (watch_id,)).fetchone()
            if row is None:
                raise SearchError("invalid_input", "未找到该监控 ID。")
            if not row["active"]:
                raise SearchError("watch_paused", "该价格监控已暂停。")
            config = json.loads(row["config"])
            slot = int(seconds // (config["interval_minutes"] * 60))
            existing = db.execute("SELECT * FROM price_runs WHERE watch_id=? ORDER BY id DESC LIMIT 1",
                                  (watch_id,)).fetchone()
            if existing and not existing["result"]:
                if seconds - datetime.fromisoformat(existing["started_at"]).timestamp() < 300:
                    raise SearchError("busy", "上次采样尚未完成，当前请求已停止。")
                interrupted = batch(status="interrupted", observations=[], observed_at=existing["started_at"],
                                    snapshot_id=existing["id"], watch_id=watch_id, reason_codes=["previous_run_interrupted"])
                db.execute("UPDATE price_runs SET completed_at=?,result=? WHERE id=?",
                           (now(), json.dumps(interrupted), existing["id"]))
                existing = db.execute("SELECT * FROM price_runs WHERE id=?", (existing["id"],)).fetchone()
            # A failed run collected nothing. Let it be repeated soon instead of blocking the whole interval.
            failed = existing and json.loads(existing["result"]).get("status") not in ("partial", "insufficient_samples")
            retry = failed and seconds - datetime.fromisoformat(existing["started_at"]).timestamp() >= RETRY_FAILED_S
            # A full interval since the previous start also guards slot boundaries.
            if existing and not retry and (existing["slot"] == slot or seconds -
                    datetime.fromisoformat(existing["started_at"]).timestamp() < config["interval_minutes"] * 60):
                result = json.loads(existing["result"])
                result.update(cached=True, is_new_observation=False)
                db.execute("COMMIT")
                return result
            if retry and existing["slot"] == slot:
                snapshot_id = existing["id"]
                db.execute("UPDATE price_runs SET started_at=?, completed_at=NULL, result=NULL WHERE id=?", (observed_at, snapshot_id))
            else:
                snapshot_id = db.execute("INSERT INTO price_runs(watch_id,slot,started_at) VALUES (?,?,?)",
                                         (watch_id, slot, observed_at)).lastrowid
            previous_rows = db.execute("SELECT result FROM price_runs WHERE watch_id=? AND result IS NOT NULL "
                                       "ORDER BY id DESC LIMIT 100", (watch_id,)).fetchall()
            previous = next((result for value in previous_rows if
                             (result := json.loads(value["result"])).get("observations")), None)
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
    try:
        response = read_market(config)
        summary = summarize(response, config, previous)
        result = batch(status="partial" if summary["observations"] else "insufficient_samples",
                       reason_codes=["listing_price_sample"] if summary["observations"] else ["no_usable_price_samples"],
                       source_status=response["status"], **summary)
    except SearchError as error:
        result = batch(status=error.code, reason_codes=[error.code],
                       errors=[{"code": error.code, "message": error.message}], observations=[])
    except BaseException:
        with closing(connect(path)) as db:
            db.execute("UPDATE price_runs SET completed_at=?, result=? WHERE id=?",
                       (now(), json.dumps({"status": "interrupted", "observations": [], "observed_at": observed_at}), snapshot_id))
        raise
    result.update(watch_id=watch_id, snapshot_id=snapshot_id, observed_at=observed_at,
                  completed_at=now(), cached=False, is_new_observation=True,
                  price_kind="asking_price" if config["platform"] == "xianyu" else "displayed_price",
                  limitations=["仅是这次筛选后的挂牌/展示价样本，样本中位数变化可能由候选更替导致。",
                               "同链接改价单独列出，商品消失不判为售出。规格、成色、运费与优惠需人工核实。"])
    with closing(connect(path)) as db:
        db.execute("UPDATE price_runs SET completed_at=?, result=? WHERE id=?",
                   (result["completed_at"], json.dumps(result, ensure_ascii=False, allow_nan=False), snapshot_id))
    return result

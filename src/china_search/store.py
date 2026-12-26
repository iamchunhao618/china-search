"""Small local cache of finished, already sanitized results.

It answers repeats without touching the site, and gives an earlier answer, clearly marked,
when a live read fails. Storage problems never fail a search.
"""
from __future__ import annotations

from contextlib import closing
from functools import wraps
import hashlib
import json
import logging
import sqlite3
import time

from .config import data_dir, enabled

logger = logging.getLogger(__name__)
FRESH_S = 600
STALE_S = 86400
KEEP_S = 30 * 86400
KEEP_ROWS = 500


def database_path():
    return data_dir() / "search-cache.sqlite3"


def connect():
    path = database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=5, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS results (
            key TEXT PRIMARY KEY, operation TEXT NOT NULL, platform TEXT NOT NULL, label TEXT NOT NULL,
            arguments TEXT NOT NULL, created_at REAL NOT NULL, status TEXT NOT NULL, items INTEGER NOT NULL, result TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS result_age ON results(created_at DESC);
        CREATE TABLE IF NOT EXISTS notes (note_id TEXT PRIMARY KEY, query TEXT NOT NULL, seen_at REAL NOT NULL);
    """)
    return db


def optional(default=None):
    """Turn a storage fault or a disabled cache into the default value."""
    def decorate(function):
        @wraps(function)
        def call(*args, **kwargs):
            if not enabled("CHINA_SEARCH_CACHE"):
                return default() if callable(default) else default
            try:
                return function(*args, **kwargs)
            except (sqlite3.Error, OSError, ValueError) as error:
                logger.warning("search cache unavailable: %s", type(error).__name__)
                return default() if callable(default) else default
        return call
    return decorate


def cache_key(operation, arguments):
    encoded = json.dumps([operation, arguments], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(encoded.encode()).hexdigest()


@optional()
def load(key, max_age=FRESH_S):
    """Return (result, age in seconds) or None."""
    with closing(connect()) as db:
        row = db.execute("SELECT result, created_at FROM results WHERE key=?", (key,)).fetchone()
    if row is None:
        return None
    age = max(0, time.time() - row["created_at"])
    return (json.loads(row["result"]), round(age)) if age <= max_age else None


@optional()
def save(key, operation, platform, label, arguments, result):
    with closing(connect()) as db:
        db.execute("INSERT OR REPLACE INTO results VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (key, operation, platform, label, json.dumps(arguments, ensure_ascii=False), time.time(), result["status"],
                    len(result.get("items", [])), json.dumps(result, ensure_ascii=False)))
        db.execute("DELETE FROM results WHERE created_at < ? OR key NOT IN "
                   "(SELECT key FROM results ORDER BY created_at DESC LIMIT ?)", (time.time() - KEEP_S, KEEP_ROWS))
        db.execute("DELETE FROM notes WHERE seen_at < ?", (time.time() - KEEP_S,))


@optional(list)
def recent(limit=40):
    with closing(connect()) as db:
        rows = db.execute("SELECT key AS id, operation, platform, label, arguments, created_at, status, items FROM results "
                          "WHERE operation='search' ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [{**dict(row), "arguments": json.loads(row["arguments"])} for row in rows]


@optional(0)
def clear():
    with closing(connect()) as db:
        removed = db.execute("DELETE FROM results").rowcount
        db.execute("DELETE FROM notes")
        db.execute("VACUUM")
    return removed


@optional()
def remember_notes(note_ids, query):
    with closing(connect()) as db:
        db.executemany("INSERT OR REPLACE INTO notes VALUES (?, ?, ?)", [(note_id, query, time.time()) for note_id in note_ids])


@optional()
def note_query(note_id):
    with closing(connect()) as db:
        row = db.execute("SELECT query FROM notes WHERE note_id=?", (note_id,)).fetchone()
    return row["query"] if row else None

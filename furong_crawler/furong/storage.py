"""SQLite 持久化：原始页快照、原始条目、清洗记录、断点状态、运行记录。"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from .utils import now_str

SCHEMA = """
CREATE TABLE IF NOT EXISTS raw_pages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,
    task TEXT NOT NULL,
    page INTEGER NOT NULL DEFAULT 0,
    url TEXT NOT NULL,
    http_status INTEGER,
    bytes INTEGER,
    sha256 TEXT,
    file_path TEXT,
    fetched_at TEXT,
    note TEXT,
    UNIQUE(platform, task, page, url)
);

CREATE TABLE IF NOT EXISTS raw_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,
    data_type TEXT NOT NULL,
    source_key TEXT NOT NULL,
    url TEXT,
    fetched_at TEXT,
    payload TEXT,
    UNIQUE(platform, source_key)
);

CREATE TABLE IF NOT EXISTS reviews (
    record_id TEXT PRIMARY KEY,
    platform TEXT NOT NULL,
    data_type TEXT NOT NULL,
    scenic_name TEXT,
    product_name TEXT,
    title TEXT,
    body TEXT,
    body_len INTEGER,
    scoped_body TEXT,
    publish_date TEXT,
    year INTEGER,
    rating REAL,
    rating_scale TEXT,
    author TEXT,
    source_url TEXT,
    source_locator TEXT,
    external_id TEXT,
    images INTEGER,
    collected_at TEXT,
    text_hash TEXT,
    simhash TEXT,
    relevance REAL,
    is_relevant INTEGER,
    scope TEXT,
    matched_keywords TEXT,
    quality_flags TEXT,
    is_duplicate INTEGER DEFAULT 0,
    duplicate_of TEXT,
    raw_id INTEGER
);

CREATE INDEX IF NOT EXISTS idx_reviews_platform ON reviews(platform);
CREATE INDEX IF NOT EXISTS idx_reviews_year ON reviews(year);
CREATE INDEX IF NOT EXISTS idx_reviews_hash ON reviews(text_hash);
CREATE INDEX IF NOT EXISTS idx_reviews_dup ON reviews(is_duplicate, is_relevant);

CREATE TABLE IF NOT EXISTS crawl_state (
    platform TEXT NOT NULL,
    task TEXT NOT NULL,
    cursor_page INTEGER DEFAULT 0,
    total_pages INTEGER DEFAULT 0,
    total_items INTEGER DEFAULT 0,
    items_saved INTEGER DEFAULT 0,
    status TEXT DEFAULT 'pending',
    updated_at TEXT,
    note TEXT,
    PRIMARY KEY (platform, task)
);

CREATE TABLE IF NOT EXISTS platform_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT,
    task TEXT,
    started_at TEXT,
    finished_at TEXT,
    requests INTEGER DEFAULT 0,
    failures INTEGER DEFAULT 0,
    items INTEGER DEFAULT 0,
    new_items INTEGER DEFAULT 0,
    duplicates INTEGER DEFAULT 0,
    status TEXT,
    note TEXT
);

CREATE TABLE IF NOT EXISTS platform_probe (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT,
    url TEXT,
    status_code INTEGER,
    bytes INTEGER,
    ok INTEGER,
    reason TEXT,
    checked_at TEXT
);

CREATE TABLE IF NOT EXISTS verifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id TEXT,
    checked_at TEXT,
    ok INTEGER,
    detail TEXT
);
"""


class Store:
    def __init__(self, db_path: str | Path):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")

    def init_schema(self) -> None:
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ---------- 原始页 ----------
    def save_raw_page(self, *, platform: str, task: str, page: int, url: str,
                      http_status: int, data: bytes, sha256: str,
                      file_path: str, fetched_at: str, note: str = "") -> None:
        self.conn.execute(
            """INSERT INTO raw_pages(platform, task, page, url, http_status, bytes, sha256, file_path, fetched_at, note)
               VALUES(?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(platform, task, page, url) DO UPDATE SET
                 http_status=excluded.http_status, bytes=excluded.bytes, sha256=excluded.sha256,
                 file_path=excluded.file_path, fetched_at=excluded.fetched_at, note=excluded.note""",
            (platform, task, page, url, http_status, len(data), sha256, file_path, fetched_at, note),
        )
        self.conn.commit()

    # ---------- 原始条目 ----------
    def save_raw_item(self, *, platform: str, data_type: str, source_key: str,
                      url: str, payload: dict[str, Any], fetched_at: str) -> int:
        self.conn.execute(
            """INSERT INTO raw_items(platform, data_type, source_key, url, fetched_at, payload)
               VALUES(?,?,?,?,?,?)
               ON CONFLICT(platform, source_key) DO UPDATE SET
                 payload=excluded.payload, fetched_at=excluded.fetched_at, url=excluded.url""",
            (platform, data_type, source_key, url, fetched_at,
             json.dumps(payload, ensure_ascii=False)),
        )
        self.conn.commit()
        row = self.conn.execute(
            "SELECT id FROM raw_items WHERE platform=? AND source_key=?",
            (platform, source_key),
        ).fetchone()
        return int(row["id"])

    # ---------- 清洗记录 ----------
    def upsert_review(self, rec: dict[str, Any]) -> None:
        cols = [
            "record_id", "platform", "data_type", "scenic_name", "product_name", "title",
            "body", "body_len", "scoped_body", "publish_date", "year", "rating",
            "rating_scale", "author", "source_url", "source_locator", "external_id",
            "images", "collected_at", "text_hash", "simhash", "relevance", "is_relevant",
            "scope", "matched_keywords", "quality_flags", "raw_id",
        ]
        values = [rec.get(c) for c in cols]
        placeholders = ",".join("?" for _ in cols)
        updates = ",".join(f"{c}=excluded.{c}" for c in cols if c != "record_id")
        self.conn.execute(
            f"INSERT INTO reviews({','.join(cols)}) VALUES({placeholders}) "
            f"ON CONFLICT(record_id) DO UPDATE SET {updates}",
            values,
        )
        self.conn.commit()

    def review_exists(self, platform: str, external_id: str) -> bool:
        if not external_id:
            return False
        row = self.conn.execute(
            "SELECT 1 FROM reviews WHERE platform=? AND external_id=? LIMIT 1",
            (platform, external_id),
        ).fetchone()
        return row is not None

    def record_exists(self, record_id: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM reviews WHERE record_id=? LIMIT 1", (record_id,)
        ).fetchone()
        return row is not None

    def body_hash_exists(self, text_hash: str) -> str | None:
        row = self.conn.execute(
            "SELECT record_id FROM reviews WHERE text_hash=? ORDER BY body_len DESC LIMIT 1",
            (text_hash,),
        ).fetchone()
        return row["record_id"] if row else None

    def source_url_exists(self, url: str) -> bool:
        if not url:
            return False
        row = self.conn.execute(
            "SELECT 1 FROM reviews WHERE source_url=? LIMIT 1", (url,)
        ).fetchone()
        return row is not None

    def all_reviews(self) -> list[sqlite3.Row]:
        return list(self.conn.execute("SELECT * FROM reviews ORDER BY collected_at, record_id"))

    def update_dedupe(self, record_id: str, is_duplicate: int, duplicate_of: str | None) -> None:
        self.conn.execute(
            "UPDATE reviews SET is_duplicate=?, duplicate_of=? WHERE record_id=?",
            (is_duplicate, duplicate_of, record_id),
        )

    def update_data_type(self, record_id: str, data_type: str) -> None:
        self.conn.execute(
            "UPDATE reviews SET data_type=? WHERE record_id=?", (data_type, record_id)
        )

    def update_analysis(self, record_id: str, *, relevance: float, is_relevant: int,
                        scope: str, matched_keywords: str, scoped_body: str,
                        quality_flags: str) -> None:
        self.conn.execute(
            """UPDATE reviews SET relevance=?, is_relevant=?, scope=?, matched_keywords=?,
               scoped_body=?, quality_flags=? WHERE record_id=?""",
            (relevance, is_relevant, scope, matched_keywords, scoped_body,
             quality_flags, record_id),
        )

    def commit(self) -> None:
        self.conn.commit()

    # ---------- 断点 ----------
    def get_state(self, platform: str, task: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM crawl_state WHERE platform=? AND task=?", (platform, task)
        ).fetchone()
        return dict(row) if row else None

    def set_state(self, *, platform: str, task: str, cursor_page: int, total_pages: int,
                  total_items: int, items_saved: int, status: str = "running",
                  note: str = "") -> None:
        self.conn.execute(
            """INSERT INTO crawl_state(platform, task, cursor_page, total_pages, total_items, items_saved, status, updated_at, note)
               VALUES(?,?,?,?,?,?,?,?,?)
               ON CONFLICT(platform, task) DO UPDATE SET
                 cursor_page=excluded.cursor_page, total_pages=excluded.total_pages,
                 total_items=excluded.total_items, items_saved=excluded.items_saved,
                 status=excluded.status, updated_at=excluded.updated_at, note=excluded.note""",
            (platform, task, cursor_page, total_pages, total_items, items_saved, status, now_str(), note),
        )
        self.conn.commit()

    def all_states(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM crawl_state ORDER BY platform, task")]

    # ---------- 运行记录 ----------
    def start_run(self, platform: str, task: str) -> int:
        cur = self.conn.execute(
            "INSERT INTO platform_runs(platform, task, started_at, status) VALUES(?,?,?,'running')",
            (platform, task, now_str()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def finish_run(self, run_id: int, *, requests: int, failures: int, items: int,
                   new_items: int, duplicates: int, status: str, note: str = "") -> None:
        self.conn.execute(
            """UPDATE platform_runs SET finished_at=?, requests=?, failures=?, items=?,
               new_items=?, duplicates=?, status=?, note=? WHERE id=?""",
            (now_str(), requests, failures, items, new_items, duplicates, status, note, run_id),
        )
        self.conn.commit()

    # ---------- 探测 / 核验 ----------
    def add_probe(self, *, name: str, url: str, status_code: int | None, size: int,
                  ok: bool, reason: str) -> None:
        self.conn.execute(
            "INSERT INTO platform_probe(name, url, status_code, bytes, ok, reason, checked_at) VALUES(?,?,?,?,?,?,?)",
            (name, url, status_code, size, 1 if ok else 0, reason, now_str()),
        )
        self.conn.commit()

    def add_verification(self, record_id: str, ok: bool, detail: str) -> None:
        self.conn.execute(
            "INSERT INTO verifications(record_id, checked_at, ok, detail) VALUES(?,?,?,?)",
            (record_id, now_str(), 1 if ok else 0, detail),
        )
        self.conn.commit()

    # ---------- 统计 ----------
    def query(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        return list(self.conn.execute(sql, tuple(params)))

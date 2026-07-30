"""Слой SQLite lidGen: схема, доступ, хелперы очереди. stdlib sqlite3 (WAL).

Таблицы: clients, sources, queue, leads_log, events_log.
Очередь — сердце продукта: буфер лидов с retry и идемпотентностью.
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any, Iterable, Optional

SCHEMA = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS clients (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    client_key    TEXT NOT NULL UNIQUE,      -- публичный ключ в URL
    name          TEXT NOT NULL DEFAULT '',
    b24_base_url  TEXT NOT NULL DEFAULT '',  -- https://portal.bitrix24.ru или свой домен (коробка)
    b24_webhook   TEXT NOT NULL DEFAULT '',  -- входящий вебхук /rest/{user}/{token}/
    b24_out_token TEXT NOT NULL DEFAULT '',  -- application_token исходящих событий
    active        INTEGER NOT NULL DEFAULT 1,
    created_at    INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS sources (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id    INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    source_type  TEXT NOT NULL,              -- tilda|jivo|vk|direct|calltouch|custom
    token        TEXT NOT NULL DEFAULT '',   -- токен источника в URL /ingress
    field_map    TEXT NOT NULL DEFAULT '{}', -- маппинг полей → Lead{}
    active       INTEGER NOT NULL DEFAULT 1,
    UNIQUE(client_id, source_type, token)
);

CREATE TABLE IF NOT EXISTS queue (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id    INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    client_id    INTEGER NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    external_id  TEXT NOT NULL DEFAULT '',   -- tranid/request_id/callId (дедуп)
    raw_payload  TEXT NOT NULL DEFAULT '',   -- сырое тело (для переигровки)
    norm_json    TEXT NOT NULL DEFAULT '',   -- нормализованный Lead{}
    status       TEXT NOT NULL DEFAULT 'new',-- new|normalized|duplicate|delivering|delivered|dead
    attempts     INTEGER NOT NULL DEFAULT 0,
    next_attempt INTEGER NOT NULL DEFAULT 0,
    last_error   TEXT NOT NULL DEFAULT '',
    created_at   INTEGER NOT NULL,
    delivered_at INTEGER,
    UNIQUE(source_id, external_id)           -- идемпотентность по внешнему ID
);
CREATE INDEX IF NOT EXISTS idx_queue_status_next ON queue(status, next_attempt);
CREATE INDEX IF NOT EXISTS idx_queue_client ON queue(client_id, status);

CREATE TABLE IF NOT EXISTS leads_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id   INTEGER NOT NULL,
    source_id   INTEGER NOT NULL DEFAULT 0,
    source_name TEXT NOT NULL DEFAULT '',
    action      TEXT NOT NULL,               -- received|duplicate|delivered|failed|dead
    phone_hash  TEXT NOT NULL DEFAULT '',
    details     TEXT NOT NULL DEFAULT '',
    ts          INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_log_client_ts ON leads_log(client_id, ts);

CREATE TABLE IF NOT EXISTS events_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id  INTEGER NOT NULL,
    event      TEXT NOT NULL,                -- ONCRMLEADADD/UPDATE/DELETE/...
    entity_id  TEXT NOT NULL DEFAULT '',
    payload    TEXT NOT NULL DEFAULT '',
    ts         INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_client_ts ON events_log(client_id, ts);
"""


def connect(db_path: str) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(db_path: str) -> None:
    conn = connect(db_path)
    try:
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


class DB:
    def __init__(self, db_path: str):
        self.conn = connect(db_path)

    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        cur = self.conn.execute(sql, tuple(params))
        self.conn.commit()
        return cur

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        return list(self.conn.execute(sql, tuple(params)))

    def query_one(self, sql: str, params: Iterable[Any] = ()) -> Optional[sqlite3.Row]:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    # --- clients / sources ---
    def get_client_by_key(self, client_key: str) -> Optional[sqlite3.Row]:
        return self.query_one(
            "SELECT * FROM clients WHERE client_key=? AND active=1", (client_key,))

    def get_source(self, client_id: int, source_type: str, token: str) -> Optional[sqlite3.Row]:
        return self.query_one(
            "SELECT * FROM sources WHERE client_id=? AND source_type=? AND token=? AND active=1",
            (client_id, source_type, token))

    # --- queue ---
    def enqueue(self, source_id: int, client_id: int, external_id: str,
                raw_payload: str, next_attempt: int) -> tuple[bool, int]:
        """Кладёт сырой лид в очередь. Возвращает (вставлен?, id). Идемпотентно."""
        now = int(time.time())
        cur = self.execute(
            "INSERT OR IGNORE INTO queue(source_id, client_id, external_id, raw_payload,"
            " status, attempts, next_attempt, created_at) VALUES(?,?,?,?, 'new', 0, ?, ?)",
            (source_id, client_id, external_id, raw_payload, next_attempt, now))
        inserted = bool(cur.rowcount)
        if inserted:
            return True, cur.lastrowid
        row = self.query_one(
            "SELECT id FROM queue WHERE source_id=? AND external_id=?",
            (source_id, external_id))
        return False, (row["id"] if row else 0)

    def due_items(self, status: str, limit: int = 50) -> list[sqlite3.Row]:
        now = int(time.time())
        return self.query(
            "SELECT * FROM queue WHERE status=? AND next_attempt<=? ORDER BY next_attempt LIMIT ?",
            (status, now, limit))

    def set_status(self, qid: int, status: str, **fields) -> None:
        parts, params = ["status=?"], [status]
        for k, v in fields.items():
            parts.append(f"{k}=?")
            params.append(v)
        params.append(qid)
        self.execute(f"UPDATE queue SET {', '.join(parts)} WHERE id=?", params)

    def log_lead(self, client_id: int, source_id: int, source_name: str,
                 action: str, phone_hash: str = "", details: str = "") -> None:
        self.execute(
            "INSERT INTO leads_log(client_id, source_id, source_name, action, phone_hash, details, ts)"
            " VALUES(?,?,?,?,?,?,?)",
            (client_id, source_id, source_name, action, phone_hash, details, int(time.time())))

    def log_event(self, client_id: int, event: str, entity_id: str, payload: str) -> None:
        self.execute(
            "INSERT INTO events_log(client_id, event, entity_id, payload, ts) VALUES(?,?,?,?,?)",
            (client_id, event, entity_id, payload, int(time.time())))

    def close(self) -> None:
        self.conn.close()

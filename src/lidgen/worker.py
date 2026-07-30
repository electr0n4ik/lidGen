"""Воркер очереди lidGen: нормализация → анти-дубль → доставка в Б24 с retry.

Отдельный процесс от приёмника: вся логика асинхронна (приёмник отвечает <1 сек).
"""
from __future__ import annotations

import hashlib
import json
import logging
import time

from .adapters import normalize
from .b24 import B24Client, B24Error
from .config import Config
from .db import DB

log = logging.getLogger("lidgen.worker")


def _phone_hash(phone: str) -> str:
    return hashlib.sha256(phone.encode()).hexdigest()[:16] if phone else ""


class Worker:
    def __init__(self, cfg: Config, db: DB):
        self.cfg = cfg
        self.db = db
        self._b24: dict[int, B24Client] = {}

    def _client(self, client_row) -> B24Client:
        cid = client_row["id"]
        if cid not in self._b24:
            self._b24[cid] = B24Client(client_row["b24_webhook"], self.cfg.b24_rate_per_sec)
        return self._b24[cid]

    def process_new(self) -> int:
        """Нормализует сырые лиды из очереди. Возвращает число обработанных."""
        done = 0
        for item in self.db.due_items("new"):
            src = self.db.query_one("SELECT * FROM sources WHERE id=?", (item["source_id"],))
            if not src:
                self.db.set_status(item["id"], "dead", last_error="source deleted")
                continue
            try:
                raw = json.loads(item["raw_payload"])
                field_map = json.loads(src["field_map"] or "{}")
                lead, ext = normalize(src["source_type"], raw, field_map)
                self.db.set_status(item["id"], "normalized", norm_json=json.dumps(lead, ensure_ascii=False))
                self.db.log_lead(item["client_id"], src["id"], src["source_type"],
                                 "received", _phone_hash(lead.get("phone", "")))
                done += 1
            except Exception as e:
                self.db.set_status(item["id"], "dead", last_error=f"normalize: {e}")
                self.db.log_lead(item["client_id"], src["id"], src["source_type"], "failed", details=str(e))
        return done

    def process_delivery(self) -> int:
        """Доставляет нормализованные лиды в Б24 с анти-дублем и retry."""
        done = 0
        for item in self.db.due_items("normalized"):
            client = self.db.query_one("SELECT * FROM clients WHERE id=?", (item["client_id"],))
            if not client or not client["b24_webhook"]:
                self.db.set_status(item["id"], "dead", last_error="no b24_webhook")
                continue
            src = self.db.query_one("SELECT source_type FROM sources WHERE id=?", (item["source_id"],))
            source_name = src["source_type"] if src else ""
            try:
                lead = json.loads(item["norm_json"])
            except Exception:
                self.db.set_status(item["id"], "dead", last_error="bad norm_json")
                continue

            b24 = self._client(client)
            try:
                # АНТИ-ДУБЛЬ ДО СОЗДАНИЯ
                if b24.find_duplicate(lead.get("phone", ""), lead.get("email", "")):
                    self.db.set_status(item["id"], "duplicate")
                    self.db.log_lead(item["client_id"], item["source_id"], source_name,
                                     "duplicate", _phone_hash(lead.get("phone", "")))
                    done += 1
                    continue
                lead_id = b24.create_lead(lead, source_name)
                self.db.set_status(item["id"], "delivered", delivered_at=int(time.time()))
                self.db.log_lead(item["client_id"], item["source_id"], source_name,
                                 "delivered", _phone_hash(lead.get("phone", "")),
                                 details=f"b24_lead_id={lead_id}")
                done += 1
            except B24Error as e:
                attempts = item["attempts"] + 1
                if e.retryable and attempts < self.cfg.max_attempts:
                    backoff = self.cfg.retry_base_sec * (2 ** (attempts - 1))
                    self.db.set_status(item["id"], "normalized",
                                       attempts=attempts, next_attempt=int(time.time()) + backoff,
                                       last_error=str(e))
                else:
                    self.db.set_status(item["id"], "dead", attempts=attempts, last_error=str(e))
                    self.db.log_lead(item["client_id"], item["source_id"], source_name,
                                     "dead", details=str(e))
        return done

    def tick(self) -> None:
        try:
            self.process_new()
        except Exception as e:
            log.exception("process_new error: %s", e)
        try:
            self.process_delivery()
        except Exception as e:
            log.exception("process_delivery error: %s", e)


def run(cfg: Config) -> None:
    from .db import init_db
    init_db(cfg.db_path)
    db = DB(cfg.db_path)
    w = Worker(cfg, db)
    log.info("worker started; tick %ss", cfg.worker_tick_sec)
    while True:
        w.tick()
        time.sleep(cfg.worker_tick_sec)

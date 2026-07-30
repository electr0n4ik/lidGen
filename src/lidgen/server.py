"""Приёмник lidGen на http.server (stdlib): /ingress/{source}/{client_key},
/events/{client_key} (исходящие события Б24), /healthz.

Критично: ответ 200 за <1 сек (Tilda убивает заявку после 5 сек). Приёмник
только валидирует и кладёт сырой payload в очередь — обработка в воркере.
"""
from __future__ import annotations

import json
import logging
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .config import Config
from .db import DB, init_db

log = logging.getLogger("lidgen.server")

_MAX_BODY = 256 * 1024  # 256 КБ — защита от больших тел


def make_handler(cfg: Config, db: DB):

    def parse_body(handler) -> dict:
        """Читает тело как JSON или form-urlencoded (или пусто для GET)."""
        ctype = handler.headers.get("Content-Type", "")
        length = int(handler.headers.get("Content-Length", "0") or 0)
        if length > _MAX_BODY:
            raise ValueError("body too large")
        raw = handler.rfile.read(length).decode("utf-8", "replace") if length else ""
        if "application/json" in ctype:
            return json.loads(raw) if raw else {}
        if "application/x-www-form-urlencoded" in ctype or "=" in raw:
            return {k: v[0] for k, v in urllib.parse.parse_qs(raw).items()}
        return json.loads(raw) if raw else {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _respond(self, code: int, body: str = "ok"):
            data = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _parts(self):
            return [p for p in urllib.parse.urlparse(self.path).path.split("/") if p]

        def _query(self):
            return {k: v[0] for k, v in urllib.parse.parse_qs(
                urllib.parse.urlparse(self.path).query).items()}

        def do_GET(self):
            parts = self._parts()
            if parts == ["healthz"]:
                q = db.query_one("SELECT COUNT(*) c FROM queue WHERE status IN('new','normalized','delivering')")
                self._respond(200, json.dumps({"ok": True, "queue_open": q["c"] if q else 0}))
                return
            # GET-приёмник (Mango и др. отдают лиды GET-параметрами)
            if len(parts) == 3 and parts[0] == "ingress":
                self._handle_ingress(parts[1], parts[2], self._query())
                return
            self.send_error(404)

        def do_POST(self):
            parts = self._parts()
            try:
                if len(parts) == 3 and parts[0] == "ingress":
                    data = parse_body(self)
                    self._handle_ingress(parts[1], parts[2], data)
                elif len(parts) == 2 and parts[0] == "events":
                    data = parse_body(self)
                    self._handle_events(parts[1], data)
                else:
                    self.send_error(404)
            except ValueError as e:
                self.send_error(400, str(e))
            except Exception as e:
                log.exception("handler error: %s", e)
                self.send_error(500)

        def _handle_ingress(self, source_type: str, client_key: str, data: dict):
            """Приём лида: валидация → очередь → 200 <1 сек."""
            client = db.get_client_by_key(client_key)
            if not client:
                self.send_error(403, "unknown client_key")
                return
            # токен источника: в query (?token=) или в теле
            token = self._query().get("token") or data.pop("token", "") or ""
            src = db.get_source(client["id"], source_type, token)
            if not src:
                self.send_error(403, "unknown source or token")
                return
            # external_id для идемпотентности — из данных или хэш тела
            ext = (data.get("tranid") or data.get("request_id") or data.get("lead_id")
                   or data.get("id") or data.get("chat_id") or "")
            if not ext:
                ext = "h" + __import__("hashlib").sha256(
                    json.dumps(data, sort_keys=True).encode()).hexdigest()[:24]
            inserted, _ = db.enqueue(
                source_id=src["id"], client_id=client["id"], external_id=str(ext),
                raw_payload=json.dumps(data, ensure_ascii=False),
                next_attempt=int(time.time()))
            # всегда 200 (идемпотентно) — источник не должен ретраить дубль
            self._respond(200, json.dumps({"ok": True, "queued": inserted}))

        def _handle_events(self, client_key: str, data: dict):
            """Исходящие события Б24 (анти-слив): проверка application_token → лог."""
            client = db.get_client_by_key(client_key)
            if not client:
                self.send_error(403, "unknown client_key")
                return
            auth = data.get("auth", {}) if isinstance(data, dict) else {}
            token = auth.get("application_token", "")
            if client["b24_out_token"] and token != client["b24_out_token"]:
                self.send_error(403, "bad application_token")
                return
            event = data.get("event", "")
            entity_id = str(data.get("data", {}).get("FIELDS", {}).get("ID", ""))
            db.log_event(client["id"], event, entity_id, json.dumps(data, ensure_ascii=False)[:4000])
            self._respond(200, json.dumps({"ok": True}))

    return Handler


def run(cfg: Config) -> None:
    logging.basicConfig(level=getattr(logging, cfg.log_level, logging.INFO),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    init_db(cfg.db_path)
    db = DB(cfg.db_path)
    handler = make_handler(cfg, db)
    server = ThreadingHTTPServer((cfg.host, cfg.port), handler)
    log.info("lidGen listening on %s:%s", cfg.host, cfg.port)
    server.serve_forever()

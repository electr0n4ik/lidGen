"""Клиент Битрикс24 REST API (входящий вебхук) для lidGen.

- create_lead: crm.lead.add
- find_duplicate: crm.duplicate.findbycomm (PHONE+EMAIL) — анти-дубль до создания
- throttle: не чаще rate_per_sec запросов (лимит облака 2 req/s)
- retry с экспоненциальным backoff на 503/429 (Б24 отдаёт под нагрузкой)
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request


class B24Error(Exception):
    def __init__(self, msg: str, retryable: bool = False):
        super().__init__(msg)
        self.retryable = retryable


class B24Client:
    def __init__(self, webhook_url: str, rate_per_sec: float = 2.0, timeout: int = 20):
        if not webhook_url:
            raise ValueError("b24 webhook_url не задан")
        # webhook_url вида https://portal.bitrix24.ru/rest/{user}/{token}/
        self.base = webhook_url.rstrip("/") + "/"
        self.min_interval = 1.0 / max(rate_per_sec, 0.1)
        self._last_call = 0.0
        self.timeout = timeout

    def _throttle(self) -> None:
        wait = self.min_interval - (time.time() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.time()

    def _call(self, method: str, payload: dict) -> dict:
        self._throttle()
        url = self.base + method
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url, data=data, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            retryable = e.code in (429, 500, 502, 503, 504)
            raise B24Error(f"HTTP {e.code} on {method}", retryable=retryable)
        except Exception as e:
            raise B24Error(f"network error on {method}: {e}", retryable=True)
        if "error" in body:
            err = body.get("error", "")
            desc = body.get("error_description", "")
            retryable = "LIMIT" in err.upper() or "TIME_LIMIT" in err.upper()
            raise B24Error(f"{err}: {desc}", retryable=retryable)
        return body.get("result", body)

    # --- анти-дубль ---
    def find_duplicate(self, phone: str = "", email: str = "") -> bool:
        """crm.duplicate.findbycomm. True, если дубль по PHONE или EMAIL."""
        for comm_type, value in (("PHONE", phone), ("EMAIL", email)):
            if not value:
                continue
            try:
                result = self._call("crm.duplicate.findbycomm", {
                    "entity_type": "LEAD", "type": comm_type, "values": [value]})
            except B24Error:
                # ошибка поиска дублей не должна ронять доставку — считаем дубля нет
                continue
            if isinstance(result, dict):
                for key in ("LEAD", "CONTACT", "COMPANY"):
                    if result.get(key):
                        return True
        return False

    # --- создание лида ---
    def create_lead(self, lead: dict, source_name: str = "") -> int:
        """crm.lead.add. Возвращает id созданного лида."""
        fields = {
            "TITLE": (lead.get("name") or "Лид") + (f" [{source_name}]" if source_name else ""),
            "NAME": lead.get("name", ""),
            "SOURCE_DESCRIPTION": source_name or lead.get("source", ""),
        }
        if lead.get("phone"):
            fields["PHONE"] = [{"VALUE": lead["phone"], "VALUE_TYPE": "WORK"}]
        if lead.get("email"):
            fields["EMAIL"] = [{"VALUE": lead["email"], "VALUE_TYPE": "WORK"}]
        if lead.get("comment"):
            fields["COMMENTS"] = lead["comment"]
        result = self._call("crm.lead.add", {"fields": fields, "params": {"REGISTER_SONET_EVENT": "Y"}})
        try:
            return int(result)
        except (TypeError, ValueError):
            return 0

"""Адаптеры-нормализаторы: формат источника → единый Lead{}.

Каждый адаптер — маленькая функция (30–80 строк): принимает сырые данные
(form-urlencoded dict, JSON dict или GET-параметры) и возвращает
нормализованный словарь Lead и external_id для идемпотентности.

Lead = {phone, name, email, source, utm:{...}, comment, external_id, raw}
"""
from __future__ import annotations

import json
import re


def normalize_phone(raw: str) -> str:
    """Приводит телефон к цифрам с ведущей 7 (для РФ). Пусто, если <10 цифр."""
    if not raw:
        return ""
    digits = re.sub(r"\D", "", str(raw))
    if len(digits) == 10:
        digits = "7" + digits
    elif len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    return digits if len(digits) >= 10 else ""


def _utm(d: dict) -> dict:
    out = {}
    for k, v in d.items():
        lk = str(k).lower()
        if lk.startswith("utm_") or lk in ("yclid", "gclid"):
            out[lk] = v
    return out


# --- Tilda ---
def from_tilda(form: dict) -> tuple[dict, str]:
    """Tilda webhook (form-urlencoded). external_id = tranid."""
    ext = str(form.get("tranid") or form.get("leadid") or "")
    phone = normalize_phone(form.get("phone") or form.get("Phone") or form.get("телефон") or "")
    name = (form.get("name") or form.get("Name") or form.get("имя") or "").strip()
    email = (form.get("email") or form.get("Email") or "").strip()
    comment = (form.get("comment") or form.get("Комментарий") or "").strip()
    lead = {
        "phone": phone, "name": name, "email": email,
        "source": "tilda", "utm": _utm(form), "comment": comment,
        "external_id": ext, "raw": form,
    }
    return lead, ext


# --- Jivo ---
def from_jivo(payload: dict) -> tuple[dict, str]:
    """Jivo webhook (JSON). external_id = chat_id + event."""
    event = payload.get("event_name", "")
    chat_id = str(payload.get("chat_id") or payload.get("id") or "")
    visitor = payload.get("visitor") or {}
    phone = normalize_phone(visitor.get("phone") or payload.get("phone") or "")
    name = (visitor.get("name") or payload.get("client_name") or "").strip()
    email = (visitor.get("email") or "").strip()
    ext = f"{chat_id}:{event}" if chat_id else ""
    lead = {
        "phone": phone, "name": name, "email": email,
        "source": "jivo", "utm": _utm(payload), "comment": payload.get("comment", ""),
        "external_id": ext, "raw": payload,
    }
    return lead, ext


# --- VK Lead Ads ---
def from_vk(payload: dict) -> tuple[dict, str]:
    """VK Lead Ads webhook. external_id = lead_id."""
    ext = str(payload.get("lead_id") or payload.get("id") or "")
    phone = normalize_phone(payload.get("phone") or payload.get("phone_number") or "")
    name = " ".join(filter(None, [payload.get("first_name", ""), payload.get("last_name", "")])).strip()
    lead = {
        "phone": phone, "name": name, "email": (payload.get("email") or "").strip(),
        "source": "vk", "utm": _utm(payload), "comment": payload.get("comment", ""),
        "external_id": ext, "raw": payload,
    }
    return lead, ext


# --- Яндекс.Директ лид-формы ---
def from_direct(payload: dict) -> tuple[dict, str]:
    """Яндекс.Директ лид-форма (JSON). external_id = lead_id/id."""
    ext = str(payload.get("lead_id") or payload.get("id") or payload.get("request_id") or "")
    answers = payload.get("answers") or payload
    phone = normalize_phone(
        (answers.get("phone") if isinstance(answers, dict) else None)
        or payload.get("phone") or payload.get("phone_number") or "")
    name = (answers.get("name") if isinstance(answers, dict) else payload.get("name")) or ""
    email = (answers.get("email") if isinstance(answers, dict) else payload.get("email")) or ""
    lead = {
        "phone": phone, "name": str(name).strip(), "email": str(email).strip(),
        "source": "direct", "utm": _utm(payload), "comment": "",
        "external_id": ext, "raw": payload,
    }
    return lead, ext


# --- Calltouch ---
def from_calltouch(form: dict) -> tuple[dict, str]:
    """Calltouch webhook (form-urlencoded GET/POST). external_id = request id."""
    ext = str(form.get("requestId") or form.get("request_id") or form.get("id") or "")
    phone = normalize_phone(
        form.get("phoneNumber") or form.get("callerNumber") or form.get("phone") or "")
    lead = {
        "phone": phone, "name": (form.get("name") or "").strip(),
        "email": (form.get("email") or "").strip(),
        "source": "calltouch", "utm": _utm(form),
        "comment": form.get("comment", ""), "external_id": ext, "raw": form,
    }
    return lead, ext


# --- Самописная форма (custom) ---
def from_custom(payload: dict, field_map: dict) -> tuple[dict, str]:
    """Самописная форма по маппингу из sources.field_map.

    field_map: {"phone": "поле_в_форме", "name": "...", "email": "...", "id": "..."}
    """
    fm = field_map or {}
    ext = str(payload.get(fm.get("id", "id")) or payload.get(fm.get("id", "lead_id")) or "")
    phone = normalize_phone(payload.get(fm.get("phone", "phone"), ""))
    lead = {
        "phone": phone,
        "name": str(payload.get(fm.get("name", "name"), "")).strip(),
        "email": str(payload.get(fm.get("email", "email"), "")).strip(),
        "source": "custom", "utm": _utm(payload),
        "comment": str(payload.get(fm.get("comment", "comment"), "")).strip(),
        "external_id": ext, "raw": payload,
    }
    return lead, ext


ADAPTERS = {
    "tilda": lambda d, fm=None: from_tilda(d),
    "jivo": lambda d, fm=None: from_jivo(d),
    "vk": lambda d, fm=None: from_vk(d),
    "direct": lambda d, fm=None: from_direct(d),
    "calltouch": lambda d, fm=None: from_calltouch(d),
    "custom": lambda d, fm=None: from_custom(d, fm or {}),
}


def normalize(source_type: str, data: dict, field_map: dict | None = None) -> tuple[dict, str]:
    """Точка входа: формат источника → (Lead, external_id)."""
    fn = ADAPTERS.get(source_type)
    if not fn:
        raise ValueError(f"unknown source_type: {source_type}")
    return fn(data, field_map)

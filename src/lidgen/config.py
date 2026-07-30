"""Конфигурация lidGen из переменных окружения. Секреты только через .env."""
from __future__ import annotations

import os
from dataclasses import dataclass


def env_str(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "").strip())
    except ValueError:
        return default


@dataclass(frozen=True)
class Config:
    host: str
    port: int
    db_path: str
    log_level: str
    # Поведение очереди/ретраев
    max_attempts: int
    retry_base_sec: int        # базовая задержка backoff
    worker_tick_sec: int
    b24_rate_per_sec: float    # throttle к Б24 (лимит облака 2 req/s)
    # Токен для алертов владельцу (опционально, Telegram)
    alert_telegram_token: str
    alert_telegram_chat: str


def load_config() -> Config:
    return Config(
        host=env_str("APP_HOST", "127.0.0.1"),
        port=env_int("APP_PORT", 8084),
        db_path=env_str("DB_PATH", "./data/lidgen.db"),
        log_level=env_str("LOG_LEVEL", "INFO"),
        max_attempts=env_int("MAX_ATTEMPTS", 8),
        retry_base_sec=env_int("RETRY_BASE_SEC", 30),
        worker_tick_sec=env_int("WORKER_TICK_SEC", 5),
        b24_rate_per_sec=float(env_str("B24_RATE_PER_SEC", "2")),
        alert_telegram_token=env_str("ALERT_TELEGRAM_TOKEN"),
        alert_telegram_chat=env_str("ALERT_TELEGRAM_CHAT"),
    )

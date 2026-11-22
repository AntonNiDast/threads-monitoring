"""Конфигурация приложения. Значения берутся из .env / переменных окружения.

Runtime-настройки (интервалы, лимиты, ключи) дополнительно хранятся в БД
и редактируются через UI (таблица Setting). .env задаёт стартовые значения.
"""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)


def _load_dotenv() -> None:
    env_file = BASE_DIR / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        k, v = k.strip(), v.strip().strip('"').strip("'")
        os.environ.setdefault(k, v)


_load_dotenv()


def env(key: str, default: str = "") -> str:
    return os.environ.get(key, default)


# --- Стартовые значения (переносятся в Setting при первом запуске) ---
DEFAULTS: dict = {
    # Адаптер источника данных: mock (демо) | live (ScrapeCreators)
    "adapter_mode": env("ADAPTER_MODE", "mock"),
    "scrapecreators_api_key": env("SCRAPECREATORS_API_KEY", ""),
    "scrapecreators_base_url": env("SCRAPECREATORS_BASE_URL", "https://api.scrapecreators.com"),
    # Интервалы фоновых задач, секунды
    "monitor_interval_sec": int(env("MONITOR_INTERVAL_SEC", "120")),
    "search_interval_sec": int(env("SEARCH_INTERVAL_SEC", "180")),
    "expand_interval_sec": int(env("EXPAND_INTERVAL_SEC", "45")),
    "metrics_interval_sec": int(env("METRICS_INTERVAL_SEC", "300")),
    "profile_refresh_hours": int(env("PROFILE_REFRESH_HOURS", "24")),
    # Лимиты обхода связанных публикаций и расходов (ТЗ 2.3)
    "max_related_per_post": int(env("MAX_RELATED_PER_POST", "5")),
    "job_credit_limit": int(env("JOB_CREDIT_LIMIT", "25")),
    "daily_credit_limit": int(env("DAILY_CREDIT_LIMIT", "500")),
    # Поиск: локальный фильтр свежести (API не поддерживает date-параметры)
    "search_max_age_days": int(env("SEARCH_MAX_AGE_DAYS", "7")),
    "scheduler_enabled": True,
    # Оценка релевантности
    "relevance_threshold": float(env("RELEVANCE_THRESHOLD", "0.6")),
    # LLM (OpenAI-совместимый endpoint). Пусто -> эвристическая оценка.
    "llm_enabled": env("LLM_ENABLED", "0") == "1",
    "llm_base_url": env("LLM_BASE_URL", "https://api.openai.com/v1"),
    "llm_api_key": env("LLM_API_KEY", ""),
    "llm_model": env("LLM_MODEL", "gpt-4o-mini"),
    "llm_generate_phrases": env("LLM_GENERATE_PHRASES", "0") == "1",
    # Тональность комментариев отдельно (ТЗ п.4.8)
    "comment_sentiment_enabled": True,
    # Telegram-алерты (опционально)
    "telegram_bot_token": env("TELEGRAM_BOT_TOKEN", ""),
    "telegram_chat_id": env("TELEGRAM_CHAT_ID", ""),
    # Учётная запись администратора по умолчанию
    "admin_username": env("ADMIN_USERNAME", "admin"),
    "admin_password": env("ADMIN_PASSWORD", "admin123"),
}

DB_PATH = DATA_DIR / "monitor.db"
DB_URL = f"sqlite:///{DB_PATH}"
HOST = env("HOST", "0.0.0.0")
PORT = int(env("PORT", "8000"))

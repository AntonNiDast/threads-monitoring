"""SQLite + SQLAlchemy. Одна БД-сессия на операцию; jobs выполняются
последовательно (APScheduler max_workers=1), поэтому конкурентная запись безопасна.
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import datetime, timezone

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import DB_URL


class Base(DeclarativeBase):
    pass


engine = create_engine(DB_URL, connect_args={"check_same_thread": False, "timeout": 30})


@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_conn, _):
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


@contextmanager
def session_scope():
    s = SessionLocal()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def dt_iso(dt: datetime | None) -> str | None:
    return dt.isoformat() + "Z" if dt else None


# --- Runtime-настройки в БД ---

def get_setting(s, key: str, default=None):
    from .models import Setting
    row = s.get(Setting, key)
    if row is None:
        return default
    try:
        return json.loads(row.value)
    except Exception:
        return row.value


def set_setting(s, key: str, value) -> None:
    from .models import Setting
    row = s.get(Setting, key)
    if row is None:
        row = Setting(key=key)
        s.add(row)
    row.value = json.dumps(value, ensure_ascii=False)
    row.updated_at = utcnow()


def init_settings(s) -> None:
    from .config import DEFAULTS
    from .models import Setting
    for k, v in DEFAULTS.items():
        if s.get(Setting, k) is None:
            set_setting(s, k, v)

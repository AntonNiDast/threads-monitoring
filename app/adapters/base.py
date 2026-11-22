"""Изоляция внешнего источника данных (ТЗ п.1).

ThreadsAdapter — чистый клиент внешнего API (live или mock).
TrackedClient  — обёртка: учёт credits, лимиты бюджета, сохранение raw JSON
                 и request_id/job_id для трассировки (ТЗ п.3 «Служебное»).
Бизнес-логика работает только с нормализованными моделями и не знает о схеме API.
"""
from __future__ import annotations

import time
import uuid
from abc import ABC, abstractmethod

from ..db import get_setting, session_scope, utcnow
from ..models import ApiRequest, Job


class ThreadsAPIError(Exception):
    pass


class CreditBudgetExceeded(Exception):
    pass


class ThreadsAdapter(ABC):
    """Контракт источника. Каждый метод возвращает сырой dict ответа API."""

    @abstractmethod
    def profile(self, handle: str) -> dict: ...

    @abstractmethod
    def user_posts(self, handle: str) -> dict: ...

    @abstractmethod
    def post(self, url: str) -> dict: ...

    @abstractmethod
    def search(self, query: str) -> dict: ...

    @abstractmethod
    def search_users(self, query: str) -> dict: ...


ENDPOINTS = {
    "profile": "/v1/threads/profile",
    "user_posts": "/v1/threads/user/posts",
    "post": "/v1/threads/post",
    "search": "/v1/threads/search",
    "search_users": "/v1/threads/search/users",
}


class TrackedClient:
    """Вызов адаптера с проверкой бюджета и журналированием каждого запроса."""

    def __init__(self, adapter: ThreadsAdapter, job_id: int | None = None):
        self.adapter = adapter
        self.job_id = job_id

    def _check_budget(self, s) -> None:
        job_limit = int(get_setting(s, "job_credit_limit", 25))
        daily_limit = int(get_setting(s, "daily_credit_limit", 500))
        if self.job_id:
            job = s.get(Job, self.job_id)
            if job and job.credits_used >= job_limit:
                raise CreditBudgetExceeded(f"Лимит credits на job исчерпан ({job_limit})")
        day_start = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        from sqlalchemy import func, select
        spent = s.execute(
            select(func.coalesce(func.sum(ApiRequest.credits_charged), 0))
            .where(ApiRequest.created_at >= day_start)
        ).scalar() or 0
        if spent >= daily_limit:
            raise CreditBudgetExceeded(f"Дневной лимит credits исчерпан ({daily_limit})")

    def call(self, method: str, **params) -> dict:
        with session_scope() as s:
            self._check_budget(s)
        request_id = str(uuid.uuid4())
        t0 = time.monotonic()
        ok, status, data, err = True, 200, None, None
        try:
            data = getattr(self.adapter, method)(**params)
        except ThreadsAPIError as e:
            ok, status, err = False, getattr(e, "status_code", None), str(e)
        except Exception as e:  # сетевые и прочие ошибки
            ok, err = False, str(e)
        duration = int((time.monotonic() - t0) * 1000)
        credits = int((data or {}).get("credits_charged") or (1 if ok else 0))
        remaining = (data or {}).get("credits_remaining")
        with session_scope() as s:
            s.add(ApiRequest(
                request_id=request_id, job_id=self.job_id,
                endpoint=ENDPOINTS.get(method, method), params=params,
                ok=ok, status_code=status, credits_charged=credits,
                credits_remaining=remaining, duration_ms=duration,
                raw_json=data,
            ))
            if self.job_id:
                job = s.get(Job, self.job_id)
                if job:
                    job.credits_used += credits
        if not ok:
            raise ThreadsAPIError(f"{method} failed: {err}")
        return data


def build_client(job_id: int | None = None) -> TrackedClient:
    """Фабрика: выбирает live/mock по runtime-настройке adapter_mode."""
    with session_scope() as s:
        mode = get_setting(s, "adapter_mode", "mock")
        key = get_setting(s, "scrapecreators_api_key", "")
        base_url = get_setting(s, "scrapecreators_base_url", "https://api.scrapecreators.com")
    if mode == "live":
        if not key:
            raise ThreadsAPIError("Режим live: не задан SCRAPECREATORS_API_KEY (Настройки)")
        from .scrapecreators import ScrapeCreatorsAdapter
        adapter = ScrapeCreatorsAdapter(api_key=key, base_url=base_url)
    else:
        from .mock import MockThreadsAdapter
        adapter = MockThreadsAdapter()
    return TrackedClient(adapter, job_id=job_id)

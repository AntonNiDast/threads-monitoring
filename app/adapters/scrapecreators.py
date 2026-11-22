"""Live-адаптер: неофициальный ScrapeCreators Threads API.

Схема подтверждена по docs.scrapecreators.com (ноябрь 2026):
  GET /v1/threads/profile      ?handle=...
  GET /v1/threads/user/posts   ?handle=...        (~20–30 последних постов)
  GET /v1/threads/post         ?url=...           (post + comments + threadItems + relatedPosts)
  GET /v1/threads/search       ?query=...         (до 10 постов; фильтр по датам API больше
                                                  не поддерживает — ограничиваем локально)
  GET /v1/threads/search/users ?query=...
Авторизация: заголовок x-api-key. Стоимость: credits_charged/credits_remaining в ответе.
"""
from __future__ import annotations

import httpx

from .base import ThreadsAPIError, ThreadsAdapter


class ScrapeCreatorsAdapter(ThreadsAdapter):
    def __init__(self, api_key: str, base_url: str = "https://api.scrapecreators.com"):
        self.base_url = base_url.rstrip("/")
        self.client = httpx.Client(
            timeout=45,
            headers={"x-api-key": api_key, "Accept": "application/json"},
        )

    def _get(self, path: str, params: dict) -> dict:
        try:
            r = self.client.get(self.base_url + path, params=params)
        except httpx.HTTPError as e:
            raise ThreadsAPIError(f"network error: {e}") from e
        if r.status_code != 200:
            err = ThreadsAPIError(f"HTTP {r.status_code}: {r.text[:300]}")
            err.status_code = r.status_code
            raise err
        try:
            data = r.json()
        except ValueError as e:
            raise ThreadsAPIError(f"invalid JSON: {e}") from e
        if isinstance(data, dict) and data.get("success") is False:
            raise ThreadsAPIError(f"API success=false: {str(data)[:300]}")
        return data

    def profile(self, handle: str) -> dict:
        return self._get("/v1/threads/profile", {"handle": handle.lstrip("@")})

    def user_posts(self, handle: str) -> dict:
        return self._get("/v1/threads/user/posts", {"handle": handle.lstrip("@")})

    def post(self, url: str) -> dict:
        return self._get("/v1/threads/post", {"url": url})

    def search(self, query: str) -> dict:
        # trim=false -> полный набор полей; даты API не поддерживает (см. docstring)
        return self._get("/v1/threads/search", {"query": query, "trim": "false"})

    def search_users(self, query: str) -> dict:
        return self._get("/v1/threads/search/users", {"query": query})

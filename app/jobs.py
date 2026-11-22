"""Фоновые workers и планировщик (ТЗ п.2).

Типы jobs:
  monitor       — обход активных аккаунтов (/user/posts) + периодическое обогащение профиля
  search        — поиск по фразам тем (/search, до 10 результатов; даты фильтруем локально)
  expand        — детальные запросы релевантных постов (/post): комментарии, просмотры,
                  продолжения автора, связанные публикации (глубина 1, лимиты credits)
  metrics       — периодическое обновление метрик с сохранением снапшотов
  account_check — разовая проверка аккаунта из UI
Каждый job ограничен лимитом credits; дневной лимит общий. Все запросы журналируются.
"""
from __future__ import annotations

import traceback
import uuid
from datetime import timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import select

from .adapters.base import CreditBudgetExceeded, ThreadsAPIError, build_client
from .db import get_setting, session_scope, set_setting, utcnow
from .models import Job, MonitoredAccount, Post, SearchPhrase, Topic
from .normalize import extract_posts, norm_profile
from .pipeline import (ingest_detail, ingest_post, is_relevant, refresh_metrics,
                       upsert_profile)

_scheduler: BackgroundScheduler | None = None

JOB_TYPES = ("monitor", "search", "expand", "metrics", "account_check")


class _Counters:
    def __init__(self):
        self.fetched = 0
        self.new = 0
        self.relevant = 0
        self.log: list[str] = []

    def note(self, msg: str):
        self.log.append(msg)


def _finish(job_id: int, c: _Counters, status: str = "done", error: str | None = None):
    with session_scope() as s:
        job = s.get(Job, job_id)
        if job:
            job.status = status
            job.finished_at = utcnow()
            job.items_fetched = c.fetched
            job.items_new = c.new
            job.items_relevant = c.relevant
            job.error = error
            job.log = "\n".join(c.log)[-6000:]


def _monitor_account(client, username: str, c: _Counters, job_id: int):
    now = utcnow()
    with session_scope() as s:
        acc = s.execute(select(MonitoredAccount).where(MonitoredAccount.username == username)).scalar_one_or_none()
        refresh_hours = int(get_setting(s, "profile_refresh_hours", 24))
        need_profile = acc is not None and (
            acc.profile_refreshed_at is None
            or acc.profile_refreshed_at < now - timedelta(hours=refresh_hours))
    if need_profile:
        raw = client.call("profile", handle=username)
        with session_scope() as s:
            prof = upsert_profile(s, norm_profile(raw), raw=raw)
            acc = s.execute(select(MonitoredAccount).where(MonitoredAccount.username == username)).scalar_one_or_none()
            if acc and prof:
                acc.profile_id = prof.id
                acc.profile_refreshed_at = utcnow()
        c.note(f"profile @{username}: ok")
    data = client.call("user_posts", handle=username)
    posts = extract_posts(data)
    c.fetched += len(posts)
    new_cnt = 0
    for raw in posts:
        with session_scope() as s:
            post, created = ingest_post(s, raw, mode="account", job_id=job_id,
                                        account_username=username)
            if created:
                new_cnt += 1
                if is_relevant(s, post):
                    c.relevant += 1
    c.new += new_cnt
    with session_scope() as s:
        acc = s.execute(select(MonitoredAccount).where(MonitoredAccount.username == username)).scalar_one_or_none()
        if acc:
            acc.last_checked_at = utcnow()
    c.note(f"@{username}: {len(posts)} постов, {new_cnt} новых")


def _job_monitor(client, c: _Counters, job_id: int, params: dict | None):
    with session_scope() as s:
        accounts = [a.username for a in s.execute(
            select(MonitoredAccount).where(MonitoredAccount.active == True)).scalars()]  # noqa: E712
    for username in accounts:
        try:
            _monitor_account(client, username, c, job_id)
        except CreditBudgetExceeded as e:
            c.note(f"БЮДЖЕТ: {e}")
            break
        except ThreadsAPIError as e:
            c.note(f"@{username}: ошибка API — {e}")


def _job_search(client, c: _Counters, job_id: int, params: dict | None):
    with session_scope() as s:
        max_age_days = int(get_setting(s, "search_max_age_days", 7))
        pairs = [(p.id, p.phrase, p.topic_id) for p in s.execute(
            select(SearchPhrase).join(Topic, SearchPhrase.topic_id == Topic.id)
            .where(SearchPhrase.active == True, Topic.active == True)).scalars()]  # noqa: E712
    cutoff = utcnow() - timedelta(days=max_age_days) if max_age_days > 0 else None
    for phrase_id, phrase, topic_id in pairs:
        try:
            data = client.call("search", query=phrase)
        except CreditBudgetExceeded as e:
            c.note(f"БЮДЖЕТ: {e}")
            break
        except ThreadsAPIError as e:
            c.note(f"search «{phrase}»: ошибка API — {e}")
            continue
        posts = extract_posts(data)
        c.fetched += len(posts)
        new_cnt = 0
        for raw in posts:
            with session_scope() as s:
                topic = s.get(Topic, topic_id)
                if topic is None:
                    continue
                # локальный фильтр по дате (API больше не поддерживает date-параметры)
                if cutoff is not None:
                    from .normalize import norm_post
                    taken = norm_post(raw).get("taken_at")
                    if taken is not None and taken < cutoff:
                        continue
                post, created = ingest_post(s, raw, mode="search", job_id=job_id,
                                            topic=topic, query=phrase)
                if created:
                    new_cnt += 1
                    if is_relevant(s, post):
                        c.relevant += 1
        c.new += new_cnt
        with session_scope() as s:
            ph = s.get(SearchPhrase, phrase_id)
            if ph:
                ph.last_searched_at = utcnow()
        c.note(f"search «{phrase}»: {len(posts)} найдено, {new_cnt} новых")


def _job_expand(client, c: _Counters, job_id: int, params: dict | None):
    with session_scope() as s:
        candidates = s.execute(
            select(Post).where(Post.expanded_at == None, Post.relevance_score != None,  # noqa: E711
                               Post.post_url != None)  # noqa: E711
            .order_by(Post.relevance_score.desc(), Post.first_seen_at.desc()).limit(15)
        ).scalars().all()
        candidates = [(p.id, p.post_url) for p in candidates if is_relevant(s, p)]
    for post_id, url in candidates:
        try:
            data = client.call("post", url=url)
        except CreditBudgetExceeded as e:
            c.note(f"БЮДЖЕТ: {e}")
            break
        except ThreadsAPIError as e:
            c.note(f"post {url}: ошибка API — {e}")
            continue
        c.fetched += 1
        with session_scope() as s:
            post = s.get(Post, post_id)
            if post is None:
                continue
            stats = ingest_detail(s, post, data, job_id=job_id)
            c.new += stats["related"] + stats["continuations"]
            c.note(f"detail {post.code}: +{stats['comments']} комм., "
                   f"+{stats['related']} связанных, +{stats['continuations']} продолжений")


def _job_metrics(client, c: _Counters, job_id: int, params: dict | None):
    with session_scope() as s:
        rows = s.execute(
            select(Post).where(Post.detail_fetched_at != None, Post.post_url != None)  # noqa: E711
            .order_by(Post.last_seen_at.asc()).limit(10)
        ).scalars().all()
        rows = [(p.id, p.post_url) for p in rows if p.last_seen_at < utcnow() - timedelta(seconds=60)]
    for post_id, url in rows:
        try:
            data = client.call("post", url=url)
        except CreditBudgetExceeded as e:
            c.note(f"БЮДЖЕТ: {e}")
            break
        except ThreadsAPIError as e:
            c.note(f"metrics {url}: ошибка API — {e}")
            continue
        c.fetched += 1
        with session_scope() as s:
            post = s.get(Post, post_id)
            if post:
                refresh_metrics(s, post, data)
                c.note(f"metrics {post.code}: likes={post.like_count}, views={post.view_counts}")


_DISPATCH = {
    "monitor": _job_monitor,
    "search": _job_search,
    "expand": _job_expand,
    "metrics": _job_metrics,
    "account_check": lambda client, c, jid, params: _monitor_account(client, (params or {}).get("username", ""), c, jid),
}


def run_job(job_type: str, params: dict | None = None) -> int:
    with session_scope() as s:
        job = Job(type=job_type, status="running", params=params, started_at=utcnow())
        s.add(job)
        s.flush()
        job_id = job.id
        set_setting(s, f"last_run_{job_type}", utcnow().isoformat())
    c = _Counters()
    try:
        client = build_client(job_id=job_id)
        _DISPATCH[job_type](client, c, job_id, params)
        _finish(job_id, c, "done")
    except Exception as e:
        c.note(traceback.format_exc()[-1500:])
        _finish(job_id, c, "error", str(e))
    return job_id


# ---------- Планировщик ----------

def _tick():
    now = utcnow()
    for job_type, setting_key in (("monitor", "monitor_interval_sec"),
                                  ("search", "search_interval_sec"),
                                  ("expand", "expand_interval_sec"),
                                  ("metrics", "metrics_interval_sec")):
        with session_scope() as s:
            interval = int(get_setting(s, setting_key, 300))
            last_raw = get_setting(s, f"last_run_{job_type}")
            enabled = bool(get_setting(s, "scheduler_enabled", True))
        if not enabled or interval <= 0:
            continue
        due = True
        if last_raw:
            try:
                from datetime import datetime
                last = datetime.fromisoformat(last_raw)
                due = now >= last + timedelta(seconds=interval)
            except ValueError:
                pass
        if due:
            run_job(job_type)


def start_scheduler() -> BackgroundScheduler:
    global _scheduler
    if _scheduler is not None:
        return _scheduler
    _scheduler = BackgroundScheduler(executors={"default": {"type": "threadpool", "max_workers": 1}},
                                     job_defaults={"coalesce": True, "max_instances": 1})
    _scheduler.add_job(_tick, "interval", seconds=10, id="tick")
    _scheduler.start()
    return _scheduler


def submit_job(job_type: str, params: dict | None = None) -> None:
    """Ручной запуск job из UI — в очередь того же однопоточного исполнителя."""
    sch = start_scheduler()
    sch.add_job(run_job, args=[job_type, params], id=f"manual-{uuid.uuid4()}")


def shutdown_scheduler():
    global _scheduler
    if _scheduler:
        _scheduler.shutdown(wait=False)
        _scheduler = None

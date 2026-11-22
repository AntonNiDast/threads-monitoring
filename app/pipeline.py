"""Конвейер обработки публикаций (ТЗ п.4).

Порядок: raw JSON (сохраняет TrackedClient) -> нормализация -> дедупликация
по id/pk/code/URL -> связи с источниками -> предфильтр -> оценка релевантности
-> детальный запрос для релевантных -> комментарии/связанные -> тональность
-> снапшоты метрик -> правила алертов (в alerts.py).
"""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from . import evaluate as ev
from .alerts import check_post_alerts
from .db import get_setting, utcnow
from .models import (AuthorSuggestion, Comment, Evaluation, MetricSnapshot,
                     MonitoredAccount, Post, PostSource, Profile, Topic)
from .normalize import (extract_detail, norm_author, norm_comment, norm_post,
                        norm_profile)

METRIC_FIELDS = ("like_count", "view_counts", "direct_reply_count",
                 "repost_count", "reshare_count", "quote_count")


# ---------- Профили ----------

def upsert_profile(s, fields: dict, raw: dict | None = None) -> Profile | None:
    if not fields.get("pk") and not fields.get("username"):
        return None
    prof = None
    if fields.get("pk"):
        prof = s.execute(select(Profile).where(Profile.pk == fields["pk"])).scalar_one_or_none()
    if prof is None and fields.get("username"):
        prof = s.execute(select(Profile).where(Profile.username == fields["username"])).scalar_one_or_none()
    if prof is None:
        prof = Profile(**{k: v for k, v in fields.items() if v is not None})
        s.add(prof)
        s.flush()
    else:
        for k, v in fields.items():
            if v is not None:
                setattr(prof, k, v)
    if raw is not None:
        prof.raw_json = raw
        prof.collected_at = utcnow()
    return prof


# ---------- Дедупликация и снапшоты ----------

def find_post(s, n: dict) -> Post | None:
    for field, key in (("pk", "pk"), ("code", "code"), ("ext_id", "ext_id"), ("post_url", "post_url")):
        val = n.get(key)
        if val:
            found = s.execute(select(Post).where(getattr(Post, field) == val)).scalar_one_or_none()
            if found:
                return found
    return None


def maybe_snapshot(s, post: Post) -> bool:
    last = s.execute(
        select(MetricSnapshot).where(MetricSnapshot.post_id == post.id)
        .order_by(MetricSnapshot.collected_at.desc(), MetricSnapshot.id.desc()).limit(1)
    ).scalar_one_or_none()
    current = {f: getattr(post, f) for f in METRIC_FIELDS}
    if last and all(getattr(last, f) == current[f] for f in METRIC_FIELDS):
        return False
    s.add(MetricSnapshot(post_id=post.id, collected_at=utcnow(), **current))
    return True


def add_source(s, post: Post, mode: str, topic_id: int | None,
               account_username: str | None, query: str | None,
               parent_post_id: int | None, job_id: int | None) -> None:
    exists = s.execute(select(PostSource).where(
        PostSource.post_id == post.id, PostSource.mode == mode,
        PostSource.account_username == account_username, PostSource.query == query,
        PostSource.parent_post_id == parent_post_id,
    )).scalar_one_or_none()
    if not exists:
        s.add(PostSource(post_id=post.id, mode=mode, topic_id=topic_id,
                         account_username=account_username, query=query,
                         parent_post_id=parent_post_id, job_id=job_id))


# ---------- Оценка ----------

def _threshold(s, topic: Topic | None) -> float:
    if topic and topic.relevance_threshold is not None:
        return topic.relevance_threshold
    return float(get_setting(s, "relevance_threshold", 0.6))


def evaluate_post_topics(s, post: Post, topics: list[Topic], lexicon: dict) -> None:
    for topic in topics:
        existing = s.execute(select(Evaluation).where(
            Evaluation.post_id == post.id, Evaluation.topic_id == topic.id
        )).scalar_one_or_none()
        if existing and (existing.manual_override or existing.relevance_score is not None):
            continue  # повторная оценка не затирает ручные правки и готовые оценки
        fields = ev.evaluate_for_topic(s, post.text, topic, lexicon)
        if existing:
            for k, v in fields.items():
                setattr(existing, k, v)
            existing.evaluated_at = utcnow()
        else:
            s.add(Evaluation(post_id=post.id, topic_id=topic.id, evaluated_at=utcnow(), **fields))
    s.flush()
    # денормализация «лучшей» оценки для списков/фильтров
    evals = s.execute(select(Evaluation).where(Evaluation.post_id == post.id)).scalars().all()
    best = max(evals, key=lambda e: e.relevance_score or 0, default=None)
    if best:
        post.relevance_score = best.relevance_score
        post.relevance_reason = best.relevance_reason
        post.relevance_method = best.relevance_method
        post.best_topic_id = best.topic_id
        post.sentiment = best.sentiment
        post.sentiment_score = best.sentiment_score
        post.sentiment_reason = best.sentiment_reason
        post.sentiment_method = best.sentiment_method


def is_relevant(s, post: Post) -> bool:
    if post.relevance_score is None:
        return False
    topic = s.get(Topic, post.best_topic_id) if post.best_topic_id else None
    return post.relevance_score >= _threshold(s, topic)


def suggest_author(s, post: Post, mode: str) -> None:
    """Авторы релевантных постов из поиска/связанных -> предложение админу (ТЗ 2.2/2.3)."""
    if mode not in ("search", "related") or not post.author_username:
        return
    monitored = s.execute(select(MonitoredAccount).where(
        MonitoredAccount.username == post.author_username)).scalar_one_or_none()
    if monitored:
        return
    exists = s.execute(select(AuthorSuggestion).where(
        AuthorSuggestion.username == post.author_username)).scalar_one_or_none()
    if exists:
        return
    s.add(AuthorSuggestion(
        username=post.author_username, author_pk=post.author_pk,
        topic_id=post.best_topic_id, source_post_id=post.id,
        reason=f"Автор релевантной публикации (режим {mode}, score {post.relevance_score})",
    ))


# ---------- Приём публикации ----------

def ingest_post(s, raw: dict, *, mode: str, job_id: int | None = None,
                topic: Topic | None = None, account_username: str | None = None,
                query: str | None = None, parent_post: Post | None = None,
                lexicon: dict | None = None, depth_child: bool = False) -> tuple[Post, bool]:
    n = norm_post(raw)
    if lexicon is None:
        lexicon = ev.load_lexicon(s)
    post = find_post(s, n)
    is_new = post is None
    now = utcnow()
    if is_new:
        author_fields = norm_author(raw.get("user"))
        prof = upsert_profile(s, author_fields)
        post = Post(**{k: v for k, v in n.items()},
                    author_profile_id=prof.id if prof else None,
                    first_seen_at=now, last_seen_at=now, collected_at=now,
                    raw_json=raw)
        if depth_child:
            post.expanded_at = now  # глубина обхода = 1 (ТЗ 2.3): дети не расширяются
        s.add(post)
        s.flush()
    else:
        # повторный пост: обновляем метрики/пустые поля, НЕ создаём дубль (ТЗ 4.4)
        for k, v in n.items():
            if v is None:
                continue
            if k in METRIC_FIELDS or getattr(post, k, None) is None or k in ("text", "post_url"):
                setattr(post, k, v)
        post.last_seen_at = now
        post.collected_at = now
        if post.raw_json is None:
            post.raw_json = raw
    add_source(s, post, mode, topic.id if topic else None,
               account_username, query, parent_post.id if parent_post else None, job_id)
    maybe_snapshot(s, post)
    # темы для оценки: контекстная (search/related) или все активные (account)
    if topic is not None:
        topics = [topic]
    elif parent_post is not None and parent_post.best_topic_id:
        t = s.get(Topic, parent_post.best_topic_id)
        topics = [t] if t else []
    else:
        topics = s.execute(select(Topic).where(Topic.active == True)).scalars().all()  # noqa: E712
    evaluate_post_topics(s, post, topics, lexicon)
    if is_new and is_relevant(s, post):
        suggest_author(s, post, mode)
    check_post_alerts(s, post)
    return post, is_new


# ---------- Детальный ответ: комментарии, продолжения, связанные ----------

def ingest_detail(s, post: Post, data: dict, job_id: int | None = None,
                  lexicon: dict | None = None) -> dict:
    if lexicon is None:
        lexicon = ev.load_lexicon(s)
    post_raw, comments_raw, thread_items, related_raw = extract_detail(data)
    stats = {"comments": 0, "related": 0, "continuations": 0}
    now = utcnow()
    if post_raw:
        n = norm_post(post_raw)
        for k, v in n.items():
            if v is not None and (k in METRIC_FIELDS or getattr(post, k, None) is None):
                setattr(post, k, v)
        post.raw_json = post_raw
        post.collected_at = now
        post.last_seen_at = now
    post.detail_fetched_at = now
    maybe_snapshot(s, post)
    # комментарии (дедупликация по pk)
    comment_sentiment = bool(get_setting(s, "comment_sentiment_enabled", True))
    for c in comments_raw:
        cn = norm_comment(c)
        if not cn.get("pk") and not cn.get("text"):
            continue
        existing = None
        if cn.get("pk"):
            existing = s.execute(select(Comment).where(
                Comment.post_id == post.id, Comment.pk == cn["pk"])).scalar_one_or_none()
        if existing:
            if cn.get("like_count") is not None:
                existing.like_count = cn["like_count"]
            continue
        sentiment = score = None
        if comment_sentiment and cn.get("text"):
            sentiment, score, _ = ev.heuristic_sentiment(cn["text"], lexicon)
        s.add(Comment(post_id=post.id, **cn, sentiment=sentiment, sentiment_score=score,
                      raw_json=c, collected_at=now))
        stats["comments"] += 1
    # продолжения автора и связанные публикации -> единая модель, depth=1
    max_related = int(get_setting(s, "max_related_per_post", 5))
    topic = s.get(Topic, post.best_topic_id) if post.best_topic_id else None
    for raw in thread_items:
        _, created = ingest_post(s, raw, mode="related", job_id=job_id, topic=topic,
                                 parent_post=post, lexicon=lexicon, depth_child=True)
        stats["continuations"] += int(created)
    for raw in related_raw[:max_related]:
        _, created = ingest_post(s, raw, mode="related", job_id=job_id, topic=topic,
                                 parent_post=post, lexicon=lexicon, depth_child=True)
        stats["related"] += int(created)
    post.expanded_at = now
    check_post_alerts(s, post)  # viral-правила после обновления просмотров/лайков
    return stats


def refresh_metrics(s, post: Post, data: dict, lexicon: dict | None = None) -> None:
    """Периодическое обновление метрик с сохранением снапшота (ТЗ 4.9)."""
    post_raw, comments_raw, _, _ = extract_detail(data)
    now = utcnow()
    if post_raw:
        n = norm_post(post_raw)
        for k in METRIC_FIELDS:
            if n.get(k) is not None:
                setattr(post, k, n[k])
        post.last_seen_at = now
        post.collected_at = now
    maybe_snapshot(s, post)
    if lexicon is None:
        lexicon = ev.load_lexicon(s)
    for c in comments_raw:
        cn = norm_comment(c)
        if not cn.get("pk"):
            continue
        existing = s.execute(select(Comment).where(
            Comment.post_id == post.id, Comment.pk == cn["pk"])).scalar_one_or_none()
        if existing:
            if cn.get("like_count") is not None:
                existing.like_count = cn["like_count"]
        elif cn.get("text"):
            sentiment, score, _ = ev.heuristic_sentiment(cn["text"], lexicon)
            s.add(Comment(post_id=post.id, **cn, sentiment=sentiment, sentiment_score=score,
                          raw_json=c, collected_at=now))
    check_post_alerts(s, post)

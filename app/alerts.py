"""Правила алертов и защита от дублирования событий (ТЗ п.4.10).

Типы правил:
  relevant_post      — новая релевантная публикация (threshold = мин. relevance score)
  negative_sentiment — негатив относительно темы (threshold = мин. |sentiment_score|)
  viral              — всплеск охвата (threshold = мин. like_count)
Дедупликация: уникальный dedup_key = тип:правило:пост — одно событие не повторяется.
Каналы: интерфейс (всегда) + Telegram (если заданы token/chat_id в настройках).
"""
from __future__ import annotations

import httpx
from sqlalchemy import select

from .db import get_setting, session_scope
from .models import Alert, AlertRule, Post


def _send_telegram(token: str, chat_id: str, text: str) -> bool:
    try:
        r = httpx.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
            timeout=15,
        )
        return r.status_code == 200
    except Exception:
        return False


def check_post_alerts(s, post: Post) -> int:
    rules = s.execute(select(AlertRule).where(AlertRule.enabled == True)).scalars().all()  # noqa: E712
    created = 0
    for rule in rules:
        if rule.topic_id is not None and post.best_topic_id != rule.topic_id:
            continue
        event = None
        if rule.type == "relevant_post":
            if (post.relevance_score or 0) >= rule.threshold:
                event = (f"rel:{rule.id}:{post.id}",
                         f"Релевантная публикация @{post.author_username or '—'} "
                         f"(score {post.relevance_score}): {(post.text or '')[:140]}")
        elif rule.type == "negative_sentiment":
            if post.sentiment == "negative" and abs(post.sentiment_score or 0) >= rule.threshold:
                event = (f"neg:{rule.id}:{post.id}",
                         f"Негатив о теме от @{post.author_username or '—'} "
                         f"(sentiment {post.sentiment_score}): {(post.text or '')[:140]}")
        elif rule.type == "viral":
            if (post.like_count or 0) >= rule.threshold:
                event = (f"viral:{rule.id}:{post.id}",
                         f"Виральный пост @{post.author_username or '—'}: "
                         f"{post.like_count} лайков, {post.view_counts or '—'} просмотров")
        if not event:
            continue
        dedup_key, message = event
        exists = s.execute(select(Alert).where(Alert.dedup_key == dedup_key)).scalar_one_or_none()
        if exists:
            continue
        alert = Alert(dedup_key=dedup_key, rule_id=rule.id, post_id=post.id,
                      topic_id=post.best_topic_id, type=rule.type, message=message,
                      payload={"post_url": post.post_url, "relevance": post.relevance_score,
                               "sentiment": post.sentiment, "likes": post.like_count})
        s.add(alert)
        s.flush()
        created += 1
        token = get_setting(s, "telegram_bot_token", "")
        chat_id = get_setting(s, "telegram_chat_id", "")
        if token and chat_id:
            if _send_telegram(token, chat_id, f"🔔 Threads Monitor\n{message}\n{post.post_url or ''}"):
                alert.telegram_sent = True
    return created

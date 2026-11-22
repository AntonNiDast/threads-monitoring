"""ORM-модели. Поля внешнего API — nullable (ТЗ п.3), raw JSON хранится отдельно.

Соответствие ТЗ:
  Profile        -> «Профиль»
  Post           -> «Публикация» + служебные поля first/last_seen, collected_at
  Comment        -> «Комментарий»
  PostSource     -> source_mode / source_account / source_query / parent_post_id
  Evaluation     -> relevance/sentiment относительно КОНКРЕТНОЙ темы (+reason/score)
  MetricSnapshot -> история метрик (не только последнее значение)
  ApiRequest     -> raw_json, credits_charged, job_id/request_id
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (JSON, Boolean, DateTime, Float, ForeignKey, Integer,
                        String, Text, UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base, utcnow


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(String(128))
    salt: Mapped[str] = mapped_column(String(32))
    role: Mapped[str] = mapped_column(String(16), default="user")  # admin | user
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Session(Base):
    __tablename__ = "sessions"
    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class Topic(Base):
    __tablename__ = "topics"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    # Описание темы/организации для LLM-оценки релевантности и тональности
    description: Mapped[str] = mapped_column(Text, default="")
    organization: Mapped[str] = mapped_column(String(200), default="")
    keywords_any: Mapped[list] = mapped_column(JSON, default=list)   # предфильтр ИЛИ
    keywords_stop: Mapped[list] = mapped_column(JSON, default=list)  # стоп-условия
    relevance_threshold: Mapped[float | None] = mapped_column(Float, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    phrases: Mapped[list["SearchPhrase"]] = relationship(back_populates="topic", cascade="all, delete-orphan")


class SearchPhrase(Base):
    __tablename__ = "search_phrases"
    id: Mapped[int] = mapped_column(primary_key=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("topics.id"))
    phrase: Mapped[str] = mapped_column(String(300))
    origin: Mapped[str] = mapped_column(String(16), default="user")  # user | llm
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_searched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    topic: Mapped[Topic] = relationship(back_populates="phrases")


class MonitoredAccount(Base):
    __tablename__ = "monitored_accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(100), unique=True)
    note: Mapped[str] = mapped_column(String(300), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    added_via: Mapped[str] = mapped_column(String(16), default="manual")  # manual | suggestion
    profile_id: Mapped[int | None] = mapped_column(ForeignKey("profiles.id"), nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    profile_refreshed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    profile: Mapped["Profile | None"] = relationship()


class Profile(Base):
    __tablename__ = "profiles"
    id: Mapped[int] = mapped_column(primary_key=True)
    pk: Mapped[str | None] = mapped_column(String(40), unique=True, nullable=True)
    username: Mapped[str | None] = mapped_column(String(100), index=True, nullable=True)
    full_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    follower_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    biography: Mapped[str | None] = mapped_column(Text, nullable=True)
    bio_links: Mapped[list | None] = mapped_column(JSON, nullable=True)
    profile_pic_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    hd_profile_pic_versions: Mapped[list | None] = mapped_column(JSON, nullable=True)
    is_verified: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    text_post_app_is_private: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    has_onboarded_to_text_post_app: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    transparency_label: Mapped[str | None] = mapped_column(String(200), nullable=True)
    is_threads_only_user: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    raw_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    collected_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Post(Base):
    __tablename__ = "posts"
    id: Mapped[int] = mapped_column(primary_key=True)
    ext_id: Mapped[str | None] = mapped_column(String(60), index=True, nullable=True)
    pk: Mapped[str | None] = mapped_column(String(40), unique=True, nullable=True)
    code: Mapped[str | None] = mapped_column(String(30), index=True, nullable=True)
    post_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    author_profile_id: Mapped[int | None] = mapped_column(ForeignKey("profiles.id"), nullable=True)
    author_pk: Mapped[str | None] = mapped_column(String(40), nullable=True)
    author_username: Mapped[str | None] = mapped_column(String(100), index=True, nullable=True)
    text: Mapped[str | None] = mapped_column(Text, nullable=True)
    text_fragments: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    taken_at: Mapped[datetime | None] = mapped_column(DateTime, index=True, nullable=True)
    like_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    view_counts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    direct_reply_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    repost_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reshare_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quote_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_reply: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    reply_to_author: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    root_post_author: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    pinned_post_info: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    quoted_post: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    reposted_post: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    link_preview_attachment: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    tag_header: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    caption_is_edited: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    is_paid_partnership: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    media: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # image_versions2 / carousel_media
    # Служебные поля
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    collected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    detail_fetched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expanded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Денормализованная «лучшая» оценка (для списков/фильтров); по темам — в Evaluation
    relevance_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    relevance_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    relevance_method: Mapped[str | None] = mapped_column(String(16), nullable=True)
    best_topic_id: Mapped[int | None] = mapped_column(ForeignKey("topics.id"), nullable=True)
    sentiment: Mapped[str | None] = mapped_column(String(16), nullable=True)
    sentiment_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    sentiment_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    sentiment_method: Mapped[str | None] = mapped_column(String(16), nullable=True)
    raw_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    author: Mapped[Profile | None] = relationship()
    sources: Mapped[list["PostSource"]] = relationship(cascade="all, delete-orphan",
                                                      foreign_keys="PostSource.post_id")
    evaluations: Mapped[list["Evaluation"]] = relationship(cascade="all, delete-orphan")
    comments: Mapped[list["Comment"]] = relationship(cascade="all, delete-orphan")
    snapshots: Mapped[list["MetricSnapshot"]] = relationship(cascade="all, delete-orphan")


class PostSource(Base):
    __tablename__ = "post_sources"
    __table_args__ = (UniqueConstraint("post_id", "mode", "account_username", "query", "parent_post_id", name="uq_source"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id"))
    topic_id: Mapped[int | None] = mapped_column(ForeignKey("topics.id"), nullable=True)
    mode: Mapped[str] = mapped_column(String(16))  # account | search | related
    account_username: Mapped[str | None] = mapped_column(String(100), nullable=True)
    query: Mapped[str | None] = mapped_column(String(300), nullable=True)
    parent_post_id: Mapped[int | None] = mapped_column(ForeignKey("posts.id"), nullable=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Evaluation(Base):
    """Релевантность и тональность публикации относительно конкретной темы."""
    __tablename__ = "evaluations"
    __table_args__ = (UniqueConstraint("post_id", "topic_id", name="uq_eval"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id"))
    topic_id: Mapped[int] = mapped_column(ForeignKey("topics.id"))
    relevance_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    relevance_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    relevance_method: Mapped[str | None] = mapped_column(String(16), nullable=True)  # llm | heuristic | manual | prefilter
    sentiment: Mapped[str | None] = mapped_column(String(16), nullable=True)
    sentiment_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    sentiment_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    sentiment_method: Mapped[str | None] = mapped_column(String(16), nullable=True)
    manual_override: Mapped[bool] = mapped_column(Boolean, default=False)
    evaluated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Comment(Base):
    __tablename__ = "comments"
    __table_args__ = (UniqueConstraint("post_id", "pk", name="uq_comment"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id"))
    ext_id: Mapped[str | None] = mapped_column(String(60), nullable=True)
    pk: Mapped[str | None] = mapped_column(String(40), nullable=True)
    author_pk: Mapped[str | None] = mapped_column(String(40), nullable=True)
    author_username: Mapped[str | None] = mapped_column(String(100), nullable=True)
    text: Mapped[str | None] = mapped_column(Text, nullable=True)
    taken_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    like_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_reply: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    reply_to_author: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    sentiment: Mapped[str | None] = mapped_column(String(16), nullable=True)
    sentiment_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    raw_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    collected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class MetricSnapshot(Base):
    __tablename__ = "metric_snapshots"
    id: Mapped[int] = mapped_column(primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id"))
    collected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    like_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    view_counts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    direct_reply_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    repost_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reshare_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quote_count: Mapped[int | None] = mapped_column(Integer, nullable=True)


class AlertRule(Base):
    __tablename__ = "alert_rules"
    id: Mapped[int] = mapped_column(primary_key=True)
    topic_id: Mapped[int | None] = mapped_column(ForeignKey("topics.id"), nullable=True)  # NULL = все темы
    type: Mapped[str] = mapped_column(String(32))  # relevant_post | negative_sentiment | viral
    threshold: Mapped[float] = mapped_column(Float, default=0.6)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Alert(Base):
    __tablename__ = "alerts"
    id: Mapped[int] = mapped_column(primary_key=True)
    dedup_key: Mapped[str] = mapped_column(String(120), unique=True)  # защита от дублей (ТЗ п.4.10)
    rule_id: Mapped[int | None] = mapped_column(ForeignKey("alert_rules.id"), nullable=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id"))
    topic_id: Mapped[int | None] = mapped_column(ForeignKey("topics.id"), nullable=True)
    type: Mapped[str] = mapped_column(String(32))
    message: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    telegram_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    read: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AuthorSuggestion(Base):
    __tablename__ = "author_suggestions"
    __table_args__ = (UniqueConstraint("username", name="uq_suggestion_username"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(100))
    author_pk: Mapped[str | None] = mapped_column(String(40), nullable=True)
    topic_id: Mapped[int | None] = mapped_column(ForeignKey("topics.id"), nullable=True)
    source_post_id: Mapped[int | None] = mapped_column(ForeignKey("posts.id"), nullable=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | approved | rejected
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str] = mapped_column(String(32))  # monitor | search | expand | metrics | account_check
    status: Mapped[str] = mapped_column(String(16), default="running")  # running | done | error
    params: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    items_fetched: Mapped[int] = mapped_column(Integer, default=0)
    items_new: Mapped[int] = mapped_column(Integer, default=0)
    items_relevant: Mapped[int] = mapped_column(Integer, default=0)
    credits_used: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    log: Mapped[str | None] = mapped_column(Text, nullable=True)


class ApiRequest(Base):
    __tablename__ = "api_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[str] = mapped_column(String(36))
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id"), nullable=True)
    endpoint: Mapped[str] = mapped_column(String(100))
    params: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    credits_charged: Mapped[int] = mapped_column(Integer, default=0)
    credits_remaining: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    raw_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class SentimentWord(Base):
    __tablename__ = "sentiment_words"
    id: Mapped[int] = mapped_column(primary_key=True)
    word: Mapped[str] = mapped_column(String(64), unique=True)
    polarity: Mapped[str] = mapped_column(String(8))  # pos | neg
    weight: Mapped[float] = mapped_column(Float, default=1.0)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

"""FastAPI: REST API + раздача web-интерфейса.

Минимальный UI-контур по ТЗ п.5: авторизация, CRUD тем/аккаунтов/фраз,
список результатов с фильтрами и пагинацией, карточка публикации с комментариями
и аналитикой, алерты, словарь тональности, статус jobs и расход credits.
"""
from __future__ import annotations

import csv
import hashlib
import io
import secrets
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, or_, select

from . import evaluate as ev
from . import jobs as jobs_mod
from .adapters.base import ThreadsAPIError, build_client
from .db import (Base, dt_iso, engine, get_setting, init_settings, session_scope,
                 set_setting, utcnow)
from .models import (Alert, AlertRule, ApiRequest, AuthorSuggestion, Comment,
                     Evaluation, Job, MetricSnapshot, MonitoredAccount, Post,
                     PostSource, Profile, SearchPhrase, SentimentWord, Session,
                     Setting, Topic, User)
from .normalize import extract_users

STATIC_DIR = Path(__file__).resolve().parent / "static"
SECRET_KEYS = {"scrapecreators_api_key", "llm_api_key", "telegram_bot_token", "admin_password"}


# ---------- Auth ----------

def hash_pw(pw: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 120_000).hex()


def ensure_user(s, username: str, password: str, role: str):
    if s.execute(select(User).where(User.username == username)).scalar_one_or_none():
        return
    salt = secrets.token_hex(8)
    s.add(User(username=username, password_hash=hash_pw(password, salt), salt=salt, role=role))


def current_user(authorization: str | None = Header(default=None)) -> User:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "Требуется авторизация")
    token = authorization[7:]
    with session_scope() as s:
        sess = s.get(Session, token)
        if not sess or sess.expires_at < utcnow():
            raise HTTPException(401, "Сессия истекла")
        user = s.get(User, sess.user_id)
        if not user:
            raise HTTPException(401, "Пользователь не найден")
        return user


def admin_only(user: User = Depends(current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(403, "Только для администратора")
    return user


# ---------- Сериализация ----------

def topic_dict(t: Topic, phrases: list[SearchPhrase] | None = None) -> dict:
    return {"id": t.id, "name": t.name, "description": t.description,
            "organization": t.organization, "keywords_any": t.keywords_any or [],
            "keywords_stop": t.keywords_stop or [], "relevance_threshold": t.relevance_threshold,
            "active": t.active, "created_at": dt_iso(t.created_at),
            "phrases": [phrase_dict(p) for p in (phrases if phrases is not None else t.phrases)]}


def phrase_dict(p: SearchPhrase) -> dict:
    return {"id": p.id, "topic_id": p.topic_id, "phrase": p.phrase, "origin": p.origin,
            "active": p.active, "last_searched_at": dt_iso(p.last_searched_at)}


def account_dict(a: MonitoredAccount, prof: Profile | None) -> dict:
    return {"id": a.id, "username": a.username, "note": a.note, "active": a.active,
            "added_via": a.added_via, "last_checked_at": dt_iso(a.last_checked_at),
            "profile_refreshed_at": dt_iso(a.profile_refreshed_at),
            "created_at": dt_iso(a.created_at),
            "profile": {"full_name": prof.full_name, "follower_count": prof.follower_count,
                        "is_verified": prof.is_verified, "biography": prof.biography,
                        "pk": prof.pk} if prof else None}


def post_item(p: Post, topic_name: str | None) -> dict:
    return {"id": p.id, "code": p.code, "post_url": p.post_url,
            "author_username": p.author_username, "text": p.text,
            "taken_at": dt_iso(p.taken_at), "first_seen_at": dt_iso(p.first_seen_at),
            "like_count": p.like_count, "view_counts": p.view_counts,
            "direct_reply_count": p.direct_reply_count, "repost_count": p.repost_count,
            "quote_count": p.quote_count,
            "relevance_score": p.relevance_score, "relevance_reason": p.relevance_reason,
            "relevance_method": p.relevance_method,
            "sentiment": p.sentiment, "sentiment_score": p.sentiment_score,
            "best_topic_id": p.best_topic_id, "topic_name": topic_name,
            "detail_fetched_at": dt_iso(p.detail_fetched_at),
            "expanded": p.expanded_at is not None}


def eval_dict(e: Evaluation, topic_name: str | None) -> dict:
    return {"id": e.id, "topic_id": e.topic_id, "topic_name": topic_name,
            "relevance_score": e.relevance_score, "relevance_reason": e.relevance_reason,
            "relevance_method": e.relevance_method, "sentiment": e.sentiment,
            "sentiment_score": e.sentiment_score, "sentiment_reason": e.sentiment_reason,
            "sentiment_method": e.sentiment_method, "manual_override": e.manual_override,
            "evaluated_at": dt_iso(e.evaluated_at)}


def comment_dict(c: Comment) -> dict:
    return {"id": c.id, "pk": c.pk, "author_username": c.author_username, "text": c.text,
            "taken_at": dt_iso(c.taken_at), "like_count": c.like_count,
            "is_reply": c.is_reply, "reply_to_author": c.reply_to_author,
            "sentiment": c.sentiment, "sentiment_score": c.sentiment_score}


def alert_dict(a: Alert) -> dict:
    return {"id": a.id, "type": a.type, "message": a.message, "post_id": a.post_id,
            "topic_id": a.topic_id, "payload": a.payload, "read": a.read,
            "telegram_sent": a.telegram_sent, "created_at": dt_iso(a.created_at)}


def job_dict(j: Job) -> dict:
    return {"id": j.id, "type": j.type, "status": j.status, "params": j.params,
            "started_at": dt_iso(j.started_at), "finished_at": dt_iso(j.finished_at),
            "items_fetched": j.items_fetched, "items_new": j.items_new,
            "items_relevant": j.items_relevant, "credits_used": j.credits_used,
            "error": j.error, "log": j.log}


def snapshot_dict(m: MetricSnapshot) -> dict:
    return {"collected_at": dt_iso(m.collected_at), "like_count": m.like_count,
            "view_counts": m.view_counts, "direct_reply_count": m.direct_reply_count,
            "repost_count": m.repost_count, "reshare_count": m.reshare_count,
            "quote_count": m.quote_count}


# ---------- Lifespan ----------

@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)
    from .seed import ensure_basics, maybe_seed_demo
    with session_scope() as s:
        init_settings(s)
        ensure_basics(s)
    maybe_seed_demo()
    jobs_mod.start_scheduler()
    yield
    jobs_mod.shutdown_scheduler()


app = FastAPI(title="Threads Monitor", lifespan=lifespan)


@app.get("/api/health")
def health():
    return {"ok": True, "time": dt_iso(utcnow())}


# ---------- Login / me ----------

@app.post("/api/login")
def login(body: dict):
    username, password = (body.get("username") or "").strip(), body.get("password") or ""
    with session_scope() as s:
        user = s.execute(select(User).where(User.username == username)).scalar_one_or_none()
        if not user or user.password_hash != hash_pw(password, user.salt):
            raise HTTPException(401, "Неверный логин или пароль")
        token = secrets.token_urlsafe(32)
        s.add(Session(token=token, user_id=user.id, expires_at=utcnow() + timedelta(days=7)))
        return {"token": token, "username": user.username, "role": user.role}


@app.get("/api/me")
def me(user: User = Depends(current_user)):
    return {"username": user.username, "role": user.role}


@app.post("/api/me/password")
def change_password(body: dict, user: User = Depends(current_user)):
    new = body.get("password") or ""
    if len(new) < 6:
        raise HTTPException(400, "Минимум 6 символов")
    with session_scope() as s:
        u = s.get(User, user.id)
        u.salt = secrets.token_hex(8)
        u.password_hash = hash_pw(new, u.salt)
    return {"ok": True}


# ---------- Stats ----------

@app.get("/api/stats")
def stats(user: User = Depends(current_user)):
    day_start = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    with session_scope() as s:
        total = s.execute(select(func.count(Post.id))).scalar() or 0
        new_today = s.execute(select(func.count(Post.id)).where(Post.first_seen_at >= day_start)).scalar() or 0
        default_thr = float(get_setting(s, "relevance_threshold", 0.6))
        relevant = s.execute(
            select(func.count(Post.id)).select_from(Post)
            .outerjoin(Topic, Post.best_topic_id == Topic.id)
            .where(Post.relevance_score >= func.coalesce(Topic.relevance_threshold, default_thr))
        ).scalar() or 0
        negative = s.execute(select(func.count(Post.id)).where(Post.sentiment == "negative")).scalar() or 0
        unread = s.execute(select(func.count(Alert.id)).where(Alert.read == False)).scalar() or 0  # noqa: E712
        credits_today = s.execute(select(func.coalesce(func.sum(ApiRequest.credits_charged), 0))
                                  .where(ApiRequest.created_at >= day_start)).scalar() or 0
        accounts = s.execute(select(func.count(MonitoredAccount.id)).where(MonitoredAccount.active == True)).scalar() or 0  # noqa: E712
        topics = s.execute(select(func.count(Topic.id)).where(Topic.active == True)).scalar() or 0
        suggestions = s.execute(select(func.count(AuthorSuggestion.id)).where(AuthorSuggestion.status == "pending")).scalar() or 0
        last_jobs = s.execute(select(Job).order_by(Job.id.desc()).limit(5)).scalars().all()
        mode = get_setting(s, "adapter_mode", "mock")
        llm = ev.llm_available(s)
        return {"total_posts": total, "new_today": new_today, "relevant": relevant,
                "negative": negative, "unread_alerts": unread, "credits_today": credits_today,
                "active_accounts": accounts, "active_topics": topics,
                "pending_suggestions": suggestions,
                "adapter_mode": mode, "llm_enabled": llm,
                "last_jobs": [job_dict(j) for j in last_jobs]}


# ---------- Topics & phrases ----------

@app.get("/api/topics")
def list_topics(user: User = Depends(current_user)):
    with session_scope() as s:
        topics = s.execute(select(Topic).order_by(Topic.id)).scalars().all()
        return [topic_dict(t) for t in topics]


@app.post("/api/topics")
def create_topic(body: dict, user: User = Depends(admin_only)):
    if not (body.get("name") or "").strip():
        raise HTTPException(400, "Название обязательно")
    with session_scope() as s:
        t = Topic(name=body["name"].strip(), description=body.get("description") or "",
                  organization=body.get("organization") or "",
                  keywords_any=body.get("keywords_any") or [],
                  keywords_stop=body.get("keywords_stop") or [],
                  relevance_threshold=body.get("relevance_threshold"),
                  active=body.get("active", True))
        s.add(t)
        s.flush()
        return topic_dict(t, [])


@app.patch("/api/topics/{topic_id}")
def update_topic(topic_id: int, body: dict, user: User = Depends(admin_only)):
    allowed = {"name", "description", "organization", "keywords_any", "keywords_stop",
               "relevance_threshold", "active"}
    with session_scope() as s:
        t = s.get(Topic, topic_id)
        if not t:
            raise HTTPException(404, "Тема не найдена")
        for k, v in body.items():
            if k in allowed:
                setattr(t, k, v)
        return topic_dict(t)


@app.delete("/api/topics/{topic_id}")
def delete_topic(topic_id: int, user: User = Depends(admin_only)):
    with session_scope() as s:
        t = s.get(Topic, topic_id)
        if not t:
            raise HTTPException(404, "Тема не найдена")
        # отвязываем ссылки, чтобы не потерять собранные публикации
        for model, field in ((Evaluation, "topic_id"), (PostSource, "topic_id"),
                             (Alert, "topic_id"), (AlertRule, "topic_id"),
                             (AuthorSuggestion, "topic_id")):
            for row in s.execute(select(model).where(getattr(model, field) == topic_id)).scalars():
                setattr(row, field, None)
        for p in s.execute(select(Post).where(Post.best_topic_id == topic_id)).scalars():
            p.best_topic_id = None
        s.delete(t)
    return {"ok": True}


@app.post("/api/topics/{topic_id}/phrases")
def add_phrase(topic_id: int, body: dict, user: User = Depends(admin_only)):
    phrase = (body.get("phrase") or "").strip()
    if not phrase:
        raise HTTPException(400, "Фраза обязательна")
    with session_scope() as s:
        if not s.get(Topic, topic_id):
            raise HTTPException(404, "Тема не найдена")
        p = SearchPhrase(topic_id=topic_id, phrase=phrase, origin=body.get("origin", "user"))
        s.add(p)
        s.flush()
        return phrase_dict(p)


@app.post("/api/topics/{topic_id}/phrases/generate")
def generate_phrases(topic_id: int, user: User = Depends(admin_only)):
    with session_scope() as s:
        t = s.get(Topic, topic_id)
        if not t:
            raise HTTPException(404, "Тема не найдена")
        if not ev.llm_available(s):
            raise HTTPException(400, "LLM не настроен (Настройки → LLM)")
        phrases = ev.llm_generate_phrases(s, t)
        created = []
        for ph in phrases:
            p = SearchPhrase(topic_id=topic_id, phrase=ph, origin="llm")
            s.add(p)
            s.flush()
            created.append(phrase_dict(p))
        return created


@app.patch("/api/phrases/{phrase_id}")
def update_phrase(phrase_id: int, body: dict, user: User = Depends(admin_only)):
    with session_scope() as s:
        p = s.get(SearchPhrase, phrase_id)
        if not p:
            raise HTTPException(404, "Фраза не найдена")
        for k in ("phrase", "active"):
            if k in body:
                setattr(p, k, body[k])
        return phrase_dict(p)


@app.delete("/api/phrases/{phrase_id}")
def delete_phrase(phrase_id: int, user: User = Depends(admin_only)):
    with session_scope() as s:
        p = s.get(SearchPhrase, phrase_id)
        if p:
            s.delete(p)
    return {"ok": True}


# ---------- Accounts & suggestions ----------

@app.get("/api/accounts")
def list_accounts(user: User = Depends(current_user)):
    with session_scope() as s:
        accs = s.execute(select(MonitoredAccount).order_by(MonitoredAccount.id)).scalars().all()
        out = []
        for a in accs:
            prof = s.get(Profile, a.profile_id) if a.profile_id else None
            out.append(account_dict(a, prof))
        return out


@app.post("/api/accounts")
def add_account(body: dict, user: User = Depends(admin_only)):
    username = (body.get("username") or "").strip().lstrip("@").lower()
    if not username:
        raise HTTPException(400, "Username обязателен")
    with session_scope() as s:
        if s.execute(select(MonitoredAccount).where(MonitoredAccount.username == username)).scalar_one_or_none():
            raise HTTPException(400, "Аккаунт уже в списке")
        a = MonitoredAccount(username=username, note=body.get("note") or "",
                             added_via=body.get("added_via", "manual"))
        s.add(a)
        s.flush()
        result = account_dict(a, None)
    jobs_mod.submit_job("account_check", {"username": username})
    return result


@app.patch("/api/accounts/{account_id}")
def update_account(account_id: int, body: dict, user: User = Depends(admin_only)):
    with session_scope() as s:
        a = s.get(MonitoredAccount, account_id)
        if not a:
            raise HTTPException(404, "Аккаунт не найден")
        for k in ("note", "active"):
            if k in body:
                setattr(a, k, body[k])
        return account_dict(a, s.get(Profile, a.profile_id) if a.profile_id else None)


@app.delete("/api/accounts/{account_id}")
def delete_account(account_id: int, user: User = Depends(admin_only)):
    with session_scope() as s:
        a = s.get(MonitoredAccount, account_id)
        if a:
            s.delete(a)
    return {"ok": True}


@app.post("/api/accounts/{account_id}/check")
def check_account(account_id: int, user: User = Depends(admin_only)):
    with session_scope() as s:
        a = s.get(MonitoredAccount, account_id)
        if not a:
            raise HTTPException(404, "Аккаунт не найден")
        username = a.username
    jobs_mod.submit_job("account_check", {"username": username})
    return {"ok": True}


@app.get("/api/suggestions")
def list_suggestions(user: User = Depends(current_user)):
    with session_scope() as s:
        rows = s.execute(select(AuthorSuggestion).order_by(AuthorSuggestion.id.desc())).scalars().all()
        return [{"id": r.id, "username": r.username, "topic_id": r.topic_id,
                 "source_post_id": r.source_post_id, "reason": r.reason,
                 "status": r.status, "created_at": dt_iso(r.created_at)} for r in rows]


@app.post("/api/suggestions/{sid}/approve")
def approve_suggestion(sid: int, user: User = Depends(admin_only)):
    with session_scope() as s:
        sug = s.get(AuthorSuggestion, sid)
        if not sug:
            raise HTTPException(404, "Не найдено")
        sug.status = "approved"
        username = sug.username
        if not s.execute(select(MonitoredAccount).where(MonitoredAccount.username == username)).scalar_one_or_none():
            s.add(MonitoredAccount(username=username, added_via="suggestion",
                                   note="Добавлен из предложений"))
    jobs_mod.submit_job("account_check", {"username": username})
    return {"ok": True}


@app.post("/api/suggestions/{sid}/reject")
def reject_suggestion(sid: int, user: User = Depends(admin_only)):
    with session_scope() as s:
        sug = s.get(AuthorSuggestion, sid)
        if not sug:
            raise HTTPException(404, "Не найдено")
        sug.status = "rejected"
    return {"ok": True}


# ---------- Posts ----------

def _posts_query(s, f: dict):
    q = select(Post)
    if f.get("topic_id"):
        tid = int(f["topic_id"])
        q = q.where(or_(Post.best_topic_id == tid,
                        Post.id.in_(select(Evaluation.post_id).where(Evaluation.topic_id == tid))))
    if f.get("mode"):
        q = q.where(Post.id.in_(select(PostSource.post_id).where(PostSource.mode == f["mode"])))
    if f.get("sentiment"):
        q = q.where(Post.sentiment == f["sentiment"])
    if f.get("relevance_min"):
        q = q.where(Post.relevance_score >= float(f["relevance_min"]))
    if f.get("relevant_only") in ("1", "true", True):
        q = q.where(Post.relevance_score >= float(get_setting(s, "relevance_threshold", 0.6)))
    if f.get("account"):
        q = q.where(Post.author_username == f["account"].lstrip("@"))
    if f.get("q"):
        q = q.where(Post.text.ilike(f"%{f['q']}%"))
    if f.get("date_from"):
        q = q.where(Post.taken_at >= f["date_from"])
    if f.get("date_to"):
        q = q.where(Post.taken_at <= f["date_to"] + "T23:59:59")
    return q


@app.get("/api/posts")
def list_posts(request: Request, user: User = Depends(current_user)):
    f = dict(request.query_params)
    page = max(1, int(f.get("page", 1)))
    page_size = min(100, max(5, int(f.get("page_size", 20))))
    sort = f.get("sort", "new")
    with session_scope() as s:
        q = _posts_query(s, f)
        total = s.execute(select(func.count()).select_from(q.subquery())).scalar() or 0
        order = {"new": Post.first_seen_at.desc(), "old": Post.taken_at.asc(),
                 "likes": Post.like_count.desc(), "relevance": Post.relevance_score.desc(),
                 "taken": Post.taken_at.desc()}.get(sort, Post.first_seen_at.desc())
        posts = s.execute(q.order_by(order).offset((page - 1) * page_size).limit(page_size)).scalars().all()
        topic_names = {t.id: t.name for t in s.execute(select(Topic)).scalars()}
        items = []
        for p in posts:
            modes = [r.mode for r in s.execute(select(PostSource).where(PostSource.post_id == p.id)).scalars()]
            item = post_item(p, topic_names.get(p.best_topic_id))
            item["modes"] = sorted(set(modes))
            item["comments_count"] = s.execute(select(func.count(Comment.id)).where(Comment.post_id == p.id)).scalar() or 0
            items.append(item)
        return {"items": items, "total": total, "page": page, "page_size": page_size}


@app.get("/api/posts/{post_id}")
def get_post(post_id: int, user: User = Depends(current_user)):
    with session_scope() as s:
        p = s.get(Post, post_id)
        if not p:
            raise HTTPException(404, "Публикация не найдена")
        topic_names = {t.id: t.name for t in s.execute(select(Topic)).scalars()}
        data = post_item(p, topic_names.get(p.best_topic_id))
        data.update({
            "ext_id": p.ext_id, "pk": p.pk, "author_pk": p.author_pk,
            "reshare_count": p.reshare_count, "is_reply": p.is_reply,
            "reply_to_author": p.reply_to_author, "root_post_author": p.root_post_author,
            "pinned_post_info": p.pinned_post_info, "quoted_post": p.quoted_post,
            "reposted_post": p.reposted_post, "link_preview_attachment": p.link_preview_attachment,
            "tag_header": p.tag_header, "caption_is_edited": p.caption_is_edited,
            "is_paid_partnership": p.is_paid_partnership, "media": p.media,
            "sentiment_reason": p.sentiment_reason, "sentiment_method": p.sentiment_method,
            "last_seen_at": dt_iso(p.last_seen_at), "collected_at": dt_iso(p.collected_at),
            "raw_json": p.raw_json,
        })
        prof = s.get(Profile, p.author_profile_id) if p.author_profile_id else None
        data["author"] = {"full_name": prof.full_name, "follower_count": prof.follower_count,
                          "is_verified": prof.is_verified, "biography": prof.biography} if prof else None
        data["evaluations"] = [eval_dict(e, topic_names.get(e.topic_id))
                               for e in s.execute(select(Evaluation).where(Evaluation.post_id == post_id)).scalars()]
        data["comments"] = [comment_dict(c) for c in s.execute(
            select(Comment).where(Comment.post_id == post_id).order_by(Comment.taken_at)).scalars()]
        data["snapshots"] = [snapshot_dict(m) for m in s.execute(
            select(MetricSnapshot).where(MetricSnapshot.post_id == post_id)
            .order_by(MetricSnapshot.collected_at)).scalars()]
        data["sources"] = [{"mode": r.mode, "topic_id": r.topic_id,
                            "topic_name": topic_names.get(r.topic_id),
                            "account_username": r.account_username, "query": r.query,
                            "parent_post_id": r.parent_post_id, "job_id": r.job_id,
                            "created_at": dt_iso(r.created_at)}
                           for r in s.execute(select(PostSource).where(PostSource.post_id == post_id)).scalars()]
        children_ids = select(PostSource.post_id).where(PostSource.parent_post_id == post_id)
        children = s.execute(select(Post).where(Post.id.in_(children_ids))).scalars().all()
        data["related"] = [post_item(c, topic_names.get(c.best_topic_id)) for c in children]
        data["alerts"] = [alert_dict(a) for a in s.execute(
            select(Alert).where(Alert.post_id == post_id).order_by(Alert.id.desc())).scalars()]
        return data


@app.patch("/api/posts/{post_id}/labels")
def override_labels(post_id: int, body: dict, user: User = Depends(current_user)):
    """Ручная корректировка relevance/sentiment (ТЗ п.5, открытый вопрос — включено)."""
    topic_id = body.get("topic_id")
    if not topic_id:
        raise HTTPException(400, "topic_id обязателен")
    with session_scope() as s:
        p = s.get(Post, post_id)
        t = s.get(Topic, int(topic_id))
        if not p or not t:
            raise HTTPException(404, "Пост или тема не найдены")
        e = s.execute(select(Evaluation).where(Evaluation.post_id == post_id,
                                               Evaluation.topic_id == t.id)).scalar_one_or_none()
        if not e:
            e = Evaluation(post_id=post_id, topic_id=t.id)
            s.add(e)
        if "relevance_score" in body and body["relevance_score"] is not None:
            e.relevance_score = max(0.0, min(1.0, float(body["relevance_score"])))
            e.relevance_method = "manual"
        if body.get("sentiment") in ("positive", "neutral", "negative"):
            e.sentiment = body["sentiment"]
            e.sentiment_method = "manual"
            if "sentiment_score" in body and body["sentiment_score"] is not None:
                e.sentiment_score = max(-1.0, min(1.0, float(body["sentiment_score"])))
        if body.get("reason"):
            e.relevance_reason = str(body["reason"])[:500]
        e.manual_override = True
        e.evaluated_at = utcnow()
        s.flush()
        evals = s.execute(select(Evaluation).where(Evaluation.post_id == post_id)).scalars().all()
        best = max(evals, key=lambda x: x.relevance_score or 0, default=None)
        if best:
            p.relevance_score, p.relevance_reason = best.relevance_score, best.relevance_reason
            p.relevance_method, p.best_topic_id = best.relevance_method, best.topic_id
            p.sentiment, p.sentiment_score = best.sentiment, best.sentiment_score
            p.sentiment_reason, p.sentiment_method = best.sentiment_reason, best.sentiment_method
    return {"ok": True}


@app.get("/api/export/posts.csv")
def export_posts(request: Request, user: User = Depends(current_user)):
    f = dict(request.query_params)
    with session_scope() as s:
        posts = s.execute(_posts_query(s, f).order_by(Post.first_seen_at.desc()).limit(5000)).scalars().all()
        topic_names = {t.id: t.name for t in s.execute(select(Topic)).scalars()}
        buf = io.StringIO()
        buf.write("\ufeff")
        w = csv.writer(buf)
        w.writerow(["id", "url", "author", "taken_at", "text", "likes", "views", "replies",
                    "reposts", "quotes", "relevance", "sentiment", "sentiment_score", "topic", "first_seen"])
        for p in posts:
            w.writerow([p.id, p.post_url, p.author_username, dt_iso(p.taken_at), p.text,
                        p.like_count, p.view_counts, p.direct_reply_count, p.repost_count,
                        p.quote_count, p.relevance_score, p.sentiment, p.sentiment_score,
                        topic_names.get(p.best_topic_id), dt_iso(p.first_seen_at)])
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": "attachment; filename=threads_posts.csv"})


# ---------- Alerts & rules ----------

@app.get("/api/alerts")
def list_alerts(request: Request, user: User = Depends(current_user)):
    unread_only = request.query_params.get("unread") in ("1", "true")
    with session_scope() as s:
        q = select(Alert).order_by(Alert.id.desc()).limit(200)
        if unread_only:
            q = q.where(Alert.read == False)  # noqa: E712
        return [alert_dict(a) for a in s.execute(q).scalars()]


@app.post("/api/alerts/{alert_id}/read")
def read_alert(alert_id: int, user: User = Depends(current_user)):
    with session_scope() as s:
        a = s.get(Alert, alert_id)
        if a:
            a.read = True
    return {"ok": True}


@app.post("/api/alerts/read-all")
def read_all_alerts(user: User = Depends(current_user)):
    with session_scope() as s:
        for a in s.execute(select(Alert).where(Alert.read == False)).scalars():  # noqa: E712
            a.read = True
    return {"ok": True}


@app.get("/api/rules")
def list_rules(user: User = Depends(current_user)):
    with session_scope() as s:
        rules = s.execute(select(AlertRule).order_by(AlertRule.id)).scalars().all()
        topic_names = {t.id: t.name for t in s.execute(select(Topic)).scalars()}
        return [{"id": r.id, "topic_id": r.topic_id, "topic_name": topic_names.get(r.topic_id),
                 "type": r.type, "threshold": r.threshold, "enabled": r.enabled} for r in rules]


@app.post("/api/rules")
def create_rule(body: dict, user: User = Depends(admin_only)):
    if body.get("type") not in ("relevant_post", "negative_sentiment", "viral"):
        raise HTTPException(400, "Неизвестный тип правила")
    with session_scope() as s:
        r = AlertRule(topic_id=body.get("topic_id"), type=body["type"],
                      threshold=float(body.get("threshold", 0.6)), enabled=body.get("enabled", True))
        s.add(r)
        s.flush()
        return {"id": r.id}


@app.patch("/api/rules/{rule_id}")
def update_rule(rule_id: int, body: dict, user: User = Depends(admin_only)):
    with session_scope() as s:
        r = s.get(AlertRule, rule_id)
        if not r:
            raise HTTPException(404, "Правило не найдено")
        for k in ("topic_id", "threshold", "enabled"):
            if k in body:
                setattr(r, k, body[k])
    return {"ok": True}


@app.delete("/api/rules/{rule_id}")
def delete_rule(rule_id: int, user: User = Depends(admin_only)):
    with session_scope() as s:
        r = s.get(AlertRule, rule_id)
        if r:
            s.delete(r)
    return {"ok": True}


# ---------- Lexicon ----------

@app.get("/api/lexicon")
def get_lexicon(user: User = Depends(current_user)):
    with session_scope() as s:
        words = s.execute(select(SentimentWord).order_by(SentimentWord.polarity, SentimentWord.word)).scalars().all()
        return [{"id": w.id, "word": w.word, "polarity": w.polarity, "weight": w.weight} for w in words]


@app.post("/api/lexicon")
def add_lexicon_word(body: dict, user: User = Depends(admin_only)):
    word = (body.get("word") or "").strip().lower()
    if not word or body.get("polarity") not in ("pos", "neg"):
        raise HTTPException(400, "Нужны word и polarity (pos|neg)")
    with session_scope() as s:
        existing = s.execute(select(SentimentWord).where(SentimentWord.word == word)).scalar_one_or_none()
        if existing:
            existing.polarity = body["polarity"]
            existing.weight = float(body.get("weight", 1.0))
            return {"id": existing.id}
        w = SentimentWord(word=word, polarity=body["polarity"], weight=float(body.get("weight", 1.0)))
        s.add(w)
        s.flush()
        return {"id": w.id}


@app.delete("/api/lexicon/{word_id}")
def delete_lexicon_word(word_id: int, user: User = Depends(admin_only)):
    with session_scope() as s:
        w = s.get(SentimentWord, word_id)
        if w:
            s.delete(w)
    return {"ok": True}


# ---------- Jobs & credits ----------

@app.get("/api/jobs")
def list_jobs(request: Request, user: User = Depends(current_user)):
    limit = min(100, int(request.query_params.get("limit", 30)))
    job_type = request.query_params.get("type")
    with session_scope() as s:
        q = select(Job).order_by(Job.id.desc()).limit(limit)
        if job_type:
            q = q.where(Job.type == job_type)
        return [job_dict(j) for j in s.execute(q).scalars()]


@app.post("/api/jobs/run")
def run_job_manual(body: dict, user: User = Depends(admin_only)):
    job_type = body.get("type")
    if job_type not in jobs_mod.JOB_TYPES:
        raise HTTPException(400, f"type должен быть одним из {jobs_mod.JOB_TYPES}")
    jobs_mod.submit_job(job_type, body.get("params"))
    return {"ok": True, "queued": job_type}


@app.get("/api/credits/summary")
def credits_summary(request: Request, user: User = Depends(current_user)):
    days = min(60, int(request.query_params.get("days", 14)))
    since = utcnow() - timedelta(days=days)
    with session_scope() as s:
        reqs = s.execute(select(ApiRequest).where(ApiRequest.created_at >= since)).scalars().all()
        phrases = {p.phrase: p.topic_id for p in s.execute(select(SearchPhrase)).scalars()}
        topic_names = {t.id: t.name for t in s.execute(select(Topic)).scalars()}
        posts_by_url = {p.post_url: p.best_topic_id for p in s.execute(select(Post)).scalars()}
        by_day, by_endpoint, by_account, by_topic = {}, {}, {}, {}
        for r in reqs:
            day = r.created_at.strftime("%Y-%m-%d")
            by_day[day] = by_day.get(day, 0) + r.credits_charged
            by_endpoint[r.endpoint] = by_endpoint.get(r.endpoint, 0) + r.credits_charged
            params = r.params or {}
            if params.get("handle"):
                by_account[params["handle"]] = by_account.get(params["handle"], 0) + r.credits_charged
            tid = None
            if params.get("query"):
                tid = phrases.get(params["query"])
            elif params.get("url"):
                tid = posts_by_url.get(params["url"])
            if tid:
                name = topic_names.get(tid, f"topic {tid}")
                by_topic[name] = by_topic.get(name, 0) + r.credits_charged
        remaining = next((r.credits_remaining for r in reversed(reqs) if r.credits_remaining is not None), None)
        return {"by_day": dict(sorted(by_day.items())), "by_endpoint": by_endpoint,
                "by_account": by_account, "by_topic": by_topic,
                "total": sum(r.credits_charged for r in reqs),
                "credits_remaining": remaining,
                "daily_limit": get_setting(s, "daily_credit_limit", 500),
                "job_limit": get_setting(s, "job_credit_limit", 25)}


@app.get("/api/credits/requests")
def credits_requests(request: Request, user: User = Depends(current_user)):
    limit = min(200, int(request.query_params.get("limit", 50)))
    with session_scope() as s:
        reqs = s.execute(select(ApiRequest).order_by(ApiRequest.id.desc()).limit(limit)).scalars().all()
        return [{"id": r.id, "request_id": r.request_id, "job_id": r.job_id,
                 "endpoint": r.endpoint, "params": r.params, "ok": r.ok,
                 "status_code": r.status_code, "credits_charged": r.credits_charged,
                 "duration_ms": r.duration_ms, "created_at": dt_iso(r.created_at)} for r in reqs]


# ---------- Settings ----------

@app.get("/api/settings")
def get_settings(user: User = Depends(admin_only)):
    with session_scope() as s:
        rows = s.execute(select(Setting)).scalars().all()
        out = {}
        for r in rows:
            if r.key.startswith("last_run_") or r.key in ("admin_username", "admin_password"):
                continue
            val = get_setting(s, r.key)
            out[r.key] = "***" if (r.key in SECRET_KEYS and val) else val
        return out


@app.put("/api/settings")
def put_settings(body: dict, user: User = Depends(admin_only)):
    from .config import DEFAULTS
    with session_scope() as s:
        for k, v in body.items():
            if k not in DEFAULTS or k in ("admin_username", "admin_password"):
                continue
            if v == "***":
                continue
            default = DEFAULTS[k]
            try:
                if isinstance(default, bool):
                    v = bool(v) if not isinstance(v, str) else v.lower() in ("1", "true", "yes", "on")
                elif isinstance(default, int):
                    v = int(v)
                elif isinstance(default, float):
                    v = float(v)
            except (TypeError, ValueError):
                raise HTTPException(400, f"Некорректное значение для {k}")
            set_setting(s, k, v)
    return {"ok": True}


# ---------- Поиск пользователей Threads ----------

@app.get("/api/threads/users")
def threads_user_search(q: str, user: User = Depends(admin_only)):
    try:
        client = build_client()
        data = client.call("search_users", query=q)
    except ThreadsAPIError as e:
        raise HTTPException(502, str(e))
    return extract_users(data)


# ---------- Static UI ----------

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/favicon.ico")
def favicon():
    return JSONResponse({}, status_code=204)

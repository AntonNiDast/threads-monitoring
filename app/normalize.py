"""Нормализация сырых ответов ScrapeCreators во внутренние модели (ТЗ п.4.3).

Все поля nullable: отсутствие любого внешнего поля не ломает конвейер.
Изменение внешней схемы затрагивает только этот модуль и адаптеры.
"""
from __future__ import annotations

from datetime import datetime, timezone


def _g(d, *path, default=None):
    cur = d
    for k in path:
        if not isinstance(cur, dict):
            return default
        cur = cur.get(k)
        if cur is None:
            return default
    return cur


def _ts(v) -> datetime | None:
    if v is None:
        return None
    try:
        return datetime.fromtimestamp(int(v), tz=timezone.utc).replace(tzinfo=None)
    except (ValueError, TypeError, OSError):
        return None


def _int(v) -> int | None:
    try:
        return int(v) if v is not None else None
    except (ValueError, TypeError):
        return None


def _str(v) -> str | None:
    return str(v) if v is not None else None


def post_url(username: str | None, code: str | None) -> str | None:
    if username and code:
        return f"https://www.threads.com/@{username}/post/{code}"
    return None


def norm_profile(raw: dict) -> dict:
    bio = raw.get("biography")
    if not bio:
        frags = _g(raw, "text_app_biography", "text_fragments", "fragments", default=[]) or []
        bio = "".join(f.get("plaintext") or "" for f in frags if isinstance(f, dict)) or None
    return {
        "pk": _str(raw.get("pk") or raw.get("id")),
        "username": raw.get("username"),
        "full_name": raw.get("full_name"),
        "follower_count": _int(raw.get("follower_count")),
        "biography": bio,
        "bio_links": raw.get("bio_links"),
        "profile_pic_url": raw.get("profile_pic_url"),
        "hd_profile_pic_versions": raw.get("hd_profile_pic_versions"),
        "is_verified": raw.get("is_verified"),
        "text_post_app_is_private": raw.get("text_post_app_is_private"),
        "has_onboarded_to_text_post_app": raw.get("has_onboarded_to_text_post_app"),
        "transparency_label": raw.get("transparency_label"),
        "is_threads_only_user": raw.get("is_threads_only_user"),
    }


def norm_author(raw_user: dict | None) -> dict:
    raw_user = raw_user or {}
    return {
        "pk": _str(raw_user.get("pk") or raw_user.get("id")),
        "username": raw_user.get("username"),
        "full_name": raw_user.get("full_name"),
        "profile_pic_url": raw_user.get("profile_pic_url"),
        "is_verified": raw_user.get("is_verified"),
        "text_post_app_is_private": raw_user.get("text_post_app_is_private"),
        "has_onboarded_to_text_post_app": raw_user.get("has_onboarded_to_text_post_app"),
        "transparency_label": raw_user.get("transparency_label"),
    }


def _text_of(raw: dict) -> str | None:
    text = _g(raw, "caption", "text")
    if text:
        return text
    frags = _g(raw, "text_post_app_info", "text_fragments", "fragments", default=[]) or []
    joined = "".join(f.get("plaintext") or "" for f in frags if isinstance(f, dict))
    return joined or None


def norm_post(raw: dict) -> dict:
    tpa = raw.get("text_post_app_info") or {}
    share = tpa.get("share_info") or {}
    username = _g(raw, "user", "username")
    code = raw.get("code")
    media = {}
    if raw.get("image_versions2"):
        media["image_versions2"] = raw["image_versions2"]
    if raw.get("carousel_media"):
        media["carousel_media"] = raw["carousel_media"]
    return {
        "ext_id": _str(raw.get("id")),
        "pk": _str(raw.get("pk")),
        "code": code,
        "post_url": post_url(username, code),
        "author_pk": _str(_g(raw, "user", "pk") or _g(raw, "user", "id")),
        "author_username": username,
        "text": _text_of(raw),
        "text_fragments": tpa.get("text_fragments"),
        "taken_at": _ts(raw.get("taken_at")),
        "like_count": _int(raw.get("like_count")),
        "view_counts": _int(raw.get("view_counts")),
        "direct_reply_count": _int(tpa.get("direct_reply_count")),
        "repost_count": _int(tpa.get("repost_count")),
        "reshare_count": _int(tpa.get("reshare_count")),
        "quote_count": _int(tpa.get("quote_count")),
        "is_reply": tpa.get("is_reply"),
        "reply_to_author": tpa.get("reply_to_author"),
        "root_post_author": tpa.get("root_post_author"),
        "pinned_post_info": tpa.get("pinned_post_info"),
        "quoted_post": share.get("quoted_post"),
        "reposted_post": share.get("reposted_post"),
        "link_preview_attachment": tpa.get("link_preview_attachment"),
        "tag_header": tpa.get("tag_header"),
        "caption_is_edited": raw.get("caption_is_edited"),
        "is_paid_partnership": raw.get("is_paid_partnership"),
        "media": media or None,
    }


def norm_comment(raw: dict) -> dict:
    tpa = raw.get("text_post_app_info") or {}
    return {
        "ext_id": _str(raw.get("id")),
        "pk": _str(raw.get("pk")),
        "author_pk": _str(_g(raw, "user", "pk") or _g(raw, "user", "id")),
        "author_username": _g(raw, "user", "username"),
        "text": _text_of(raw),
        "taken_at": _ts(raw.get("taken_at")),
        "like_count": _int(raw.get("like_count")),
        "is_reply": tpa.get("is_reply"),
        "reply_to_author": tpa.get("reply_to_author"),
    }


def extract_posts(data: dict) -> list[dict]:
    """Список постов из ответа user/posts или search — устойчиво к имени ключа."""
    for key in ("posts", "items", "thread_items", "threads_items", "data"):
        v = data.get(key)
        if isinstance(v, list):
            return [x for x in v if isinstance(x, dict)]
    return []


def extract_detail(data: dict) -> tuple[dict | None, list[dict], list[dict], list[dict]]:
    """Детальный ответ /post -> (post, comments, threadItems, relatedPosts)."""
    post = data.get("post") or data.get("data")
    if not isinstance(post, dict):
        post = data if ("caption" in data or "pk" in data) else None
    def _list(*keys):
        for k in keys:
            v = data.get(k)
            if isinstance(v, list):
                return [x for x in v if isinstance(x, dict)]
        return []
    return (post,
            _list("comments", "replies"),
            _list("threadItems", "thread_items", "author_continuations"),
            _list("relatedPosts", "related_posts"))


def extract_users(data: dict) -> list[dict]:
    for key in ("users", "items", "data"):
        v = data.get(key)
        if isinstance(v, list):
            return [x for x in v if isinstance(x, dict)]
    return []

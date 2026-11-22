"""Оценка релевантности и тональности (ТЗ п.4.5–4.8).

Два движка:
  LLM        — OpenAI-совместимый endpoint (настройки llm_*), один вызов на пост×тему
               возвращает и релевантность, и тональность с обоснованиями.
  heuristic  — запасной вариант без ключей: ключевые слова темы + словарь тональности
               (редактируется в UI) с обработкой отрицаний.
Предфильтр (слова/стоп-условия) отсекает кандидатов ДО дорогой LLM-оценки.
"""
from __future__ import annotations

import json
import math
import re

import httpx

from .db import get_setting
from .models import SentimentWord, Topic

NEGATIONS = {"не", "ни", "no", "not", "без", "никогда"}


def _tokens(text: str) -> list[str]:
    return re.findall(r"[а-яёa-z0-9]+", (text or "").lower())


def load_lexicon(s) -> dict[str, tuple[str, float]]:
    return {w.word.lower(): (w.polarity, w.weight) for w in s.query(SentimentWord).all()}


# ---------- Предфильтр ----------

def prefilter(text: str | None, topic: Topic) -> tuple[bool, str | None]:
    t = (text or "").lower()
    if not t.strip():
        return False, "пустой текст"
    for stop in topic.keywords_stop or []:
        if stop and stop.lower() in t:
            return False, f"стоп-слово: «{stop}»"
    kws = [k.lower() for k in (topic.keywords_any or []) if k]
    if kws and not any(k in t for k in kws):
        return False, "нет ключевых слов темы"
    return True, None


# ---------- Эвристики ----------

def heuristic_relevance(text: str | None, topic: Topic) -> tuple[float, str]:
    t = (text or "").lower()
    matched = [k for k in (topic.keywords_any or []) if k and k.lower() in t]
    score = 0.0
    reasons = []
    if matched:
        score += min(0.95, 0.55 + 0.12 * (len(matched) - 1))
        reasons.append("ключевые слова: " + ", ".join(matched[:4]))
    # пересечение со словами описания темы / организации
    desc_words = {w for w in _tokens((topic.description or "") + " " + (topic.organization or "")) if len(w) > 4}
    overlap = desc_words & set(_tokens(t))
    if overlap:
        add = min(0.35, 0.08 * len(overlap))
        score += add
        reasons.append("слова темы: " + ", ".join(sorted(overlap)[:4]))
    if not reasons:
        return 0.05, "совпадений с темой не найдено"
    return round(min(1.0, score), 2), "; ".join(reasons)


def heuristic_sentiment(text: str | None, lexicon: dict) -> tuple[str, float, str]:
    t = (text or "").lower()
    toks = _tokens(t)
    pos, neg = 0.0, 0.0
    hits_pos, hits_neg = [], []
    used_spans: list[tuple[int, int]] = []
    # многословные записи словаря («не работает», «верните деньги»...)
    for word, (pol, weight) in lexicon.items():
        if " " not in word:
            continue
        start = t.find(word)
        while start != -1:
            end = start + len(word)
            used_spans.append((start, end))
            if pol == "pos":
                pos += weight; hits_pos.append(word)
            else:
                neg += weight; hits_neg.append(word)
            start = t.find(word, end)
    # одиночные слова с учётом отрицания
    for i, tok in enumerate(toks):
        entry = lexicon.get(tok)
        if not entry:
            continue
        pol, weight = entry
        negated = any(toks[j] in NEGATIONS for j in range(max(0, i - 2), i))
        if negated:
            pol = "neg" if pol == "pos" else "pos"
            weight *= 0.8
        if pol == "pos":
            pos += weight; hits_pos.append(("не " if negated else "") + tok)
        else:
            neg += weight; hits_neg.append(("не " if negated else "") + tok)
    raw = pos - neg
    score = round(math.tanh(raw / 3.0), 2)
    label = "positive" if score > 0.15 else ("negative" if score < -0.15 else "neutral")
    parts = []
    if hits_pos:
        parts.append("+ " + ", ".join(hits_pos[:4]))
    if hits_neg:
        parts.append("− " + ", ".join(hits_neg[:4]))
    reason = "; ".join(parts) if parts else "эмоционально окрашенных слов не найдено"
    return label, score, reason


# ---------- LLM ----------

_SYSTEM = (
    "Ты аналитик системы мониторинга соцсети Threads. Оцени публикацию относительно темы мониторинга. "
    "Верни СТРОГО JSON без пояснений и markdown: "
    '{"relevance_score": число 0..1, "relevance_reason": "кратко по-русски", '
    '"sentiment": "positive|neutral|negative", "sentiment_score": число -1..1, '
    '"sentiment_reason": "кратко по-русски"}. '
    "Тональность оценивай ОТНОСИТЕЛЬНО темы/организации, а не общий тон текста."
)


def llm_available(s) -> bool:
    return bool(get_setting(s, "llm_enabled", False)) and bool(get_setting(s, "llm_api_key", ""))


def _llm_chat(s, messages: list[dict], max_tokens: int = 400) -> str | None:
    base = (get_setting(s, "llm_base_url", "") or "").rstrip("/")
    key = get_setting(s, "llm_api_key", "")
    model = get_setting(s, "llm_model", "gpt-4o-mini")
    try:
        r = httpx.post(
            base + "/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            json={"model": model, "messages": messages, "temperature": 0.1, "max_tokens": max_tokens},
            timeout=45,
        )
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]
    except Exception:
        return None


def _parse_json(text: str) -> dict | None:
    if not text:
        return None
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
    m = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except ValueError:
        return None


def llm_evaluate(s, text: str, topic: Topic) -> dict | None:
    user = (
        f"Тема: {topic.name}\nОписание темы: {topic.description or '—'}\n"
        f"Организация: {topic.organization or '—'}\n\nПубликация:\n{text[:2500]}"
    )
    content = _llm_chat(s, [{"role": "system", "content": _SYSTEM}, {"role": "user", "content": user}])
    data = _parse_json(content or "")
    if not data:
        return None
    try:
        rel = max(0.0, min(1.0, float(data.get("relevance_score", 0))))
        sent = data.get("sentiment") if data.get("sentiment") in ("positive", "neutral", "negative") else "neutral"
        ss = max(-1.0, min(1.0, float(data.get("sentiment_score", 0))))
        return {
            "relevance_score": round(rel, 2),
            "relevance_reason": str(data.get("relevance_reason") or "")[:500],
            "sentiment": sent, "sentiment_score": round(ss, 2),
            "sentiment_reason": str(data.get("sentiment_reason") or "")[:500],
        }
    except (TypeError, ValueError):
        return None


def llm_generate_phrases(s, topic: Topic) -> list[str]:
    """Дополнительные поисковые формулировки от LLM (ТЗ п.2.2)."""
    content = _llm_chat(s, [
        {"role": "system", "content": "Придумай поисковые фразы для мониторинга Threads. Верни строго JSON: {\"phrases\": [\"...\"]} — 5 коротких фраз на языке темы, без решёток и кавычек."},
        {"role": "user", "content": f"Тема: {topic.name}. Описание: {topic.description}. Организация: {topic.organization}. Ключевые слова: {', '.join(topic.keywords_any or [])}."},
    ], max_tokens=300)
    data = _parse_json(content or "") or {}
    phrases = data.get("phrases") or []
    return [str(p).strip()[:300] for p in phrases if str(p).strip()][:5]


# ---------- Общая точка входа ----------

def evaluate_for_topic(s, text: str | None, topic: Topic, lexicon: dict) -> dict:
    """Возвращает поля Evaluation: relevance_* (+ sentiment_* если релевантно)."""
    ok, stop_reason = prefilter(text, topic)
    if not ok:
        return {"relevance_score": 0.0, "relevance_reason": f"Предфильтр: {stop_reason}",
                "relevance_method": "prefilter",
                "sentiment": None, "sentiment_score": None, "sentiment_reason": None, "sentiment_method": None}
    result = None
    if llm_available(s):
        result = llm_evaluate(s, text or "", topic)
    if result:
        out = {**result, "relevance_method": "llm", "sentiment_method": "llm"}
    else:
        rel, rel_reason = heuristic_relevance(text, topic)
        out = {"relevance_score": rel, "relevance_reason": rel_reason, "relevance_method": "heuristic",
               "sentiment": None, "sentiment_score": None, "sentiment_reason": None, "sentiment_method": None}
    threshold = topic.relevance_threshold if topic.relevance_threshold is not None else float(get_setting(s, "relevance_threshold", 0.6))
    if out["relevance_score"] is not None and out["relevance_score"] >= threshold and out.get("sentiment") is None:
        label, score, reason = heuristic_sentiment(text, lexicon)
        out.update(sentiment=label, sentiment_score=score, sentiment_reason=reason, sentiment_method="heuristic")
    return out

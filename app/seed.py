"""Начальное наполнение: пользователи, словарь тональности, правила алертов.

В демо-режиме (adapter_mode=mock) при пустой БД создаются демонстрационные
темы/фразы/аккаунты вокруг вымышленного бренда «Квант Банк» и сразу выполняется
первый цикл сбора, чтобы интерфейс открылся с данными.
"""
from __future__ import annotations

from sqlalchemy import select

from .db import Base, engine, get_setting, init_settings, session_scope
from .models import AlertRule, MonitoredAccount, SearchPhrase, SentimentWord, Topic

LEXICON_POS = [
    "отлично", "лучший", "люблю", "рекомендую", "круто", "спасибо", "респект",
    "доволен", "довольна", "удобно", "удобное", "летает", "приятно", "кайф",
    "супер", "класс", "нравится", "восторг", "быстро", "честный", "честному",
    "полезно", "порадовал", "топ", "огонь", "идеально", "рад", "рада",
    "good", "great", "love", "best", "awesome", "thanks", "excellent",
    "всё отлично", "лучший банк", "честному курсу", "без комиссии",
]
LEXICON_NEG = [
    "ужас", "ужасно", "кошмар", "бесит", "ненавижу", "плохо", "плохой",
    "безобразие", "стыдно", "игнорит", "молчит", "вылетает", "тормозит",
    "тормозят", "завис", "заблокировал", "заблокирована", "худший", "проблема",
    "жалоба", "обман", "развод", "потерял", "зря", "негатив", "шаблонами",
    "дурак", "игнор", "bad", "terrible", "hate", "worst", "awful", "scam",
    "не работает", "не могу", "верните деньги", "не советую", "двойную комиссию",
    "без объяснений", "поддержка молчит", "карта заблокирована", "оставили без денег",
]

DEMO_TOPICS = [
    {
        "name": "Упоминания Квант Банка",
        "organization": "Квант Банк (QuantBank)",
        "description": ("Публикации о Квант Банке (QuantBank): отзывы клиентов, новости банка, "
                        "продукты (карты, вклады, переводы, мобильное приложение), качество "
                        "сервиса и поддержки. Тональность оценивать относительно банка."),
        "keywords_any": ["квант", "quantbank"],
        "keywords_stop": ["продаю", "велосипед"],
        "phrases": ["квант банк", "quantbank", "квантбанк"],
    },
    {
        "name": "Проблемы мобильных банков",
        "organization": "",
        "description": ("Жалобы и проблемы пользователей мобильных банков в целом: приложения "
                        "не работают, блокировки карт, зависшие переводы, плохая поддержка. "
                        "Конкурентный мониторинг рынка."),
        "keywords_any": ["приложение", "карта", "банк", "перевод"],
        "keywords_stop": ["продаю"],
        "relevance_threshold": 0.55,
        "phrases": ["приложение не работает", "карта заблокирована"],
    },
]

DEMO_ACCOUNTS = ["quantbank", "fintech_review", "maria_money",
                 "tech_insider_ru", "angry_client_77", "invest_dima"]


def ensure_basics(s) -> None:
    from .api import ensure_user
    ensure_user(s, get_setting(s, "admin_username", "admin"),
                get_setting(s, "admin_password", "admin123"), "admin")
    ensure_user(s, "user", "user123", "user")
    if not s.execute(select(SentimentWord).limit(1)).scalar_one_or_none():
        for w in LEXICON_POS:
            s.add(SentimentWord(word=w, polarity="pos", weight=1.2 if " " in w else 1.0))
        for w in LEXICON_NEG:
            s.add(SentimentWord(word=w, polarity="neg", weight=1.4 if " " in w else 1.0))
    if not s.execute(select(AlertRule).limit(1)).scalar_one_or_none():
        s.add(AlertRule(type="relevant_post", threshold=0.6))
        s.add(AlertRule(type="negative_sentiment", threshold=0.3))
        s.add(AlertRule(type="viral", threshold=400))


def maybe_seed_demo() -> None:
    with session_scope() as s:
        if get_setting(s, "adapter_mode", "mock") != "mock":
            return
        if s.execute(select(Topic).limit(1)).scalar_one_or_none():
            return
        for t in DEMO_TOPICS:
            topic = Topic(name=t["name"], organization=t["organization"],
                          description=t["description"], keywords_any=t["keywords_any"],
                          keywords_stop=t["keywords_stop"],
                          relevance_threshold=t.get("relevance_threshold"))
            s.add(topic)
            s.flush()
            for ph in t["phrases"]:
                s.add(SearchPhrase(topic_id=topic.id, phrase=ph))
        for username in DEMO_ACCOUNTS:
            s.add(MonitoredAccount(username=username, note="Демо-аккаунт"))
    # первый цикл сбора — синхронно, чтобы UI открылся сразу с данными
    from .jobs import run_job
    run_job("monitor")
    run_job("search")
    run_job("expand")


if __name__ == "__main__":
    Base.metadata.create_all(engine)
    with session_scope() as sess:
        init_settings(sess)
        ensure_basics(sess)
    maybe_seed_demo()
    with session_scope() as sess:
        from .models import Post, Alert
        posts = sess.execute(select(Post)).scalars().all()
        alerts = sess.execute(select(Alert)).scalars().all()
        print(f"Seed OK: posts={len(posts)}, alerts={len(alerts)}")

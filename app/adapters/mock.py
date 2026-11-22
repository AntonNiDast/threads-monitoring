"""Mock-адаптер для демо-режима: синтетические данные в ТОЧНОЙ схеме ScrapeCreators.

Позволяет запустить и проверить весь конвейер (дедупликация, оценка, комментарии,
связанные посты, снапшоты метрик, алерты, расход credits) без ключа и бюджета.
Данные эволюционируют во времени: каждые ~2 минуты появляются новые посты,
метрики растут — как в живой сети.
"""
from __future__ import annotations

import hashlib
import random
import re
import time

from .base import ThreadsAdapter

CYCLE = 120  # секунд на «цикл» появления новых постов
_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-"
_credits_left = 99_500
_boot = int(time.time())


def _h(*parts) -> int:
    return int(hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:12], 16)


def _code(seed: int) -> str:
    rng = random.Random(seed)
    return "".join(rng.choice(_ALPHABET) for _ in range(11))


BRAND_WORDS = ("квант", "quantbank")

PERSONAS: dict[str, dict] = {
    "quantbank":       dict(name="Квант Банк", pk="63000000001", followers=184000, verified=True,
                            bio="Официальный аккаунт Квант Банка. Банк в вашем кармане.", aff=["official", "news"]),
    "fintech_review":  dict(name="Финтех Обзоры", pk="63000000002", followers=56200, verified=True,
                            bio="Честные обзоры банков и финтех-продуктов.", aff=["review", "news", "positive"]),
    "maria_money":     dict(name="Мария про деньги", pk="63000000003", followers=23800, verified=False,
                            bio="Личные финансы без воды. Копим и инвестируем.", aff=["positive", "review"]),
    "tech_insider_ru": dict(name="Тех Инсайдер", pk="63000000004", followers=91400, verified=True,
                            bio="Технологии, стартапы, финтех.", aff=["news", "noise", "review"]),
    "angry_client_77": dict(name="Недовольный клиент", pk="63000000005", followers=1200, verified=False,
                            bio="Пишу правду о сервисе. банки, слышьте нас!", aff=["negative"]),
    "invest_dima":     dict(name="Дима Инвестор", pk="63000000006", followers=12700, verified=False,
                            bio="Инвестиции, крипта и немного нытья.", aff=["review", "noise", "positive"]),
    # Авторы «из поиска» — не в мониторинге, попадут в предложения
    "bank_watch":      dict(name="Наблюдатель за банками", pk="63000000007", followers=8900, verified=False,
                            bio="Мониторю банки, чтобы вы не страдали.", aff=["banking", "negative", "news"]),
    "olya_saves":      dict(name="Оля Копилка", pk="63000000008", followers=4300, verified=False,
                            bio="Коплю на мечту и делюсь лайфхаками.", aff=["positive", "banking"]),
    "credit_guru":     dict(name="Кредитный Гуру", pk="63000000009", followers=15600, verified=False,
                            bio="Всё о кредитах, вкладах и ставках.", aff=["review", "banking", "news"]),
    "cat_lady_23":     dict(name="Котомама", pk="63000000010", followers=900, verified=False,
                            bio="Коты. Много котов.", aff=["noise"]),
    "sport_fan_23":    dict(name="Фанат Спорта", pk="63000000011", followers=2100, verified=False,
                            bio="Футбол 24/7.", aff=["noise"]),
}

TEMPLATES: list[tuple[str, str]] = [
    # official
    ("Запустили мгновенные переводы по номеру телефона в Квант Банке — без комиссии до 100 000 ₽ в месяц. Подробности в приложении.", "official"),
    ("Квант Банк обновил дизайн приложения: новая главная, виджеты и тёмная тема. Расскажите, что думаете!", "official"),
    ("Технические работы в Квант Банке завершены: все сервисы работают штатно. Спасибо за терпение 🙏", "official"),
    ("Квант Банк получил лицензию на брокерскую деятельность. Скоро — инвестиции прямо в приложении.", "official"),
    ("Совет дня: включите уведомления о расходах в приложении Квант Банка, чтобы держать бюджет под контролем.", "official"),
    # positive
    ("Перешёл в Квант Банк месяц назад — приложение летает, кэшбэк реально приходит. Наконец-то банк, который не бесит.", "positive"),
    ("Квантбанк — лучший банк для путешествий: конвертация по честному курсу, карта работает везде. Рекомендую!", "positive"),
    ("Поддержка Квант Банка ответила за две минуты и решила вопрос с переводом. Вот это сервис, респект.", "positive"),
    ("quantbank порадовал: открыл вклад под 18% за пару кликов, без походов в отделение. Будущее уже здесь.", "positive"),
    ("Кэшбэк 5% на кафе в Квант Банке — за месяц вернул почти три тысячи. Мелочь, а приятно.", "positive"),
    # negative
    ("Квант Банк опять обновился, и теперь приложение не работает на старом андроиде. Вы что там, совсем не тестируете?!", "negative"),
    ("Третий день не могу зайти в Квантбанк — приложение не работает, поддержка молчит. Худший банк, ухожу.", "negative"),
    ("Квант Банк заблокировал карту без объяснений прямо в отпуске. Спасибо, что оставили без денег в чужой стране. Ужас.", "negative"),
    ("У Квант Банка карта заблокирована за «подозрительную операцию» — я просто купил кофе! Разблокировка три дня, безобразие.", "negative"),
    ("quantbank списал двойную комиссию за перевод. Верните деньги! Поддержка отвечает шаблонами.", "negative"),
    ("Приложение Квант Банка вылетает при оплате по QR. Стыдно за такой банк в 2026 году.", "negative"),
    # review / mixed
    ("Сравниваю Квант Банк и конкурентов: у первого лучше ставки по вкладам, у других — экосистема. Пока держу две карты.", "review"),
    ("Обзор: Квантбанк для ИП. Тарифы норм, но бухгалтерия слабая. Для фрилансеров пойдёт, для ООО смотрите альтернативы.", "review"),
    ("Кто пользуется Квант Банком? Думаю перейти из-за ставки 18% на накопительный счёт. Поделитесь опытом.", "review"),
    ("Честный отзыв про quantbank: приложение удобное, но лимиты на снятие налички маленькие. В целом доволен.", "review"),
    # news
    ("Квант Банк вошёл в топ-5 банков по приросту клиентов за квартал. Конкуренция на финтех-рынке обостряется.", "news"),
    ("ЦБ снизил ключевую ставку — банки, включая Квант Банк, пересматривают условия по вкладам. Следим за рынком.", "news"),
    ("Финтех-дайджест: Квантбанк тестирует переводы по QR без комиссии, конкуренты обещают ответные меры.", "news"),
    # banking general (тема конкурентного мониторинга)
    ("У кого-нибудь ещё банковское приложение не работает с утра? Перевод завис, деньги списались. Какой банк ни возьми — везде одно.", "banking"),
    ("Карта заблокирована посреди оплаты в магазине — стоял как дурак. Банки, хватит блокировать без предупреждения!", "banking"),
    ("Сменил банк в третий раз за год: у всех приложения тормозят и поддержка боты. Есть вообще нормальный мобильный банк?", "banking"),
    # noise (нерелевантный контент — должен отсекаться)
    ("Мой кот сегодня спал 16 часов. Завидую ему каждый день, хочу так же.", "noise"),
    ("Смотрел вчера финал ЛЧ — вот это матч! До сих пор под впечатлением.", "noise"),
    ("Кто какие сериалы смотрит на выходных? Посоветуйте что-нибудь лёгкое.", "noise"),
    ("Биткоин снова штормит. Крипта — это казино, но я всё равно смотрю графики каждый час.", "noise"),
    ("Рецепт идеальных сырников: творог 500 г, яйцо, две ложки сахара. Секрет — рисовая мука.", "noise"),
    ("Переехал в новый район, теперь до работы 10 минут пешком. Счастье в мелочах.", "noise"),
    ("Продаю велосипед, почти новый, самовывоз. Пишите в личку.", "noise"),
]

COMMENTS = [
    ("Подтверждаю, у меня так же — всё отлично работает", "pos"),
    ("Лучший банк, сам пользуюсь каждый день", "pos"),
    ("Спасибо, что поделились! Очень полезно", "pos"),
    ("Ого, круто, надо попробовать", "pos"),
    ("У меня та же проблема, ужас просто", "neg"),
    ("Поддержка игнорит, кошмар какой-то", "neg"),
    ("Не советую этот банк никому, плохой сервис", "neg"),
    ("Верните деньги, безобразие!", "neg"),
    ("А в каком регионе это работает?", "neutral"),
    ("Сколько по времени заняло?", "neutral"),
    ("Тоже думаю перейти, изучаю варианты", "neutral"),
    ("Подписался, интересно наблюдать", "neutral"),
]

CONTINUATIONS = [
    "Продолжение: лимиты и тарифы можно посмотреть в разделе «Тарифы» в приложении.",
    "И да — для премиум-клиентов комиссия не списывается вообще.",
    "Отвечаю на частый вопрос: переводы работают и на карты других банков.",
]


def _persona(handle: str) -> dict:
    h = handle.lstrip("@").lower()
    if h in PERSONAS:
        return PERSONAS[h]
    # неизвестный аккаунт в демо-режиме — синтетическая персона
    seed = _h("persona", h)
    return dict(name=h.replace("_", " ").title(), pk=str(64000000000 + seed % 10**9),
                followers=500 + seed % 50000, verified=False,
                bio=f"Демо-профиль @{h} (синтетические данные mock-адаптера).",
                aff=["review", "noise", "positive", "banking"])


def _templates_for(p: dict) -> list[str]:
    return [t for t, c in TEMPLATES if c in p["aff"]]


def _make_post(username: str, p: dict, text: str, seed_key, taken_at: int) -> dict:
    seed = _h("post", username, seed_key)
    rng = random.Random(seed)
    pk = str(3600000000000000000 + seed % 10**15)
    code = _code(seed)
    now = int(time.time())
    age_h = max(0.2, (now - taken_at) / 3600)
    pop = (p["followers"] ** 0.5) / 8
    likes = int(pop * (1 + age_h ** 0.6) * (0.5 + rng.random()))
    bucket = now // CYCLE
    growth_buckets = min(120, max(0, bucket - taken_at // CYCLE))  # рост первые ~4 часа, затем плато
    likes += growth_buckets * max(1, int(pop / 20))
    views = likes * (30 + rng.randint(0, 50)) + rng.randint(50, 400)
    return {
        "id": f"{pk}_{p['pk']}", "pk": pk, "code": code,
        "user": {"pk": p["pk"], "id": p["pk"], "username": username,
                 "full_name": p["name"], "profile_pic_url": None,
                 "is_verified": p["verified"], "text_post_app_is_private": False,
                 "has_onboarded_to_text_post_app": True, "transparency_label": None},
        "caption": {"text": text, "pk": str(18000000000000000 + seed % 10**14)},
        "caption_is_edited": rng.random() < 0.1,
        "taken_at": taken_at,
        "like_count": likes,
        "text_post_app_info": {
            "direct_reply_count": max(0, likes // 8 + rng.randint(0, 3)),
            "repost_count": likes // 15, "reshare_count": likes // 20,
            "quote_count": likes // 25,
            "is_reply": False, "reply_to_author": None, "root_post_author": None,
            "pinned_post_info": {"is_pinned_to_profile": False, "is_pinned_to_parent_post": False},
            "share_info": {"quoted_post": None, "reposted_post": None},
            "link_preview_attachment": None,
            "tag_header": {"display_name": "QuantBank", "id": "18400000000000001"} if any(w in text.lower() for w in BRAND_WORDS) else None,
            "text_fragments": {"fragments": [{"fragment_type": "plaintext", "plaintext": text}]},
        },
        "is_paid_partnership": None,
        "image_versions2": {"candidates": []},
        "carousel_media": None,
        "media_type": 19,
        "_views": views,  # внутреннее: отдаём только в детальном ответе, как реальный API
    }


def _all_posts() -> list[dict]:
    """Пул: базовые посты персон + новые, появляющиеся по временным бакетам."""
    now = int(time.time())
    bucket = now // CYCLE
    out = []
    for username, p in PERSONAS.items():
        texts = _templates_for(p)
        for i, text in enumerate(texts):
            taken = _boot - (i + 1) * 6 * 3600 - _h(username, i) % 3600
            out.append(_make_post(username, p, text, ("base", i), taken))
        # новые посты последних 24 бакетов (~48 минут истории)
        for b in range(bucket - 24, bucket + 1):
            if _h("new", username, b) % 10 < 4:
                rng = random.Random(_h("pick", username, b))
                text = rng.choice(texts)
                taken = b * CYCLE + _h(username, b) % 60
                if taken <= now:
                    out.append(_make_post(username, p, text, ("new", b), taken))
    return out


def _wrap(payload: dict) -> dict:
    global _credits_left
    _credits_left -= 1
    time.sleep(0.03)
    return {"success": True, "credits_charged": 1, "credits_remaining": _credits_left, **payload}


def _strip(post: dict) -> dict:
    return {k: v for k, v in post.items() if not k.startswith("_")}


class MockThreadsAdapter(ThreadsAdapter):
    def profile(self, handle: str) -> dict:
        h = handle.lstrip("@").lower()
        p = _persona(h)
        growth = (int(time.time()) // CYCLE) % 100
        return _wrap({
            "pk": p["pk"], "id": p["pk"], "username": h, "full_name": p["name"],
            "follower_count": p["followers"] + growth * 3,
            "biography": p["bio"],
            "text_app_biography": {"text_fragments": {"fragments": [{"fragment_type": "plaintext", "plaintext": p["bio"]}]}},
            "bio_links": [{"url": f"https://example.com/{h}", "is_verified": False, "link_id": "17800000000000001"}],
            "profile_pic_url": None, "hd_profile_pic_versions": [],
            "is_verified": p["verified"], "text_post_app_is_private": False,
            "has_onboarded_to_text_post_app": True,
            "transparency_label": None, "is_threads_only_user": False,
        })

    def user_posts(self, handle: str) -> dict:
        h = handle.lstrip("@").lower()
        p = _persona(h)
        texts = _templates_for(p)
        now = int(time.time())
        bucket = now // CYCLE
        posts = []
        for i, text in enumerate(texts):
            taken = _boot - (i + 1) * 6 * 3600 - _h(h, i) % 3600
            posts.append(_make_post(h, p, text, ("base", i), taken))
        for b in range(bucket - 24, bucket + 1):
            if _h("new", h, b) % 10 < 4:
                rng = random.Random(_h("pick", h, b))
                text = rng.choice(texts)
                taken = b * CYCLE + _h(h, b) % 60
                if taken <= now:
                    posts.append(_make_post(h, p, text, ("new", b), taken))
        posts.sort(key=lambda x: x["taken_at"], reverse=True)
        return _wrap({"posts": [_strip(x) for x in posts[:25]]})

    def search(self, query: str) -> dict:
        q = query.lower().strip()
        pool = [p for p in _all_posts() if q in (p["caption"]["text"] or "").lower()]
        pool.sort(key=lambda x: x["taken_at"], reverse=True)
        return _wrap({"posts": [_strip(x) for x in pool[:10]]})  # как реальный API: до 10

    def search_users(self, query: str) -> dict:
        q = query.lower().strip()
        users = []
        for username, p in PERSONAS.items():
            if q in username or q in p["name"].lower() or q in p["bio"].lower():
                users.append({"pk": p["pk"], "username": username, "full_name": p["name"],
                              "follower_count": p["followers"], "is_verified": p["verified"],
                              "profile_pic_url": None})
        return _wrap({"users": users})

    def post(self, url: str) -> dict:
        m = re.search(r"/post/([A-Za-z0-9_-]+)", url or "")
        code = m.group(1) if m else None
        pool = _all_posts()
        target = next((p for p in pool if p["code"] == code), None)
        if target is None:
            # неизвестный код — синтетический пост (демо-устойчивость)
            p = _persona("unknown_author")
            target = _make_post("unknown_author", p, f"Демо-пост по ссылке {url}", ("url", code), int(time.time()) - 3600)
        rng = random.Random(_h("detail", target["pk"]))
        post = _strip(target)
        post["view_counts"] = target["_views"]
        # комментарии
        comments = []
        names = list(PERSONAS.keys())
        for i in range(2 + rng.randint(0, 3)):
            cu = rng.choice(names)
            cp = PERSONAS[cu]
            text, _pol = rng.choice(COMMENTS)
            cpk = str(3700000000000000000 + _h(target["pk"], i) % 10**15)
            comments.append({
                "id": f"{cpk}_{cp['pk']}", "pk": cpk,
                "user": {"pk": cp["pk"], "id": cp["pk"], "username": cu, "is_verified": cp["verified"],
                         "profile_pic_url": None, "text_post_app_is_private": False,
                         "has_onboarded_to_text_post_app": True},
                "caption": {"text": text, "pk": str(18100000000000000 + _h(cpk) % 10**13)},
                "taken_at": target["taken_at"] + (i + 1) * 600,
                "like_count": rng.randint(0, 40),
                "text_post_app_info": {
                    "is_reply": i > 0 and rng.random() < 0.4,
                    "reply_to_author": {"username": target["user"]["username"], "id": target["user"]["pk"]} if i > 0 else None,
                    "direct_reply_count": 0, "repost_count": 0, "quote_count": 0, "reshare_count": None,
                },
                "code": _code(_h(cpk)),
            })
        # продолжения автора
        thread_items = []
        if target["user"]["username"] == "quantbank" or rng.random() < 0.25:
            for j in range(1 + rng.randint(0, 1)):
                cont = _make_post(target["user"]["username"], _persona(target["user"]["username"]),
                                  rng.choice(CONTINUATIONS), ("cont", target["pk"], j),
                                  target["taken_at"] + 300 * (j + 1))
                cont["text_post_app_info"]["is_reply"] = True
                cont["text_post_app_info"]["reply_to_author"] = {"username": target["user"]["username"], "id": target["user"]["pk"]}
                cont["text_post_app_info"]["root_post_author"] = {"pk": target["user"]["pk"], "id": target["user"]["pk"]}
                thread_items.append(_strip(cont))
        # связанные публикации (другие авторы, про бренд)
        related = [p for p in pool
                   if p["code"] != target["code"]
                   and p["user"]["username"] != target["user"]["username"]
                   and any(w in p["caption"]["text"].lower() for w in BRAND_WORDS)]
        rng.shuffle(related)
        related_posts = [_strip(p) for p in related[:4]]
        return _wrap({"post": post, "comments": comments,
                      "threadItems": thread_items, "relatedPosts": related_posts})

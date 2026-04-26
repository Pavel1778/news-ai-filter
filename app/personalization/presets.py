from __future__ import annotations

from copy import deepcopy
from typing import Any


FEED_PRESETS: dict[str, dict[str, Any]] = {
    "important": {
        "label": "Самое важное",
        "topics": [],
        "instruction": "",
        "source_usernames": [],
        "only_important": True,
        "min_importance": 35,
    },
    "ai": {
        "label": "ИИ",
        "topics": ["ai", "technology"],
        "instruction": "искусственный интеллект, нейросети, OpenAI, модели, AI, artificial intelligence, machine learning, LLM, без слухов",
        "source_usernames": [
            "rss_ai_news",
            "rss_mit_technology_review",
            "rss_theverge",
            "rss_bbc_technology",
            "rss_habr_news",
        ],
    },
    "business": {
        "label": "Бизнес",
        "topics": ["business", "startups"],
        "instruction": "бизнес, рынки, компании, сделки, банки, инвестиции, только значимые события",
        "source_usernames": ["rss_rbc", "rss_vedomosti", "rss_nyt_business", "rss_techcrunch", "rss_venturebeat"],
    },
    "crypto": {
        "label": "Крипта",
        "topics": ["crypto"],
        "instruction": "криптовалюты, bitcoin, ethereum, блокчейн, биржи, регулирование, без хайпа",
        "source_usernames": ["rss_coindesk", "rss_cointelegraph", "rss_decrypt"],
    },
    "politics": {
        "label": "Политика",
        "topics": ["politics", "world"],
        "instruction": "политика и международные события, без спорта и шоу-бизнеса",
        "source_usernames": [
            "rss_interfax",
            "rss_kommersant",
            "rss_rbc",
            "rss_bbc_world_news",
            "rss_guardian_world",
            "rss_france24",
        ],
    },
    "science": {
        "label": "Наука",
        "topics": ["science"],
        "instruction": "наука, исследования, космос, медицина, открытия, только проверяемые факты",
        "source_usernames": ["rss_nplus1", "rss_sciencedaily", "rss_mit_technology_review"],
    },
    "startups": {
        "label": "Стартапы",
        "topics": ["startups", "technology", "business"],
        "instruction": "стартапы, startup, venture, funding, founder, венчурные сделки, новые продукты, запуск компаний, технологический бизнес",
        "source_usernames": ["rss_techcrunch", "rss_venturebeat", "rss_vc", "rss_theverge"],
    },
    "technology": {
        "label": "Технологии",
        "topics": ["technology", "ai", "startups"],
        "instruction": "технологии, гаджеты, софт, кибербезопасность, платформы, значимые обновления",
        "source_usernames": [
            "rss_theverge",
            "rss_bbc_technology",
            "rss_habr_news",
            "rss_cnews",
            "rss_mit_technology_review",
        ],
    },
    "games": {
        "label": "Игры",
        "topics": ["games"],
        "instruction": "игры, game, gaming, Xbox, PlayStation, Nintendo, Steam, игровая индустрия, консоли, студии, геймдев, без рекламных подборок",
        "source_usernames": [
            "rss_polygon",
            "rss_ign_games",
            "rss_gamespot",
            "rss_rockpapershotgun",
            "rss_eurogamer",
            "rss_dtf",
        ],
    },
}


def list_presets() -> list[dict[str, Any]]:
    return [{"key": key, **deepcopy(value)} for key, value in FEED_PRESETS.items()]


def get_preset(key: str | None) -> dict[str, Any] | None:
    if not key:
        return None
    preset = FEED_PRESETS.get(key)
    if not preset:
        return None
    return {"key": key, **deepcopy(preset)}

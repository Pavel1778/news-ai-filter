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
        "instruction": "искусственный интеллект, нейросети, OpenAI, модели, AI, machine learning, LLM, без слухов",
        "source_usernames": [
            "habr_com",
            "tproger",
            "vcnews",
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
        "source_usernames": [
            "rbc_news",
            "kommersant",
            "vcnews",
            "rb_ru",
            "rss_rbc",
            "rss_vedomosti",
            "rss_nyt_business",
            "rss_techcrunch",
            "rss_venturebeat",
        ],
    },
    "crypto": {
        "label": "Крипта",
        "topics": ["crypto"],
        "instruction": "криптовалюты, bitcoin, ethereum, блокчейн, биржи, регулирование, без хайпа",
        "source_usernames": [
            "forklog",
            "bitsmedia",
            "cointelegraph",
            "rss_cryptoslate",
            "rss_cointelegraph",
            "rss_decrypt",
        ],
    },
    "politics": {
        "label": "Политика",
        "topics": ["politics", "world"],
        "instruction": "политика и международные события, без спорта и шоу-бизнеса",
        "source_usernames": [
            "rian_ru",
            "rbc_news",
            "kommersant",
            "tass_agency",
            "bbcrussian",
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
        "source_usernames": [
            "nplusone",
            "nakedscience",
            "postnauka",
            "rss_nplus1",
            "rss_sciencedaily",
            "rss_mit_technology_review",
        ],
    },
    "food": {
        "label": "Еда",
        "topics": ["food"],
        "instruction": "еда, питание, рестораны, продукты, кухня, рецепты, гастрономия",
        "source_usernames": [
            "rss_nyt_food",
            "rss_guardian_food",
            "rss_bbc_good_food",
            "rss_eater",
            "rss_lenta",
            "rss_rbc",
        ],
    },
    "culture": {
        "label": "Культура",
        "topics": ["culture"],
        "instruction": "кино, музыка, сериалы, культура, театр, искусство, выставки",
        "source_usernames": [
            "rss_guardian_culture",
            "rss_nyt_arts",
            "rss_lenta",
            "rss_rbc",
        ],
    },
    "sports": {
        "label": "Спорт",
        "topics": ["sports"],
        "instruction": "спорт, футбол, хоккей, матчи, турниры, команды",
        "source_usernames": [
            "rss_championat",
            "rss_espn",
            "rss_lenta",
        ],
    },
    "startups": {
        "label": "Стартапы",
        "topics": ["startups", "technology", "business"],
        "instruction": "стартапы, venture, funding, founders, новые продукты, запуск компаний, технологический бизнес",
        "source_usernames": [
            "vcnews",
            "rb_ru",
            "tproger",
            "rss_techcrunch",
            "rss_venturebeat",
            "rss_vc",
            "rss_theverge",
        ],
    },
    "technology": {
        "label": "Технологии",
        "topics": ["technology", "ai", "startups"],
        "instruction": "технологии, гаджеты, софт, кибербезопасность, платформы, значимые обновления",
        "source_usernames": [
            "habr_com",
            "tproger",
            "vcnews",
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
        "instruction": "игры, киберспорт, esports, gaming, Xbox, PlayStation, Nintendo, Steam, игровая индустрия, консоли, студии, геймдев, без рекламных подборок",
        "source_usernames": [
            "dtfbest",
            "igromania",
            "kanobu",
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


def ingest_preset_keys() -> list[str]:
    return [key for key, preset in FEED_PRESETS.items() if preset.get("source_usernames")]


def get_preset(key: str | None) -> dict[str, Any] | None:
    if not key:
        return None
    preset = FEED_PRESETS.get(key)
    if not preset:
        return None
    return {"key": key, **deepcopy(preset)}


def source_usernames_for_preset(key: str | None) -> list[str]:
    preset = get_preset(key)
    if not preset:
        return []
    return list(dict.fromkeys(preset.get("source_usernames", [])))


def infer_preset_from_instruction(instruction: str | None) -> str | None:
    if not instruction:
        return None
    text = instruction.lower()
    aliases = {
        "ai": ("ии", "ai", "нейросет", "openai", "llm", "искусственный интеллект"),
        "business": ("бизнес", "рынок", "банк", "акции", "инвест", "business", "market", "stocks"),
        "crypto": ("крипт", "bitcoin", "биткоин", "ethereum", "blockchain", "блокчейн", "binance"),
        "politics": ("политик", "выбор", "президент", "санкц", "правительств", "world", "trump", "biden", "росси", "фронт", "сво", "украин"),
        "science": ("наук", "исслед", "космос", "медицин", "science", "space", "nasa"),
        "food": ("еда", "еды", "еду", "питание", "ресторан", "кухня", "кулинар", "food", "recipe", "restaurant"),
        "culture": ("кино", "фильм", "сериал", "музык", "культур", "театр", "искусств", "culture", "movie", "music"),
        "games": ("киберспорт", "киберспортив", "esports", "e-sports", "игры", "игра", "gaming", "playstation", "xbox", "steam", "гейм", "nintendo", "mario", "sony"),
        "sports": ("спорт", "спортив", "футбол", "хоккей", "матч", "теннис", "sports", "football"),
        "startups": ("стартап", "startup", "venture", "funding", "founder"),
        "technology": ("технолог", "гаджет", "софт", "кибер", "apple", "google", "iphone", "android", "айти", "it", "программ", "разработ"),
    }
    words = set(text.split())
    for key, terms in aliases.items():
        if any(_alias_matches(term, text, words) for term in terms):
            return key
    return None


def _alias_matches(alias: str, text: str, words: set[str]) -> bool:
    if alias == "спорт":
        return alias in words
    if len(alias) <= 4 and any("а" <= char <= "я" or char == "ё" for char in alias):
        forms = {alias}
        if alias in {"еда", "еды", "еду", "еде", "едой"}:
            forms.update({"еда", "еды", "еду", "еде", "едой"})
        return bool(forms & words)
    if len(alias) <= 2:
        return alias in words
    return alias in text

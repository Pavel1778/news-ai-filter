from __future__ import annotations

from dataclasses import dataclass, field
from difflib import SequenceMatcher

from app.search.alias_expander import expand_query_aliases
from app.search.date_intent import DateRange, MONTH_WORDS, parse_date_range
from app.search.query_normalizer import normalize_query_text
from app.utils.text_utils import normalize_for_hash


@dataclass(slots=True)
class QueryIntent:
    raw: str
    tokens: list[str]
    preset: str | None = None
    topics: set[str] = field(default_factory=set)
    source_terms: set[str] = field(default_factory=set)
    broad: bool = False
    date_range: DateRange | None = None


STOP_WORDS = {
    "про",
    "что",
    "как",
    "это",
    "для",
    "или",
    "новости",
    "новость",
    "найди",
    "покажи",
    "последние",
    "свежие",
    "главные",
    "сегодня",
    "сейчас",
    "за",
    "на",
    "about",
    "news",
    "find",
    "show",
    "latest",
    "the",
    "and",
    "for",
    "with",
    "без",
    "исключи",
    "убери",
    "кроме",
    *MONTH_WORDS,
}

NEGATIVE_MARKERS = {"без", "исключи", "убери", "кроме"}
ALLOWED_SHORT = {"ai", "ии", "it", "vr", "ar", "ml", "cs", "кс", "ps"}

TOPIC_ALIASES: dict[str, tuple[str, ...]] = {
    "ai": ("ии", "ai", "нейросет", "openai", "chatgpt", "llm", "искусственный интеллект"),
    "business": ("бизнес", "рынок", "банк", "банки", "акции", "инвест", "эконом", "business", "market", "stocks"),
    "crypto": ("крипт", "bitcoin", "биткоин", "ethereum", "blockchain", "блокчейн", "binance"),
    "politics": (
        "политик",
        "россия",
        "россии",
        "рф",
        "госдум",
        "правительств",
        "президент",
        "выбор",
        "санкц",
        "фронт",
        "сво",
        "украин",
        "войн",
        "world",
        "trump",
        "biden",
    ),
    "science": ("наук", "исслед", "космос", "медицин", "science", "space", "nasa"),
    "food": ("еда", "еды", "еду", "питание", "ресторан", "рестораны", "кухня", "кулинар", "food", "recipe", "restaurant"),
    "culture": ("кино", "фильм", "сериал", "музык", "культур", "театр", "искусств", "culture", "movie", "music"),
    "games": (
        "киберспорт",
        "киберспортив",
        "esports",
        "e-sports",
        "gaming",
        "dota",
        "counter strike",
        "cs2",
        "\u0434\u043e\u0442\u0430",
        "\u043a\u04412",
        "gta",
        "\u0433\u0442\u0430",
        "minecraft",
        "\u043c\u0430\u0439\u043d\u043a\u0440\u0430\u0444\u0442",
        "roblox",
        "\u0440\u043e\u0431\u043b\u043e\u043a\u0441",
        "fortnite",
        "\u0444\u043e\u0440\u0442\u043d\u0430\u0439\u0442",
        "valorant",
        "\u0432\u0430\u043b\u043e\u0440\u0430\u043d\u0442",
        "playstation",
        "xbox",
        "steam",
        "гейм",
        "nintendo",
        "mario",
        "sony",
        "игры",
        "игра",
    ),
    "sports": ("спорт", "спортив", "футбол", "хоккей", "матч", "теннис", "лига", "sports", "football", "hockey"),
    "startups": ("стартап", "startup", "venture", "funding", "founder"),
    "technology": (
        "айти",
        "it",
        "технолог",
        "софт",
        "программ",
        "разработ",
        "код",
        "кибер",
        "гаджет",
        "apple",
        "google",
        "iphone",
        "android",
    ),
}

PRESET_TOPICS = {
    "ai": {"ai"},
    "business": {"business"},
    "crypto": {"crypto"},
    "politics": {"politics", "world", "local"},
    "science": {"science"},
    "food": {"food"},
    "culture": {"culture"},
    "sports": {"sports"},
    "startups": {"startups"},
    "technology": {"technology", "ai", "startups"},
    "games": {"games"},
}

GENERAL_TOPIC_TERMS = {
    "ии",
    "ai",
    "айти",
    "it",
    "бизнес",
    "крипта",
    "крипто",
    "политика",
    "наука",
    "еда",
    "питание",
    "рестораны",
    "кино",
    "спорт",
    "стартапы",
    "стартап",
    "технологии",
    "технология",
    "игры",
    "игра",
}

WHOLE_WORD_ALIASES = {"спорт"}


def parse_query_intent(query: str | None) -> QueryIntent:
    raw = query or ""
    normalized = normalize_query_text(raw)
    tokens = _query_tokens(normalized)
    alias_text = " ".join(sorted(expand_query_aliases(normalized)))
    expanded_normalized = normalize_for_hash(f"{normalized} {alias_text}")
    preset = _infer_preset(expanded_normalized)
    topics = set(PRESET_TOPICS.get(preset or "", set()))
    if "фронт" in normalized or "сво" in normalized or "украин" in normalized:
        topics.update({"politics", "world"})
    if "росси" in normalized or "россия" in normalized or "рф" in normalized:
        topics.update({"politics", "world", "local"})
    broad = _is_broad(normalized, tokens, preset)
    return QueryIntent(
        raw=raw,
        tokens=tokens,
        preset=preset,
        topics=topics,
        broad=broad,
        date_range=parse_date_range(raw),
    )


def _query_tokens(normalized: str) -> list[str]:
    tokens: list[str] = []
    skip_negative_terms = 0
    for token in normalized.split():
        if token in NEGATIVE_MARKERS:
            skip_negative_terms = 2
            continue
        if skip_negative_terms:
            skip_negative_terms -= 1
            continue
        if (len(token) < 3 and token not in ALLOWED_SHORT) or token in STOP_WORDS:
            continue
        if token not in tokens:
            tokens.append(token)
    return tokens[:16]


def _infer_preset(normalized: str) -> str | None:
    words = set(normalized.split())
    for preset, aliases in TOPIC_ALIASES.items():
        if any(_alias_matches(alias, normalized, words) for alias in aliases):
            return preset
    return None


def _alias_matches(alias: str, normalized: str, words: set[str]) -> bool:
    if alias in WHOLE_WORD_ALIASES:
        return alias in words
    if len(alias) <= 4 and _has_cyrillic(alias):
        return bool(_short_forms(alias) & words)
    if len(alias) <= 2:
        return alias in words
    if alias in normalized:
        return True
    alias_words = normalize_for_hash(alias).split()
    if len(alias_words) == 1 and len(alias_words[0]) >= 5:
        target = alias_words[0]
        return any(
            abs(len(word) - len(target)) <= 2 and SequenceMatcher(None, word, target).ratio() >= 0.84
            for word in words
        )
    return False


def _has_cyrillic(value: str) -> bool:
    return any("а" <= char <= "я" or char == "ё" for char in value)


def _short_forms(value: str) -> set[str]:
    forms = {value}
    if value in {"еда", "еды", "еду", "еде", "едой"}:
        forms.update({"еда", "еды", "еду", "еде", "едой"})
    return forms


def _is_broad(normalized: str, tokens: list[str], preset: str | None) -> bool:
    broad_markers = ("последн", "свеж", "главн", "сегодня", "сейчас", "новост")
    if any(marker in normalized for marker in broad_markers) and _is_general_topic_query(tokens):
        return True
    if preset and len(tokens) <= 2 and any(token in GENERAL_TOPIC_TERMS for token in tokens):
        return True
    return False


def _is_general_topic_query(tokens: list[str]) -> bool:
    return bool(tokens) and all(token in GENERAL_TOPIC_TERMS for token in tokens)

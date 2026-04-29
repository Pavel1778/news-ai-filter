from __future__ import annotations

import re

from app.utils.mojibake import repair_text
from app.utils.text_utils import normalize_for_hash, normalize_spaces


NEWS_VERBS = {
    "сообщил",
    "сообщили",
    "заявил",
    "заявили",
    "рассказал",
    "объявил",
    "объявили",
    "представил",
    "представили",
    "запустил",
    "запустили",
    "выпустил",
    "выпустили",
    "опубликовал",
    "опубликовали",
    "принял",
    "приняли",
    "одобрил",
    "одобрили",
    "задержал",
    "задержали",
    "погиб",
    "погибли",
    "атаковал",
    "атаковала",
    "атаковали",
    "обстрелял",
    "обстреляли",
    "повредил",
    "повредили",
    "разрушил",
    "разрушили",
    "эвакуировали",
    "вырос",
    "снизился",
    "подорожал",
    "подешевел",
    "reported",
    "said",
    "announced",
    "launched",
    "released",
    "published",
}

LOW_VALUE_MARKERS = {
    "стрим",
    "онлайн",
    "подписаться",
    "подпишись",
    "наш канал",
    "канал рбк",
    "приложение рбк",
    "рбк в максе",
    "рбк в max",
    "скачайте приложение",
    "читать в max",
    "читать в максе",
    "реклама",
    "промокод",
    "розыгрыш",
    "голосам",
    "поддержите канал",
    "дайджест",
    "good morning",
    "subscribe",
    "follow us",
}

PROMO_TAIL_PATTERNS = [
    re.compile(r"[\s▪•·;,-]+канал\s+рбк\b.*$", re.IGNORECASE | re.DOTALL),
    re.compile(r"[\s▪•·;,-]+приложение\s+рбк\b.*$", re.IGNORECASE | re.DOTALL),
    re.compile(r"[\s▪•·;,-]+рбк\s+в\s+[«\"]?(?:максе|max)\b.*$", re.IGNORECASE | re.DOTALL),
    re.compile(r"[\s▪•·;,-]+(?:подписывайтесь|подпишитесь|скачайте приложение|наш канал)\b.*$", re.IGNORECASE | re.DOTALL),
]

TEASER_ONLY_MARKERS = {
    "в инфографике",
    "инфографика",
    "смотрите видео",
    "видео дня",
    "фоторепортаж",
    "читайте подробнее",
}


def cleanup_news_text(text: str) -> str:
    text = repair_text(text or "")
    for pattern in PROMO_TAIL_PATTERNS:
        text = pattern.sub("", text)
    text = re.sub(r"[▪•·]\s*", "\n", text)
    lines = [normalize_spaces(line) for line in text.splitlines()]
    useful: list[str] = []
    for line in lines:
        if not line:
            continue
        if _is_noise_line(line):
            continue
        useful.append(line)
    return "\n".join(_dedupe(useful))


def is_newsworthy(text: str, *, views: int = 0, reactions: int = 0) -> bool:
    cleaned = cleanup_news_text(text)
    normalized = normalize_for_hash(cleaned)
    words = normalized.split()
    if len(words) < 8:
        return False
    if _is_low_value_only(normalized, words):
        return False
    if _is_teaser_without_detail(normalized, words):
        return False
    has_news_verb = any(verb in normalized for verb in NEWS_VERBS)
    has_entityish = bool(re.search(r"\b[A-ZА-ЯЁ][\wА-Яа-яЁё-]{2,}\b", cleaned))
    has_number_or_date = bool(re.search(r"\b\d{2,4}\b|%|₽|\$|€", cleaned))
    enough_context = len(words) >= 18
    engagement = views >= 5000 or reactions >= 30
    if len(words) < 14 and not has_news_verb and not engagement:
        return False
    return has_news_verb or (enough_context and (has_entityish or has_number_or_date or engagement))


def reject_reason_for_text(text: str, *, views: int = 0, reactions: int = 0) -> str | None:
    cleaned = cleanup_news_text(text)
    if not cleaned.strip():
        return "not_news" if (text or "").strip() else "empty_after_cleanup"
    if not is_newsworthy(cleaned, views=views, reactions=reactions):
        return "not_news"
    return None


def _is_noise_line(line: str) -> bool:
    normalized = normalize_for_hash(line)
    if not normalized:
        return True
    if any(marker in normalized for marker in LOW_VALUE_MARKERS) and len(normalized.split()) <= 12:
        return True
    if any(marker in normalized for marker in TEASER_ONLY_MARKERS) and len(normalized.split()) <= 18:
        return True
    if normalized.startswith(("http ", "t me ", "vk ", "youtube ", "whatsapp ")):
        return True
    if normalized in {"сайт без vpn telegram whatsapp youtube рассылка", "подписаться", "читать далее"}:
        return True
    return False


def _is_low_value_only(normalized: str, words: list[str]) -> bool:
    marker_hits = sum(1 for marker in LOW_VALUE_MARKERS if marker in normalized)
    if marker_hits and len(words) <= 18:
        return True
    return False


def _is_teaser_without_detail(normalized: str, words: list[str]) -> bool:
    if any(marker in normalized for marker in TEASER_ONLY_MARKERS) and len(words) <= 22:
        return True
    if len(words) <= 16 and normalized.endswith(("главное", "подробности", "что известно")):
        return True
    return False


def _dedupe(lines: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for line in lines:
        key = normalize_for_hash(line)
        if key in seen:
            continue
        seen.add(key)
        result.append(line)
    return result

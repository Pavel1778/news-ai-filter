from __future__ import annotations

import re

from app.utils.mojibake import repair_text
from app.utils.text_utils import normalize_for_hash, strip_urls


HARD_AD_MARKERS = (
    "реклама",
    "на правах рекламы",
    "партнерский материал",
    "партнёрский материал",
    "промокод",
    "erid",
    "telega.in",
    "рекламодатель",
    "скидка по промокоду",
)

COMMERCIAL_MARKERS = (
    "купить",
    "заказать",
    "скидка",
    "акция",
    "распродажа",
    "розыгрыш",
    "подарок",
    "бесплатный вебинар",
    "записаться на курс",
    "оставить заявку",
    "переходите по ссылке",
    "подробнее по ссылке",
    "подписывайтесь",
    "подпишитесь",
    "наш канал",
    "регистрируйтесь",
    "цена от",
    "только сегодня",
)

CTA_RE = re.compile(
    r"(?:жми|жмите|переходи|переходите|забирай|заберите|оформить|оформляйте|"
    r"подписаться|подписывайтесь|подпишитесь|регистрируйтесь|оставьте заявку)",
    re.IGNORECASE,
)
PRICE_RE = re.compile(r"(?:\b\d+[\s\u00a0]*(?:₽|руб|р\.|%|скидк)|(?:от|за)\s+\d+[\s\u00a0]*(?:₽|руб|р\.))", re.IGNORECASE)
LINKISH_RE = re.compile(r"(?:https?://|t\.me/|@\w{4,}|utm_|bit\.ly|clck\.ru|vk\.cc)", re.IGNORECASE)


def advertisement_score(text: str) -> int:
    normalized = _normalized(text)
    if not normalized:
        return 0
    score = 0
    score += sum(55 for marker in HARD_AD_MARKERS if _contains_marker(normalized, marker))
    score += sum(14 for marker in COMMERCIAL_MARKERS if _contains_marker(normalized, marker))
    if CTA_RE.search(normalized):
        score += 22
    if PRICE_RE.search(normalized):
        score += 18
    if LINKISH_RE.search(text or ""):
        score += 16
    if "бот" in normalized and any(marker in normalized for marker in ("заказ", "куп", "скид", "промокод")):
        score += 18
    if "курс" in normalized and any(marker in normalized for marker in ("скид", "запис", "бесплатн", "промокод")):
        score += 20
    if len(normalized.split()) <= 22 and any(_contains_marker(normalized, marker) for marker in HARD_AD_MARKERS + COMMERCIAL_MARKERS):
        score += 12
    return min(score, 100)


def is_advertisement(text: str, *, threshold: int = 42) -> bool:
    return advertisement_score(text) >= threshold


def reject_ad_reason(text: str) -> str | None:
    return "advertisement" if is_advertisement(text) else None


def _normalized(text: str) -> str:
    repaired = repair_text(text or "")
    without_urls = strip_urls(repaired)
    return normalize_for_hash(f"{repaired}\n{without_urls}")


def _contains_marker(normalized: str, marker: str) -> bool:
    marker = normalize_for_hash(marker)
    if not marker:
        return False
    if marker.isascii() or len(marker) <= 4:
        return bool(re.search(rf"(?<![a-zа-я0-9]){re.escape(marker)}(?![a-zа-я0-9])", normalized))
    return marker in normalized

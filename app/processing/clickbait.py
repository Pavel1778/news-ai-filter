from __future__ import annotations

import re


CLICKBAIT_PHRASES = (
    "вы не поверите",
    "you won't believe",
    "шок",
    "shocking",
    "сенсация",
    "bombshell",
    "срочно!!!",
    "breaking!!!",
    "взорвал сеть",
    "breaks the internet",
    "никто не ожидал",
    "nobody expected",
    "раскрыт секрет",
    "secret revealed",
    "назван простой способ",
    "one simple trick",
    "это изменит все",
    "this changes everything",
)
VAGUE_MARKERS = ("этот", "эта", "эти", "такой", "такое", "вот что", "в сети", "this", "these", "what happened")


def clickbait_score(title: str, text: str = "") -> int:
    payload = f"{title} {text}".lower()
    score = 0
    score += sum(28 for phrase in CLICKBAIT_PHRASES if phrase in payload)
    score += sum(8 for marker in VAGUE_MARKERS if marker in title.lower())
    if re.search(r"!{2,}|\?{2,}", title):
        score += 22
    if len(title) > 0:
        uppercase = sum(1 for char in title if char.isupper())
        letters = sum(1 for char in title if char.isalpha())
        if letters and uppercase / letters > 0.65:
            score += 20
    if re.search(r"\b\d+\s+(?:причин|способов|фактов|reasons|ways|facts)\b", title.lower()):
        score += 12
    if len(title) < 28 and any(marker in payload for marker in ("срочно", "шок", "ужас", "breaking", "shocking")):
        score += 14
    return min(100, score)


def is_clickbait(title: str, text: str = "", threshold: int = 45) -> bool:
    return clickbait_score(title, text) >= threshold


def clean_clickbait_title(title: str) -> str:
    cleaned = re.sub(r"[!?]{2,}", ".", title).strip()
    for phrase in CLICKBAIT_PHRASES:
        cleaned = re.sub(re.escape(phrase), "", cleaned, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", cleaned).strip(" -:.") or title

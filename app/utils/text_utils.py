from __future__ import annotations

import hashlib
import re
from difflib import SequenceMatcher


URL_RE = re.compile(r"https?://\S+|t\.me/\S+", re.IGNORECASE)
RELATIVE_CONTENT_PATH_RE = re.compile(
    r"(?:(?<=\s)|^)/[a-z][a-z0-9_-]*(?:/[a-z0-9_-]+)*/\d{4,}\b",
    re.IGNORECASE,
)
SPACE_RE = re.compile(r"\s+")
EMOJI_REPEAT_RE = re.compile(r"([\U0001F300-\U0001FAFF]){3,}")


def strip_urls(text: str) -> str:
    text = URL_RE.sub("", text)
    return RELATIVE_CONTENT_PATH_RE.sub("", text)


def normalize_spaces(text: str) -> str:
    return SPACE_RE.sub(" ", text).strip()


def normalize_for_hash(text: str) -> str:
    cleaned = strip_urls(text).lower()
    cleaned = re.sub(r"[^\w\s\u0430-\u044f\u0451-]", " ", cleaned, flags=re.IGNORECASE)
    return normalize_spaces(cleaned)


def stable_text_hash(text: str) -> str:
    return hashlib.sha256(normalize_for_hash(text).encode("utf-8")).hexdigest()


def title_similarity(left: str, right: str) -> float:
    return SequenceMatcher(None, normalize_for_hash(left), normalize_for_hash(right)).ratio()


def collapse_repeated_emoji(text: str) -> str:
    return EMOJI_REPEAT_RE.sub(lambda match: match.group(1), text)

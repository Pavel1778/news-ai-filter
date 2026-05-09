from __future__ import annotations

import re

from app.utils.sentences import split_sentences
from app.utils.text_utils import normalize_for_hash


_BROKEN_LEAD_RE = re.compile(
    r"^(?:[\u043c\u0433\u043b]\s+|[mgl]\s+|(?:\u043a\u0443\u0431|\u043a\u0432|\u0441\u043c|\u043c\u043c|\u043a\u043c|\u043c\u043b\u043d|\u043c\u043b\u0440\u0434|\u0442\u044b\u0441|cub|sq|mln|bn|thousand)\b)",
    re.IGNORECASE,
)


def make_theses(text: str, limit: int = 4, exclude_text: str | None = None) -> list[str]:
    lines = [line.strip(" -\u2022\t") for line in text.splitlines() if line.strip()]
    body_lines = lines[1:] if _can_skip_title_line(lines) else lines
    body = _normalize_numbered_text(" ".join(body_lines))
    sentences = _merge_broken_fragments(split_sentences(body))
    excluded = normalize_for_hash(exclude_text or "")
    candidates: list[tuple[int, str, float]] = []
    for index, sentence in enumerate(sentences):
        cleaned = _strip_numbering(sentence.strip())
        if len(cleaned) < 18 or _looks_broken_fragment(cleaned):
            continue
        if _is_redundant(cleaned, excluded):
            continue
        candidates.append((index, cleaned[:220], _sentence_score(cleaned, index)))
    theses = [
        sentence
        for _, sentence, _ in sorted(
            sorted(candidates, key=lambda item: item[2], reverse=True)[:limit],
            key=lambda item: item[0],
        )
    ]
    if not theses and lines and not excluded:
        theses.append(_strip_numbering(lines[0])[:220])
    return theses


def _merge_broken_fragments(sentences: list[str]) -> list[str]:
    merged: list[str] = []
    for sentence in sentences:
        cleaned = sentence.strip()
        if not cleaned:
            continue
        if merged and _looks_broken_fragment(cleaned):
            merged[-1] = f"{merged[-1].rstrip()} {cleaned}"
            continue
        merged.append(cleaned)
    return merged


def _looks_broken_fragment(sentence: str) -> bool:
    return bool(_BROKEN_LEAD_RE.match(sentence.strip()))


def _can_skip_title_line(lines: list[str]) -> bool:
    if len(lines) <= 1:
        return False
    if _looks_broken_fragment(lines[1]):
        return False
    return True


def _is_redundant(sentence: str, excluded: str) -> bool:
    if not excluded:
        return False
    normalized = normalize_for_hash(sentence)
    if not normalized:
        return False
    if normalized in excluded:
        return True
    if excluded in normalized and len(excluded.split()) >= 8:
        return True
    sentence_prefix = " ".join(normalized.split()[:12])
    excluded_prefix = " ".join(excluded.split()[:12])
    if sentence_prefix and excluded_prefix and sentence_prefix == excluded_prefix:
        return True
    sentence_words = {word for word in normalized.split() if len(word) >= 4}
    excluded_words = {word for word in excluded.split() if len(word) >= 4}
    if len(sentence_words) < 4 or not excluded_words:
        return False
    sentence_overlap = len(sentence_words & excluded_words) / len(sentence_words)
    excluded_overlap = len(sentence_words & excluded_words) / len(excluded_words)
    return sentence_overlap >= 0.72 or excluded_overlap >= 0.82


def _normalize_numbered_text(text: str) -> str:
    return re.sub(r"(?<!\d)\b\d{1,2}\.\s+", " ", text or "")


def _strip_numbering(text: str) -> str:
    return re.sub(r"^(?:\d{1,2}[.)]\s*)+", "", text).lstrip(" .,:;-").strip()


def _sentence_score(sentence: str, index: int) -> float:
    normalized = normalize_for_hash(sentence)
    words = normalized.split()
    score = max(0.0, 8.0 - index * 0.35)
    if re.search(r"\d|%|₽|\$|€", sentence):
        score += 3.0
    markers = (
        "по данным",
        "сообщил",
        "заявил",
        "источник",
        "причин",
        "решени",
        "собира",
        "надеет",
        "вынуд",
        "отказ",
        "ущерб",
        "дефицит",
        "инфляц",
        "впервые",
    )
    score += sum(2.5 for marker in markers if marker in normalized)
    if len(words) > 12:
        score += 1.0
    return score

from __future__ import annotations

from collections import Counter
from math import sqrt

from app.utils.text_utils import normalize_for_hash, title_similarity


DEDUP_SIMILARITY_THRESHOLD = 0.85
CLUSTER_SIMILARITY_THRESHOLD = 0.75


def cosine_similarity(left: str, right: str) -> float:
    left_counts = _token_counts(left)
    right_counts = _token_counts(right)
    if not left_counts or not right_counts:
        return title_similarity(left, right)

    shared = left_counts.keys() & right_counts.keys()
    dot = sum(left_counts[token] * right_counts[token] for token in shared)
    left_norm = sqrt(sum(value * value for value in left_counts.values()))
    right_norm = sqrt(sum(value * value for value in right_counts.values()))
    if not left_norm or not right_norm:
        return 0.0
    return dot / (left_norm * right_norm)


def news_similarity(left_title: str, left_text: str, right_title: str, right_text: str) -> float:
    title_score = cosine_similarity(left_title, right_title)
    text_score = cosine_similarity(f"{left_title} {left_text}", f"{right_title} {right_text}")
    score = max(text_score, title_score * 0.65 + text_score * 0.35)
    if title_score >= 0.7 and text_score >= 0.7:
        score += 0.03
    return min(1.0, score)


def _token_counts(text: str) -> Counter[str]:
    tokens = [
        token
        for token in normalize_for_hash(text).split()
        if len(token) > 2 and token not in _STOP_WORDS
    ]
    return Counter(tokens)


_STOP_WORDS = {
    "the",
    "and",
    "for",
    "with",
    "from",
    "that",
    "this",
    "are",
    "was",
    "were",
    "has",
    "have",
    "will",
    "about",
    "after",
    "before",
    "into",
    "over",
    "under",
    "what",
    "when",
    "where",
    "как",
    "что",
    "это",
    "для",
    "при",
    "или",
    "его",
    "она",
    "они",
    "уже",
    "еще",
    "ещё",
    "был",
    "была",
    "были",
    "будет",
    "после",
    "перед",
    "новости",
    "заявил",
    "заявила",
    "сообщил",
    "сообщила",
    "рассказал",
    "рассказала",
}

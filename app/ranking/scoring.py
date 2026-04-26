from __future__ import annotations

from datetime import datetime

from app.processing.entity_extractor import extract_entities
from app.utils.time_utils import freshness_score


class ImportanceScorer:
    def score(self, text: str, views: int = 0, reactions: int = 0, source_trust: float = 0) -> float:
        score = 12.0
        length = len(text)
        if length > 350:
            score += 10
        if length > 900:
            score += 8
        score += min(views / 1000, 18)
        score += min(reactions / 100, 12)
        score += min(source_trust / 2, 15)
        if extract_entities(text):
            score += 8
        clickbait_markers = ("шок", "срочно!!!", "вы не поверите", "сенсация")
        if any(marker in text.lower() for marker in clickbait_markers):
            score -= 14
        return max(0, min(100, round(score, 2)))


def engagement_score(views: int, reactions: int, forwards: int) -> float:
    return min(20, views / 1500 + reactions / 80 + forwards / 40)


def final_score(
    importance_score: float,
    source_trust_score: float,
    published_at: datetime,
    views: int,
    reactions: int,
    forwards: int,
    duplicate_penalty: float = 0,
) -> float:
    return round(
        importance_score
        + source_trust_score
        + freshness_score(published_at)
        + engagement_score(views, reactions, forwards)
        - duplicate_penalty,
        2,
    )


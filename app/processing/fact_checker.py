from __future__ import annotations

from dataclasses import dataclass
import re

from app.models.news import Article
from app.utils.text_utils import normalize_for_hash


@dataclass(slots=True)
class FactCheckResult:
    status: str
    confidence: float
    contradiction: bool
    notes: list[str]
    discrepancies: list[str]
    checked_claims: list[str]
    source_count: int
    sources: list[str]
    related_urls: list[str]

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "confidence": self.confidence,
            "contradiction": self.contradiction,
            "notes": self.notes,
            "discrepancies": self.discrepancies,
            "checked_claims": self.checked_claims,
            "source_count": self.source_count,
            "sources": self.sources,
            "related_urls": self.related_urls,
        }


def basic_fact_check(article: Article, cluster_articles: list[Article] | None = None) -> FactCheckResult:
    related = cluster_articles or _cluster_articles(article)
    sources = sorted({item.source.title for item in related if item.source})
    urls = [item.source_url for item in related if item.source_url]
    notes: list[str] = []
    discrepancies: list[str] = []
    confidence = 0.35
    status = "single_source"
    checked_claims = _claims(article)

    if len(sources) >= 3:
        status = "multi_source"
        confidence = 0.78
        notes.append(f"инфоповод найден в {len(sources)} источниках")
    elif len(sources) == 2:
        status = "partly_confirmed"
        confidence = 0.62
        notes.append("есть подтверждение во втором источнике")
    else:
        notes.append("найден только один источник")

    lowered = article.clean_text.lower()
    if any(marker in lowered for marker in ("по данным", "сообщил", "заявил", "источник", "ведомство")):
        confidence += 0.08
        notes.append("есть атрибуция заявления")
    if any(marker in lowered for marker in ("шок", "сенсация", "срочно!!!", "невероятно")):
        confidence -= 0.18
        notes.append("похоже на кликбейт")
    if any(marker in lowered for marker in ("опроверг", "не подтверд", "расхожд", "спорн")):
        status = "needs_review"
        confidence = min(confidence, 0.55)
        notes.append("есть признаки расхождений или опровержения")

    discrepancies.extend(_cluster_discrepancies(related))
    if discrepancies:
        status = "needs_review"
        confidence = min(confidence, 0.58)
        notes.append("найдены возможные расхождения")
    contradiction = bool(discrepancies)

    return FactCheckResult(
        status=status,
        confidence=round(max(0.05, min(0.95, confidence)), 2),
        contradiction=contradiction,
        notes=notes[:3],
        discrepancies=discrepancies[:4],
        checked_claims=checked_claims[:4],
        source_count=len(sources),
        sources=sources,
        related_urls=urls[:6],
    )


def _cluster_articles(article: Article) -> list[Article]:
    if article.dedup_cluster and article.dedup_cluster.articles:
        return [item for item in article.dedup_cluster.articles if item.status == "processed"]
    return [article]


def _claims(article: Article) -> list[str]:
    lines = [line.strip() for line in article.clean_text.splitlines() if line.strip()]
    body = lines[1:] if len(lines) > 1 else lines
    claims = []
    for line in body:
        if len(line) >= 24:
            claims.append(line[:220])
    return claims or [article.title]


def _cluster_discrepancies(articles: list[Article]) -> list[str]:
    if len(articles) < 2:
        return []
    discrepancies: list[str] = []
    topics = {article.topic for article in articles if article.topic}
    if len(topics) > 2:
        discrepancies.append("источники относят инфоповод к разным темам")

    number_sets = [_numbers(article.clean_text) for article in articles]
    flattened = [number for numbers in number_sets for number in numbers]
    if len(set(flattened)) >= 3 and len(flattened) >= 4:
        discrepancies.append("в материалах встречаются разные числовые оценки")

    normalized_titles = [set(normalize_for_hash(article.title).split()) for article in articles]
    shared = set.intersection(*normalized_titles) if normalized_titles else set()
    if len(shared) < 2:
        discrepancies.append("заголовки похожего события описывают разные акценты")

    text = " ".join(article.clean_text.lower() for article in articles)
    if any(marker in text for marker in ("опроверг", "не подтверд", "отрицает", "расходятся")):
        discrepancies.append("есть формулировки опровержения или несогласия")
    return discrepancies


def _numbers(text: str) -> list[str]:
    return re.findall(r"\b\d+(?:[,.]\d+)?\b", text)

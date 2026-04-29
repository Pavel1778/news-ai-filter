from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable

from app.ai.llm_client import LLMClient
from app.config import Settings, get_settings
from app.models.news import Article


@dataclass(slots=True)
class PersonalizationDecision:
    article_id: int
    score: float
    reason: str


class LLMPersonalizer:
    def __init__(self, settings: Settings | None = None, llm_client: LLMClient | None = None) -> None:
        self.settings = settings or get_settings()
        self.llm_client = llm_client or LLMClient(self.settings)

    def is_available(self) -> bool:
        return self.settings.ai_personalization_enabled and self.llm_client.is_available()

    def rank_clusters(
        self,
        clusters: list[list[Article]],
        profile: dict[str, Any],
        base_score: Callable[[Article, dict[str, Any]], float],
    ) -> tuple[list[list[Article]], dict[int, str]]:
        if not self.is_available() or not clusters:
            return clusters, {}

        batch_size = max(1, self.settings.ai_personalization_batch_size)
        head = clusters[:batch_size]
        tail = clusters[batch_size:]
        articles = [cluster[0] for cluster in head]
        prompt = _rank_prompt(articles, profile)
        try:
            raw = self.llm_client.complete_sync(prompt)
            decisions = _parse_decisions(raw)
        except Exception:
            return clusters, {}

        decisions_by_id = {decision.article_id: decision for decision in decisions}

        def score(cluster: list[Article]) -> float:
            article = cluster[0]
            decision = decisions_by_id.get(article.id)
            if decision is None:
                return base_score(article, profile)
            return base_score(article, profile) + max(min(decision.score, 100), 0)

        ranked_head = sorted(head, key=score, reverse=True)
        reasons = {
            article_id: decision.reason
            for article_id, decision in decisions_by_id.items()
            if decision.reason
        }
        return ranked_head + tail, reasons


def _rank_prompt(articles: list[Article], profile: dict[str, Any]) -> str:
    article_rows = [
        {
            "id": article.id,
            "title": article.title[:180],
            "topic": article.topic,
            "summary": (article.summary or article.clean_text)[:500],
            "source_id": article.source_id,
            "importance": round(float(article.importance_score or 0), 1),
        }
        for article in articles
    ]
    profile_payload = {
        "interests": profile.get("interests", []),
        "language": profile.get("language"),
        "topic_read_counts": profile.get("topic_read_counts", {}),
        "topic_ignore_counts": profile.get("topic_ignore_counts", {}),
        "topic_scores": profile.get("topic_scores", {}),
        "source_scores": profile.get("source_scores", {}),
    }
    return (
        "Ты ранжируешь персональную новостную ленту пользователя.\n"
        "Учитывай интересы, прочитанные темы, скрытые/нежелательные темы и важность новости.\n"
        "Не выдумывай факты. Верни только JSON-массив объектов без markdown.\n"
        "Формат: [{\"id\": 123, \"score\": 0-100, \"reason\": \"короткая причина по-русски\"}]\n\n"
        f"Профиль пользователя:\n{json.dumps(profile_payload, ensure_ascii=False)}\n\n"
        f"Кандидаты:\n{json.dumps(article_rows, ensure_ascii=False)}"
    )


def _parse_decisions(raw: str) -> list[PersonalizationDecision]:
    payload = _extract_json(raw)
    parsed = json.loads(payload)
    if not isinstance(parsed, list):
        return []
    decisions: list[PersonalizationDecision] = []
    for item in parsed:
        if not isinstance(item, dict):
            continue
        try:
            article_id = int(item["id"])
            score = float(item.get("score", 0))
        except (KeyError, TypeError, ValueError):
            continue
        reason = str(item.get("reason", "")).strip()[:180]
        decisions.append(PersonalizationDecision(article_id, score, reason))
    return decisions


def _extract_json(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("["):
        return raw
    match = re.search(r"\[[\s\S]*\]", raw)
    if not match:
        raise ValueError("model did not return a JSON array")
    return match.group(0)

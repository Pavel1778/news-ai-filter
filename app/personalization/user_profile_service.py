from __future__ import annotations

import json
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.models.news import Article
from app.personalization.llm_personalizer import LLMPersonalizer


DEFAULT_PROFILE_PATH = Path("data/user_profile.json")
DEFAULT_USER_ID = 1


class UserProfileService:
    def __init__(self, storage_path: Path | str = DEFAULT_PROFILE_PATH) -> None:
        self.storage_path = Path(storage_path)
        self.llm_personalizer = LLMPersonalizer()

    def get_profile(self, user_id: int = DEFAULT_USER_ID) -> dict[str, Any]:
        data = self._read()
        return data.setdefault(str(user_id), deepcopy(_DEFAULT_PROFILE))

    def update_preferences(self, payload: dict[str, Any], user_id: int = DEFAULT_USER_ID) -> dict[str, Any]:
        data = self._read()
        profile = data.setdefault(str(user_id), deepcopy(_DEFAULT_PROFILE))
        if "interests" in payload and payload["interests"] is not None:
            profile["interests"] = _clean_string_list(payload["interests"])
        if "language" in payload:
            profile["language"] = payload["language"] or None
        if "only_important" in payload and payload["only_important"] is not None:
            profile["only_important"] = bool(payload["only_important"])
        if "summary_length" in payload and payload["summary_length"]:
            profile["summary_length"] = str(payload["summary_length"])
        if "disliked_source_ids" in payload and payload["disliked_source_ids"] is not None:
            profile["disliked_source_ids"] = _clean_int_list(payload["disliked_source_ids"])
        self._write(data)
        return profile

    def record_event(self, article: Article, action: str, user_id: int = DEFAULT_USER_ID) -> dict[str, Any]:
        data = self._read()
        profile = data.setdefault(str(user_id), deepcopy(_DEFAULT_PROFILE))
        action = action.lower()
        article_id = int(article.id)
        source_id = int(article.source_id)
        topic = article.topic or "other"

        if action == "open":
            _add_unique(profile["opened_article_ids"], article_id)
            _inc(profile["topic_read_counts"], topic, 1)
            _inc(profile["source_read_counts"], str(source_id), 1)
        elif action == "save":
            _add_unique(profile["saved_article_ids"], article_id)
            _inc(profile["topic_scores"], topic, 3)
            _inc(profile["source_scores"], str(source_id), 2)
        elif action == "unsave":
            _remove(profile["saved_article_ids"], article_id)
            _inc(profile["topic_scores"], topic, -2)
        elif action == "hide":
            _add_unique(profile["hidden_article_ids"], article_id)
            _inc(profile["topic_ignore_counts"], topic, 1)
            _inc(profile["topic_scores"], topic, -4)
            _inc(profile["source_scores"], str(source_id), -3)
        elif action == "less_like":
            _inc(profile["topic_ignore_counts"], topic, 1)
            _inc(profile["topic_scores"], topic, -3)
            _inc(profile["source_scores"], str(source_id), -2)
        elif action == "more_like":
            _inc(profile["topic_read_counts"], topic, 1)
            _inc(profile["topic_scores"], topic, 4)
            _inc(profile["source_scores"], str(source_id), 2)
            _remove(profile["disliked_source_ids"], source_id)
        else:
            raise ValueError(f"unknown profile action: {action}")

        if profile["source_scores"].get(str(source_id), 0) <= -8:
            _add_unique(profile["disliked_source_ids"], source_id)

        self._trim(profile)
        self._write(data)
        return profile

    def personalize_clusters(
        self,
        clusters: list[list[Article]],
        user_id: int = DEFAULT_USER_ID,
    ) -> tuple[list[list[Article]], dict[int, str]]:
        profile = self.get_profile(user_id)
        hidden_ids = set(profile.get("hidden_article_ids", []))
        personalized: list[list[Article]] = []
        reasons: dict[int, str] = {}

        for cluster in clusters:
            visible = [article for article in cluster if article.id not in hidden_ids]
            if not visible:
                continue
            visible.sort(key=lambda article: self.personalized_score(article, profile), reverse=True)
            lead = visible[0]
            if self._source_blocked(lead, profile):
                continue
            personalized.append(visible)
            reasons[lead.id] = self.reason_for_article(lead, profile)

        personalized.sort(
            key=lambda cluster: self.personalized_score(cluster[0], profile),
            reverse=True,
        )
        llm_ranked, llm_reasons = self.llm_personalizer.rank_clusters(
            personalized,
            profile,
            self.personalized_score,
        )
        if llm_reasons:
            personalized = llm_ranked
            reasons.update(llm_reasons)
        return personalized, reasons

    def personalized_score(self, article: Article, profile: dict[str, Any] | None = None) -> float:
        profile = profile or self.get_profile()
        source_id = str(article.source_id)
        topic = article.topic or "other"
        score = float(article.final_score or 0)
        if article.published_at:
            published_at = article.published_at
            if published_at.tzinfo is None:
                published_at = published_at.replace(tzinfo=UTC)
            age_hours = max((datetime.now(tz=UTC) - published_at.astimezone(UTC)).total_seconds() / 3600, 0)
            score += max(0, 80 - age_hours * 3.0)

        if article.id in set(profile.get("hidden_article_ids", [])):
            return -10_000
        if int(article.source_id) in set(profile.get("disliked_source_ids", [])):
            score -= 90
        if topic in set(profile.get("interests", [])):
            score += 18
        if article.id in set(profile.get("saved_article_ids", [])):
            score += 35

        score += min(int(profile.get("topic_read_counts", {}).get(topic, 0)) * 1.8, 16)
        score -= min(int(profile.get("topic_ignore_counts", {}).get(topic, 0)) * 2.4, 22)
        score += float(profile.get("topic_scores", {}).get(topic, 0)) * 2.2
        score += float(profile.get("source_scores", {}).get(source_id, 0)) * 1.6
        return round(score, 2)

    def reason_for_article(self, article: Article, profile: dict[str, Any] | None = None) -> str:
        profile = profile or self.get_profile()
        topic = article.topic or "other"
        source_id = str(article.source_id)
        reasons: list[str] = []
        if topic in set(profile.get("interests", [])):
            reasons.append("совпадает с выбранными интересами")
        if int(profile.get("topic_read_counts", {}).get(topic, 0)) >= 2:
            reasons.append("вы часто читаете эту тему")
        if float(profile.get("topic_scores", {}).get(topic, 0)) > 0:
            reasons.append("вы просили больше такого")
        if float(profile.get("source_scores", {}).get(source_id, 0)) > 2:
            reasons.append("источник подходит по прошлым действиям")
        if not reasons:
            reasons.append(article.why_in_feed or "подходит под настройки ленты")
        return "; ".join(reasons[:2])

    def _source_blocked(self, article: Article, profile: dict[str, Any]) -> bool:
        source_id = int(article.source_id)
        return source_id in set(profile.get("disliked_source_ids", []))

    def _read(self) -> dict[str, Any]:
        if not self.storage_path.exists():
            return {}
        try:
            return json.loads(self.storage_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}

    def _write(self, data: dict[str, Any]) -> None:
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        self.storage_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _trim(self, profile: dict[str, Any]) -> None:
        for key in ("opened_article_ids", "saved_article_ids", "hidden_article_ids"):
            profile[key] = _clean_int_list(profile.get(key, []))[-500:]
        profile["disliked_source_ids"] = _clean_int_list(profile.get("disliked_source_ids", []))[-200:]


def _inc(mapping: dict[str, int], key: str, value: int) -> None:
    mapping[key] = int(mapping.get(key, 0)) + value


def _add_unique(items: list[int], value: int) -> None:
    if value not in items:
        items.append(value)


def _remove(items: list[int], value: int) -> None:
    while value in items:
        items.remove(value)


def _clean_int_list(items: Any) -> list[int]:
    result: list[int] = []
    for item in items or []:
        try:
            value = int(item)
        except (TypeError, ValueError):
            continue
        if value not in result:
            result.append(value)
    return result


def _clean_string_list(items: Any) -> list[str]:
    result: list[str] = []
    for item in items or []:
        value = str(item).strip()
        if value and value not in result:
            result.append(value)
    return result


_DEFAULT_PROFILE: dict[str, Any] = {
    "interests": [],
    "language": None,
    "only_important": True,
    "summary_length": "short",
    "opened_article_ids": [],
    "saved_article_ids": [],
    "hidden_article_ids": [],
    "disliked_source_ids": [],
    "topic_read_counts": {},
    "topic_ignore_counts": {},
    "source_read_counts": {},
    "topic_scores": {},
    "source_scores": {},
}

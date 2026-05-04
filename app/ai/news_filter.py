from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import httpx

from app.config import Settings, get_settings
from app.models.news import Article
from app.utils.text_utils import normalize_for_hash


@dataclass(slots=True)
class FilterDecision:
    keep: bool
    reason: str
    confidence: float
    provider: str


class ArticleFilter(Protocol):
    def filter(self, article: Article, instruction: str) -> FilterDecision:
        pass


class RuleBasedArticleFilter:
    provider = "rule_based"

    def filter(self, article: Article, instruction: str) -> FilterDecision:
        instruction = normalize_for_hash(instruction)
        if not instruction:
            return FilterDecision(True, "без пользовательской инструкции", 1.0, self.provider)

        text = normalize_for_hash(f"{article.title} {article.summary} {article.clean_text} {article.topic}")
        allowed_short = {"ии", "ai"}
        tokens = [token for token in instruction.split() if len(token) >= 3 or token in allowed_short]
        negative = {"без", "исключи", "убрать", "не", "кроме", "оставь", "оставить", "новости", "новость", "про"}
        negative_terms = _negative_terms(tokens)
        text_words = set(text.split())
        for token in negative_terms:
            if _token_matches_text(token, text, text_words):
                return FilterDecision(False, f"исключено по пресету: {token}", 0.75, self.provider)
        matched = []
        for token in tokens:
            if token in negative or token in negative_terms:
                continue
            if _token_matches_text(token, text, text_words):
                matched.append(token)

        if any(word in instruction for word in ("важн", "главн", "только значим")) and article.importance_score < 35:
            return FilterDecision(False, "низкая важность для пресета", 0.7, self.provider)
        if tokens and not matched:
            return FilterDecision(False, "не совпало с инструкцией пользователя", 0.64, self.provider)
        return FilterDecision(True, f"совпало: {', '.join(matched[:4])}" if matched else "подходит", 0.68, self.provider)


class OllamaArticleFilter:
    provider = "ollama"

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def filter(self, article: Article, instruction: str) -> FilterDecision:
        prompt = _filter_prompt(article, instruction)
        try:
            with httpx.Client(timeout=min(self.settings.ai_filter_timeout_seconds, 20), trust_env=False) as client:
                response = client.post(
                    f"{self.settings.ai_filter_base_url.rstrip('/')}/api/generate",
                    json={
                        "model": self.settings.ai_filter_model,
                        "prompt": prompt,
                        "stream": False,
                        "keep_alive": "10m",
                        "options": {"num_predict": 32, "temperature": 0},
                    },
                )
                response.raise_for_status()
                text = response.json().get("response", "").lower()
        except httpx.HTTPError:
            return RuleBasedArticleFilter().filter(article, instruction)
        return _decision_from_model_text(text, self.provider)


class OpenAICompatibleArticleFilter:
    provider = "openai_compatible"

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def filter(self, article: Article, instruction: str) -> FilterDecision:
        if not self.settings.ai_filter_api_key:
            return RuleBasedArticleFilter().filter(article, instruction)
        prompt = _filter_prompt(article, instruction)
        try:
            with httpx.Client(timeout=self.settings.ai_filter_timeout_seconds, trust_env=False) as client:
                response = client.post(
                    f"{self.settings.ai_filter_base_url.rstrip('/')}/chat/completions",
                    headers={"Authorization": f"Bearer {self.settings.ai_filter_api_key}"},
                    json={
                        "model": self.settings.ai_filter_model,
                        "messages": [
                            {"role": "system", "content": "Return only KEEP or DROP and a short Russian reason."},
                            {"role": "user", "content": prompt},
                        ],
                        "temperature": 0,
                    },
                )
                response.raise_for_status()
                text = response.json()["choices"][0]["message"]["content"].lower()
        except (httpx.HTTPError, KeyError, IndexError):
            return RuleBasedArticleFilter().filter(article, instruction)
        return _decision_from_model_text(text, self.provider)


class NewsFilterService:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.filterer = self._build_filterer()

    def filter_articles(self, articles: list[Article], instruction: str | None) -> tuple[list[Article], dict[int, FilterDecision]]:
        if not instruction:
            return articles, {}
        kept: list[Article] = []
        decisions: dict[int, FilterDecision] = {}
        for article in articles:
            decision = self.filterer.filter(article, instruction)
            decisions[article.id] = decision
            if decision.keep:
                kept.append(article)
        return kept, decisions

    def _build_filterer(self) -> ArticleFilter:
        provider = self.settings.ai_filter_provider.lower()
        if provider == "ollama":
            return OllamaArticleFilter(self.settings)
        if provider in {"openai", "openai_compatible"}:
            return OpenAICompatibleArticleFilter(self.settings)
        return RuleBasedArticleFilter()


def _filter_prompt(article: Article, instruction: str) -> str:
    return (
        "Пользовательский фильтр:\n"
        f"{instruction}\n\n"
        "Новость:\n"
        f"Заголовок: {article.title}\n"
        f"Тема: {article.topic}\n"
        f"Кратко: {article.summary}\n\n"
        "Реши, оставлять ли новость в ленте. Формат: KEEP/DROP: причина."
    )


def _negative_terms(tokens: list[str]) -> set[str]:
    markers = {"без", "исключи", "убрать", "кроме"}
    stop = {"и", "или", "но", "а"}
    terms: set[str] = set()
    capture = False
    for token in tokens:
        if token in markers:
            capture = True
            continue
        if capture and token in stop:
            capture = False
            continue
        if capture and len(token) >= 3:
            terms.add(token)
    return terms


def _token_matches_text(token: str, text: str, text_words: set[str]) -> bool:
    if len(token) <= 2:
        return token in text_words
    return token in text


def _decision_from_model_text(text: str, provider: str) -> FilterDecision:
    keep = "keep" in text[:40] or "остав" in text[:80]
    drop = "drop" in text[:40] or "убрать" in text[:80] or "не подходит" in text[:120]
    if drop and not keep:
        return FilterDecision(False, text[:180] or "нейросеть отклонила", 0.82, provider)
    return FilterDecision(True, text[:180] or "нейросеть оставила", 0.82, provider)

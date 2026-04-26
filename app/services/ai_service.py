from __future__ import annotations

from app.ai.news_filter import NewsFilterService
from app.processing.classifier import TopicClassifier
from app.processing.summarizer import NewsSummarizer


class AIService:
    def __init__(self) -> None:
        self.classifier = TopicClassifier()
        self.summarizer = NewsSummarizer(use_llm=True)
        self.filter_service = NewsFilterService()

    def classify(self, text: str) -> str:
        return self.classifier.classify(text)

    def summarize(self, texts: list[str], mode: str = "medium") -> str:
        return self.summarizer.summarize_many(texts, mode=mode)

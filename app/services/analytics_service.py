from __future__ import annotations

from app.models.news import Article
from app.personalization.user_profile_service import UserProfileService


class AnalyticsService:
    def __init__(self) -> None:
        self.profile_service = UserProfileService()

    def record_article_event(self, article: Article, action: str) -> dict:
        return self.profile_service.record_event(article, action)

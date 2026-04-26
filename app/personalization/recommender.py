from __future__ import annotations

from app.models.news import Article
from app.personalization.filters import article_matches_profile
from app.personalization.user_profile import UserProfile


class Recommender:
    def filter_articles(self, articles: list[Article], profile: UserProfile) -> list[Article]:
        return [article for article in articles if article_matches_profile(article, profile)]


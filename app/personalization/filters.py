from __future__ import annotations

from app.models.news import Article
from app.personalization.user_profile import UserProfile


def article_matches_profile(article: Article, profile: UserProfile) -> bool:
    if profile.topics and article.topic not in profile.topics:
        return False
    if profile.language and article.language != profile.language:
        return False
    if profile.only_important and article.importance_score < 45:
        return False
    return True


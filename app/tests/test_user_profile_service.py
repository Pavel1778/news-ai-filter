from __future__ import annotations

from datetime import UTC, datetime

from app.models.news import Article
from app.personalization.user_profile_service import UserProfileService


def article(article_id: int, source_id: int = 1, topic: str = "technology", score: float = 50) -> Article:
    item = Article(
        id=article_id,
        source_id=source_id,
        telegram_message_id=article_id,
        telegram_channel_id=1,
        title=f"News {article_id}",
        raw_text="Text",
        clean_text="Text",
        summary="Text",
        language="ru",
        topic=topic,
        published_at=datetime.now(tz=UTC),
        status="processed",
        importance_score=50,
        relevance_score=50,
        final_score=score,
        text_hash=f"hash-{article_id}",
    )
    item.why_in_feed = "base reason"
    return item


def test_profile_service_hides_articles(tmp_path):
    service = UserProfileService(tmp_path / "profile.json")
    first = article(1)
    second = article(2)
    service.record_event(first, "hide")

    clusters, reasons = service.personalize_clusters([[first], [second]])

    assert [cluster[0].id for cluster in clusters] == [2]
    assert reasons[2]


def test_profile_service_boosts_more_like_topic(tmp_path):
    service = UserProfileService(tmp_path / "profile.json")
    tech = article(1, topic="technology", score=30)
    sport = article(2, topic="sports", score=40)
    service.record_event(tech, "more_like")

    clusters, reasons = service.personalize_clusters([[sport], [tech]])

    assert clusters[0][0].id == 1
    assert "больше такого" in reasons[1]

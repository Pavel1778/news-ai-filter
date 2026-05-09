from __future__ import annotations

from datetime import UTC, datetime

from app.api.dependencies import direct_article_image_url
from app.models.news import Article, MediaAsset


def test_sticker_media_is_not_used_as_article_image():
    article = Article(
        id=1,
        source_id=1,
        title="News",
        raw_text="News text",
        clean_text="News text",
        summary="News text",
        published_at=datetime.now(tz=UTC),
        text_hash="hash",
        status="processed",
        image_url="https://example.test/sticker.webp",
    )
    article.media_assets = [
        MediaAsset(
            id=10,
            article_id=1,
            source_id=1,
            local_path="https://example.test/sticker.webp",
            original_filename="sticker.webp",
            mime_type="image/webp",
            media_kind="sticker",
            is_selected=True,
        )
    ]
    article.selected_media_id = 10

    assert direct_article_image_url(article) is None


def test_regular_news_image_is_used_as_article_image():
    article = Article(
        id=1,
        source_id=1,
        title="News",
        raw_text="News text",
        clean_text="News text",
        summary="News text",
        published_at=datetime.now(tz=UTC),
        text_hash="hash",
        status="processed",
        image_url="https://example.test/news-photo.jpg",
    )

    assert direct_article_image_url(article) == "https://example.test/news-photo.jpg"

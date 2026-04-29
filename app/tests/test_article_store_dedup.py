from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.db.base import Base
from app.ingestion.article_store import ArticleStore
from app.ingestion.dto import ParsedArticle
from app.models import news, parser, preferences, source, user, user_events  # noqa: F401
from app.models.source import Source


def _session() -> Session:
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)()


def _source(db: Session) -> Source:
    source = Source(title="Test RSS", name="Test RSS", username="test_rss", type="rss", rss_url="https://example.test/rss")
    db.add(source)
    db.commit()
    db.refresh(source)
    return source


def _article(source_id: int, **kwargs) -> ParsedArticle:
    text = kwargs.pop("clean_text", "Company X announced a real product launch today with enough context about technology and markets.")
    return ParsedArticle(
        source_id=source_id,
        external_id=kwargs.pop("external_id", "1"),
        url=kwargs.pop("url", "https://example.test/news/1"),
        canonical_url=kwargs.pop("canonical_url", "https://example.test/news/1"),
        title=kwargs.pop("title", "Parsed article"),
        raw_text=text,
        clean_text=text,
        published_at=datetime(2026, 4, 28, 10, 0, tzinfo=UTC),
        **kwargs,
    )


def test_same_url_is_not_saved_twice():
    db = _session()
    source = _source(db)
    store = ArticleStore(db)

    assert store.save(_article(source.id, external_id="url-1"))[1] == "created"
    assert store.save(_article(source.id, external_id="url-2", canonical_url="https://example.test/news/2"))[1] == "duplicate"


def test_same_canonical_url_is_not_saved_twice():
    db = _session()
    source = _source(db)
    store = ArticleStore(db)

    assert store.save(_article(source.id, url="https://example.test/a", canonical_url="https://example.test/c"))[1] == "created"
    assert store.save(_article(source.id, external_id="2", url="https://example.test/b", canonical_url="https://example.test/c", clean_text="Company Y announced another real product launch today with a different body."))[1] == "duplicate"


def test_same_content_hash_is_not_saved_twice():
    db = _session()
    source = _source(db)
    store = ArticleStore(db)

    text = "Company X announced the same long enough parsed article content for deduplication today."
    assert store.save(_article(source.id, url="https://example.test/a", canonical_url="https://example.test/a", clean_text=text))[1] == "created"
    assert store.save(_article(source.id, external_id="2", url="https://example.test/b", canonical_url="https://example.test/b", clean_text=text))[1] == "duplicate"


def test_same_telegram_channel_message_is_not_saved_twice():
    db = _session()
    source = Source(title="Test TG", name="Test TG", username="test_tg", type="telegram")
    db.add(source)
    db.commit()
    db.refresh(source)
    store = ArticleStore(db)

    first = _article(source.id, url="https://t.me/test/1", canonical_url="https://t.me/test/1", telegram_channel_id=10, telegram_message_id=1)
    second = _article(source.id, external_id="tg-2", url="https://t.me/test/2", canonical_url="https://t.me/test/2", telegram_channel_id=10, telegram_message_id=1)
    assert store.save(first)[1] == "created"
    assert store.save(second)[1] == "duplicate"

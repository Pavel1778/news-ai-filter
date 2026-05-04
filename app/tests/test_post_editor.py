from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.ai.post_editor import PostEditorService
from app.config import Settings
from app.db.base import Base
from app.models import news, parser, preferences, source, user, user_events  # noqa: F401
from app.models.news import Article, ArticleEditCache
from app.models.source import Source
from app.utils.text_utils import stable_text_hash


class FakeLLM:
    def __init__(self, responses: list[str]) -> None:
        self.responses = responses
        self.calls = 0

    def is_available(self) -> bool:
        return True

    def complete_sync(self, prompt: str) -> str:
        self.calls += 1
        return self.responses.pop(0)


def _session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)()


def _article(db) -> Article:
    source = Source(title="Source", name="Source", username="rss_polygon", type="rss", rss_url="https://example.test/rss")
    db.add(source)
    db.flush()
    text = "INTERFAX.RU В городе открыли новый транспортный узел. Работы завершили утром, движение уже запущено."
    article = Article(
        source_id=source.id,
        title="INTERFAX.RU: В городе открыли транспортный узел",
        raw_text=text,
        clean_text=text,
        summary=text,
        raw_payload="{}",
        language="ru",
        topic="local",
        published_at=datetime(2026, 5, 2, 10, 0, tzinfo=UTC),
        status="processed",
        text_hash=stable_text_hash(text),
        content_hash=stable_text_hash(text),
        final_score=50,
        importance_score=50,
        relevance_score=50,
    )
    db.add(article)
    db.commit()
    return article


def _settings() -> Settings:
    return Settings(ai_post_editor_enabled=True, ai_filter_provider="ollama", ai_filter_model="llama3.1")


def test_post_editor_sanitizes_json_and_caches_result():
    db = _session()
    article = _article(db)
    llm = FakeLLM(
        [
            '{"title":"INTERFAX.RU Новый транспортный узел открыт","summary":"В городе открыли транспортный узел. Подробнее: https://interfax.ru/news","bullet_points":["В городе открыли транспортный узел.","В городе открыли транспортный узел.","Движение уже запущено утром."]}'
        ]
    )

    service = PostEditorService(db, settings=_settings(), llm_client=llm)
    edited = service.edit(
        article,
        title=article.title,
        summary=article.summary,
        bullet_points=["В городе открыли транспортный узел.", "Движение уже запущено утром."],
        summary_size="short",
    )
    cached = service.edit(
        article,
        title=article.title,
        summary=article.summary,
        bullet_points=["В городе открыли транспортный узел.", "Движение уже запущено утром."],
        summary_size="short",
    )

    assert edited is not None
    assert "INTERFAX.RU" not in edited.title.upper()
    assert "http" not in edited.summary
    assert edited.bullet_points == ["Движение уже запущено утром."]
    assert cached is not None and cached.cached is True
    assert llm.calls == 1
    assert db.scalar(select(ArticleEditCache).where(ArticleEditCache.article_id == article.id)) is not None


def test_post_editor_invalid_json_falls_back_without_cache():
    db = _session()
    article = _article(db)
    service = PostEditorService(db, settings=_settings(), llm_client=FakeLLM(["not-json"]))

    edited = service.edit(
        article,
        title=article.title,
        summary=article.summary,
        bullet_points=[],
        summary_size="medium",
    )

    assert edited is None
    assert db.scalar(select(ArticleEditCache).where(ArticleEditCache.article_id == article.id)) is None

from __future__ import annotations

from datetime import UTC, datetime

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.dependencies import db_session
from app.db.base import Base
from app.main import app
from app.models import news, parser, preferences, source, user, user_events  # noqa: F401
from app.models.news import Article
from app.models.source import Source
from app.utils.text_utils import stable_text_hash


def _client_with_data() -> tuple[TestClient, Session]:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    db = maker()
    source = Source(title="Cyber Source", name="Cyber Source", username="cyber", type="rss", rss_url="https://example.test/rss")
    db.add(source)
    db.flush()
    _add_article(db, source.id, "Киберспорт: финал турнира", "Summary about esports", "Long clean text about teams and esports.", datetime(2026, 4, 28, 9, 0, tzinfo=UTC), topic="games")
    _add_article(db, source.id, "PlayStation users report game license checks", "Console gaming update", "Long clean text about digital games and console stores.", datetime(2026, 4, 28, 9, 10, tzinfo=UTC), topic="games")
    _add_article(db, source.id, "Финал турнира по теннису", "Summary about tournament", "Long clean text about tennis tournament.", datetime(2026, 4, 28, 9, 30, tzinfo=UTC), topic="sports")
    _add_article(db, source.id, "Экономика", "Cyber mention in summary", "Long clean text about markets.", datetime(2026, 4, 28, 10, 0, tzinfo=UTC), topic="business")
    _add_article(db, source.id, "Технологии", "Regular summary", "Long clean text with neural networks and parser.", datetime(2026, 4, 28, 11, 0, tzinfo=UTC), topic="technology")
    _add_article(db, source.id, "Стартап выпустил модель ИИ", "Команда показала новый AI product for business", "Long clean text about neural networks, machine learning and founders.", datetime(2026, 4, 28, 12, 0, tzinfo=UTC), topic="ai", importance_score=60)
    _add_article(db, source.id, "Old esports", "Summary about esports", "Long clean text about esports.", datetime(2026, 4, 20, 10, 0, tzinfo=UTC), topic="games")
    db.commit()

    def override_db():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[db_session] = override_db
    return TestClient(app), db


def _add_article(
    db: Session,
    source_id: int,
    title: str,
    summary: str,
    clean_text: str,
    published_at: datetime,
    *,
    topic: str = "games",
    language: str = "ru",
    importance_score: int = 10,
) -> None:
    db.add(
        Article(
            source_id=source_id,
            title=title,
            raw_text=clean_text,
            clean_text=clean_text,
            summary=summary,
            raw_payload="{}",
            language=language,
            topic=topic,
            published_at=published_at,
            source_url=f"https://example.test/{stable_text_hash(title)[:8]}",
            url=f"https://example.test/{stable_text_hash(title)[:8]}",
            status="processed",
            text_hash=stable_text_hash(clean_text),
            content_hash=stable_text_hash(clean_text),
            final_score=importance_score,
            importance_score=importance_score,
            relevance_score=importance_score,
        )
    )


def test_search_finds_article_by_title():
    client, _db = _client_with_data()
    try:
        response = client.get("/articles/search?q=киберспорт&period=all")
        assert response.status_code == 200
        titles = [item["title"].lower() for item in response.json()["items"]]
        assert any("киберспорт" in title for title in titles)
    finally:
        app.dependency_overrides.clear()


def test_search_finds_article_by_summary():
    client, _db = _client_with_data()
    try:
        response = client.get("/articles/search?q=cyber&period=all")
        assert response.status_code == 200
        assert response.json()["total"] >= 1
    finally:
        app.dependency_overrides.clear()


def test_articles_always_have_display_image_url():
    client, _db = _client_with_data()
    try:
        response = client.get("/articles?period=all&limit=5")
        assert response.status_code == 200
        items = response.json()["items"]
        assert items
        assert all(item["image_url"] for item in items)
        assert all(item["fallback_image_url"] for item in items)
        assert all("/media/generated/" not in item["image_url"] for item in items)
        assert all(item["fallback_image_url"].startswith("https://images.unsplash.com/") for item in items)
    finally:
        app.dependency_overrides.clear()


def test_search_finds_article_by_clean_text():
    client, _db = _client_with_data()
    try:
        response = client.get("/articles/search?q=parser&period=all")
        assert response.status_code == 200
        assert response.json()["total"] == 1
    finally:
        app.dependency_overrides.clear()


def test_search_finds_article_by_semantic_meaning():
    client, _db = _client_with_data()
    try:
        response = client.get("/articles/search", params={"q": "новости про искусственный интеллект", "period": "all"})
        assert response.status_code == 200
        data = response.json()
        titles = [item["title"] for item in data["items"]]
        assert "Стартап выпустил модель ИИ" in titles
        assert any(item["matched_reason"] for item in data["items"])
    finally:
        app.dependency_overrides.clear()


def test_search_does_not_return_random_articles_by_common_words():
    client, _db = _client_with_data()
    try:
        response = client.get("/articles/search", params={"q": "новости сегодня что", "period": "all"})
        assert response.status_code == 200
        assert response.json()["items"] == []
    finally:
        app.dependency_overrides.clear()


def test_search_does_not_return_article_outside_period():
    client, _db = _client_with_data()
    try:
        response = client.get("/articles/search?q=old&period=today")
        assert response.status_code == 200
        assert response.json()["total"] == 0
    finally:
        app.dependency_overrides.clear()


def test_search_returns_empty_when_nothing_matches():
    client, _db = _client_with_data()
    try:
        response = client.get("/articles/search?q=nonexistentquery&period=all")
        assert response.status_code == 200
        assert response.json()["items"] == []
    finally:
        app.dependency_overrides.clear()


def test_empty_query_returns_regular_feed():
    client, _db = _client_with_data()
    try:
        response = client.get("/articles/search?period=all")
        assert response.status_code == 200
        assert response.json()["total"] >= 5
    finally:
        app.dependency_overrides.clear()


def test_search_respects_topic_filter():
    client, _db = _client_with_data()
    try:
        response = client.get("/articles/search", params={"q": "турнир", "period": "all", "topic": "sports"})
        assert response.status_code == 200
        titles = [item["title"] for item in response.json()["items"]]
        assert titles == ["Финал турнира по теннису"]
    finally:
        app.dependency_overrides.clear()


def test_search_respects_only_important_filter():
    client, _db = _client_with_data()
    try:
        response = client.get("/articles/search", params={"q": "искусственный интеллект", "period": "all", "only_important": True})
        assert response.status_code == 200
        titles = [item["title"] for item in response.json()["items"]]
        assert titles == ["Стартап выпустил модель ИИ"]
    finally:
        app.dependency_overrides.clear()


def test_search_requires_full_query_context_not_any_single_word():
    client, _db = _client_with_data()
    try:
        response = client.get("/articles/search?q=киберспорт%20турнир&period=all")
        assert response.status_code == 200
        titles = [item["title"].lower() for item in response.json()["items"]]
        assert any("киберспорт" in title for title in titles)
        assert not any("теннису" in title for title in titles)
    finally:
        app.dependency_overrides.clear()


def test_search_falls_back_to_relevant_partial_match_instead_of_empty():
    client, _db = _client_with_data()
    try:
        response = client.get("/articles/search?q=neural%20randomword&period=all")
        assert response.status_code == 200
        titles = [item["title"] for item in response.json()["items"]]
        assert "Технологии" in titles
        assert "Финал турнира по теннису" not in titles
    finally:
        app.dependency_overrides.clear()


def test_search_fallback_keeps_anchor_context():
    client, _db = _client_with_data()
    try:
        query = "\u043a\u0438\u0431\u0435\u0440\u0441\u043f\u043e\u0440\u0442 randomword"
        response = client.get("/articles/search", params={"q": query, "period": "all"})
        assert response.status_code == 200
        titles = [item["title"].lower() for item in response.json()["items"]]
        assert any("\u043a\u0438\u0431\u0435\u0440\u0441\u043f\u043e\u0440\u0442" in title for title in titles)
        assert not any("\u0442\u0435\u043d\u043d\u0438\u0441\u0443" in title for title in titles)
    finally:
        app.dependency_overrides.clear()


def test_search_does_not_treat_broad_topic_as_full_context():
    client, _db = _client_with_data()
    try:
        query = "\u043a\u0438\u0431\u0435\u0440\u0441\u043f\u043e\u0440\u0442 dota \u0442\u0443\u0440\u043d\u0438\u0440"
        response = client.get("/articles/search", params={"q": query, "period": "all"})
        assert response.status_code == 200
        titles = [item["title"].lower() for item in response.json()["items"]]
        assert any("\u043a\u0438\u0431\u0435\u0440\u0441\u043f\u043e\u0440\u0442" in title for title in titles)
        assert not any("playstation" in title for title in titles)
    finally:
        app.dependency_overrides.clear()

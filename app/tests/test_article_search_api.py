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
from app.api.routes.articles import _effective_search_limit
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
    _add_article(
        db,
        source.id,
        "\u0412 \u0422\u0443\u0430\u043f\u0441\u0435 \u0432\u044b\u0432\u0435\u0437\u043b\u0438 \u0433\u0440\u0443\u043d\u0442 \u0438 \u043c\u0430\u0437\u0443\u0442",
        "\u0412 \u0422\u0443\u0430\u043f\u0441\u0435 \u0441\u043e\u0431\u0440\u0430\u043d\u043e 13,3 \u0442\u044b\u0441. \u043a\u0443\u0431. \u043c \u0433\u0440\u0443\u043d\u0442\u0430.",
        "\u0412 \u0422\u0443\u0430\u043f\u0441\u0435 \u0441\u043e\u0431\u0440\u0430\u043d\u043e \u0438 \u0432\u044b\u0432\u0435\u0437\u0435\u043d\u043e 13,3 \u0442\u044b\u0441. \u043a\u0443\u0431. \u043c \u0437\u0430\u0433\u0440\u044f\u0437\u043d\u0435\u043d\u043d\u043e\u0433\u043e \u0433\u0440\u0443\u043d\u0442\u0430 \u0438 \u043c\u0430\u0437\u0443\u0442\u0430.",
        datetime(2026, 4, 20, 13, 0, tzinfo=UTC),
        topic="local",
        importance_score=10,
    )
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
    image_url: str | None = None,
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
            image_url=image_url,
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


def test_public_feed_and_search_exclude_telegram_posts():
    client, db = _client_with_data()
    try:
        telegram_source = Source(
            title="User Telegram",
            name="User Telegram",
            username="user_tg",
            type="telegram",
        )
        db.add(telegram_source)
        db.flush()
        _add_article(
            db,
            telegram_source.id,
            "Telegram only post",
            "Telegram summary",
            "Telegram clean text",
            datetime(2026, 4, 28, 12, 30, tzinfo=UTC),
            topic="other",
            importance_score=80,
        )
        db.commit()

        feed = client.get("/articles?period=all&limit=100")
        assert feed.status_code == 200
        assert all(item["source"]["type"] != "telegram" for item in feed.json()["items"])

        search = client.get("/articles/search?q=Telegram&period=all&limit=100")
        assert search.status_code == 200
        assert all(item["source"]["type"] != "telegram" for item in search.json()["items"])
    finally:
        app.dependency_overrides.clear()


def test_search_can_run_inside_selected_preset():
    client, db = _client_with_data()
    try:
        games_source = Source(title="Polygon", name="Polygon", username="rss_polygon", type="rss", rss_url="https://example.test/games")
        business_source = Source(title="RBC", name="RBC", username="rss_rbc", type="rss", rss_url="https://example.test/business")
        db.add_all([games_source, business_source])
        db.flush()
        _add_article(
            db,
            games_source.id,
            "Nintendo представила новую игру",
            "Nintendo показала новую игру для Switch.",
            "Nintendo показала новую игру для Switch и назвала дату релиза.",
            datetime(2026, 4, 28, 13, 0, tzinfo=UTC),
            topic="games",
            importance_score=50,
        )
        _add_article(
            db,
            business_source.id,
            "Nintendo отчиталась о выручке",
            "Компания Nintendo опубликовала финансовый отчет.",
            "Компания Nintendo опубликовала финансовый отчет за квартал.",
            datetime(2026, 4, 28, 13, 5, tzinfo=UTC),
            topic="business",
            importance_score=50,
        )
        db.commit()
        response = client.get("/articles/search", params={"q": "Nintendo", "preset": "games", "period": "all"})
        assert response.status_code == 200
        titles = [item["title"] for item in response.json()["items"]]
        assert "Nintendo представила новую игру" in titles
        assert "Nintendo отчиталась о выручке" not in titles
    finally:
        app.dependency_overrides.clear()


def test_feed_preset_filters_general_sources_by_topic():
    client, db = _client_with_data()
    try:
        food_source = Source(title="Lenta", name="Lenta", username="rss_lenta", type="rss", rss_url="https://example.test/lenta")
        db.add(food_source)
        db.flush()
        _add_article(
            db,
            food_source.id,
            "В ресторане запустили новое сезонное меню",
            "Шеф-повар представил блюда из местных продуктов.",
            "Ресторан запустил сезонное меню, шеф-повар представил блюда из местных продуктов.",
            datetime(2026, 4, 28, 14, 0, tzinfo=UTC),
            topic="food",
            importance_score=50,
        )
        _add_article(
            db,
            food_source.id,
            "Футбольный клуб объявил состав на матч",
            "Команда назвала игроков на ближайший матч.",
            "Футбольный клуб объявил состав на матч чемпионата.",
            datetime(2026, 4, 28, 14, 5, tzinfo=UTC),
            topic="sports",
            importance_score=50,
        )
        db.commit()
        response = client.get("/articles", params={"preset": "food", "period": "all", "diversify": False})
        assert response.status_code == 200
        titles = [item["title"] for item in response.json()["items"]]
        assert "В ресторане запустили новое сезонное меню" in titles
        assert "Футбольный клуб объявил состав на матч" not in titles
    finally:
        app.dependency_overrides.clear()


def test_feed_preset_also_uses_matching_topic_from_general_sources():
    client, _db = _client_with_data()
    try:
        response = client.get("/articles", params={"preset": "business", "period": "all", "diversify": False})
        assert response.status_code == 200
        titles = [item["title"] for item in response.json()["items"]]
        assert "Экономика" in titles
    finally:
        app.dependency_overrides.clear()


def test_feed_preset_orders_fresh_articles_before_old_high_score_items():
    client, db = _client_with_data()
    try:
        business_source = Source(title="RBC", name="RBC", username="rss_rbc", type="rss", rss_url="https://example.test/business")
        db.add(business_source)
        db.flush()
        _add_article(
            db,
            business_source.id,
            "Old high score market regulation story",
            "Old market regulation story.",
            "Old market regulation story with enough text about taxes and companies.",
            datetime(2026, 4, 30, 10, 0, tzinfo=UTC),
            topic="business",
            importance_score=90,
        )
        _add_article(
            db,
            business_source.id,
            "Fresh lower score startup funding story",
            "Fresh startup funding story.",
            "Fresh startup funding story with enough text about founders and investors.",
            datetime(2026, 5, 2, 10, 0, tzinfo=UTC),
            topic="business",
            importance_score=20,
        )
        db.commit()

        response = client.get("/articles", params={"preset": "business", "period": "all", "diversify": False, "limit": 100})
        assert response.status_code == 200
        titles = [item["title"] for item in response.json()["items"]]
        assert titles.index("Fresh lower score startup funding story") < titles.index("Old high score market regulation story")
    finally:
        app.dependency_overrides.clear()


def test_search_preset_filters_general_sources_by_topic():
    client, db = _client_with_data()
    try:
        food_source = Source(title="Lenta", name="Lenta", username="rss_lenta", type="rss", rss_url="https://example.test/lenta")
        db.add(food_source)
        db.flush()
        _add_article(
            db,
            food_source.id,
            "Матч завершился победой команды",
            "Футбольный матч завершился со счетом 2:1.",
            "Футбольный матч завершился победой команды со счетом 2:1.",
            datetime(2026, 4, 28, 15, 0, tzinfo=UTC),
            topic="sports",
            importance_score=50,
        )
        db.commit()
        response = client.get("/articles/search", params={"q": "матч", "preset": "food", "period": "all"})
        assert response.status_code == 200
        assert "Матч завершился победой команды" not in [item["title"] for item in response.json()["items"]]
    finally:
        app.dependency_overrides.clear()


def test_articles_without_real_media_use_placeholder_instead_of_stock_image():
    client, _db = _client_with_data()
    try:
        response = client.get("/articles?period=all&limit=5")
        assert response.status_code == 200
        items = response.json()["items"]
        assert items
        assert all(item["image_url"] is None for item in items)
        assert all(item["fallback_image_url"] is None for item in items)
    finally:
        app.dependency_overrides.clear()


def test_articles_borrow_real_image_from_semantically_similar_post():
    client, db = _client_with_data()
    try:
        image_url = "https://example.test/tuapse-mazut.jpg"
        _add_article(
            db,
            1,
            "\u0422\u0443\u0430\u043f\u0441\u0435 \u0443\u0431\u0438\u0440\u0430\u0435\u0442 \u043c\u0430\u0437\u0443\u0442 \u043f\u043e\u0441\u043b\u0435 \u0448\u0442\u043e\u0440\u043c\u0430",
            "\u0412 \u0422\u0443\u0430\u043f\u0441\u0435 \u0438\u0434\u0435\u0442 \u0443\u0431\u043e\u0440\u043a\u0430 \u043c\u0430\u0437\u0443\u0442\u0430 \u043d\u0430 \u0431\u0435\u0440\u0435\u0433\u0443.",
            "\u0412 \u0422\u0443\u0430\u043f\u0441\u0435 \u0441\u043f\u0435\u0446\u0438\u0430\u043b\u0438\u0441\u0442\u044b \u0443\u0431\u0438\u0440\u0430\u044e\u0442 \u043c\u0430\u0437\u0443\u0442 \u0438 \u0433\u0440\u0443\u043d\u0442 \u043d\u0430 \u0431\u0435\u0440\u0435\u0433\u0443.",
            datetime(2026, 4, 20, 14, 0, tzinfo=UTC),
            topic="local",
            importance_score=9,
            image_url=image_url,
        )
        db.commit()
        response = client.get(
            "/articles/search",
            params={"q": "\u043d\u043e\u0432\u043e\u0441\u0442\u0438 \u0422\u0443\u0430\u043f\u0441\u0435", "period": "all"},
        )
        assert response.status_code == 200
        items = response.json()["items"]
        target = next(
            item
            for item in items
            if item["title"] == "\u0412 \u0422\u0443\u0430\u043f\u0441\u0435 \u0432\u044b\u0432\u0435\u0437\u043b\u0438 \u0433\u0440\u0443\u043d\u0442 \u0438 \u043c\u0430\u0437\u0443\u0442"
        )
        assert target["image_url"] == image_url
        assert target["fallback_image_url"] is None
    finally:
        app.dependency_overrides.clear()


def test_feed_borrows_real_image_from_same_topic_outside_visible_representatives():
    client, db = _client_with_data()
    try:
        image_url = "https://example.test/sports-real.jpg"
        _add_article(
            db,
            1,
            "\u0421\u043f\u043e\u0440\u0442: \u0444\u043e\u0442\u043e \u0441 \u043c\u0430\u0442\u0447\u0430",
            "\u0421\u043f\u043e\u0440\u0442\u0438\u0432\u043d\u043e\u0435 \u0441\u043e\u0431\u044b\u0442\u0438\u0435 \u0441 \u0440\u0435\u0430\u043b\u044c\u043d\u044b\u043c \u0444\u043e\u0442\u043e.",
            "\u0412 \u0441\u043f\u043e\u0440\u0442\u0435 \u043f\u0440\u043e\u0448\u0435\u043b \u043c\u0430\u0442\u0447, \u0435\u0441\u0442\u044c \u0444\u043e\u0442\u043e \u0441 \u043c\u0435\u0441\u0442\u0430 \u0441\u043e\u0431\u044b\u0442\u0438\u044f.",
            datetime(2026, 4, 21, 14, 0, tzinfo=UTC),
            topic="sports",
            importance_score=1,
            image_url=image_url,
        )
        db.commit()
        response = client.get("/articles", params={"period": "all", "limit": 5, "diversify": False})
        assert response.status_code == 200
        target = next(item for item in response.json()["items"] if item["title"] == "\u0424\u0438\u043d\u0430\u043b \u0442\u0443\u0440\u043d\u0438\u0440\u0430 \u043f\u043e \u0442\u0435\u043d\u043d\u0438\u0441\u0443")
        assert target["image_url"] == image_url
    finally:
        app.dependency_overrides.clear()


def test_summary_and_bullets_do_not_repeat_same_text():
    client, db = _client_with_data()
    try:
        title = "\u0412 \u0420\u043e\u0441\u0442\u043e\u0432\u0435-\u043d\u0430-\u0414\u043e\u043d\u0443 \u0434\u0432\u0443\u0445 \u0434\u0435\u0432\u0443\u0448\u0435\u043a \u0437\u0430\u0434\u0435\u0440\u0436\u0430\u043b\u0438 \u0437\u0430 \u0442\u0430\u043d\u0446\u044b"
        _add_article(
            db,
            1,
            title,
            f"{title} \u041f\u043e\u043b\u0438\u0446\u0438\u044f \u0437\u0430\u0434\u0435\u0440\u0436\u0430\u043b\u0430 \u0434\u0432\u0443\u0445 \u0434\u0435\u0432\u0443\u0448\u0435\u043a, \u0441\u043d\u044f\u0432\u0448\u0438\u0445 \u0432\u0438\u0434\u0435\u043e\u0440\u043e\u043b\u0438\u043a \u0441 \u0442\u0430\u043d\u0446\u0430\u043c\u0438.",
            f"{title}\n\u041f\u043e\u043b\u0438\u0446\u0438\u044f \u0437\u0430\u0434\u0435\u0440\u0436\u0430\u043b\u0430 \u0434\u0432\u0443\u0445 \u0434\u0435\u0432\u0443\u0448\u0435\u043a, \u0441\u043d\u044f\u0432\u0448\u0438\u0445 \u0432\u0438\u0434\u0435\u043e\u0440\u043e\u043b\u0438\u043a \u0441 \u0442\u0430\u043d\u0446\u0430\u043c\u0438 \u043d\u0430 \u0444\u043e\u043d\u0435 \u0441\u043e\u0431\u043e\u0440\u0430. \u041f\u043e \u0438\u043d\u0444\u043e\u0440\u043c\u0430\u0446\u0438\u0438 \u0432\u0435\u0434\u043e\u043c\u0441\u0442\u0432\u0430, \u0432\u0438\u0434\u0435\u043e \u0441\u043d\u044f\u043b\u0438 4 \u0430\u043f\u0440\u0435\u043b\u044f.",
            datetime(2026, 4, 29, 14, 0, tzinfo=UTC),
            topic="local",
            importance_score=50,
        )
        db.commit()
        response = client.get("/articles/search", params={"q": "\u0420\u043e\u0441\u0442\u043e\u0432-\u043d\u0430-\u0414\u043e\u043d\u0443", "period": "all"})
        assert response.status_code == 200
        item = next(article for article in response.json()["items"] if article["title"] == title)
        assert not item["summary"].startswith(title)
        assert "\u0444\u043e\u043d\u0435 \u0441\u043e\u0431\u043e\u0440\u0430" in item["summary"]
        assert all(point != item["summary"] for point in item["bullet_points"])
        assert all(title not in point for point in item["bullet_points"])
    finally:
        app.dependency_overrides.clear()


def test_hyphenated_city_search_expands_and_relaxes_sparse_results():
    client, db = _client_with_data()
    try:
        _add_article(
            db,
            1,
            "\u0421\u0443\u0434 \u0432 \u0420\u043e\u0441\u0442\u043e\u0432\u0435-\u043d\u0430-\u0414\u043e\u043d\u0443 \u0440\u0430\u0441\u0441\u043c\u043e\u0442\u0440\u0435\u043b \u0434\u0435\u043b\u043e",
            "\u0421\u0443\u0434 \u0432 \u0420\u043e\u0441\u0442\u043e\u0432\u0435-\u043d\u0430-\u0414\u043e\u043d\u0443 \u0440\u0430\u0441\u0441\u043c\u043e\u0442\u0440\u0435\u043b \u0434\u0435\u043b\u043e.",
            "\u0421\u0443\u0434 \u0432 \u0420\u043e\u0441\u0442\u043e\u0432\u0435-\u043d\u0430-\u0414\u043e\u043d\u0443 \u0440\u0430\u0441\u0441\u043c\u043e\u0442\u0440\u0435\u043b \u0434\u0435\u043b\u043e \u043e \u043c\u0435\u0441\u0442\u043d\u043e\u043c \u0438\u043d\u0446\u0438\u0434\u0435\u043d\u0442\u0435.",
            datetime(2026, 4, 27, 14, 0, tzinfo=UTC),
            topic="local",
            importance_score=15,
        )
        _add_article(
            db,
            1,
            "\u0420\u043e\u0441\u0442\u043e\u0432\u0441\u043a\u0438\u0435 \u0441\u043f\u0430\u0441\u0430\u0442\u0435\u043b\u0438 \u043f\u0440\u0438\u0431\u044b\u043b\u0438 \u0432 \u0440\u0435\u0433\u0438\u043e\u043d",
            "\u0421\u043f\u0430\u0441\u0430\u0442\u0435\u043b\u0438 \u0438\u0437 \u0420\u043e\u0441\u0442\u043e\u0432\u0441\u043a\u043e\u0439 \u043e\u0431\u043b\u0430\u0441\u0442\u0438 \u043f\u0440\u0438\u0431\u044b\u043b\u0438 \u0432 \u0440\u0435\u0433\u0438\u043e\u043d.",
            "\u0421\u043f\u0430\u0441\u0430\u0442\u0435\u043b\u0438 \u0438\u0437 \u0420\u043e\u0441\u0442\u043e\u0432\u0441\u043a\u043e\u0439 \u043e\u0431\u043b\u0430\u0441\u0442\u0438 \u043f\u0440\u0438\u0431\u044b\u043b\u0438 \u0432 \u0440\u0435\u0433\u0438\u043e\u043d.",
            datetime(2026, 4, 27, 15, 0, tzinfo=UTC),
            topic="local",
            importance_score=12,
        )
        db.commit()
        response = client.get(
            "/articles/search",
            params={"q": "\u043d\u043e\u0432\u043e\u0441\u0442\u0438 \u0420\u043e\u0441\u0442\u043e\u0432-\u043d\u0430-\u0414\u043e\u043d\u0443", "period": "today", "only_important": True},
        )
        assert response.status_code == 200
        titles = [item["title"] for item in response.json()["items"]]
        assert "\u0421\u0443\u0434 \u0432 \u0420\u043e\u0441\u0442\u043e\u0432\u0435-\u043d\u0430-\u0414\u043e\u043d\u0443 \u0440\u0430\u0441\u0441\u043c\u043e\u0442\u0440\u0435\u043b \u0434\u0435\u043b\u043e" in titles
        assert len(titles) >= 2
    finally:
        app.dependency_overrides.clear()


def test_thematic_search_limit_is_capped_but_date_feed_queries_can_be_larger():
    assert _effective_search_limit("\u043d\u043e\u0432\u043e\u0441\u0442\u0438 \u0422\u0443\u0430\u043f\u0441\u0435", 50) == 30
    assert _effective_search_limit("\u043d\u043e\u0432\u043e\u0441\u0442\u0438 \u0437\u0430 2 \u0434\u043d\u044f", 50) == 50


def test_date_feed_query_uses_today_instead_of_all_dates():
    client, db = _client_with_data()
    try:
        _add_article(
            db,
            1,
            "\u0421\u0435\u0433\u043e\u0434\u043d\u044f\u0448\u043d\u044f\u044f \u0432\u0430\u0436\u043d\u0430\u044f \u043d\u043e\u0432\u043e\u0441\u0442\u044c",
            "\u0421\u0432\u0435\u0436\u0430\u044f \u043d\u043e\u0432\u043e\u0441\u0442\u044c \u0437\u0430 \u044d\u0442\u043e\u0442 \u0434\u0435\u043d\u044c.",
            "\u0421\u0432\u0435\u0436\u0430\u044f \u043d\u043e\u0432\u043e\u0441\u0442\u044c \u0437\u0430 \u044d\u0442\u043e\u0442 \u0434\u0435\u043d\u044c.",
            datetime.now(tz=UTC),
            topic="local",
            importance_score=50,
        )
        db.commit()
        response = client.get("/articles/search", params={"q": "\u043d\u043e\u0432\u043e\u0441\u0442\u0438 \u0434\u043d\u044f", "period": "all"})
        assert response.status_code == 200
        titles = [item["title"] for item in response.json()["items"]]
        assert "\u0421\u0435\u0433\u043e\u0434\u043d\u044f\u0448\u043d\u044f\u044f \u0432\u0430\u0436\u043d\u0430\u044f \u043d\u043e\u0432\u043e\u0441\u0442\u044c" in titles
        assert "Old esports" not in titles
    finally:
        app.dependency_overrides.clear()


def test_date_feed_query_understands_absolute_russian_day_month():
    client, db = _client_with_data()
    try:
        _add_article(
            db,
            1,
            "Новость ровно за третье мая",
            "Свежая новость за указанную дату.",
            "Свежая новость за указанную дату.",
            datetime(2026, 5, 3, 12, 0, tzinfo=UTC),
            topic="local",
            importance_score=50,
        )
        _add_article(
            db,
            1,
            "Новость за второе мая",
            "Старая новость за соседнюю дату.",
            "Старая новость за соседнюю дату.",
            datetime(2026, 5, 2, 12, 0, tzinfo=UTC),
            topic="local",
            importance_score=50,
        )
        db.commit()
        response = client.get("/articles/search", params={"q": "новости 3 мая", "period": "all"})
        assert response.status_code == 200
        titles = [item["title"] for item in response.json()["items"]]
        assert "Новость ровно за третье мая" in titles
        assert "Новость за второе мая" not in titles
    finally:
        app.dependency_overrides.clear()


def test_date_feed_query_excludes_next_calendar_day():
    client, db = _client_with_data()
    try:
        _add_article(
            db,
            1,
            "\u041d\u043e\u0432\u043e\u0441\u0442\u044c \u0437\u0430 5 \u043c\u0430\u044f",
            "\u041d\u043e\u0432\u043e\u0441\u0442\u044c \u0440\u043e\u0432\u043d\u043e \u0437\u0430 \u043f\u044f\u0442\u043e\u0435 \u043c\u0430\u044f.",
            "\u041d\u043e\u0432\u043e\u0441\u0442\u044c \u0440\u043e\u0432\u043d\u043e \u0437\u0430 \u043f\u044f\u0442\u043e\u0435 \u043c\u0430\u044f.",
            datetime(2026, 5, 5, 12, 0, tzinfo=UTC),
            topic="local",
            importance_score=50,
        )
        _add_article(
            db,
            1,
            "\u041d\u043e\u0432\u043e\u0441\u0442\u044c \u0437\u0430 6 \u043c\u0430\u044f",
            "\u041d\u043e\u0432\u043e\u0441\u0442\u044c \u0437\u0430 \u0441\u043b\u0435\u0434\u0443\u044e\u0449\u0438\u0439 \u0434\u0435\u043d\u044c.",
            "\u041d\u043e\u0432\u043e\u0441\u0442\u044c \u0437\u0430 \u0441\u043b\u0435\u0434\u0443\u044e\u0449\u0438\u0439 \u0434\u0435\u043d\u044c.",
            datetime(2026, 5, 6, 12, 0, tzinfo=UTC),
            topic="local",
            importance_score=50,
        )
        db.commit()
        response = client.get("/articles/search", params={"q": "\u043d\u043e\u0432\u043e\u0441\u0442\u0438 5 \u043c\u0430\u044f", "period": "all"})
        assert response.status_code == 200
        titles = [item["title"] for item in response.json()["items"]]
        assert "\u041d\u043e\u0432\u043e\u0441\u0442\u044c \u0437\u0430 5 \u043c\u0430\u044f" in titles
        assert "\u041d\u043e\u0432\u043e\u0441\u0442\u044c \u0437\u0430 6 \u043c\u0430\u044f" not in titles
    finally:
        app.dependency_overrides.clear()


def test_daily_feed_query_excludes_low_value_celebrity_lifestyle_news():
    client, db = _client_with_data()
    try:
        now = datetime.now(tz=UTC)
        weak_title = "\u041f\u0435\u0432\u0435\u0446 \u0428\u0443\u0440\u0430 \u043a\u0443\u043f\u0438\u043b \u043a\u0432\u0430\u0440\u0442\u0438\u0440\u0443"
        strong_title = "\u0412 \u0418\u0440\u0430\u043d\u0435 \u043e\u0442\u0440\u0435\u0430\u0433\u0438\u0440\u043e\u0432\u0430\u043b\u0438 \u043d\u0430 \u043f\u0440\u0435\u0434\u043b\u043e\u0436\u0435\u043d\u0438\u0435 \u0421\u0428\u0410"
        _add_article(
            db,
            1,
            weak_title,
            "\u0428\u0443\u0440\u0430 \u043f\u0440\u0438\u0437\u043d\u0430\u043b\u0441\u044f, \u0447\u0442\u043e \u043a\u0443\u043f\u0438\u043b \u043a\u0432\u0430\u0440\u0442\u0438\u0440\u0443, \u0430 \u0443 \u0430\u0440\u0442\u0438\u0441\u0442\u0430 \u0435\u0441\u0442\u044c \u0441\u043e\u0431\u0430\u043a\u0430.",
            "\u041f\u0435\u0432\u0435\u0446 \u0428\u0443\u0440\u0430 \u043a\u0443\u043f\u0438\u043b \u043a\u0432\u0430\u0440\u0442\u0438\u0440\u0443. \u0428\u0443\u0440\u0430 \u043f\u0440\u0438\u0437\u043d\u0430\u043b\u0441\u044f, \u0447\u0442\u043e \u0435\u043c\u0443 \u043d\u0443\u0436\u043d\u0430 \u0431\u043e\u043b\u044c\u0448\u0430\u044f \u043f\u043b\u043e\u0449\u0430\u0434\u044c \u0438 \u0443 \u043d\u0435\u0433\u043e \u0435\u0441\u0442\u044c \u0441\u043e\u0431\u0430\u043a\u0430.",
            now,
            topic="culture",
            importance_score=38,
        )
        _add_article(
            db,
            1,
            strong_title,
            "\u0412\u043b\u0430\u0441\u0442\u0438 \u0418\u0440\u0430\u043d\u0430 \u043e\u0442\u0432\u0435\u0442\u0438\u043b\u0438 \u043d\u0430 \u043f\u0440\u0435\u0434\u043b\u043e\u0436\u0435\u043d\u0438\u0435 \u0421\u0428\u0410 \u043e \u043f\u0435\u0440\u0435\u043c\u0438\u0440\u0438\u0438.",
            "\u0412\u043b\u0430\u0441\u0442\u0438 \u0418\u0440\u0430\u043d\u0430 \u043e\u0442\u0432\u0435\u0442\u0438\u043b\u0438 \u043d\u0430 \u043f\u0440\u0435\u0434\u043b\u043e\u0436\u0435\u043d\u0438\u0435 \u0421\u0428\u0410 \u043e \u043f\u0435\u0440\u0435\u043c\u0438\u0440\u0438\u0438 \u0438 \u0443\u0441\u043b\u043e\u0432\u0438\u044f\u0445 \u0434\u0438\u0430\u043b\u043e\u0433\u0430.",
            now,
            topic="politics",
            importance_score=45,
        )
        db.commit()
        response = client.get("/articles/search", params={"q": "\u043d\u043e\u0432\u043e\u0441\u0442\u0438 \u0434\u043d\u044f", "period": "all", "limit": 60})
        assert response.status_code == 200
        titles = [item["title"] for item in response.json()["items"]]
        assert strong_title in titles
        assert weak_title not in titles
    finally:
        app.dependency_overrides.clear()


def test_date_feed_query_ignores_stale_feed_filters():
    client, db = _client_with_data()
    try:
        _add_article(
            db,
            1,
            "\u041d\u0435\u0431\u043e\u043b\u044c\u0448\u0430\u044f \u043d\u043e\u0432\u043e\u0441\u0442\u044c \u0437\u0430 \u043f\u044f\u0442\u043e\u0435 \u043c\u0430\u044f",
            "\u0421\u0432\u0435\u0436\u0430\u044f \u043d\u043e\u0432\u043e\u0441\u0442\u044c \u0437\u0430 \u0443\u043a\u0430\u0437\u0430\u043d\u043d\u0443\u044e \u0434\u0430\u0442\u0443.",
            "\u0421\u0432\u0435\u0436\u0430\u044f \u043d\u043e\u0432\u043e\u0441\u0442\u044c \u0437\u0430 \u0443\u043a\u0430\u0437\u0430\u043d\u043d\u0443\u044e \u0434\u0430\u0442\u0443.",
            datetime(2026, 5, 5, 12, 0, tzinfo=UTC),
            topic="local",
            importance_score=5,
        )
        db.commit()
        response = client.get(
            "/articles/search",
            params={
                "q": "\u043d\u043e\u0432\u043e\u0441\u0442\u0438 5 \u043c\u0430\u044f",
                "period": "all",
                "preset": "ai",
                "feed_mode": "important",
                "only_important": True,
            },
        )
        assert response.status_code == 200
        titles = [item["title"] for item in response.json()["items"]]
        assert "\u041d\u0435\u0431\u043e\u043b\u044c\u0448\u0430\u044f \u043d\u043e\u0432\u043e\u0441\u0442\u044c \u0437\u0430 \u043f\u044f\u0442\u043e\u0435 \u043c\u0430\u044f" in titles
    finally:
        app.dependency_overrides.clear()


def test_date_feed_query_tolerates_typos_case_and_keyboard_layout():
    client, db = _client_with_data()
    try:
        _add_article(
            db,
            1,
            "\u041d\u043e\u0432\u043e\u0441\u0442\u044c \u0437\u0430 \u043f\u044f\u0442\u043e\u0435 \u043c\u0430\u044f",
            "\u041d\u043e\u0432\u043e\u0441\u0442\u044c \u0437\u0430 \u0443\u043a\u0430\u0437\u0430\u043d\u043d\u0443\u044e \u0434\u0430\u0442\u0443.",
            "\u041d\u043e\u0432\u043e\u0441\u0442\u044c \u0437\u0430 \u0443\u043a\u0430\u0437\u0430\u043d\u043d\u0443\u044e \u0434\u0430\u0442\u0443.",
            datetime(2026, 5, 5, 12, 0, tzinfo=UTC),
            topic="local",
            importance_score=5,
        )
        db.commit()
        for query in (
            "\u043d\u0432\u043e\u043e\u0441\u0442\u0438 5 \u043c\u044f\u0430",
            "\u041d\u041e\u0412\u0421\u0422\u0418 5 \u041c\u0410\u042f",
            "yjdjcnb 5 vfz",
        ):
            response = client.get("/articles/search", params={"q": query, "period": "all"})
            assert response.status_code == 200
            titles = [item["title"] for item in response.json()["items"]]
            assert "\u041d\u043e\u0432\u043e\u0441\u0442\u044c \u0437\u0430 \u043f\u044f\u0442\u043e\u0435 \u043c\u0430\u044f" in titles
    finally:
        app.dependency_overrides.clear()


def test_search_falls_back_to_fuzzy_text_match_when_exact_sql_terms_miss():
    client, _db = _client_with_data()
    try:
        response = client.get(
            "/articles/search",
            params={"q": "\u043d\u043e\u0432\u043e\u0441\u0442\u0438 \u0422\u0443\u0430\u043f\u0441\u0441\u0435", "period": "all"},
        )
        assert response.status_code == 200
        titles = [item["title"] for item in response.json()["items"]]
        assert "\u0412 \u0422\u0443\u0430\u043f\u0441\u0435 \u0432\u044b\u0432\u0435\u0437\u043b\u0438 \u0433\u0440\u0443\u043d\u0442 \u0438 \u043c\u0430\u0437\u0443\u0442" in titles
    finally:
        app.dependency_overrides.clear()


def test_search_tolerates_typos_in_meaningful_query_words():
    client, db = _client_with_data()
    try:
        title = "\u0422\u0440\u0430\u043c\u043f \u0443\u0432\u0438\u0434\u0435\u043b \u0432\u044b\u0433\u043e\u0434\u0443 \u0432 \u043a\u043e\u043d\u0444\u043b\u0438\u043a\u0442\u0435 \u0441 \u0418\u0440\u0430\u043d\u043e\u043c"
        text = (
            "\u041f\u043e \u0434\u0430\u043d\u043d\u044b\u043c Yahoo Finance, \u043f\u0440\u0435\u0437\u0438\u0434\u0435\u043d\u0442 \u0421\u0428\u0410 \u0414\u043e\u043d\u0430\u043b\u044c\u0434 \u0422\u0440\u0430\u043c\u043f "
            "\u0441\u043e\u0431\u0440\u0430\u043b\u0441\u044f \u043d\u0430\u0434\u043e\u043b\u0433\u043e \u0437\u0430\u0431\u043b\u043e\u043a\u0438\u0440\u043e\u0432\u0430\u0442\u044c \u041e\u0440\u043c\u0443\u0437\u0441\u043a\u0438\u0439 \u043f\u0440\u043e\u043b\u0438\u0432, "
            "\u0447\u0442\u043e\u0431\u044b \u0432\u044b\u043d\u0443\u0434\u0438\u0442\u044c \u0418\u0440\u0430\u043d \u043e\u0442\u043a\u0430\u0437\u0430\u0442\u044c\u0441\u044f \u043e\u0442 \u044f\u0434\u0435\u0440\u043d\u043e\u0439 \u043f\u0440\u043e\u0433\u0440\u0430\u043c\u043c\u044b."
        )
        _add_article(db, 1, title, text, text, datetime(2026, 5, 5, 12, 0, tzinfo=UTC), topic="politics", importance_score=60)
        db.commit()
        response = client.get(
            "/articles/search",
            params={"q": "\u043d\u043e\u0432\u043e\u0441\u0442\u0438 \u0442\u0440\u043c\u0430\u043f \u0438\u0440\u043d\u0430", "period": "all"},
        )
        assert response.status_code == 200
        titles = [item["title"] for item in response.json()["items"]]
        assert title in titles
    finally:
        app.dependency_overrides.clear()


def test_search_matches_english_game_names_to_russian_aliases():
    client, db = _client_with_data()
    try:
        dota_title = "\u0422\u0443\u0440\u043d\u0438\u0440 \u043f\u043e \u0414\u043e\u0442\u0430 2 \u0441\u043e\u0431\u0440\u0430\u043b \u0444\u0438\u043d\u0430\u043b\u0438\u0441\u0442\u043e\u0432"
        cs_title = "\u041e\u0431\u043d\u043e\u0432\u043b\u0435\u043d\u0438\u0435 \u041a\u04212 \u0438\u0437\u043c\u0435\u043d\u0438\u043b\u043e \u043a\u0430\u0440\u0442\u044b"
        gta_title = "GTA 6 \u043f\u043e\u043b\u0443\u0447\u0438\u043b\u0430 \u043d\u043e\u0432\u044b\u0439 \u0442\u0440\u0435\u0439\u043b\u0435\u0440"
        _add_article(db, 1, dota_title, "\u041a\u043e\u043c\u0430\u043d\u0434\u044b \u0441\u044b\u0433\u0440\u0430\u044e\u0442 \u0432 \u0414\u043e\u0442\u0430 2.", "\u041a\u0438\u0431\u0435\u0440\u0441\u043f\u043e\u0440\u0442\u0438\u0432\u043d\u044b\u0439 \u0442\u0443\u0440\u043d\u0438\u0440 \u043f\u043e \u0414\u043e\u0442\u0430 2.", datetime(2026, 5, 5, 12, 0, tzinfo=UTC), topic="games", importance_score=60)
        _add_article(db, 1, cs_title, "\u0412 \u041a\u04212 \u0432\u044b\u0448\u0435\u043b \u043f\u0430\u0442\u0447.", "\u0412 \u041a\u04212 \u0432\u044b\u0448\u0435\u043b \u043f\u0430\u0442\u0447 \u0434\u043b\u044f \u043a\u0430\u0440\u0442.", datetime(2026, 5, 5, 12, 5, tzinfo=UTC), topic="games", importance_score=60)
        _add_article(db, 1, gta_title, "\u041d\u043e\u0432\u044b\u0439 \u0440\u043e\u043b\u0438\u043a Grand Theft Auto.", "\u041d\u043e\u0432\u044b\u0439 \u0440\u043e\u043b\u0438\u043a Grand Theft Auto 6.", datetime(2026, 5, 5, 12, 10, tzinfo=UTC), topic="games", importance_score=60)
        db.commit()

        response = client.get("/articles/search", params={"q": "dota 2", "period": "all"})
        assert response.status_code == 200
        assert dota_title in [item["title"] for item in response.json()["items"]]

        response = client.get("/articles/search", params={"q": "counter strike 2", "period": "all"})
        assert response.status_code == 200
        assert cs_title in [item["title"] for item in response.json()["items"]]

        response = client.get("/articles/search", params={"q": "\u0433\u0442\u0430 6", "period": "all"})
        assert response.status_code == 200
        assert gta_title in [item["title"] for item in response.json()["items"]]
    finally:
        app.dependency_overrides.clear()


def test_interesting_feed_mode_keeps_unusual_news():
    client, db = _client_with_data()
    try:
        _add_article(
            db,
            1,
            "Ученые впервые обнаружили необычный космический сигнал",
            "Редкое открытие удивило исследователей.",
            "Ученые впервые обнаружили необычный космический сигнал, редкое открытие удивило исследователей.",
            datetime(2026, 5, 3, 10, 0, tzinfo=UTC),
            topic="science",
            importance_score=40,
        )
        _add_article(
            db,
            1,
            "Компания обновила обычный отчет",
            "Обычная корпоративная новость без выделяющихся деталей.",
            "Компания обновила обычный отчет без выделяющихся деталей.",
            datetime(2026, 5, 3, 11, 0, tzinfo=UTC),
            topic="business",
            importance_score=40,
        )
        db.commit()
        response = client.get(
            "/articles",
            params={"feed_mode": "interesting", "period": "all", "diversify": False, "limit": 20},
        )
        assert response.status_code == 200
        titles = [item["title"] for item in response.json()["items"]]
        assert "Ученые впервые обнаружили необычный космический сигнал" in titles
        assert "Компания обновила обычный отчет" not in titles
    finally:
        app.dependency_overrides.clear()


def test_search_clusters_duplicate_versions_of_same_story():
    client, db = _client_with_data()
    try:
        base_text = "\u041e\u0410\u042d \u0432\u044b\u0445\u043e\u0434\u044f\u0442 \u0438\u0437 \u041e\u041f\u0415\u041a \u0438 \u041e\u041f\u0415\u041a+ \u0441 1 \u043c\u0430\u044f 2026 \u0433\u043e\u0434\u0430. \u0420\u0435\u0448\u0435\u043d\u0438\u0435 \u0431\u0443\u0434\u0435\u0442 \u043e\u0431\u0441\u0443\u0436\u0434\u0430\u0442\u044c\u0441\u044f \u0432 \u0438\u044e\u043d\u0435."
        _add_article(db, 1, "\u041e\u0410\u042d \u0432\u044b\u0445\u043e\u0434\u044f\u0442 \u0438\u0437 \u041e\u041f\u0415\u041a \u0438 \u041e\u041f\u0415\u041a+ \u0441 1 \u043c\u0430\u044f", base_text, base_text, datetime.now(tz=UTC), topic="business", importance_score=60)
        _add_article(db, 1, "\u041e\u0410\u042d \u0441 1 \u043c\u0430\u044f \u043f\u043e\u043a\u0438\u043d\u0443\u0442 \u041e\u041f\u0415\u041a \u0438 \u041e\u041f\u0415\u041a+", base_text, base_text, datetime.now(tz=UTC), topic="business", importance_score=55)
        _add_article(db, 1, "\u041e\u0410\u042d \u043e\u0431\u044a\u044f\u0432\u0438\u043b\u0438 \u043e \u0432\u044b\u0445\u043e\u0434\u0435 \u0438\u0437 \u041e\u041f\u0415\u041a", base_text, base_text, datetime.now(tz=UTC), topic="business", importance_score=50)
        db.commit()
        response = client.get("/articles/search", params={"q": "\u041e\u0410\u042d \u041e\u041f\u0415\u041a", "period": "all"})
        assert response.status_code == 200
        data = response.json()
        opec_items = [item for item in data["items"] if "\u041e\u041f\u0415\u041a" in item["title"]]
        assert len(opec_items) == 1
        assert opec_items[0]["cluster_size"] >= 3
    finally:
        app.dependency_overrides.clear()


def test_search_removes_copy_paste_cards_with_different_titles():
    client, db = _client_with_data()
    try:
        body = (
            "\u041a\u043e\u043c\u043f\u0430\u043d\u0438\u044f PixelNews \u043e\u0431\u044a\u044f\u0432\u0438\u043b\u0430 \u043e \u043d\u043e\u0432\u043e\u043c \u0441\u0435\u0440\u0432\u0438\u0441\u0435 "
            "\u0434\u043b\u044f \u0431\u044b\u0441\u0442\u0440\u043e\u0439 \u043f\u043e\u0434\u0431\u043e\u0440\u043a\u0438 \u043d\u043e\u0432\u043e\u0441\u0442\u0435\u0439. "
            "\u0417\u0430\u043f\u0443\u0441\u043a \u0434\u043e\u043b\u0436\u0435\u043d \u0441\u043d\u0438\u0437\u0438\u0442\u044c \u0434\u0443\u0431\u043b\u0438 \u0432 \u043b\u0435\u043d\u0442\u0435."
        )
        for index in range(10):
            _add_article(
                db,
                1,
                f"PixelNews \u0437\u0430\u043f\u0443\u0441\u0442\u0438\u043b \u0441\u0435\u0440\u0432\u0438\u0441 \u043d\u043e\u0432\u043e\u0441\u0442\u0435\u0439 {index}",
                body,
                body,
                datetime.now(tz=UTC),
                topic="technology",
                importance_score=70 - index,
            )
        db.commit()
        response = client.get("/articles/search", params={"q": "PixelNews", "period": "all"})
        assert response.status_code == 200
        items = [item for item in response.json()["items"] if "PixelNews" in item["title"]]
        assert len(items) == 1
    finally:
        app.dependency_overrides.clear()


def test_search_removes_same_sports_story_with_shared_paragraphs():
    client, db = _client_with_data()
    try:
        shared = (
            "\u041f\u0435\u0440\u0432\u044b\u0439 \u043c\u0430\u0442\u0447 \u043c\u0435\u0436\u0434\u0443 \u044d\u0442\u0438\u043c\u0438 \u043a\u043e\u043c\u0430\u043d\u0434\u0430\u043c\u0438 "
            "\u0437\u0430\u0432\u0435\u0440\u0448\u0438\u043b\u0441\u044f \u0432\u043d\u0438\u0447\u044c\u044e \u0441\u043e \u0441\u0447\u0435\u0442\u043e\u043c 0:0. "
            "\u0412 \u0441\u0435\u0440\u0438\u0438 \u043f\u0435\u043d\u0430\u043b\u044c\u0442\u0438 \u0438\u0433\u0440\u043e\u043a\u0438 \u0426\u0421\u041a\u0410 "
            "\u043e\u043a\u0430\u0437\u0430\u043b\u0438\u0441\u044c \u0442\u043e\u0447\u043d\u0435\u0435. "
            "\u041e\u0441\u043d\u043e\u0432\u043d\u043e\u0435 \u0432\u0440\u0435\u043c\u044f \u0432\u0441\u0442\u0440\u0435\u0447\u0438 "
            "\u0442\u0430\u043a\u0436\u0435 \u0437\u0430\u0432\u0435\u0440\u0448\u0438\u043b\u043e\u0441\u044c \u0432\u043d\u0438\u0447\u044c\u044e \u0441\u043e \u0441\u0447\u0435\u0442\u043e\u043c 0:0."
        )
        _add_article(
            db,
            1,
            "\u0413\u043b\u0430\u0432\u043d\u044b\u0439 \u0442\u0440\u0435\u043d\u0435\u0440 \u00ab\u0421\u043f\u0430\u0440\u0442\u0430\u043a\u0430\u00bb \u043f\u043e\u0431\u043b\u0430\u0433\u043e\u0434\u0430\u0440\u0438\u043b \u0431\u043e\u043b\u0435\u043b\u044c\u0449\u0438\u043a\u043e\u0432",
            "\u041a\u0430\u0440\u043f\u0438\u043d \u043f\u043e\u0431\u043b\u0430\u0433\u043e\u0434\u0430\u0440\u0438\u043b \u0431\u043e\u043b\u0435\u043b\u044c\u0449\u0438\u043a\u043e\u0432 \u0437\u0430 \u043f\u043e\u0434\u0434\u0435\u0440\u0436\u043a\u0443.",
            shared,
            datetime.now(tz=UTC),
            topic="sports",
            importance_score=65,
        )
        _add_article(
            db,
            1,
            "\u0424\u0430\u043d\u0430\u0442\u044b \u0426\u0421\u041a\u0410 \u0438\u0441\u043f\u043e\u043b\u044c\u0437\u043e\u0432\u0430\u043b\u0438 \u043f\u0438\u0440\u043e\u0442\u0435\u0445\u043d\u0438\u043a\u0443 \u043f\u043e\u0441\u043b\u0435 \u0434\u0435\u0440\u0431\u0438 \u0441\u043e \u00ab\u0421\u043f\u0430\u0440\u0442\u0430\u043a\u043e\u043c\u00bb",
            "\u041d\u0430 \u0442\u0440\u0438\u0431\u0443\u043d\u0435 \u0444\u0430\u043d\u0430\u0442\u043e\u0432 \u0426\u0421\u041a\u0410 \u0437\u0430\u043c\u0435\u0442\u0438\u043b\u0438 \u043f\u0438\u0440\u043e\u0442\u0435\u0445\u043d\u0438\u043a\u0443.",
            shared,
            datetime.now(tz=UTC),
            topic="sports",
            importance_score=63,
        )
        db.commit()
        response = client.get("/articles/search", params={"q": "\u0421\u043f\u0430\u0440\u0442\u0430\u043a \u0426\u0421\u041a\u0410", "period": "all"})
        assert response.status_code == 200
        titles = [item["title"] for item in response.json()["items"]]
        assert len([title for title in titles if "\u0426\u0421\u041a\u0410" in title or "\u0421\u043f\u0430\u0440\u0442\u0430\u043a" in title]) == 1
    finally:
        app.dependency_overrides.clear()


def test_search_requires_both_team_anchors_in_sports_query():
    client, db = _client_with_data()
    try:
        _add_article(
            db,
            1,
            "\u00ab\u0424\u0435\u043d\u0435\u0440\u0431\u0430\u0445\u0447\u0435\u00bb \u0443\u0432\u043e\u043b\u0438\u043b \u044d\u043a\u0441-\u0442\u0440\u0435\u043d\u0435\u0440\u0430 \u00ab\u0421\u043f\u0430\u0440\u0442\u0430\u043a\u0430\u00bb",
            "\u041d\u043e\u0432\u043e\u0441\u0442\u044c \u043f\u0440\u043e \u0431\u044b\u0432\u0448\u0435\u0433\u043e \u0442\u0440\u0435\u043d\u0435\u0440\u0430 \u043a\u043b\u0443\u0431\u0430.",
            "\u0422\u0435\u043a\u0441\u0442 \u043f\u0440\u043e \u0421\u043f\u0430\u0440\u0442\u0430\u043a \u0438 \u0442\u0443\u0440\u0435\u0446\u043a\u0438\u0439 \u043a\u043b\u0443\u0431.",
            datetime.now(tz=UTC),
            topic="sports",
            importance_score=60,
        )
        _add_article(
            db,
            1,
            "\u041c\u0430\u0442\u0447 \u00ab\u0421\u043f\u0430\u0440\u0442\u0430\u043a\u00bb \u2014 \u0426\u0421\u041a\u0410 \u0437\u0430\u043a\u043e\u043d\u0447\u0438\u043b\u0441\u044f \u0432\u043d\u0438\u0447\u044c\u044e",
            "\u0414\u0435\u0440\u0431\u0438 \u043f\u0440\u043e\u0448\u043b\u043e \u0432 \u041c\u043e\u0441\u043a\u0432\u0435.",
            "\u0421\u043f\u0430\u0440\u0442\u0430\u043a \u0438 \u0426\u0421\u041a\u0410 \u0441\u044b\u0433\u0440\u0430\u043b\u0438 \u043c\u0430\u0442\u0447.",
            datetime.now(tz=UTC),
            topic="sports",
            importance_score=62,
        )
        db.commit()
        response = client.get("/articles/search", params={"q": "\u0421\u043f\u0430\u0440\u0442\u0430\u043a \u0426\u0421\u041a\u0410", "period": "all"})
        assert response.status_code == 200
        titles = [item["title"] for item in response.json()["items"]]
        assert "\u041c\u0430\u0442\u0447 \u00ab\u0421\u043f\u0430\u0440\u0442\u0430\u043a\u00bb \u2014 \u0426\u0421\u041a\u0410 \u0437\u0430\u043a\u043e\u043d\u0447\u0438\u043b\u0441\u044f \u0432\u043d\u0438\u0447\u044c\u044e" in titles
        assert "\u00ab\u0424\u0435\u043d\u0435\u0440\u0431\u0430\u0445\u0447\u0435\u00bb \u0443\u0432\u043e\u043b\u0438\u043b \u044d\u043a\u0441-\u0442\u0440\u0435\u043d\u0435\u0440\u0430 \u00ab\u0421\u043f\u0430\u0440\u0442\u0430\u043a\u0430\u00bb" not in titles
    finally:
        app.dependency_overrides.clear()


def test_search_with_only_stop_words_does_not_return_random_feed():
    client, _db = _client_with_data()
    try:
        response = client.get("/articles/search", params={"q": "\u043d\u043e\u0432\u043e\u0441\u0442\u0438", "period": "all"})
        assert response.status_code == 200
        assert response.json()["items"] == []
    finally:
        app.dependency_overrides.clear()


def test_bullet_points_skip_summary_duplicate_with_extra_tail():
    client, db = _client_with_data()
    try:
        text = (
            "\u041e\u0410\u042d \u0432\u044b\u0445\u043e\u0434\u044f\u0442 \u0438\u0437 \u041e\u041f\u0415\u041a \u0438 \u041e\u041f\u0415\u041a+ \u0441 1 \u043c\u0430\u044f 2026 \u0433\u043e\u0434\u0430.\n"
            "\u0412\u044b\u0445\u043e\u0434 \u041e\u0410\u042d \u0438\u0437 \u041e\u041f\u0415\u041a \u0438 \u041e\u041f\u0415\u041a+ \u0431\u0443\u0434\u0435\u0442 \u043e\u0431\u0441\u0443\u0436\u0434\u0430\u0442\u044c\u0441\u044f \u0432 \u0445\u043e\u0434\u0435 \u0441\u043b\u0435\u0434\u0443\u044e\u0449\u0435\u0439 \u0432\u0441\u0442\u0440\u0435\u0447\u0438 \u0441\u0442\u0440\u0430\u043d — \u0443\u0447\u0430\u0441\u0442\u043d\u0438\u0446 \u0430\u043b\u044c\u044f\u043d\u0441\u0430 \u0432 \u0438\u044e\u043d\u0435, \u0441\u043e\u043e\u0431\u0449\u0438\u043b \u0422\u0410\u0421\u0421 \u0438\u0441\u0442\u043e\u0447\u043d\u0438\u043a.\n"
            "\u0420\u0435\u0448\u0435\u043d\u0438\u0435 \u043e \u0432\u044b\u0445\u043e\u0434\u0435 \u0438\u0437 \u041e\u041f\u0415\u041a \u0438 \u041e\u041f\u0415\u041a+ \u044f\u0432\u043b\u044f\u0435\u0442\u0441\u044f \u0441\u0443\u0432\u0435\u0440\u0435\u043d\u043d\u044b\u043c \u0440\u0435\u0448\u0435\u043d\u0438\u0435\u043c \u041e\u0410\u042d."
        )
        summary = "\u0412\u044b\u0445\u043e\u0434 \u041e\u0410\u042d \u0438\u0437 \u041e\u041f\u0415\u041a \u0438 \u041e\u041f\u0415\u041a+ \u0431\u0443\u0434\u0435\u0442 \u043e\u0431\u0441\u0443\u0436\u0434\u0430\u0442\u044c\u0441\u044f \u0432 \u0445\u043e\u0434\u0435 \u0441\u043b\u0435\u0434\u0443\u044e\u0449\u0435\u0439 \u0432\u0441\u0442\u0440\u0435\u0447\u0438 \u0441\u0442\u0440\u0430\u043d — \u0443\u0447\u0430\u0441\u0442\u043d\u0438\u0446 \u0430\u043b\u044c\u044f\u043d\u0441\u0430 \u0432 \u0438\u044e\u043d\u0435, \u0441\u043e\u043e\u0431\u0449\u0438\u043b \u0422\u0410\u0421\u0421."
        _add_article(db, 1, "\u041e\u0410\u042d \u0432\u044b\u0445\u043e\u0434\u044f\u0442 \u0438\u0437 \u041e\u041f\u0415\u041a \u0438 \u041e\u041f\u0415\u041a+ \u0441 1 \u043c\u0430\u044f 2026 \u0433\u043e\u0434\u0430. \u0413\u043b\u0430\u0432\u043d\u043e\u0435", summary, text, datetime.now(tz=UTC), topic="business", importance_score=60)
        db.commit()
        response = client.get("/articles/search", params={"q": "\u041e\u0410\u042d \u041e\u041f\u0415\u041a", "period": "all", "summary_size": "short"})
        assert response.status_code == 200
        item = next(item for item in response.json()["items"] if item["title"].startswith("\u041e\u0410\u042d"))
        assert all(not point.startswith("\u0412\u044b\u0445\u043e\u0434 \u041e\u0410\u042d") for point in item["bullet_points"])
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


def test_search_relaxes_importance_and_period_instead_of_returning_empty():
    client, _db = _client_with_data()
    try:
        response = client.get(
            "/articles/search",
            params={
                "q": "\u043d\u043e\u0432\u043e\u0441\u0442\u0438 \u0422\u0443\u0430\u043f\u0441\u0435",
                "period": "today",
                "only_important": True,
            },
        )
        assert response.status_code == 200
        titles = [item["title"] for item in response.json()["items"]]
        assert "\u0412 \u0422\u0443\u0430\u043f\u0441\u0435 \u0432\u044b\u0432\u0435\u0437\u043b\u0438 \u0433\u0440\u0443\u043d\u0442 \u0438 \u043c\u0430\u0437\u0443\u0442" in titles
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

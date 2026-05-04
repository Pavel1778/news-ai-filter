from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db.base import Base
from app.ingestion.article_store import ArticleStore
from app.ingestion.dto import ParsedArticle
from app.models import news, parser, preferences, source, user, user_events  # noqa: F401
from app.models.source import Source
from app.processing.translator import ArticleTranslator
from app.processing.translator import TranslatedArticleText


def test_translator_skips_russian_text() -> None:
    translator = ArticleTranslator(settings=Settings(translation_enabled=True))

    result = translator.translate_article(
        title="Новости технологий",
        summary="Компания представила обновление.",
        clean_text="Новости технологий\nКомпания представила обновление.",
        source_language="ru",
    )

    assert result.translated is False
    assert result.title == "Новости технологий"


def test_translator_replaces_foreign_feed_fields(monkeypatch) -> None:
    translator = ArticleTranslator(settings=Settings(translation_enabled=True, translation_provider="none"))
    translations = {
        "Game studio announced a release": "Игровая студия объявила релиз",
        "The game will launch in August.": "Игра выйдет в августе.",
        "The studio confirmed console versions.": "Студия подтвердила версии для консолей.",
    }

    monkeypatch.setattr(
        translator,
        "translate_text",
        lambda text, source_language, max_chars=900: translations.get(text, text),
    )

    result = translator.translate_article(
        title="Game studio announced a release",
        summary="The game will launch in August.",
        clean_text="Game studio announced a release\nThe studio confirmed console versions.",
        source_language="en",
    )

    assert result.translated is True
    assert result.title == "Игровая студия объявила релиз"
    assert result.summary == "Игра выйдет в августе."
    assert "Студия подтвердила версии для консолей." in result.clean_text


def test_translator_batches_foreign_feed_fields(monkeypatch) -> None:
    translator = ArticleTranslator(settings=Settings(translation_enabled=True, translation_provider="none"))
    calls = []

    def fake_translate_text(text, source_language, max_chars=900):
        calls.append(text)
        return (
            "ZXQPART0ZXQ\nРРіСЂРѕРІР°СЏ СЃС‚СѓРґРёСЏ РѕР±СЉСЏРІРёР»Р° СЂРµР»РёР·\n"
            "ZXQPART1ZXQ\nРРіСЂР° РІС‹Р№РґРµС‚ РІ Р°РІРіСѓСЃС‚Рµ.\n"
            "ZXQPART2ZXQ\nРЎС‚СѓРґРёСЏ РїРѕРґС‚РІРµСЂРґРёР»Р° РІРµСЂСЃРёРё РґР»СЏ РєРѕРЅСЃРѕР»РµР№."
        )

    monkeypatch.setattr(translator, "translate_text", fake_translate_text)

    result = translator.translate_article(
        title="Game studio announced a release",
        summary="The game will launch in August.",
        clean_text="Game studio announced a release\nThe studio confirmed console versions.",
        source_language="en",
    )

    assert len(calls) == 1
    assert result.translated is True
    assert result.title == "РРіСЂРѕРІР°СЏ СЃС‚СѓРґРёСЏ РѕР±СЉСЏРІРёР»Р° СЂРµР»РёР·"
    assert result.summary == "РРіСЂР° РІС‹Р№РґРµС‚ РІ Р°РІРіСѓСЃС‚Рµ."
    assert "РЎС‚СѓРґРёСЏ РїРѕРґС‚РІРµСЂРґРёР»Р°" in result.clean_text


def test_article_store_translates_future_foreign_articles(monkeypatch) -> None:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    source = Source(
        title="English Source",
        name="English Source",
        username="english",
        type="rss",
        rss_url="https://example.test/rss",
        language="en",
    )
    db.add(source)
    db.flush()

    def fake_translate_article(self, *, title, summary, clean_text, source_language):
        return TranslatedArticleText(
            title="Новость игровой студии",
            summary="Игра выйдет в августе.",
            clean_text="Новость игровой студии\nСтудия подтвердила версии для консолей.",
            translated=True,
        )

    monkeypatch.setattr(ArticleTranslator, "translate_article", fake_translate_article)

    article, state = ArticleStore(db).save(
        ParsedArticle(
            source_id=source.id,
            external_id="game-1",
            url="https://example.test/game-1",
            canonical_url=None,
            title="Game studio announced a release",
            raw_text=(
                "Game studio announced a release\n"
                "The studio confirmed console versions and said the game will launch in August 2026 "
                "after a closed test with more than 10000 players."
            ),
            clean_text=(
                "The studio confirmed console versions and said the game will launch in August 2026 "
                "after a closed test with more than 10000 players."
            ),
            published_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
            language="en",
        )
    )

    assert state == "created"
    assert article is not None
    assert article.language == "ru"
    assert article.title == "Новость игровой студии"
    assert "Студия подтвердила" in article.clean_text

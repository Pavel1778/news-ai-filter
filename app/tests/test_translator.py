from __future__ import annotations

from app.config import Settings
from app.processing.translator import ArticleTranslator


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

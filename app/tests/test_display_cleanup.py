from __future__ import annotations

from app.api.dependencies import _repair_dangling_title_boundary, _trim_dangling_title_tail
from app.processing.news_quality import cleanup_news_text


def test_cleanup_removes_relative_article_paths():
    text = (
        "\u0421\u0411\u041f. \u0422\u043e\u0447\u043a\u0438, \u043a\u043e\u0442\u043e\u0440\u044b\u0435 "
        "\u043f\u043e\u0434\u0434\u0435\u0440\u0436\u0438\u0432\u0430\u044e\u0442 \u043e\u043f\u043b\u0430\u0442\u0443, "
        "\u0435\u0441\u0442\u044c \u0432 \u0421\u0442\u0430\u043c\u0431\u0443\u043b\u0435 /travel/2888152"
    )

    cleaned = cleanup_news_text(text)

    assert "/travel/2888152" not in cleaned
    assert "\u0421\u0442\u0430\u043c\u0431\u0443\u043b\u0435" in cleaned


def test_cleanup_removes_domain_prefixed_article_paths():
    text = (
        "\u041a\u0430\u0440\u0442\u0443 \u0441 \u044d\u0442\u0438\u043c\u0438 \u0442\u043e\u0447\u043a\u0430\u043c\u0438 "
        "\u0440\u0430\u0437\u0432\u0438\u0432\u0430\u0435\u0442 Turinvoice vc.ru/travel/2888152"
    )

    cleaned = cleanup_news_text(text)

    assert "vc.ru" not in cleaned
    assert "/travel/2888152" not in cleaned


def test_dangling_title_preposition_is_trimmed():
    title = (
        "\u0410\u0441\u0441\u043e\u0446\u0438\u0430\u0446\u0438\u044f \u0442\u0443\u0440\u043e\u043f\u0435\u0440\u0430\u0442\u043e\u0440\u043e\u0432 "
        "\u0420\u043e\u0441\u0441\u0438\u0438 \u0440\u0430\u0441\u0441\u043a\u0430\u0437\u0430\u043b\u0430 \u043e "
        "\u0432\u043e\u0437\u043c\u043e\u0436\u043d\u043e\u0441\u0442\u0438 \u043e\u043f\u043b\u0430\u0447\u0438\u0432\u0430\u0442\u044c "
        "\u043f\u043e\u043a\u0443\u043f\u043a\u0438 \u0432 \u0422\u0443\u0440\u0446\u0438\u0438 "
        "\u0440\u0443\u0431\u043b\u044f\u043c\u0438 \u0447\u0435\u0440\u0435\u0437"
    )

    assert _trim_dangling_title_tail(title).endswith("\u0440\u0443\u0431\u043b\u044f\u043c\u0438")


def test_dangling_title_boundary_moves_short_phrase_to_title():
    raw_title = (
        "\u0410\u0441\u0441\u043e\u0446\u0438\u0430\u0446\u0438\u044f \u0440\u0430\u0441\u0441\u043a\u0430\u0437\u0430\u043b\u0430 "
        "\u043e\u0431 \u043e\u043f\u043b\u0430\u0442\u0435 \u0440\u0443\u0431\u043b\u044f\u043c\u0438 \u0447\u0435\u0440\u0435\u0437"
    )
    title = _trim_dangling_title_tail(raw_title)
    summary = (
        "\u0447\u0435\u0440\u0435\u0437 \u0421\u0411\u041f. "
        "\u0422\u043e\u0447\u043a\u0438 \u0435\u0441\u0442\u044c \u0432 \u0421\u0442\u0430\u043c\u0431\u0443\u043b\u0435."
    )

    repaired_title, repaired_summary = _repair_dangling_title_boundary(raw_title, title, summary)

    assert repaired_title.endswith("\u0447\u0435\u0440\u0435\u0437 \u0421\u0411\u041f")
    assert repaired_summary.startswith("\u0422\u043e\u0447\u043a\u0438")

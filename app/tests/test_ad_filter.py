from __future__ import annotations

from app.processing.news_quality import reject_reason_for_text


def test_advertisement_is_rejected_even_with_engagement():
    text = (
        "\u0420\u0435\u043a\u043b\u0430\u043c\u0430. \u041a\u0443\u043f\u0438\u0442\u0435 "
        "\u043a\u0443\u0440\u0441 \u0441\u043e \u0441\u043a\u0438\u0434\u043a\u043e\u0439 "
        "\u043f\u043e \u043f\u0440\u043e\u043c\u043e\u043a\u043e\u0434\u0443 NEWS. "
        "\u041f\u0435\u0440\u0435\u0445\u043e\u0434\u0438\u0442\u0435 \u043f\u043e "
        "\u0441\u0441\u044b\u043b\u043a\u0435 t.me/example"
    )

    assert reject_reason_for_text(text, views=100000, reactions=1000) == "advertisement"


def test_regular_news_is_not_rejected_as_advertisement():
    text = (
        "\u041a\u043e\u043c\u043f\u0430\u043d\u0438\u044f X \u0441\u043e\u043e\u0431\u0449\u0438\u043b\u0430 "
        "\u043e \u0437\u0430\u043f\u0443\u0441\u043a\u0435 \u043d\u043e\u0432\u043e\u0433\u043e "
        "\u0441\u0435\u0440\u0432\u0438\u0441\u0430. \u041f\u043e \u0434\u0430\u043d\u043d\u044b\u043c "
        "\u0438\u0441\u0442\u043e\u0447\u043d\u0438\u043a\u043e\u0432, \u043e\u043d "
        "\u0443\u0436\u0435 \u0434\u043e\u0441\u0442\u0443\u043f\u0435\u043d "
        "\u043f\u043e\u043b\u044c\u0437\u043e\u0432\u0430\u0442\u0435\u043b\u044f\u043c "
        "\u0432 \u0420\u043e\u0441\u0441\u0438\u0438."
    )

    assert reject_reason_for_text(text) is None

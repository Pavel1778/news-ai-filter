from __future__ import annotations

from datetime import UTC, datetime

from app.search.date_intent import parse_date_range
from app.search.query_intent import parse_query_intent


def test_parse_russian_day_month_as_local_day_range():
    result = parse_date_range("новости за 28 апреля", now=datetime(2026, 4, 28, 12, tzinfo=UTC))

    assert result is not None
    assert result.start == datetime(2026, 4, 27, 21, tzinfo=UTC)
    assert result.end == datetime(2026, 4, 28, 21, tzinfo=UTC)


def test_query_intent_keeps_date_out_of_search_tokens():
    intent = parse_query_intent("новости за 28 апреля")

    assert intent.date_range is not None
    assert "апреля" not in intent.tokens


def test_date_intent_tolerates_typos_case_and_keyboard_layout():
    typo = parse_query_intent("\u043d\u0432\u043e\u043e\u0441\u0442\u0438 5 \u043c\u044f\u0430")
    upper = parse_query_intent("\u041d\u041e\u0412\u0421\u0422\u0418 5 \u041c\u0410\u042f")
    layout = parse_query_intent("yjdjcnb 5 vfz")

    assert typo.date_range is not None
    assert upper.date_range is not None
    assert layout.date_range is not None

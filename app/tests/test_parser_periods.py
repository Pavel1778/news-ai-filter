from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.ingestion.periods import resolve_parse_period


def test_today_period_uses_project_day_until_now():
    now = datetime(2026, 4, 28, 15, 30, tzinfo=ZoneInfo("Europe/Moscow"))
    period = resolve_parse_period("today", now=now)

    assert period.contains(datetime(2026, 4, 28, 0, 0, tzinfo=ZoneInfo("Europe/Moscow")))
    assert period.contains(now - timedelta(seconds=1))
    assert not period.contains(datetime(2026, 4, 27, 23, 59, tzinfo=ZoneInfo("Europe/Moscow")))


def test_yesterday_period_contains_only_yesterday():
    now = datetime(2026, 4, 28, 15, 30, tzinfo=ZoneInfo("Europe/Moscow"))
    period = resolve_parse_period("yesterday", now=now)

    assert period.contains(datetime(2026, 4, 27, 12, 0, tzinfo=ZoneInfo("Europe/Moscow")))
    assert not period.contains(datetime(2026, 4, 28, 0, 0, tzinfo=ZoneInfo("Europe/Moscow")))
    assert not period.contains(datetime(2026, 4, 26, 23, 59, tzinfo=ZoneInfo("Europe/Moscow")))


def test_day_before_yesterday_period_contains_only_that_day():
    now = datetime(2026, 4, 28, 15, 30, tzinfo=ZoneInfo("Europe/Moscow"))
    period = resolve_parse_period("day_before_yesterday", now=now)

    assert period.contains(datetime(2026, 4, 26, 12, 0, tzinfo=ZoneInfo("Europe/Moscow")))
    assert not period.contains(datetime(2026, 4, 27, 0, 0, tzinfo=ZoneInfo("Europe/Moscow")))


def test_last_24h_period_is_rolling_window():
    now = datetime(2026, 4, 28, 15, 30, tzinfo=ZoneInfo("Europe/Moscow"))
    period = resolve_parse_period("last_24h", now=now)

    assert period.contains(datetime(2026, 4, 27, 16, 0, tzinfo=ZoneInfo("Europe/Moscow")))
    assert not period.contains(datetime(2026, 4, 27, 15, 0, tzinfo=ZoneInfo("Europe/Moscow")))


def test_custom_period_uses_date_from_and_date_to():
    period = resolve_parse_period("custom", date_from="2026-04-20", date_to="2026-04-22")

    assert period.contains(datetime(2026, 4, 21, 12, 0, tzinfo=ZoneInfo("Europe/Moscow")))
    assert not period.contains(datetime(2026, 4, 23, 12, 0, tzinfo=ZoneInfo("Europe/Moscow")))

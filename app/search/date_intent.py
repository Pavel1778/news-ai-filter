from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.config import get_settings
from app.search.query_normalizer import normalize_query_text


@dataclass(frozen=True, slots=True)
class DateRange:
    start: datetime
    end: datetime
    label: str

    def contains(self, value: datetime) -> bool:
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        value = value.astimezone(UTC)
        return self.start <= value < self.end


MONTHS = {
    "января": 1,
    "январь": 1,
    "февраля": 2,
    "февраль": 2,
    "марта": 3,
    "март": 3,
    "апреля": 4,
    "апрель": 4,
    "мая": 5,
    "май": 5,
    "июня": 6,
    "июнь": 6,
    "июля": 7,
    "июль": 7,
    "августа": 8,
    "август": 8,
    "сентября": 9,
    "сентябрь": 9,
    "октября": 10,
    "октябрь": 10,
    "ноября": 11,
    "ноябрь": 11,
    "декабря": 12,
    "декабрь": 12,
}

MONTH_WORDS = frozenset(MONTHS)
_MONTH_PATTERN = "|".join(sorted(MONTHS, key=len, reverse=True))
_TEXTUAL_DATE_RE = re.compile(
    rf"\b(?P<day>[0-3]?\d)\s+(?P<month>{_MONTH_PATTERN})(?:\s+(?P<year>20\d{{2}}|19\d{{2}}))?\b",
    re.IGNORECASE,
)
_NUMERIC_DATE_RE = re.compile(r"\b(?P<day>[0-3]?\d)[./-](?P<month>[01]?\d)(?:[./-](?P<year>20\d{2}|19\d{2}))?\b")
_ISO_DATE_RE = re.compile(r"\b(?P<year>20\d{2}|19\d{2})-(?P<month>[01]?\d)-(?P<day>[0-3]?\d)\b")


def parse_date_range(query: str | None, now: datetime | None = None) -> DateRange | None:
    text = normalize_query_text(query)
    if not text:
        return None
    tz = _app_timezone()
    local_now = (now or datetime.now(tz=tz)).astimezone(tz)

    if _has_word(text, "сегодня"):
        return _local_day_range(local_now.date(), tz, "сегодня")
    if _has_word(text, "вчера"):
        target = local_now.date() - timedelta(days=1)
        return _local_day_range(target, tz, "вчера")

    iso_match = _ISO_DATE_RE.search(text)
    if iso_match:
        target = _safe_date_from_parts(iso_match.group("day"), iso_match.group("month"), iso_match.group("year"), local_now)
        if target is None:
            return None
        return _local_day_range(target, tz, target.isoformat())

    numeric_match = _NUMERIC_DATE_RE.search(text)
    if numeric_match:
        target = _safe_date_from_parts(
            numeric_match.group("day"),
            numeric_match.group("month"),
            numeric_match.group("year"),
            local_now,
        )
        if target is None:
            return None
        return _local_day_range(target, tz, target.isoformat())

    text_match = _TEXTUAL_DATE_RE.search(text)
    if text_match:
        month = MONTHS[text_match.group("month").lower()]
        target = _safe_date_from_parts(text_match.group("day"), str(month), text_match.group("year"), local_now)
        if target is None:
            return None
        return _local_day_range(target, tz, target.isoformat())

    return None


def _date_from_parts(day: str, month: str, year: str | None, local_now: datetime) -> date:
    parsed_year = int(year) if year else local_now.year
    return date(parsed_year, int(month), int(day))


def _safe_date_from_parts(day: str, month: str, year: str | None, local_now: datetime) -> date | None:
    try:
        return _date_from_parts(day, month, year, local_now)
    except ValueError:
        return None


def _local_day_range(target: date, tz: ZoneInfo, label: str) -> DateRange:
    start_local = datetime.combine(target, time.min, tzinfo=tz)
    end_local = start_local + timedelta(days=1)
    return DateRange(
        start=start_local.astimezone(UTC),
        end=end_local.astimezone(UTC),
        label=label,
    )


def _app_timezone() -> ZoneInfo:
    try:
        return ZoneInfo(get_settings().app_timezone)
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")


def _has_word(text: str, word: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text, re.IGNORECASE) is not None

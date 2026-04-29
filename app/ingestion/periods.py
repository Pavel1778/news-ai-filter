from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.config import get_settings


SUPPORTED_PERIODS = {"today", "yesterday", "day_before_yesterday", "last_24h", "last_7d", "custom"}


@dataclass(frozen=True, slots=True)
class ParsePeriod:
    name: str
    date_from: datetime
    date_to: datetime

    def contains(self, value: datetime) -> bool:
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        value = value.astimezone(UTC)
        return self.date_from <= value < self.date_to


def resolve_parse_period(
    period: str = "today",
    date_from: datetime | date | str | None = None,
    date_to: datetime | date | str | None = None,
    now: datetime | None = None,
) -> ParsePeriod:
    period = period or "today"
    if period not in SUPPORTED_PERIODS:
        raise ValueError(f"Unsupported parser period: {period}")

    tz = _project_timezone()
    local_now = (now or datetime.now(tz=tz)).astimezone(tz)
    today = local_now.date()

    if period == "today":
        start = _start_of_day(today, tz)
        end = local_now
    elif period == "yesterday":
        start = _start_of_day(today - timedelta(days=1), tz)
        end = _start_of_day(today, tz)
    elif period == "day_before_yesterday":
        start = _start_of_day(today - timedelta(days=2), tz)
        end = _start_of_day(today - timedelta(days=1), tz)
    elif period == "last_24h":
        end = local_now
        start = end - timedelta(hours=24)
    elif period == "last_7d":
        end = local_now
        start = end - timedelta(days=7)
    else:
        if date_from is None or date_to is None:
            raise ValueError("custom period requires date_from and date_to")
        start = _parse_boundary(date_from, tz, is_end=False)
        end = _parse_boundary(date_to, tz, is_end=True)

    if end <= start:
        raise ValueError("date_to must be greater than date_from")
    return ParsePeriod(period, start.astimezone(UTC), end.astimezone(UTC))


def _start_of_day(value: date, tz: ZoneInfo) -> datetime:
    return datetime.combine(value, time.min, tzinfo=tz)


def _parse_boundary(value: datetime | date | str, tz: ZoneInfo, is_end: bool) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime.combine(value, time.max if is_end else time.min)
    else:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if isinstance(parsed, datetime) and parsed.time() == time.min and is_end and "T" not in str(value):
            parsed = parsed.replace(hour=23, minute=59, second=59, microsecond=999999)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
    return parsed.astimezone(tz)


def _project_timezone() -> ZoneInfo:
    try:
        return ZoneInfo(get_settings().app_timezone)
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")

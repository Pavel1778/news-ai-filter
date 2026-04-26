from __future__ import annotations

from datetime import UTC, datetime, timedelta


def utc_now() -> datetime:
    return datetime.now(tz=UTC)


def period_start(period: str) -> datetime | None:
    now = utc_now()
    if period == "24h":
        return now - timedelta(hours=24)
    if period == "7d":
        return now - timedelta(days=7)
    return None


def freshness_score(published_at: datetime) -> float:
    if published_at.tzinfo is None:
        published_at = published_at.replace(tzinfo=UTC)
    age_hours = max((utc_now() - published_at).total_seconds() / 3600, 0)
    if age_hours <= 1:
        return 18
    if age_hours <= 6:
        return 14
    if age_hours <= 24:
        return 10
    if age_hours <= 72:
        return 5
    return 1


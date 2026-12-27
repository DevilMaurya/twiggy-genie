from __future__ import annotations

from datetime import datetime, timezone
from typing import Protocol


class IClock(Protocol):
    """Injectable UTC clock for deterministic expiry & rate-limit tests."""

    def now(self) -> datetime: ...


class SystemClock:
    """Default UTC wall clock."""

    def now(self) -> datetime:
        return datetime.now(timezone.utc)


def ensure_utc(dt: datetime) -> datetime:
    """Normalize SQLite naive datetimes and aware datetimes to UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)

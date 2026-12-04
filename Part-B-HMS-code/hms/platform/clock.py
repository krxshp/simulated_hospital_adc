"""M4 Clock (platform-hiding module).

Secret: where time comes from. The rest of the HMS only calls now().
RealClock is used when running; FakeClock lets tests jump forward
(for example 90 s, to check the offline rule) without waiting.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone


def utc(dt: datetime) -> datetime:
    """Return dt as a timezone-aware UTC datetime."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def iso(dt: datetime) -> str:
    """UTC ISO-8601 text with milliseconds, e.g. 2026-11-05T17:02:15.123Z."""
    return utc(dt).strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc(dt).microsecond // 1000:03d}Z"


def parse_iso(text: str) -> datetime:
    """Parse ISO-8601 text (with Z or an offset) into a UTC datetime."""
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return utc(datetime.fromisoformat(text))


class Clock:
    """Interface: now() -> aware UTC datetime."""

    def now(self) -> datetime:  # pragma: no cover - interface
        raise NotImplementedError


class RealClock(Clock):
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


class FakeClock(Clock):
    """Test clock. Starts at a fixed time and only moves when told to."""

    def __init__(self, start: datetime | None = None):
        self._now = utc(start or datetime(2026, 11, 5, 12, 0, 0, tzinfo=timezone.utc))

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now = self._now + timedelta(seconds=seconds)

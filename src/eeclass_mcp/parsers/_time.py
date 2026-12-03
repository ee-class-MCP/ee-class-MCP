"""Shared date/time helpers for ee-class pages (all times are Asia/Taipei, UTC+8)."""

import re
from datetime import datetime, timedelta, timezone

TAIPEI = timezone(timedelta(hours=8))

_FULL = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?)?$")
_NO_YEAR = re.compile(r"^(\d{1,2})-(\d{1,2})\s+(\d{1,2}):(\d{2})$")


def parse_ee_datetime(text: str, now: datetime | None = None) -> datetime:
    """Parse an ee-class date string into an aware datetime (+08:00).

    Supported: ``YYYY-MM-DD HH:MM[:SS]``, ``MM-DD HH:MM`` (year taken from ``now``, per the
    model standard) and ``YYYY-MM-DD`` (completed to 23:59:59).

    Raises:
        ValueError: if the text matches none of the formats or is not a real date.
    """
    value = text.strip()
    try:
        if m := _FULL.match(value):
            year, month, day, hour, minute, second = m.groups()
            if hour is None:
                return datetime(int(year), int(month), int(day), 23, 59, 59, tzinfo=TAIPEI)
            return datetime(
                int(year),
                int(month),
                int(day),
                int(hour),
                int(minute),
                int(second or 0),
                tzinfo=TAIPEI,
            )
        if m := _NO_YEAR.match(value):
            reference = (now or datetime.now(TAIPEI)).astimezone(TAIPEI)
            month, day, hour, minute = (int(g) for g in m.groups())
            return datetime(reference.year, month, day, hour, minute, tzinfo=TAIPEI)
    except ValueError as exc:
        raise ValueError(f"Invalid ee-class datetime: {text!r}") from exc
    raise ValueError(f"Unrecognised ee-class datetime format: {text!r}")

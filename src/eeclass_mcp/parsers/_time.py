"""Shared date/time helpers for ee-class pages (all times are Asia/Taipei, UTC+8)."""

import re
from datetime import datetime, timedelta, timezone

TAIPEI = timezone(timedelta(hours=8))

_FULL = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:\s+(\d{1,2}):(\d{2})(?::(\d{2}))?)?$")
_NO_YEAR = re.compile(r"^(\d{1,2})-(\d{1,2})\s+(\d{1,2}):(\d{2})$")


def parse_ee_datetime(text: str, now: datetime | None = None) -> datetime:
    """Parse an ee-class date string into an aware datetime (+08:00).

    Supported: ``YYYY-MM-DD HH:MM[:SS]``, ``MM-DD HH:MM`` and ``YYYY-MM-DD`` (completed to
    23:59:59).

    A year-less ``MM-DD HH:MM`` takes the year, among the years before, of and after ``now``,
    that puts the result closest to ``now``. This corrects the model standard's "use the
    current year" rule, which is wrong around New Year (e.g. on 12-30 a page showing
    ``01-05`` means next year). Candidates that are not real dates (``02-29`` in a non-leap
    year) are skipped.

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
            current = now or datetime.now(TAIPEI)
            if current.tzinfo is None:
                current = current.replace(tzinfo=TAIPEI)
            reference = current.astimezone(TAIPEI)
            month, day, hour, minute = (int(g) for g in m.groups())
            candidates: list[datetime] = []
            for year in (reference.year - 1, reference.year, reference.year + 1):
                try:
                    candidates.append(datetime(year, month, day, hour, minute, tzinfo=TAIPEI))
                except ValueError:
                    continue
            if not candidates:
                raise ValueError("no valid year")
            return min(candidates, key=lambda c: abs(c - reference))
    except ValueError as exc:
        raise ValueError(f"Invalid ee-class datetime: {text!r}") from exc
    raise ValueError(f"Unrecognised ee-class datetime format: {text!r}")

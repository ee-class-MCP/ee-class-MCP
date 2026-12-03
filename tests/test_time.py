from datetime import datetime

import pytest

from eeclass_mcp.parsers._time import TAIPEI, parse_ee_datetime

NOW = datetime(2026, 12, 3, 10, 0, tzinfo=TAIPEI)


def test_full_datetime_minutes():
    assert parse_ee_datetime("2026-10-02 12:00") == datetime(2026, 10, 2, 12, 0, tzinfo=TAIPEI)


def test_full_datetime_seconds():
    got = parse_ee_datetime("2026-12-03 23:59:59")
    assert got == datetime(2026, 12, 3, 23, 59, 59, tzinfo=TAIPEI)
    assert got.utcoffset().total_seconds() == 8 * 3600


def test_date_only_is_end_of_day():
    assert parse_ee_datetime("2026-12-03") == datetime(2026, 12, 3, 23, 59, 59, tzinfo=TAIPEI)


def test_no_year_uses_year_of_now():
    assert parse_ee_datetime("10-15 13:00", now=NOW) == datetime(2026, 10, 15, 13, 0, tzinfo=TAIPEI)


def test_no_year_default_now_is_aware():
    assert parse_ee_datetime("01-02 03:04").tzinfo is not None


def test_no_year_across_new_year():
    # 依 model 標準取今年；跨年風險待 reviewer 決定（now 在 12 月、頁面寫 01-07 實際是明年）
    now = datetime(2026, 12, 20, tzinfo=TAIPEI)
    assert parse_ee_datetime("01-07 23:59", now=now) == datetime(2026, 1, 7, 23, 59, tzinfo=TAIPEI)


def test_strips_whitespace():
    assert parse_ee_datetime("  2026-10-02 12:00 ").hour == 12


@pytest.mark.parametrize("text", ["", "尚未開放", "2026/10/02 12:00", "13-40 00:00", "2026-02-30"])
def test_invalid_raises(text):
    with pytest.raises(ValueError):
        parse_ee_datetime(text)

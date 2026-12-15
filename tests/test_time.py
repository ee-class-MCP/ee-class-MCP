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


def test_no_year_naive_now_is_treated_as_taipei():
    naive = datetime(2026, 12, 30, 10, 0)
    aware = datetime(2026, 12, 30, 10, 0, tzinfo=TAIPEI)
    assert parse_ee_datetime("01-05 09:00", now=naive) == parse_ee_datetime(
        "01-05 09:00", now=aware
    )


def test_no_year_default_now_is_aware():
    assert parse_ee_datetime("01-02 03:04").tzinfo is not None


@pytest.mark.parametrize(
    ("text", "now", "expected"),
    [
        # 12 月的 now、頁面寫 01-xx → 明年
        ("01-05 10:00", datetime(2026, 12, 30, tzinfo=TAIPEI), datetime(2027, 1, 5, 10, 0)),
        ("01-07 23:59", datetime(2026, 12, 20, tzinfo=TAIPEI), datetime(2027, 1, 7, 23, 59)),
        # 1 月的 now、頁面寫 12-xx → 去年
        ("12-31 23:59", datetime(2027, 1, 3, tzinfo=TAIPEI), datetime(2026, 12, 31, 23, 59)),
        # 同年一般情況
        ("10-15 13:00", datetime(2026, 12, 3, tzinfo=TAIPEI), datetime(2026, 10, 15, 13, 0)),
        ("06-01 08:00", datetime(2026, 6, 15, tzinfo=TAIPEI), datetime(2026, 6, 1, 8, 0)),
    ],
)
def test_no_year_picks_nearest_year(text, now, expected):
    assert parse_ee_datetime(text, now=now) == expected.replace(tzinfo=TAIPEI)


def test_no_year_leap_day_skips_invalid_candidates():
    # 2026、2027 都沒有 02-29；最近的閏年候選是 2028（now 在 2027 年底）
    now = datetime(2027, 12, 20, tzinfo=TAIPEI)
    assert parse_ee_datetime("02-29 12:00", now=now) == datetime(2028, 2, 29, 12, 0, tzinfo=TAIPEI)


def test_no_year_leap_day_in_leap_year():
    now = datetime(2028, 2, 10, tzinfo=TAIPEI)
    assert parse_ee_datetime("02-29 12:00", now=now) == datetime(2028, 2, 29, 12, 0, tzinfo=TAIPEI)


def test_no_year_leap_day_without_any_leap_candidate_raises():
    with pytest.raises(ValueError):
        parse_ee_datetime("02-29 12:00", now=datetime(2026, 6, 1, tzinfo=TAIPEI))


def test_strips_whitespace():
    assert parse_ee_datetime("  2026-10-02 12:00 ").hour == 12


@pytest.mark.parametrize("text", ["", "尚未開放", "2026/10/02 12:00", "13-40 00:00", "2026-02-30"])
def test_invalid_raises(text):
    with pytest.raises(ValueError):
        parse_ee_datetime(text)

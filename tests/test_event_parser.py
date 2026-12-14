import logging
from datetime import datetime
from pathlib import Path

import pytest

from eeclass_mcp.models.event import EventType
from eeclass_mcp.parsers import parse_events
from eeclass_mcp.parsers._time import TAIPEI

BASE = "https://ncueeclass.ncu.edu.tw"


def _load(name: str) -> str:
    return (Path(__file__).parent / "fixtures" / name).read_text(encoding="utf-8")


def _table(*rows: str) -> str:
    return (
        "<table id='recentEventTable'><thead><tr><th>標題</th><th>來源</th><th>期限</th></tr>"
        f"</thead><tbody>{''.join(rows)}</tbody></table>"
    )


def _row(
    item_href: str = "/course/homework/1",
    course_href: str | None = "/course/10",
    due: str | None = "2026-12-07 23:59:59",
    title: str = "T",
) -> str:
    course = f"<a href='{course_href}'><span class='text'>C</span></a>" if course_href else ""
    title_attr = f" title='{due}'" if due is not None else ""
    return (
        f"<tr><td><a href='{item_href}'><span class='fs-iconfont'></span>"
        f"<span class='text'>{title}</span></a></td>"
        f"<td>{course}</td>"
        f"<td class='col-date'><div{title_attr}>x</div></td></tr>"
    )


def test_existing_fixture_all_homework() -> None:
    events = parse_events(_load("dashboard_latestEvent.html"))

    assert len(events) == 5
    assert {e.type for e in events} == {EventType.HOMEWORK}
    first = events[0]
    assert first.id == "75575"
    assert first.course_id == "40304"
    assert first.title == "First Presentation – Slide Upload"
    assert first.type is EventType.HOMEWORK
    assert first.due_at.isoformat() == "2026-12-03T23:59:59+08:00"
    assert first.due_at.utcoffset() == TAIPEI.utcoffset(None)
    assert str(first.url) == f"{BASE}/course/homework/75575"


def test_exam_fixture_counts_and_order() -> None:
    events = parse_events(_load("dashboard_latestEvent_exam.html"))

    assert len(events) == 10
    assert sum(e.type is EventType.HOMEWORK for e in events) == 6
    assert sum(e.type is EventType.EXAM for e in events) == 4
    assert [e.title for e in events] == [
        "測試作業 1",
        "測試作業 2",
        "測試考試 1",
        "測試作業 3",
        "測試考試 2",
        "測試考試 3",
        "測試考試 4",
        "測試作業 4",
        "測試作業 5",
        "測試作業 6",
    ]


def test_exam_fixture_full_exam_event() -> None:
    exam = parse_events(_load("dashboard_latestEvent_exam.html"))[2]

    assert exam.id == "13556"
    assert exam.course_id == "40339"
    assert exam.title == "測試考試 1"
    assert exam.type is EventType.EXAM
    assert exam.due_at.isoformat() == "2026-12-07T23:59:59+08:00"
    assert str(exam.url) == f"{BASE}/course/exam/13556"


def test_custom_base_url() -> None:
    events = parse_events(_table(_row()), base_url="https://example.com")

    assert str(events[0].url) == "https://example.com/course/homework/1"


def test_questionnaire_link() -> None:
    events = parse_events(_table(_row(item_href="/course/questionnaire/77")))

    assert [(e.id, e.type) for e in events] == [("77", EventType.QUESTIONNAIRE)]
    assert str(events[0].url) == f"{BASE}/course/questionnaire/77"


def test_unknown_item_link_is_skipped() -> None:
    events = parse_events(_table(_row(item_href="/course/forum/5"), _row()))

    assert [e.id for e in events] == ["1"]


def test_missing_due_date_is_skipped(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        events = parse_events(_table(_row(due=None), _row(item_href="/course/exam/2")))

    assert [e.id for e in events] == ["2"]
    assert "no due date" in caplog.text


def test_unparseable_due_date_is_skipped(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        events = parse_events(_table(_row(due="soon"), _row(due="2026-13-45 99:99:99"), _row()))

    assert [e.id for e in events] == ["1"]
    assert "bad due date" in caplog.text


def test_missing_course_link_is_skipped(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        events = parse_events(_table(_row(course_href=None), _row(item_href="/course/exam/2")))

    assert [e.id for e in events] == ["2"]
    assert "no course link" in caplog.text


def test_empty_table_returns_empty_list() -> None:
    no_data = "<tr id='noData' role='noData'><td colspan=3>沒有資料</td></tr>"

    assert parse_events(_table(no_data)) == []
    assert parse_events(_table()) == []


def test_not_an_event_page_raises() -> None:
    with pytest.raises(ValueError, match="recentEventTable"):
        parse_events("<html><body><p>login</p></body></html>")


def test_inline_tags_in_title_keep_their_space() -> None:
    events = parse_events(_table(_row(title="<b>HW</b> <i>1</i>")))
    assert events[0].title == "HW 1"


def test_blank_title_is_skipped(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        events = parse_events(_table(_row(title="   "), _row(item_href="/course/exam/2")))
    assert [e.id for e in events] == ["2"]
    assert "no title" in caplog.text


def test_now_sets_year_of_year_less_due_date() -> None:
    now = datetime(2030, 11, 30, 12, 0, tzinfo=TAIPEI)
    events = parse_events(_table(_row(due="12-07 23:59")), now=now)
    assert events[0].due_at == datetime(2030, 12, 7, 23, 59, tzinfo=TAIPEI)

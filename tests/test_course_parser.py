"""Tests for parsers.course against real (anonymized) /dashboard and history pages."""

from collections import Counter
from pathlib import Path

import pytest

from eeclass_mcp.models.course import Course
from eeclass_mcp.parsers.course import (
    DEFAULT_BASE_URL,
    parse_courses,
    parse_history_courses,
)

BASE_URL = "https://ncueeclass.ncu.edu.tw"
# A page that is neither /dashboard nor /dashboard/historyCourse, e.g. after the session expired.
LOGIN_PAGE = "<html><body class='body-index'><form id='login_form'></form></body></html>"


def _load(name: str) -> str:
    return (Path(__file__).parent / "fixtures" / name).read_text(encoding="utf-8")


@pytest.fixture
def courses() -> list[Course]:
    return parse_courses(_load("dashboard.html"), base_url=BASE_URL)


def test_parses_every_course_card(courses: list[Course]) -> None:
    assert len(courses) == 9
    assert len({c.id for c in courses}) == 9


def test_course_fields(courses: list[Course]) -> None:
    compiler = next(c for c in courses if c.id == "40286")
    assert compiler.model_dump(mode="json") == {
        "id": "40286",
        "code": "CE3006*",
        "name": "編譯器 Compiler",
        "instructor": ["鄭永斌", "洪慧儒"],
        "semester": None,
        "url": f"{BASE_URL}/course/40286",
    }


def test_many_instructors_are_split(courses: list[Course]) -> None:
    project = next(c for c in courses if c.code == "CE3008B")
    assert len(project.instructor) == 9
    assert all(name and "," not in name for name in project.instructor)


def test_every_course_has_code_and_absolute_url(courses: list[Course]) -> None:
    for course in courses:
        assert course.code
        assert str(course.url) == f"{BASE_URL}/course/{course.id}"


def test_course_without_class_line_still_parses(courses: list[Course]) -> None:
    # The homeroom (導師班) card has 老師 and 代碼 but no 班級 line.
    homeroom = next(c for c in courses if c.code == "CE001J")
    assert homeroom.name == "資訊工程學系導師班"
    assert homeroom.instructor == ["孫敏德"]


def test_semester_is_not_on_dashboard(courses: list[Course]) -> None:
    # /dashboard lists the current courses without a semester label.
    assert all(c.semester is None for c in courses)


def _card(href: str, name: str, hints: list[str]) -> str:
    hint_html = "".join(f"<div>{h}</div>" for h in hints)
    return (
        '<li><div class="fs-imageEx">'
        f'<div class="fs-label"><a href="{href}">{name}</a></div>'
        f'<div class="fs-hint">{hint_html}</div>'
        "</div></li>"
    )


def _page(*cards: str) -> str:
    return (
        '<div class="module app-dashboard app-dashboard-show"><ul class="clearfix">'
        + "".join(cards)
        + "</ul></div>"
    )


def test_card_without_code_is_skipped() -> None:
    assert parse_courses(_page(_card("/course/1", "No Code", ["老師: A"]))) == []


def test_card_without_instructor_line() -> None:
    [course] = parse_courses(_page(_card("/course/2", "Self Study", ["代碼: XX0001"])))
    assert course.instructor == []


def test_english_labels_and_default_base_url() -> None:
    html = _page(_card("/course/7", "Compiler", ["Teacher: Alice、Bob", "Code: CE3006*"]))
    [course] = parse_courses(html)
    assert course == Course(
        id="7",
        code="CE3006*",
        name="Compiler",
        instructor=["Alice", "Bob"],
        url=f"{DEFAULT_BASE_URL}/course/7",
    )


def test_custom_base_url() -> None:
    html = _page(_card("/course/7", "Compiler", ["代碼: CE3006*"]))
    [course] = parse_courses(html, base_url="https://example.test")
    assert str(course.url) == "https://example.test/course/7"


def test_card_with_non_course_link_is_skipped() -> None:
    html = _page(_card("/course/homework/5", "Homework", ["代碼: CE3006*"]))
    assert parse_courses(html) == []


def test_absolute_or_decorated_course_links() -> None:
    html = _page(
        _card(f"{BASE_URL}/course/7?from=dashboard", "A", ["代碼: AA0001"]),
        _card("/course/8/#top", "B", ["代碼: BB0001"]),
    )
    courses = parse_courses(html)
    assert [(c.id, str(c.url)) for c in courses] == [
        ("7", f"{DEFAULT_BASE_URL}/course/7"),
        ("8", f"{DEFAULT_BASE_URL}/course/8"),
    ]


def test_dashboard_without_courses() -> None:
    assert parse_courses(_page()) == []


def test_cards_outside_the_course_block_are_ignored() -> None:
    stray = '<ul class="clearfix">' + _card("/course/9", "Stray", ["代碼: XX0009"]) + "</ul>"
    assert parse_courses(stray + _page()) == []


@pytest.mark.parametrize(
    "html",
    [
        pytest.param(LOGIN_PAGE, id="login"),
        pytest.param(_load("dashboard_historyCourse.html"), id="historyCourse"),
        pytest.param(_load("dashboard_latestEvent.html"), id="latestEvent"),
        pytest.param(_load("course_40286.html"), id="course"),
    ],
)
def test_rejects_other_pages(html: str) -> None:
    # Same contract as parse_history_courses: a wrong page is an error, not "no courses".
    with pytest.raises(ValueError, match="dashboard"):
        parse_courses(html)


# --- /dashboard/historyCourse -------------------------------------------------------


@pytest.fixture
def history() -> list[Course]:
    return parse_history_courses(_load("dashboard_historyCourse.html"), base_url=BASE_URL)


def test_history_parses_every_row(history: list[Course]) -> None:
    assert len(history) == 48
    assert len({c.id for c in history}) == 48
    assert Counter(c.semester for c in history) == {
        "1151": 9,
        "1142": 9,
        "1141": 8,
        "1132": 11,
        "1131": 11,
    }


def test_history_course_fields(history: list[Course]) -> None:
    compiler = next(c for c in history if c.id == "40286")
    assert compiler.model_dump(mode="json") == {
        "id": "40286",
        "code": "CE3006*",
        "name": "編譯器 Compiler",
        "instructor": ["鄭永斌", "洪慧儒"],
        "semester": "1151",
        "url": f"{BASE_URL}/course/40286",
    }


def test_history_current_semester_matches_dashboard(
    history: list[Course], courses: list[Course]
) -> None:
    current = {c.id: c for c in history if c.semester == "1151"}
    assert set(current) == {c.id for c in courses}
    for course in courses:
        assert current[course.id].model_copy(update={"semester": None}) == course


def _history_page(
    rows: str, headers: tuple[str, ...] = ("學期", "課程代碼", "課程名稱", "教師")
) -> str:
    head = "".join(f"<th>{h}</th>" for h in headers)
    return (
        f'<table id="myCourseHistoryTable"><thead><tr>{head}</tr></thead>'
        f"<tbody>{rows}</tbody></table>"
    )


def test_history_reads_columns_by_header() -> None:
    row = '<tr><td><a href="/course/9">Golf</a></td><td>A, B</td><td>1142</td><td>PE2151*</td></tr>'
    html = _history_page(row, headers=("課程名稱", "教師", "學期", "課程代碼"))
    [course] = parse_history_courses(html)
    assert (course.id, course.semester, course.code, course.instructor) == (
        "9",
        "1142",
        "PE2151*",
        ["A", "B"],
    )
    assert str(course.url) == f"{DEFAULT_BASE_URL}/course/9"


def test_history_empty_table() -> None:
    assert parse_history_courses(_history_page('<tr><td colspan="4">沒有資料</td></tr>')) == []


@pytest.mark.parametrize(
    "html",
    [
        pytest.param(LOGIN_PAGE, id="login"),
        pytest.param(_load("dashboard.html"), id="dashboard"),
        pytest.param(_load("course_40286.html"), id="course"),
    ],
)
def test_history_rejects_other_pages(html: str) -> None:
    with pytest.raises(ValueError, match="myCourseHistoryTable"):
        parse_history_courses(html)


def test_history_rejects_unknown_columns() -> None:
    with pytest.raises(ValueError, match="columns"):
        parse_history_courses(_history_page("", headers=("Semester", "Code", "Name", "Teacher")))

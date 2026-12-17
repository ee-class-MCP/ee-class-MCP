import logging
from datetime import datetime
from pathlib import Path

import pytest

from eeclass_mcp.parsers import parse_quiz_detail, parse_quizzes
from eeclass_mcp.parsers._time import TAIPEI

BASE = "https://ncueeclass.ncu.edu.tw"
NOW = datetime(2026, 12, 3, 10, 0, tzinfo=TAIPEI)


def _load(name: str) -> str:
    return (Path(__file__).parent / "fixtures" / name).read_text(encoding="utf-8")


def _list_html(due: str, score: str) -> str:
    return f"""<table id="examListTable"><thead><tr>
<th>項次</th><th>名稱</th><th>期限</th><th>分數</th></tr></thead><tbody><tr><td>1</td>
<td><a href="/course/exam/9?ajaxAuth=SECRET" title="Q"><span class="text">Q</span></a></td>
<td>{due}</td><td>{score}</td></tr></tbody></table>"""


def _detail_html(
    title: str | None = "Q",
    course: bool = True,
    period: str = "2026-12-07 00:00 ~ 2026-12-07 23:59",
) -> str:
    title_el = (
        f'<div class="fs-page-header"><div class="title">{title}</div></div>' if title else ""
    )
    link = '<a href="/course/123">C</a>' if course else ""
    return f"""<body>{link}<div class="app-course_exam-show">{title_el}
<div class="fs-description"><dl class="dl-horizontal"><dt>測驗期間</dt><dd>{period}</dd>
<dt>成績比重</dt><dd>20%</dd><dt>滿分</dt><dd>50</dd><dt>及格</dt><dd>30</dd></dl>
</div></div></body>"""


def test_quiz_list_rows():
    items = parse_quizzes(_load("course_examList_40286.html"), course_id="40286", now=NOW)
    assert len(items) == 15
    assert items[0].id == "12953"
    assert items[-1].id == "13516"
    assert all(q.course_id == "40286" for q in items)

    first = items[0]
    assert first.title == "測試測驗 1"
    assert str(first.url) == f"{BASE}/course/exam/12953"
    assert first.due_at == datetime(2026, 9, 24, 23, 59, tzinfo=TAIPEI)
    assert first.due_at is not None
    assert first.due_at.utcoffset().total_seconds() == 8 * 3600
    assert first.score == 100.0

    assert items[1].score == 0.0  # a real zero is not "no score"
    assert items[2].score is None  # "-"
    assert items[6].score == 77.5
    assert items[5].due_at == datetime(2026, 10, 12, 1, 0, tzinfo=TAIPEI)


def test_quiz_detail_fixture():
    quiz = parse_quiz_detail(_load("course_exam_13556.html"), "13556", now=NOW)
    assert quiz.id == "13556"
    assert quiz.course_id == "40339"
    assert quiz.title == "測試測驗 1"
    assert str(quiz.url) == f"{BASE}/course/exam/13556"
    assert quiz.start_at == datetime(2026, 12, 7, 0, 0, tzinfo=TAIPEI)
    assert quiz.end_at == datetime(2026, 12, 7, 23, 59, tzinfo=TAIPEI)
    assert quiz.due_at == quiz.end_at
    assert quiz.weight == 0.0
    assert quiz.full_score == 100.0
    assert quiz.pass_score == 60.0
    assert quiz.score is None


def test_quiz_detail_weight_and_scores():
    quiz = parse_quiz_detail(_detail_html(), "9")
    assert quiz.weight == pytest.approx(0.2)
    assert quiz.full_score == 50.0
    assert quiz.pass_score == 30.0


def test_empty_list_returns_empty():
    html = """<table id="examListTable"><thead><tr><th>名稱</th></tr></thead>
<tbody><tr class='noData' role='noData'><td colspan=4>沒有資料</td></tr></tbody></table>"""
    assert parse_quizzes(html, course_id="1") == []


def test_non_quiz_list_page_raises():
    with pytest.raises(ValueError):
        parse_quizzes("<html><body><p>hi</p></body></html>", course_id="1")


def test_non_quiz_detail_page_raises():
    with pytest.raises(ValueError):
        parse_quiz_detail("<html><body></body></html>", "9")


def test_detail_missing_course_link_raises():
    with pytest.raises(ValueError, match="Course id"):
        parse_quiz_detail(_detail_html(course=False), "9")


def test_detail_missing_title_raises():
    with pytest.raises(ValueError, match="title"):
        parse_quiz_detail(_detail_html(title=None), "9")


@pytest.mark.parametrize("due", ["-", ""])
def test_list_blank_due_is_none(due):
    assert parse_quizzes(_list_html(due, "5"), course_id="1")[0].due_at is None


def test_list_unparseable_due_is_none_and_warns(caplog):
    with caplog.at_level(logging.WARNING):
        items = parse_quizzes(_list_html("tomorrow", "5"), course_id="1")
    assert items[0].due_at is None
    assert "tomorrow" in caplog.text


def test_list_date_only_due_gets_end_of_day():
    item = parse_quizzes(_list_html("2026-10-01", "5"), course_id="1")[0]
    assert item.due_at == datetime(2026, 10, 1, 23, 59, 59, tzinfo=TAIPEI)


@pytest.mark.parametrize("score", ["-", "", "未作答", "N/A"])
def test_list_non_numeric_score_is_none(score):
    assert parse_quizzes(_list_html("10-01 00:00", score), course_id="1", now=NOW)[0].score is None


def test_detail_bad_period_is_none():
    quiz = parse_quiz_detail(_detail_html(period="-"), "9")
    assert quiz.start_at is None
    assert quiz.end_at is None
    assert quiz.due_at is None


def test_no_credentials_in_urls():
    items = parse_quizzes(_load("course_examList_40286.html"), course_id="40286", now=NOW)
    items.append(parse_quizzes(_list_html("10-01 00:00", "5"), course_id="1", now=NOW)[0])
    items.append(parse_quiz_detail(_load("course_exam_13556.html"), "13556", now=NOW))
    assert all("ajaxAuth" not in str(q.url) and "SECRET" not in str(q.url) for q in items)


def test_empty_base_url_falls_back_to_default():
    item = parse_quizzes(_list_html("10-01 00:00", "5"), course_id="1", base_url="", now=NOW)[0]
    assert str(item.url) == f"{BASE}/course/exam/9"
    quiz = parse_quiz_detail(_detail_html(), "9", base_url="")
    assert str(quiz.url) == f"{BASE}/course/exam/9"


def test_custom_base_url():
    item = parse_quizzes(_list_html("-", "5"), course_id="1", base_url="https://example.test")[0]
    assert str(item.url) == "https://example.test/course/exam/9"


def test_list_absolute_link_and_non_quiz_link():
    html = _list_html("-", "5").replace('href="/course/exam/9', f'href="{BASE}/course/exam/9')
    assert parse_quizzes(html, course_id="1")[0].id == "9"
    report = _list_html("-", "5").replace("/course/exam/9?ajaxAuth=SECRET", "/course/exam/9/report")
    assert parse_quizzes(report, course_id="1") == []


def test_list_title_falls_back_to_link_title():
    html = _list_html("-", "5").replace('<span class="text">Q</span>', "")
    html = html.replace('title="Q"', 'title="  期中   考  "')
    assert parse_quizzes(html, course_id="1")[0].title == "期中 考"


def test_year_less_due_near_new_year_takes_next_year():
    new_year_eve = datetime(2026, 12, 30, 10, 0, tzinfo=TAIPEI)
    item = parse_quizzes(_list_html("01-05 23:59", "5"), course_id="1", now=new_year_eve)[0]
    assert item.due_at == datetime(2027, 1, 5, 23, 59, tzinfo=TAIPEI)


@pytest.mark.parametrize(
    "name", ["course_homeworkList_40286.html", "course_homework_72152.html", "dashboard.html"]
)
def test_other_real_pages_are_rejected(name):
    with pytest.raises(ValueError, match="Not a quiz"):
        parse_quizzes(_load(name), course_id="40286")
    with pytest.raises(ValueError, match="Not a quiz"):
        parse_quiz_detail(_load(name), "1")

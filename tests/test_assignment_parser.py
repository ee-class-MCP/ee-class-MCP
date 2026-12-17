from datetime import datetime
from pathlib import Path

import pytest

from eeclass_mcp.models.assignment import AssignmentStatus
from eeclass_mcp.parsers import parse_assignment_detail, parse_assignments
from eeclass_mcp.parsers._time import TAIPEI

BASE = "https://ncueeclass.ncu.edu.tw"
NOW = datetime(2026, 12, 3, 10, 0, tzinfo=TAIPEI)


def _load(name: str) -> str:
    return (Path(__file__).parent / "fixtures" / name).read_text(encoding="utf-8")


def _list_html(score: str, check: bool = True) -> str:
    icon = '<span class="fa-check"></span>' if check else ""
    return f"""<table id="homeworkListTable"><thead><tr>
<th>項次</th><th>名稱</th><th></th><th>分組作業</th><th>開放繳交</th><th>期限</th><th>繳交</th>
<th>分數</th><th>評語</th></tr></thead><tbody><tr><td>1</td>
<td><a href="/course/homework/9" title="HW"><span class="text">HW</span></a></td>
<td></td><td></td><td>10-01 00:00</td><td>10-02 00:00</td><td>{icon}</td><td>{score}</td><td></td>
</tr></tbody></table>"""


def test_assignment_list_rows():
    items = parse_assignments(_load("course_homeworkList_40286.html"), course_id="40286", now=NOW)
    assert [a.id for a in items] == ["73772", "75166", "75167"]
    first = items[0]
    assert first.course_id == "40286"
    assert first.title == "BA1 code上傳區"
    assert str(first.url) == f"{BASE}/course/homework/73772"
    assert first.due_at == datetime(2026, 10, 15, 13, 0, tzinfo=TAIPEI)
    assert first.due_at.utcoffset().total_seconds() == 8 * 3600
    assert first.status == AssignmentStatus.SUBMITTED
    assert first.score is None
    assert items[2].due_at == datetime(2026, 12, 31, 23, 59, tzinfo=TAIPEI)
    for item in items[1:]:
        assert item.status == AssignmentStatus.NOT_SUBMITTED
        assert item.score is None


def test_assignment_list_empty():
    assert parse_assignments(_load("course_homeworkList_42511.html"), course_id="42511") == []


def test_assignment_list_graded_numeric_score():
    (item,) = parse_assignments(_list_html("95"), course_id="1", now=NOW)
    assert item.status == AssignmentStatus.GRADED
    assert item.score == 95.0
    assert isinstance(item.score, float)


def test_assignment_list_not_submitted_inline():
    (item,) = parse_assignments(_list_html("-", check=False), course_id="1", now=NOW)
    assert item.status == AssignmentStatus.NOT_SUBMITTED
    assert item.score is None


@pytest.mark.parametrize(
    ("name", "hw_id", "course_id", "title", "allow_late", "due", "weight", "count"),
    [
        (
            "course_homework_72152.html",
            "72152",
            "40285",
            "Exercise 1",
            True,
            datetime(2026, 10, 2, 12, 0, tzinfo=TAIPEI),
            0.05,
            34,
        ),
        (
            "course_homework_75575.html",
            "75575",
            "40304",
            "First Presentation – Slide Upload",
            False,
            datetime(2026, 12, 3, 23, 59, 59, tzinfo=TAIPEI),
            0.2,
            16,
        ),
    ],
)
def test_assignment_detail(name, hw_id, course_id, title, allow_late, due, weight, count):
    a = parse_assignment_detail(_load(name), hw_id)
    assert a.id == hw_id
    assert a.course_id == course_id
    assert a.title == title
    assert str(a.url) == f"{BASE}/course/homework/{hw_id}"
    assert a.due_at == due
    assert a.allow_late is allow_late
    assert a.weight == pytest.approx(weight)
    assert a.submitted_count == count
    assert a.content
    assert a.content.startswith("**測試作業說明 1**")
    assert "\n" in a.content
    assert a.status == AssignmentStatus.SUBMITTED
    assert a.score is None
    assert a.attachments == []


_DETAIL_HEAD = """<a href="/course/homeworkList/5">作業</a>
<div class="app-course_homework-show">
<div class="fs-page-header"><div class="title">T</div></div>
<div class="fs-filelist">"""


def test_assignment_detail_attachments():
    html = (
        _DETAIL_HEAD
        + """<a href="/filedownload/2793904"><span class="text">7.pdf
<span class="fs-hint">(1.5 MB)</span></span></a></div></div>"""
    )
    a = parse_assignment_detail(html, "1")
    (att,) = a.attachments
    assert att.id == "2793904"
    assert att.filename == "7.pdf"
    assert str(att.download_url) == f"{BASE}/filedownload/2793904"
    assert att.file_size == "1.5 MB"
    assert a.content is None
    assert a.due_at is None
    assert a.allow_late is None


def test_assignment_detail_attachment_without_size():
    html = (
        _DETAIL_HEAD
        + """<a href="/filedownload/5"><span class="text">a.pdf</span></a>
</div></div>"""
    )
    (att,) = parse_assignment_detail(html, "1").attachments
    assert att.id == "5"
    assert att.filename == "a.pdf"
    assert att.file_size is None


def test_assignment_list_empty_base_url_uses_default():
    (item,) = parse_assignments(_list_html("-"), course_id="1", base_url="", now=NOW)
    assert str(item.url).startswith("https://ncueeclass.ncu.edu.tw/")


def test_assignment_detail_empty_base_url_uses_default():
    html = (
        _DETAIL_HEAD
        + """<a href="/filedownload/5"><span class="text">a.pdf</span></a>
</div></div>"""
    )
    a = parse_assignment_detail(html, "1", base_url="")
    assert str(a.url).startswith("https://ncueeclass.ncu.edu.tw/")
    assert str(a.attachments[0].download_url).startswith("https://ncueeclass.ncu.edu.tw/")


def test_assignment_list_title_fallback_normalizes_whitespace():
    html = _list_html("-").replace(
        '<a href="/course/homework/9" title="HW"><span class="text">HW</span></a>',
        '<a href="/course/homework/9" title="  My \n   HW  "></a>',
    )
    (item,) = parse_assignments(html, course_id="1", now=NOW)
    assert item.title == "My HW"


def test_assignment_detail_missing_root():
    with pytest.raises(ValueError):
        parse_assignment_detail("<html><body></body></html>", "1")


def test_assignment_detail_missing_course_link():
    html = """<div class="app-course_homework-show">
<div class="fs-page-header"><div class="title">T</div></div></div>"""
    with pytest.raises(ValueError, match="Course id"):
        parse_assignment_detail(html, "1")


def test_assignment_list_non_numeric_score_is_graded():
    (item,) = parse_assignments(_list_html("A"), course_id="1", now=NOW)
    assert item.status == AssignmentStatus.GRADED
    assert item.score is None


def test_assignment_list_fraction_score_is_graded():
    (item,) = parse_assignments(_list_html("85 / 100"), course_id="1", now=NOW)
    assert item.status == AssignmentStatus.GRADED
    assert item.score is None


@pytest.mark.parametrize("due", ["-", "尚未開放", ""])
def test_assignment_list_odd_due_cell_keeps_row(due, caplog):
    html = _list_html("-").replace("<td>10-02 00:00</td>", f"<td>{due}</td>")
    (item,) = parse_assignments(html, course_id="1", now=NOW)
    assert item.id == "9"
    assert item.due_at is None
    if due == "尚未開放":
        assert "尚未開放" in caplog.text


def test_assignment_detail_missing_title():
    html = """<a href="/course/homeworkList/5">作業</a>
<div class="app-course_homework-show"><div class="fs-page-header"></div></div>"""
    with pytest.raises(ValueError, match="title"):
        parse_assignment_detail(html, "1")


def test_assignment_list_inline_space_between_elements_kept():
    html = _list_html("-").replace("<td>10-02 00:00</td>", "<td>2026-10-02 <span>12:00</span></td>")
    (item,) = parse_assignments(html, course_id="1", now=NOW)
    assert item.due_at == datetime(2026, 10, 2, 12, 0, tzinfo=TAIPEI)


def test_assignment_list_title_words_not_glued():
    html = _list_html("-").replace(
        '<span class="text">HW</span>', '<span class="text">Final <b>Project</b> Report</span>'
    )
    (item,) = parse_assignments(html, course_id="1", now=NOW)
    assert item.title == "Final Project Report"


def _list_html_no_score_column(comment: str) -> str:
    return f"""<table id="homeworkListTable"><thead><tr>
<th>項次</th><th>名稱</th><th></th><th>分組作業</th><th>開放繳交</th><th>期限</th><th>繳交</th>
<th>評語</th></tr></thead><tbody><tr><td>1</td>
<td><a href="/course/homework/9" title="HW"><span class="text">HW</span></a></td>
<td></td><td></td><td>10-01 00:00</td><td>10-02 00:00</td><td></td><td>{comment}</td>
</tr></tbody></table>"""


def test_assignment_list_header_without_score_column_does_not_fall_back():
    (item,) = parse_assignments(_list_html_no_score_column("寫得很好"), course_id="1", now=NOW)
    assert item.score is None
    assert item.status == AssignmentStatus.NOT_SUBMITTED


def test_assignment_list_header_without_score_column_still_submitted():
    html = _list_html_no_score_column("寫得很好").replace(
        "<td></td><td>寫得很好</td>", '<td><span class="fa-check"></span></td><td>寫得很好</td>'
    )
    (item,) = parse_assignments(html, course_id="1", now=NOW)
    assert item.status == AssignmentStatus.SUBMITTED


def test_assignment_list_without_thead_uses_default_columns():
    html = _list_html("95")
    html = html[: html.index("<thead>")] + html[html.index("</thead>") + len("</thead>") :]
    (item,) = parse_assignments(html, course_id="1", now=NOW)
    assert item.status == AssignmentStatus.GRADED
    assert item.score == 95.0


def _detail_html(content: str = "", extra: str = "", after: str = "") -> str:
    return f"""<a href="/course/homeworkList/5">作業</a>
<div class="app-course_homework-show">
<div class="fs-page-header"><div class="title">T</div></div>
<div class="fs-description"><dl class="dl-horizontal">
<dt>說明</dt><dd>{content}</dd>{extra}</dl></div>{after}</div>"""


def test_assignment_detail_inline_formatting_stays_on_one_line():
    html = _detail_html('請 <b>準時</b> 繳交 <a href="/x">連結</a> <span>謝謝</span>')
    assert parse_assignment_detail(html, "1").content == f"請 **準時** 繳交 [連結]({BASE}/x) 謝謝"


def test_assignment_detail_block_boundaries_break_lines():
    html = _detail_html("<p>第一段 <b>粗體</b></p><div>第二段</div><h3>標題</h3><p>第四段</p>")
    assert parse_assignment_detail(html, "1").content == (
        "第一段 **粗體**\n\n第二段\n\n### 標題\n\n第四段"
    )


def test_assignment_detail_content_markdown_list_and_image():
    html = _detail_html('<ul><li>甲</li><li>乙</li></ul><img src="/p.png" alt="圖">')
    content = parse_assignment_detail(html, "1").content
    assert content is not None
    assert "* 甲" in content
    assert "* 乙" in content
    assert f"![圖]({BASE}/p.png)" in content


def test_assignment_detail_content_strips_ajax_auth_keeps_other_params():
    html = _detail_html('<a href="/x?ajaxAuth=abc&id=1">Template</a>')
    assert parse_assignment_detail(html, "1").content == f"[Template]({BASE}/x?id=1)"


def test_assignment_detail_content_external_link_unchanged():
    html = _detail_html('<a href="https://example.com/a?q=1">外部</a>')
    assert parse_assignment_detail(html, "1").content == "[外部](https://example.com/a?q=1)"


@pytest.mark.parametrize(
    "name",
    [
        "course_homework_71213.html",
        "course_homework_72152.html",
        "course_homework_73959.html",
        "course_homework_75167.html",
        "course_homework_75575.html",
        "course_homework_76598.html",
    ],
)
def test_assignment_detail_fixture_content_has_no_ajax_auth(name):
    a = parse_assignment_detail(_load(name), "1")
    assert "ajaxAuth" not in a.model_dump_json()


def test_assignment_detail_draft_from_notice():
    a = parse_assignment_detail(_load("course_homework_75167.html"), "75167")
    assert a.title == "Final Project 繳交區"
    assert a.status == AssignmentStatus.DRAFTED
    assert a.score is None
    assert a.due_at == datetime(2026, 12, 31, 23, 59, 59, tzinfo=TAIPEI)


def test_assignment_detail_not_submitted():
    a = parse_assignment_detail(_load("course_homework_76598.html"), "76598")
    assert a.status == AssignmentStatus.NOT_SUBMITTED
    assert a.score is None
    assert a.allow_late is False
    assert a.submitted_count == 3


def test_assignment_detail_submitted_without_score_on_page():
    a = parse_assignment_detail(_load("course_homework_73959.html"), "73959")
    assert a.status == AssignmentStatus.SUBMITTED
    # 列表頁顯示已評分，但單一作業頁不顯示分數
    assert a.score is None
    (att,) = a.attachments
    assert att.id == "2719305"
    assert att.filename == "Week 11 作業說明.docx"
    assert att.file_size == "15.5 KB"
    assert str(att.download_url) == f"{BASE}/filedownload/2719305"


def test_assignment_detail_graded_from_fixture():
    a = parse_assignment_detail(_load("course_homework_71213.html"), "71213")
    assert a.id == "71213"
    assert a.course_id == "42325"
    assert a.title == "第五週作業"
    assert a.status == AssignmentStatus.GRADED
    assert a.score == 10.0
    assert isinstance(a.score, float)
    assert a.due_at == datetime(2026, 10, 19, 23, 59, 59, tzinfo=TAIPEI)
    assert a.allow_late is False
    assert a.weight == pytest.approx(0.05769)
    assert a.submitted_count == 66


@pytest.mark.parametrize("name", ["course_homework_72152.html", "course_homework_75575.html"])
def test_assignment_detail_submitted_when_button_says_modify(name):
    assert parse_assignment_detail(_load(name), "1").status == AssignmentStatus.SUBMITTED


def test_assignment_detail_draft_note_in_description_is_not_draft():
    html = _detail_html('<div class="fs-text-notice text-center">(作業編輯中，尚未繳交)</div>')
    assert parse_assignment_detail(html, "1").status == AssignmentStatus.NOT_SUBMITTED


def test_assignment_detail_unrelated_notice_outside_description_is_not_draft():
    html = _detail_html(after='<div class="fs-text-notice text-center">已超過繳交期限</div>')
    assert parse_assignment_detail(html, "1").status == AssignmentStatus.NOT_SUBMITTED


def _detail_html_with_score(score_text: str) -> str:
    report = (
        '<div class="fs-report thin"><div class="inline-block"><div class="report">'
        f'<div class="number">{score_text}</div></div></div></div>'
    )
    return _detail_html(after=report)


def test_assignment_detail_graded_numeric_score():
    a = parse_assignment_detail(_detail_html_with_score("92.5"), "1")
    assert a.status == AssignmentStatus.GRADED
    assert a.score == 92.5


def test_assignment_detail_graded_non_numeric_score():
    a = parse_assignment_detail(_detail_html_with_score("A"), "1")
    assert a.status == AssignmentStatus.GRADED
    assert a.score is None


@pytest.mark.parametrize("score_text", ["-", "尚未批改", ""])
def test_assignment_detail_placeholder_score_does_not_fail_or_mark_graded(score_text):
    a = parse_assignment_detail(_detail_html_with_score(score_text), "1")
    assert a.status == AssignmentStatus.NOT_SUBMITTED
    assert a.score is None


def test_assignment_detail_course_id_falls_back_to_course_link():
    html = _detail_html().replace("/course/homeworkList/5", "/course/7")
    assert parse_assignment_detail(html, "1").course_id == "7"


def test_assignment_detail_malformed_fields_return_none():
    extra = (
        "<dt>成績比重</dt><dd>很多</dd><dt>已繳交</dt><dd>尚無</dd>"
        "<dt>允許遲交</dt><dd>也許</dd><dt>繳交期限</dt><dd>不明</dd>"
    )
    a = parse_assignment_detail(_detail_html("x", extra), "1")
    assert a.weight is None
    assert a.submitted_count is None
    assert a.allow_late is None
    assert a.due_at is None


def test_assignment_list_no_permission_page_raises():
    html = "<html><body><div class='alert'>您沒有權限瀏覽此頁面</div></body></html>"
    with pytest.raises(ValueError, match="Not an assignment list page"):
        parse_assignments(html, course_id="1")

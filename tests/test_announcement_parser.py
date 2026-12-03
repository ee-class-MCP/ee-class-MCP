from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from eeclass_mcp.parsers import parse_announcement_content, parse_announcements

FIXTURES = Path(__file__).parent / "fixtures"
BASE = "https://ncueeclass.ncu.edu.tw"
TAIPEI = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=TAIPEI)


def _list_html(rows: str) -> str:
    return (
        "<div class='module mod_bulletin mod_bulletin-list'>"
        "<table id='bulletinMgrTable'><tbody>" + rows + "</tbody></table></div>"
    )


def _row(ann_id: str, title: str, author: str = "王老師", date: str = "2026-11-20") -> str:
    return (
        f"<tr><td class='col-num'>1</td><td><a href='####' class='fs-bulletin-item' "
        f"data-url='/bulletin/content/?id={ann_id}&pageId=course.1'><span>{title}</span></a></td>"
        f"<td class='col-char2'>1</td><td class='col-name'>{author}</td>"
        f"<td class='col-date'>{date}</td></tr>"
    )


def test_list_fixture_count_and_order():
    html = (FIXTURES / "course_bulletin_40286.html").read_text(encoding="utf-8")
    items = parse_announcements(html, course_id="40286", now=NOW)
    assert len(items) == 19
    assert [i.title for i in items[:3]] == ["測試公告 01", "測試公告 02", "測試公告 03"]
    assert [i.id for i in items[:3]] == ["174798", "174778", "174415"]


def test_list_fixture_full_fields():
    html = (FIXTURES / "course_bulletin_40286.html").read_text(encoding="utf-8")
    items = parse_announcements(html, course_id="40286", now=NOW)
    first, third = items[0], items[2]
    assert first.course_id == "40286"
    assert first.author == "使用者02"
    assert first.published_at == datetime(2026, 11, 20, 23, 59, 59, tzinfo=TAIPEI)
    assert first.published_at.utcoffset() == timedelta(hours=8)
    assert str(first.url).startswith(f"{BASE}/bulletin/content/?id=174798&pageId=course.40286")
    assert third.author == "使用者03"
    assert third.published_at == datetime(2026, 11, 17, 23, 59, 59, tzinfo=TAIPEI)
    assert first.content is None
    assert first.attachments == []


def test_content_fixture():
    html = (FIXTURES / "bulletin_content.html").read_text(encoding="utf-8")
    ann = parse_announcement_content(
        html, announcement_id="173919", course_id="41374", now=NOW, title="測試公告"
    )
    assert ann.id == "173919"
    assert ann.course_id == "41374"
    assert ann.title == "測試公告"
    assert ann.author == "使用者35"
    assert ann.published_at is None  # page only shows a bare "11-12" (no year or time)
    assert ann.content is not None
    assert ann.content.startswith("測試公告內文 1")
    assert ann.content == "測試公告內文 1\n測試公告內文 2\n測試公告內文 3"
    assert str(ann.url).startswith(f"{BASE}/bulletin/content/?id=173919")
    assert ann.attachments == []


def test_content_attachments_inline():
    html = (
        "<div class='app-bulletin-content'><div class='modal-iframe-ext2'>人氣: 1, "
        "公告日期 2026-11-12 08:30, by 王老師</div>"
        "<div class='bulletin-content'><div>hello</div></div>"
        "<div class='fs-filelist'><ul><li><a href='/filedownload/99'>"
        "<span class='text'>a.pdf <span class='fs-hint'>(1.5 MB)</span></span></a></li></ul></div>"
        "</div>"
    )
    ann = parse_announcement_content(html, "5", "7", title="T")
    assert ann.published_at == datetime(2026, 11, 12, 8, 30, tzinfo=TAIPEI)
    assert str(ann.url) == f"{BASE}/bulletin/content/?id=5"
    assert len(ann.attachments) == 1
    att = ann.attachments[0]
    assert (att.id, att.filename, att.file_size) == ("99", "a.pdf", "1.5 MB")
    assert str(att.download_url) == f"{BASE}/filedownload/99"


def test_empty_list_returns_empty():
    html = _list_html("<tr id='noData'><td colspan=5>沒有資料</td></tr>")
    assert parse_announcements(html, course_id="1") == []


def test_non_announcement_page_raises():
    with pytest.raises(ValueError):
        parse_announcements("<html><body><p>hi</p></body></html>", course_id="1")


@pytest.mark.parametrize("cell", ["-", "", "not a date", "2026-13-45"])
def test_bad_date_keeps_row_with_none(cell: str):
    items = parse_announcements(_list_html(_row("10", "T", date=cell)), course_id="1")
    assert len(items) == 1
    assert items[0].id == "10"
    assert items[0].published_at is None


def test_bad_date_logs_warning(caplog: pytest.LogCaptureFixture):
    with caplog.at_level("WARNING"):
        parse_announcements(_list_html(_row("10", "T", date="oops")), course_id="1")
    assert "oops" in caplog.text


def test_content_missing_title_raises():
    html = "<div class='bulletin-content'><div>x</div></div>"
    with pytest.raises(ValueError):
        parse_announcement_content(html, "5", "7")


def test_content_not_announcement_raises():
    with pytest.raises(ValueError):
        parse_announcement_content("<p>x</p>", "5", "7", title="T")

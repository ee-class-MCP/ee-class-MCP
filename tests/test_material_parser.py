import logging
import time
from datetime import datetime
from pathlib import Path

import pytest

from eeclass_mcp.models.material import MaterialSource, MaterialType
from eeclass_mcp.parsers import parse_material_detail, parse_materials
from eeclass_mcp.parsers._time import TAIPEI

BASE = "https://ncueeclass.ncu.edu.tw"
# The fixtures were captured on 2026-11-26 ("4 天前" there means 2026-11-22).
NOW = datetime(2026, 11, 26, 16, 0, tzinfo=TAIPEI)
CREDENTIALS = ("ajaxAuth", "anticsrf", "auth=")


def _load(name: str) -> str:
    return (Path(__file__).parent / "fixtures" / name).read_text(encoding="utf-8")


def _row(icon: str, href: str = "/media/doc/9", date: str = "11-05", extra: str = "") -> str:
    return f"""<tr><td>1</td><td><div class="icon pull-right">{extra}</div>
<a href='{href}'><span class='fs-iconfont {icon}'></span> <span class='text '>T</span></a></td>
<td class='col-name'>x</td><td>0</td><td>0</td><td class='col-date'><div>{date}</div></td></tr>"""


def _list_html(*rows: str) -> str:
    return f"<table id='materialListTable'><tbody>{''.join(rows)}</tbody></table>"


def test_list_count_and_order():
    items = parse_materials(_load("course_material_40286.html"), now=NOW)
    assert len(items) == 56
    assert [i.id for i in items[:3]] == ["257172", "257179", "257177"]
    assert items[-1].id == "245648"
    assert all(i.source == MaterialSource.MATERIAL for i in items)


def test_list_slides_row():
    first = parse_materials(_load("course_material_40286.html"), now=NOW)[0]
    assert first.title == "Ch06 bottom up parsing"
    assert first.type == MaterialType.SLIDES
    assert str(first.url) == f"{BASE}/media/doc/257172"
    assert first.published_at == datetime(2026, 11, 22, tzinfo=TAIPEI)
    assert first.duration is None
    assert first.main_file is None


def test_list_video_row_has_duration_and_file_type():
    item = parse_materials(_load("course_material_40286.html"), now=NOW)[2]
    assert item.id == "257177"
    assert item.title == "chap7-60-end"
    assert item.type == MaterialType.FILE
    assert item.duration == "23:26"


def test_list_month_day_uses_year_of_now():
    items = parse_materials(_load("course_material_40286.html"), now=NOW)
    assert items[-1].published_at == datetime(2026, 9, 13, tzinfo=TAIPEI)


def test_list_types_present():
    items = parse_materials(_load("course_material_40286.html"), now=NOW)
    assert {i.type for i in items} == {MaterialType.SLIDES, MaterialType.FILE}


def test_detail_page():
    item = parse_material_detail(_load("media_doc_257408.html"), "257408", now=NOW)
    assert item.id == "257408"
    assert item.title == "lecture notes 上課筆記"
    assert item.type == MaterialType.PAGE
    assert item.source == MaterialSource.MATERIAL
    assert item.content is None
    assert item.main_file is None
    assert str(item.url) == f"{BASE}/media/doc/257408"
    assert item.published_at == datetime(2026, 11, 23, 13, 53, 1, tzinfo=TAIPEI)
    assert [(a.id, a.filename, str(a.download_url), a.file_size) for a in item.attachments] == [
        ("2793904", "7.pdf", f"{BASE}/filedownload/2793904", "1.5 MB"),
        ("2793905", "8.pdf", f"{BASE}/filedownload/2793905", "1.7 MB"),
        ("2793906", "9.pdf", f"{BASE}/filedownload/2793906", "1.4 MB"),
        ("2793907", "10.pdf", f"{BASE}/filedownload/2793907", "1.6 MB"),
    ]


def test_no_credentials_in_any_output():
    listing = parse_materials(_load("course_material_40286.html"), now=NOW)
    detail = parse_material_detail(_load("media_doc_257408.html"), "257408", now=NOW)
    dumped = "".join(i.model_dump_json() for i in [*listing, detail])
    for needle in CREDENTIALS:
        assert needle not in dumped


def test_credentialed_attachment_link_falls_back_to_material_page():
    html = """<div class='mod_media-docTitle'><h2><div class='title'>T</div></h2></div>
<div class='mod_media-attachList'><ul><li><div class='text'>
<a href='/x/get?ajaxAuth=SECRET'><span class='text'>a.pdf <span class='fs-hint'>(1 KB)</span>
</span></a></div></li></ul></div>"""
    item = parse_material_detail(html, "5")
    assert str(item.attachments[0].download_url) == f"{BASE}/media/doc/5"
    assert "SECRET" not in item.model_dump_json()


def test_empty_list_returns_empty():
    assert parse_materials("<table id='materialListTable'><tbody></tbody></table>") == []


@pytest.mark.parametrize("html", ["<html><body><p>login</p></body></html>", ""])
def test_non_material_list_raises(html):
    with pytest.raises(ValueError):
        parse_materials(html)


def test_non_material_detail_raises():
    with pytest.raises(ValueError):
        parse_material_detail("<html><body>nope</body></html>", "1")


@pytest.mark.parametrize("date", ["-", "", "garbage", "13-45"])
def test_bad_date_keeps_row_with_none(date, caplog):
    with caplog.at_level(logging.WARNING):
        items = parse_materials(_list_html(_row("far fa-file-alt", date=date)), now=NOW)
    assert len(items) == 1
    assert items[0].published_at is None
    assert ("Unparseable" in caplog.text) == (date in ("garbage", "13-45"))


def test_full_date_variants():
    items = parse_materials(
        _list_html(
            _row("far fa-file-alt", date="2026-10-01"),
            _row("far fa-file-alt", href="/media/doc/10", date="2026-10-01 08:30"),
        ),
        now=NOW,
    )
    assert items[0].published_at == datetime(2026, 10, 1, 0, 0, tzinfo=TAIPEI)  # not 23:59:59
    assert items[1].published_at == datetime(2026, 10, 1, 8, 30, tzinfo=TAIPEI)


@pytest.mark.parametrize(
    ("icon", "expected"),
    [
        ("far fa-file-alt", MaterialType.PAGE),
        ("fab fa-youtube", MaterialType.VIDEO),  # 推測
        ("far fa-file-pdf", MaterialType.FILE),  # 推測
        ("far fa-file-powerpoint", MaterialType.SLIDES),
    ],
)
def test_types_by_icon(icon, expected):
    assert parse_materials(_list_html(_row(icon)), now=NOW)[0].type == expected


def test_detail_content_and_file_type():
    html = """<div class='mod_media-docTitle'><h2><div class='title'> Intro </div></h2>
<div class='ext2 fs-hint'>1 觀看數, 更新時間 2026-10-05 09:00, by x</div></div>
<div class='mod_mediaDoc-show'><div class='fs-block-body'><p>Line 1</p><p>Line 2</p></div></div>
<ol><li class='xtree-node' data-id='7'><span class='font-icon far fa-file-pdf'></span></li></ol>
<div class='mod_media-attachList'><ul><li><div class='text'><a href='/filedownload/3'>
<span class='text'>m.pdf <span class='fs-hint'>(2 MB)</span></span></a></div></li></ul></div>"""
    item = parse_material_detail(html, "7", now=NOW)
    assert item.title == "Intro"
    assert item.content == "Line 1\n\nLine 2"
    assert item.type == MaterialType.FILE
    assert item.published_at == datetime(2026, 10, 5, 9, 0, tzinfo=TAIPEI)
    assert item.main_file is None
    assert item.attachments[0].filename == "m.pdf"


@pytest.mark.parametrize(
    ("now", "date", "expected"),
    [
        # Early January: "12-28" is last December, not a future date.
        (datetime(2027, 1, 2, 9, 0, tzinfo=TAIPEI), "12-28", datetime(2026, 12, 28, tzinfo=TAIPEI)),
        # Late December: "01-05" is the coming January (closest year, same rule as _time).
        (datetime(2026, 12, 30, 9, 0, tzinfo=TAIPEI), "01-05", datetime(2027, 1, 5, tzinfo=TAIPEI)),
        # 02-29 only exists in the leap year among the candidates.
        (
            datetime(2027, 12, 31, 9, 0, tzinfo=TAIPEI),
            "02-29",
            datetime(2028, 2, 29, tzinfo=TAIPEI),
        ),
    ],
)
def test_month_day_takes_year_closest_to_now(now, date, expected):
    items = parse_materials(_list_html(_row("far fa-file-alt", date=date)), now=now)
    assert items[0].published_at == expected


@pytest.mark.parametrize(
    ("date", "expected"),
    [
        ("2 小時前", datetime(2026, 11, 26, 14, 0, tzinfo=TAIPEI)),
        ("30 分鐘前", datetime(2026, 11, 26, 15, 30, tzinfo=TAIPEI)),
        ("4 天前", datetime(2026, 11, 22, tzinfo=TAIPEI)),
    ],
)
def test_relative_dates(date, expected):
    items = parse_materials(_list_html(_row("far fa-file-alt", date=date)), now=NOW)
    assert items[0].published_at == expected


@pytest.fixture
def utc_local_time(monkeypatch: pytest.MonkeyPatch):
    """Run with the process in UTC, like CI, so naive datetimes are not read as UTC+8."""
    if not hasattr(time, "tzset"):
        pytest.skip("time.tzset() is POSIX-only")
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.usefixtures("utc_local_time")
@pytest.mark.parametrize("date", ["2 小時前", "30 分鐘前", "01-01"])
def test_naive_now_is_taipei_time(date):
    html = _list_html(_row("far fa-file-alt", date=date))
    naive = datetime(2026, 7, 2, 8, 0)
    aware = naive.replace(tzinfo=TAIPEI)
    assert parse_materials(html, now=naive)[0].published_at == (
        parse_materials(html, now=aware)[0].published_at
    )


def test_inline_tags_in_title_keep_their_space():
    row = _row("far fa-file-alt").replace(
        "<span class='text '>T</span>", "<span class='text '><b>Week 1</b> <i>Intro</i></span>"
    )
    assert parse_materials(_list_html(row), now=NOW)[0].title == "Week 1 Intro"


def test_detail_content_is_markdown_without_credentials():
    html = (
        "<div class='mod_media-docTitle'><h2><span class='title'>T</span></h2></div>"
        "<div class='mod_mediaDoc-show'><div class='fs-block-body'>"
        "<p>請看 <b>第一章</b> 的"
        "<a href='/media/doc/1?auth=SECRET&amp;anticsrf=SECRET'>講義</a></p><p>第二段</p>"
        "</div></div>"
    )
    item = parse_material_detail(html, "9")
    assert item.content == (
        "請看 **第一章** 的[講義](https://ncueeclass.ncu.edu.tw/media/doc/1)\n\n第二段"
    )


@pytest.mark.parametrize(
    "href",
    [
        "/x/get?a=1;auth=SECRET",
        "/x/get#auth=SECRET",
        "/x/get?u=%2Fx%3Fauth%3DSECRET",
        "  JAVASCRIPT:void(0)",
        "http://[bad",
    ],
)
def test_unsafe_attachment_href_falls_back_to_material_page(href: str):
    html = f"""<div class='mod_media-docTitle'><h2><div class='title'>T</div></h2></div>
<div class='mod_media-attachList'><ul><li><div class='text'>
<a href='{href}'>a.pdf <span class='fs-hint'>()</span></a></div></li></ul></div>"""
    item = parse_material_detail(html, "5", base_url="")
    assert str(item.attachments[0].download_url) == f"{BASE}/media/doc/5"
    assert item.attachments[0].file_size is None
    assert "SECRET" not in item.model_dump_json()


def test_empty_base_url_falls_back_to_default():
    items = parse_materials(_list_html(_row("far fa-file-alt")), base_url="", now=NOW)
    assert str(items[0].url) == f"{BASE}/media/doc/9"


def test_detail_completed_checkmark_does_not_hide_slides_icon():
    html = """<div class='mod_media-docTitle'><h2><div class='title'>Slides</div></h2></div>
<ol><li class='xtree-node' data-id='7'>
  <span class='font-icon fs-text-success item-pass fa fa-check-circle'></span>
  <div class='xtree-node-label'>
    <span class='icon'><span class='font-icon far fa-file-powerpoint'></span></span>
  </div>
</li></ol>"""
    item = parse_material_detail(html, "7")
    assert item.type == MaterialType.SLIDES


def test_detail_material_id_with_quotes_does_not_fail_selector():
    html = "<div class='mod_media-docTitle'><h2><div class='title'>T</div></h2></div>"
    item = parse_material_detail(html, "7'x")
    assert item.type == MaterialType.PAGE

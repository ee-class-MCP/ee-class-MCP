import logging
from datetime import datetime
from pathlib import Path

import pytest

from eeclass_mcp.models.discussion import DiscussionType
from eeclass_mcp.parsers import parse_discussion_thread, parse_discussions
from eeclass_mcp.parsers._time import TAIPEI

BASE = "https://ncueeclass.ncu.edu.tw"
NOW = datetime(2026, 12, 3, 10, 0, tzinfo=TAIPEI)


def _load(name: str) -> str:
    return (Path(__file__).parent / "fixtures" / name).read_text(encoding="utf-8")


def _row(
    href: str = "/course/courseDiscuss/9",
    *,
    attrs: str = "",
    cell: str = "09-01<span class='lastPosterName'>, 使用者01</span>",
    cell_title: str = "2026-09-01 08:30:00 by 使用者01",
    count: str = "3",
    title: str = "測試討論 9",
) -> str:
    return (
        f"<div data-id='9' {attrs} class='forum-tr'>"
        f"<div class='forum-td col-id'><a href='{href}'><span class='text'>9</span></a></div>"
        f"<div title='{cell_title}' class='forum-td col-lastPostTime'>{cell}</div>"
        f"<div class='forum-td col-char5'>{count}</div>"
        f"<div class='forum-td col-title'><a href='#'><span class='text'>{title}</span></a></div>"
        "</div>"
    )


def _board(rows: str, head: str = "", body_class: str = "body-layout-discuss") -> str:
    return (
        f"<html><head>{head}</head><body class='{body_class}'>"
        f"<div class='forum-table'><div class='forum-tbody'>{rows}</div></div></body></html>"
    )


def _post(
    sn: int,
    *,
    author: str = "使用者01",
    date: str = "2026-09-01 08:30:00",
    likes: str = "0",
    msg: str = "<div>內文</div>",
    extra: str = "",
) -> str:
    shown = date[5:10] if date[:4].isdigit() else date
    return (
        f'<div class="post" data-sn="{sn}"><div class="header"><div class="poster-name">{author}'
        f'</div><span class="date" title="{date}">{shown}</span></div>'
        f'<div class="body"><div class="msg">{msg}</div>{extra}'
        f'<span class="cmtLikes">{likes}</span></div></div>'
    )


def _thread(
    posts: str,
    *,
    title: str = "測試討論 1",
    crumbs: str = '<a href="/course/40286">課</a><a href="/course/discuss/40286">討論區</a>',
) -> str:
    return (
        f'<ol class="breadcrumb"><li>{crumbs}</li></ol>'
        f'<div class="fs-page-header"><h2><div class="title">{title}</div></h2></div>'
        f'<div id="discuss-thread">{posts}</div>'
    )


def _all_urls(discussions) -> list[str]:
    urls = []
    for d in discussions:
        urls.append(str(d.url))
        for p in d.posts:
            urls.extend(str(a.download_url) for a in p.attachments)
    return urls


# ---- board list (fixtures) ----


def test_list_rows_in_page_order():
    items = parse_discussions(_load("course_discuss_40286.html"), course_id="40286", now=NOW)
    assert [d.id for d in items] == [
        "286539",
        "284358",
        "280989",
        "280630",
        "278816",
        "277321",
        "275595",
    ]
    assert [d.type for d in items] == [DiscussionType.GENERAL] * 6 + [DiscussionType.MATERIAL]
    assert all(d.course_id == "40286" and d.posts == [] for d in items)


def test_list_general_discussion_fields():
    first = parse_discussions(_load("course_discuss_40286.html"), "40286", now=NOW)[0]
    assert first.title == "測試討論 1"
    assert first.reply_count == 2
    assert first.last_post_at == datetime(2026, 11, 11, 9, 30, 40, tzinfo=TAIPEI)
    assert first.last_poster == "使用者01"
    assert str(first.url) == f"{BASE}/course/courseDiscuss/286539"
    assert first.material_id is None


def test_list_material_comment_fields():
    material = parse_discussions(_load("course_discuss_40286.html"), "40286", now=NOW)[-1]
    assert material.type is DiscussionType.MATERIAL
    assert material.id == "275595"
    assert material.material_id == "245648"
    assert material.title is None
    assert material.reply_count == 2
    assert material.last_post_at == datetime(2026, 9, 13, 20, 17, 51, tzinfo=TAIPEI)
    assert material.last_poster == "使用者04"
    assert str(material.url) == f"{BASE}/media/doc/245648#cmt275595"


def test_list_homework_tab_is_empty():
    html = _load("course_discuss_40286_type_homework.html")
    assert parse_discussions(html, "40286", now=NOW) == []


# ---- board list (inline) ----


def test_list_homework_tab_type_from_canonical_and_body_class():
    row = _row()
    canonical = "<link rel='canonical' href='https://x/course/discuss/1?type=homework'>"
    (item,) = parse_discussions(_board(row, head=canonical), "1", now=NOW)
    assert item.type is DiscussionType.HOMEWORK
    (item,) = parse_discussions(_board(row, body_class="body-layout-homeworkDiscuss"), "1")
    assert item.type is DiscussionType.HOMEWORK


def test_list_team_tab_type():
    canonical = "<link rel='canonical' href='https://x/course/discuss/1?type=team'>"
    (item,) = parse_discussions(_board(_row(), head=canonical), "1", now=NOW)
    assert item.type is DiscussionType.TEAM
    (item,) = parse_discussions(_board(_row(), body_class="body-layout-teamDiscuss"), "1")
    assert item.type is DiscussionType.TEAM


def test_list_unknown_row_link_is_skipped_on_general_tab():
    assert parse_discussions(_board(_row(href="/somewhere/else")), "1") == []


def test_list_unknown_row_link_uses_data_id_on_other_tabs():
    html = _board(_row(href="/course/homework/5"), body_class="body-layout-homeworkDiscuss")
    (item,) = parse_discussions(html, "1", now=NOW)
    assert (item.id, item.type) == ("9", DiscussionType.HOMEWORK)


def test_list_last_post_time_prefers_machine_readable_values():
    # A relative cell text ("2 天前") must not matter when a full timestamp exists.
    relative = _row(cell="2 天前<span class='lastPosterName'>, 使用者02</span>")
    (item,) = parse_discussions(_board(relative), "1", now=NOW)
    assert item.last_post_at == datetime(2026, 9, 1, 8, 30, tzinfo=TAIPEI)
    assert item.last_poster == "使用者02"
    stamped = _row(attrs="data-lastPostTime='2026-10-01 12:00:01'")
    (item,) = parse_discussions(_board(stamped), "1", now=NOW)
    assert item.last_post_at == datetime(2026, 10, 1, 12, 0, 1, tzinfo=TAIPEI)


def test_list_last_post_time_falls_back_to_month_day_text():
    row = _row(cell="11-11<span class='lastPosterName'>, 使用者01</span>", cell_title="")
    (item,) = parse_discussions(_board(row), "1", now=NOW)
    # Year comes from `now`; a date without a time is completed to 00:00:00.
    assert item.last_post_at == datetime(2026, 11, 11, 0, 0, tzinfo=TAIPEI)


def test_list_last_poster_from_title_when_name_span_missing():
    (item,) = parse_discussions(_board(_row(cell="09-01")), "1", now=NOW)
    assert item.last_poster == "使用者01"


@pytest.mark.parametrize("text", ["", "-"])
def test_list_blank_date_is_none_without_warning(text, caplog):
    row = _row(cell=text, cell_title="")
    with caplog.at_level(logging.WARNING):
        (item,) = parse_discussions(_board(row), "1", now=NOW)
    assert item.last_post_at is None
    assert caplog.records == []


def test_list_unparseable_date_is_none_with_warning(caplog):
    row = _row(cell="昨天", cell_title="")
    with caplog.at_level(logging.WARNING):
        (item,) = parse_discussions(_board(row), "1", now=NOW)
    assert item.last_post_at is None
    assert any("昨天" in r.getMessage() for r in caplog.records)


def test_list_rejects_non_discussion_page():
    with pytest.raises(ValueError):
        parse_discussions("<html><body><p>login</p></body></html>", "1")


def test_list_url_has_no_credentials():
    row = _row(href="/course/courseDiscuss/9?ajaxAuth=abc123&x=1")
    (item,) = parse_discussions(_board(row), "1", now=NOW)
    assert str(item.url) == f"{BASE}/course/courseDiscuss/9?x=1"


# ---- thread (fixture) ----


def test_thread_fixture_posts():
    d = parse_discussion_thread(_load("course_courseDiscuss_286539.html"), "286539", now=NOW)
    assert (d.id, d.course_id, d.type) == ("286539", "40286", DiscussionType.GENERAL)
    assert d.title == "測試討論 1"
    assert str(d.url) == f"{BASE}/course/courseDiscuss/286539"
    assert d.material_id is None
    assert [p.floor for p in d.posts] == [0, 1, 2]
    assert [p.author for p in d.posts] == ["使用者01", "使用者05", "使用者01"]
    assert [p.posted_at for p in d.posts] == [
        datetime(2026, 11, 9, 9, 48, 47, tzinfo=TAIPEI),
        datetime(2026, 11, 9, 14, 42, 20, tzinfo=TAIPEI),
        datetime(2026, 11, 11, 9, 30, 40, tzinfo=TAIPEI),
    ]
    assert [p.likes for p in d.posts] == [0, 0, 0]
    assert all(p.title is None for p in d.posts)


def test_thread_fixture_summary_fields():
    d = parse_discussion_thread(_load("course_courseDiscuss_286539.html"), "286539", now=NOW)
    assert d.reply_count == 2
    assert d.last_post_at == datetime(2026, 11, 11, 9, 30, 40, tzinfo=TAIPEI)
    assert d.last_poster == "使用者01"


def test_thread_fixture_content_is_markdown():
    d = parse_discussion_thread(_load("course_courseDiscuss_286539.html"), "286539", now=NOW)
    assert d.posts[0].content == "測試討論內文 1\n\n測試討論內文 2\n\n測試討論內文 3"
    # Inline spans join without a break; <br> becomes a Markdown hard line break.
    assert d.posts[1].content == "測試討論內文 4  \n測試討論內文 5  \n測試討論內文 6"
    assert d.posts[2].content == "測試討論內文 7"


def test_thread_fixture_attachment():
    d = parse_discussion_thread(_load("course_courseDiscuss_286539.html"), "286539", now=NOW)
    (att,) = d.posts[0].attachments
    assert att.filename == "測試附件 1.pdf"
    assert att.id == "2809051"
    assert att.file_size == "83.1 KB"
    assert str(att.download_url) == f"{BASE}/filedownload/2809051"
    assert d.posts[1].attachments == []


# ---- thread (inline) ----


def test_thread_likes_and_attachment_without_credentials():
    attach = (
        '<div class="fs-filelist"><ul><li><div class="text">'
        '<a href="/filedownload/77?ajaxAuth=secret"><span class="text">測試附件 2.pdf'
        '<span class="fs-hint">(1 MB)</span></span></a></div></li></ul></div>'
    )
    html = _thread(_post(0, likes="3", extra=attach) + _post(1, author="使用者02"))
    d = parse_discussion_thread(html, "9", now=NOW)
    assert d.posts[0].likes == 3
    assert str(d.posts[0].attachments[0].download_url) == f"{BASE}/filedownload/77"
    assert d.posts[0].attachments[0].filename == "測試附件 2.pdf"
    assert d.reply_count == 1
    assert d.last_poster == "使用者02"
    assert all("ajaxAuth" not in u for u in _all_urls([d]))


def test_thread_original_post_time_uses_first_date_of_title():
    date = "發表時間: 2026-09-01 08:30:00, 最後回應: 2026-09-05 10:00:00"
    html = _thread(_post(0, date=date))
    d = parse_discussion_thread(html, "9", now=NOW)
    assert d.posts[0].posted_at == datetime(2026, 9, 1, 8, 30, tzinfo=TAIPEI)


def test_thread_date_only_is_midnight_and_blank_is_none(caplog):
    html = _thread(_post(0, date="2026-09-01") + _post(1, date="-"))
    with caplog.at_level(logging.WARNING):
        d = parse_discussion_thread(html, "9", now=NOW)
    assert d.posts[0].posted_at == datetime(2026, 9, 1, 0, 0, tzinfo=TAIPEI)
    assert d.posts[1].posted_at is None
    assert d.last_post_at is None
    assert caplog.records == []


def test_thread_unparseable_date_is_none_with_warning(caplog):
    html = _thread(_post(0, date="昨天"))
    with caplog.at_level(logging.WARNING):
        d = parse_discussion_thread(html, "9", now=NOW)
    assert d.posts[0].posted_at is None
    assert any("昨天" in r.getMessage() for r in caplog.records)


def test_thread_without_replies():
    d = parse_discussion_thread(_thread(_post(0)), "9", now=NOW)
    assert d.reply_count == 0
    assert len(d.posts) == 1


def test_thread_type_from_discussion_board_link():
    crumbs = '<a href="/course/40286">課</a><a href="/course/discuss/40286?type=team">討論區</a>'
    d = parse_discussion_thread(_thread(_post(0), crumbs=crumbs), "9", now=NOW)
    assert d.type is DiscussionType.TEAM


def test_thread_missing_course_link_raises():
    with pytest.raises(ValueError, match="course"):
        parse_discussion_thread(_thread(_post(0), crumbs="<a href='/x'>x</a>"), "9")


def test_thread_missing_title_raises():
    with pytest.raises(ValueError, match="title"):
        parse_discussion_thread(_thread(_post(0), title=""), "9")


def test_thread_without_posts_raises():
    with pytest.raises(ValueError):
        parse_discussion_thread(_thread(""), "9")


def test_list_month_day_near_new_year_takes_last_year():
    row = _row(cell="12-31<span class='lastPosterName'>, 使用者01</span>", cell_title="")
    (item,) = parse_discussions(_board(row), "1", now=datetime(2027, 1, 2, 9, 0, tzinfo=TAIPEI))
    assert item.last_post_at == datetime(2026, 12, 31, 0, 0, tzinfo=TAIPEI)


def test_thread_content_keeps_links_without_credentials():
    msg = '<p>看<a href="/media/doc/5?ajaxAuth=abc">這份教材</a></p><p><b>重點</b></p>'
    d = parse_discussion_thread(_thread(_post(0, msg=msg)), "9", now=NOW)
    assert d.posts[0].content == f"看[這份教材]({BASE}/media/doc/5)\n\n**重點**"


def test_thread_empty_message_is_none():
    d = parse_discussion_thread(_thread(_post(0, msg="<div> </div>")), "9", now=NOW)
    assert d.posts[0].content is None


def test_empty_base_url_falls_back_to_default():
    (item,) = parse_discussions(_board(_row()), "1", base_url="", now=NOW)
    assert str(item.url) == f"{BASE}/course/courseDiscuss/9"
    attach = (
        '<div class="fs-filelist"><a href="/filedownload/77"><span class="text">a.pdf</span></a>'
        "</div>"
    )
    d = parse_discussion_thread(_thread(_post(0, extra=attach)), "9", base_url="", now=NOW)
    assert str(d.url) == f"{BASE}/course/courseDiscuss/9"
    assert str(d.posts[0].attachments[0].download_url) == f"{BASE}/filedownload/77"


@pytest.mark.parametrize(
    "name", ["dashboard.html", "course_homework_72152.html", "course_40286.html"]
)
def test_other_real_pages_are_rejected(name):
    with pytest.raises(ValueError, match="discussion board"):
        parse_discussions(_load(name), "40286")
    with pytest.raises(ValueError, match="discussion thread"):
        parse_discussion_thread(_load(name), "1")


def test_board_page_is_not_a_thread():
    with pytest.raises(ValueError, match="discussion thread"):
        parse_discussion_thread(_load("course_discuss_40286.html"), "1")


def test_list_comment_and_blank_nodes_before_last_post_time():
    row = _row(
        attrs="",
        cell="<!-- comment -->\n  09-01<span class='lastPosterName'>, 使用者01</span>",
        cell_title="",
    )
    (item,) = parse_discussions(_board(row), "1", now=NOW)
    assert item.last_post_at == datetime(2026, 9, 1, 0, 0, tzinfo=TAIPEI)


def test_list_material_link_with_query_before_fragment():
    row = _row(href="/media/doc/55?x=1#cmt88")
    (item,) = parse_discussions(_board(row), "1", now=NOW)
    assert item.type is DiscussionType.MATERIAL
    assert item.material_id == "55"
    assert item.id == "88"


def test_list_homework_non_http_href_is_skipped():
    row = _row(href="javascript:void(0)")
    assert parse_discussions(_board(row, body_class="body-layout-homeworkDiscuss"), "1") == []


def test_thread_attachment_query_slash_and_empty_size():
    attach = (
        '<div class="fs-filelist"><ul><li><div class="text">'
        '<a href="/filedownload/77?next=/course/1"><span class="text">a.pdf'
        '<span class="fs-hint">()</span></span></a></div></li></ul></div>'
    )
    d = parse_discussion_thread(_thread(_post(0, extra=attach)), "9", now=NOW)
    att = d.posts[0].attachments[0]
    assert att.id == "77"
    assert att.file_size is None

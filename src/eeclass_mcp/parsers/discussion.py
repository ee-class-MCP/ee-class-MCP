"""HTML parsers for NCU ee-class discussion pages (board list and single thread)."""

import logging
import re
from datetime import datetime
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup, Tag

from eeclass_mcp.models.attachment import Attachment
from eeclass_mcp.models.discussion import Discussion, DiscussionType, Post

from ._time import TAIPEI, parse_ee_datetime
from .assignment import DEFAULT_BASE_URL

logger = logging.getLogger(__name__)

_THREAD_HREF = re.compile(r"^/course/courseDiscuss/(\d+)")
_MATERIAL_HREF = re.compile(r"^/media/doc/(\d+)#cmt(\d+)")
_COURSE_HREF = re.compile(r"^/course/(\d+)$")
_TYPE_PARAM = re.compile(r"[?&]type=(homework|team)\b")
_BODY_LAYOUT = {"homeworkDiscuss": DiscussionType.HOMEWORK, "teamDiscuss": DiscussionType.TEAM}
_DATE_IN_TEXT = re.compile(r"\d{4}-\d{1,2}-\d{1,2}(?:\s+\d{1,2}:\d{2}(?::\d{2})?)?")
_MONTH_DAY = re.compile(r"^(\d{1,2})-(\d{1,2})$")
_REPLY_COUNT = re.compile(r"回應\s*\((\d+)\)")
_BY_POSTER = re.compile(r"\sby\s+(.+)$")
# Query parameters that are credentials; they must never reach the output.
_SECRET_PARAMS = {"ajaxauth", "auth", "anticsrf"}
_BLOCK_TAGS = {"div", "p", "li", "ul", "ol", "tr", "table", "blockquote", "pre"} | {
    f"h{i}" for i in range(1, 7)
}


def _text(el: Tag | None) -> str | None:
    if el is None:
        return None
    text = el.get_text(strip=True)
    return text or None


def _clean_url(base_url: str, href: str) -> str:
    """Resolve ``href`` to an absolute URL and drop credential query parameters."""
    parts = urlsplit(urljoin(base_url, href))
    query = [(k, v) for k, v in parse_qsl(parts.query) if k.lower() not in _SECRET_PARAMS]
    return urlunsplit(parts._replace(query=urlencode(query)))


def _lenient_datetime(text: str | None, now: datetime | None) -> datetime | None:
    """Parse a post time. Blank or ``-`` is None; an unparseable text is None plus a warning.

    A date without a time means the post time is unknown within the day, so it is completed to
    00:00:00 (deadlines are the ones completed to 23:59:59, which ``parse_ee_datetime`` does).
    """
    value = (text or "").strip()
    if value in {"", "-"}:
        return None
    try:
        if m := _MONTH_DAY.match(value):
            year = (now or datetime.now(TAIPEI)).astimezone(TAIPEI).year
            return datetime(year, int(m.group(1)), int(m.group(2)), tzinfo=TAIPEI)
        if re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", value):
            value += " 00:00:00"
        return parse_ee_datetime(value, now)
    except ValueError:
        logger.warning("Unparseable ee-class date %r; leaving it as None.", text)
        return None


def _attr(el: Tag, name: str) -> str:
    """Attribute lookup that is case-insensitive (``data-lastPostTime`` is lowered by lxml)."""
    value = el.get(name)
    return value if isinstance(value, str) else ""


def _list_tab_type(soup: BeautifulSoup) -> DiscussionType:
    """Tell which tab of the board the page is.

    The board is one URL, ``/course/discuss/{id}``, with an optional ``?type=homework`` or
    ``?type=team``. The server states the tab in two places: the canonical link (verified with
    a real homework page) and the ``<body>`` layout class (``body-layout-homeworkDiscuss`` for
    homework; ``teamDiscuss`` is inferred, there is no real team sample). No hint means general.
    """
    canonical = soup.select_one("link[rel=canonical]")
    if canonical and (m := _TYPE_PARAM.search(_attr(canonical, "href"))):
        return DiscussionType(m.group(1))
    body = soup.body
    if body is not None:
        for cls in body.get("class") or []:
            if cls.startswith("body-layout-") and cls[len("body-layout-") :] in _BODY_LAYOUT:
                return _BODY_LAYOUT[cls[len("body-layout-") :]]
    return DiscussionType.GENERAL


def _last_post_time(row: Tag, now: datetime | None) -> datetime | None:
    # The visible cell can be relative ("2 天前, name"), so prefer the machine-readable values:
    # data-lastPostTime, then the cell's title ("YYYY-MM-DD HH:MM:SS by name"), then the text.
    value = _attr(row, "data-lastposttime")
    cell = row.select_one(".col-lastPostTime")
    if not value and cell is not None:
        m = _DATE_IN_TEXT.search(_attr(cell, "title"))
        value = m.group(0) if m else ""
    if not value and cell is not None:
        value = next((s.strip() for s in cell.find_all(string=True, recursive=False)), "")
        value = value.strip(", ")
    return _lenient_datetime(value, now)


def _last_poster(row: Tag) -> str | None:
    if name := _text(row.select_one(".lastPosterName")):
        return name.lstrip(",").strip() or None
    cell = row.select_one(".col-lastPostTime")
    if cell is not None and (m := _BY_POSTER.search(_attr(cell, "title"))):
        return m.group(1).strip() or None
    return None


def _reply_count(row: Tag) -> int:
    text = _text(row.select_one(".col-char5")) or ""
    if text.isdigit():
        return int(text)
    hint = _text(row.select_one(".fs-hint"))
    if hint and (m := _REPLY_COUNT.search(hint)):
        return int(m.group(1))
    logger.warning("Cannot read the reply count %r; using 0.", text)
    return 0


def _parse_list_row(
    row: Tag,
    course_id: str,
    tab: DiscussionType,
    base_url: str,
    now: datetime | None,
) -> Discussion | None:
    link = row.select_one(".col-id a[href]")
    if link is None:
        return None
    href = str(link["href"])
    title: str | None = None
    material_id: str | None = None
    if m := _THREAD_HREF.match(href):
        discussion_id, dtype = m.group(1), tab
        title = _text(row.select_one(".col-title .text"))
    elif m := _MATERIAL_HREF.match(href):
        # The title cell of a material comment holds a snippet of the comment, not a title,
        # and the model says material comments have no title.
        material_id, discussion_id, dtype = m.group(1), m.group(2), DiscussionType.MATERIAL
    elif tab is not DiscussionType.GENERAL and _attr(row, "data-id"):
        # No real homework/team row exists, so the link shape there is unknown: trust data-id.
        discussion_id, dtype = _attr(row, "data-id"), tab
        title = _text(row.select_one(".col-title .text"))
    else:
        logger.warning("Skipping a discussion row with unknown link %r.", href)
        return None
    return Discussion(
        id=discussion_id,
        course_id=course_id,
        type=dtype,
        title=title,
        reply_count=_reply_count(row),
        last_post_at=_last_post_time(row, now),
        last_poster=_last_poster(row),
        url=_clean_url(base_url, href),
        material_id=material_id,
    )


def parse_discussions(
    html: str,
    course_id: str,
    base_url: str = DEFAULT_BASE_URL,
    now: datetime | None = None,
) -> list[Discussion]:
    """Parse ``/course/discuss/{course_id}`` (and its ``?type=homework|team`` tabs).

    The board is not a ``<table>``: rows are ``div.forum-tr`` inside ``div.forum-table``.
    Posts are returned without ``posts`` (list view only).

    Raises:
        ValueError: if the page is not a discussion board.
    """
    soup = BeautifulSoup(html, "lxml")
    if soup.select_one(".forum-table") is None:
        raise ValueError("Not an ee-class discussion board page: no .forum-table found")
    tab = _list_tab_type(soup)
    discussions: list[Discussion] = []
    for row in soup.select(".forum-table .forum-tbody > .forum-tr"):
        discussion = _parse_list_row(row, course_id, tab, base_url, now)
        if discussion is not None:
            discussions.append(discussion)
    return discussions


def _plain_text(root: Tag) -> str:
    """Flatten rich text to plain text: blocks and ``<br>`` become ``\\n``, inline tags join."""
    parts: list[str] = []

    def walk(node: Tag) -> None:
        for child in node.children:
            if isinstance(child, Tag):
                if child.name == "br":
                    parts.append("\n")
                    continue
                block = child.name in _BLOCK_TAGS
                if block:
                    parts.append("\n")
                walk(child)
                if block:
                    parts.append("\n")
            else:
                parts.append(str(child).replace("\xa0", " "))

    walk(root)
    lines = [line.rstrip() for line in "".join(parts).splitlines()]
    text = "\n".join(lines).strip()
    return re.sub(r"\n{3,}", "\n\n", text)


def _post_time(post: Tag, now: datetime | None) -> datetime | None:
    date = post.select_one(".header .date")
    if date is None:
        return None
    # The original post's title is "發表時間: <t1>, 最後回應: <t2>"; the first date is the post.
    m = _DATE_IN_TEXT.search(_attr(date, "title"))
    return _lenient_datetime(m.group(0) if m else date.get_text(strip=True), now)


def _post_likes(post: Tag) -> int:
    text = _text(post.select_one(".cmtLikes")) or ""
    return int(text) if text.isdigit() else 0


def _post_attachments(post: Tag, base_url: str) -> list[Attachment]:
    attachments: list[Attachment] = []
    for link in post.select('.fs-filelist a[href^="/filedownload/"]'):
        href = str(link["href"])
        label = link.select_one(".text")
        size_el = link.select_one(".fs-hint")
        size = _text(size_el)
        if size_el is not None:
            size_el.extract()  # keep the size out of the filename
        name = _text(label) or _text(link)
        if size:
            size = size.strip("()")
        if name:
            file_id = href.rstrip("/").rsplit("/", 1)[-1].split("?")[0]
            attachments.append(
                Attachment(
                    id=file_id or None,
                    filename=name,
                    download_url=_clean_url(base_url, href),
                    file_size=size,
                )
            )
    return attachments


def _parse_post(post: Tag, floor: int, base_url: str, now: datetime | None) -> Post:
    msg = post.select_one(".body .msg")
    return Post(
        floor=floor,
        author=_text(post.select_one(".poster-name")) or "",
        posted_at=_post_time(post, now),
        likes=_post_likes(post),
        content=_plain_text(msg) if msg is not None else None,
        attachments=_post_attachments(post, base_url),
    )


def _thread_course_id(soup: BeautifulSoup) -> str:
    for link in soup.select(".breadcrumb a[href]"):
        if m := _COURSE_HREF.match(str(link["href"])):
            return m.group(1)
    raise ValueError("Cannot find the course link in the discussion breadcrumb")


def _thread_type(soup: BeautifulSoup) -> DiscussionType:
    # Real thread pages only exist for general discussions (all carry body-layout-courseDiscuss).
    # If the "討論區" breadcrumb link ever points at a tab, believe it; this is not verified.
    for link in soup.select(".breadcrumb a[href]"):
        href = str(link["href"])
        if href.startswith("/course/discuss/") and (m := _TYPE_PARAM.search(href)):
            return DiscussionType(m.group(1))
    return DiscussionType.GENERAL


def parse_discussion_thread(
    html: str,
    discussion_id: str,
    base_url: str = DEFAULT_BASE_URL,
    now: datetime | None = None,
) -> Discussion:
    """Parse ``/course/courseDiscuss/{discussion_id}`` into a Discussion with its posts.

    Floor 0 is the original post, replies follow in page order (``data-sn``).
    ``reply_count`` is the number of replies (posts minus the original post).

    Raises:
        ValueError: if the course link, the title or the original post cannot be found.
    """
    soup = BeautifulSoup(html, "lxml")
    course_id = _thread_course_id(soup)
    title = _text(soup.select_one(".fs-page-header .title"))
    if title is None:
        raise ValueError("Cannot find the discussion title")
    post_els = soup.select("#discuss-thread .post[data-sn]")
    if not post_els:
        raise ValueError("Cannot find any post in the discussion thread")
    posts = [
        _parse_post(el, floor, base_url, now)
        for floor, el in enumerate(sorted(post_els, key=lambda e: int(_attr(e, "data-sn") or 0)))
    ]
    last = posts[-1]
    return Discussion(
        id=discussion_id,
        course_id=course_id,
        type=_thread_type(soup),
        title=title,
        reply_count=len(posts) - 1,
        last_post_at=last.posted_at,
        last_poster=last.author or None,
        url=_clean_url(base_url, f"/course/courseDiscuss/{discussion_id}"),
        posts=posts,
    )

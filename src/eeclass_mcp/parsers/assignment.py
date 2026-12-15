"""HTML parsers for NCU ee-class assignment pages (list and detail)."""

import logging
import re
from datetime import datetime
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag
from bs4.element import Comment, Doctype

from eeclass_mcp.models.assignment import Assignment, AssignmentStatus
from eeclass_mcp.models.attachment import Attachment

from ._html import html_to_markdown
from ._time import parse_ee_datetime

logger = logging.getLogger(__name__)

# Assignment.url is HttpUrl, so relative hrefs must be resolved against an absolute base.
DEFAULT_BASE_URL = "https://ncueeclass.ncu.edu.tw"

_ASSIGNMENT_HREF = re.compile(r"^/course/homework/(\d+)")
_COURSE_ASSIGNMENT_LIST_HREF = re.compile(r"^/course/homeworkList/(\d+)")
_COURSE_HREF = re.compile(r"^/course/(\d+)$")
_FILE_HREF = re.compile(r"^/filedownload/(\d+)")
_NO_SCORE = {"", "-", "尚未批改"}

# Fallback positions in /course/homeworkList when the thead cannot be read.
_DEFAULT_COLUMNS = {"名稱": 1, "期限": 5, "繳交": 6, "分數": 7}


_BLOCK_TAGS = frozenset(
    [
        "address",
        "article",
        "aside",
        "blockquote",
        "dd",
        "details",
        "div",
        "dl",
        "dt",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hr",
        "li",
        "main",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "tbody",
        "td",
        "tfoot",
        "th",
        "thead",
        "tr",
        "ul",
    ]
)


def _lines(el: Tag) -> list[str]:
    """Text lines of `el`: break only at block boundaries and `<br>`, keep inline text together."""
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
            elif not isinstance(child, (Comment, Doctype)):
                parts.append(str(child))

    walk(el)
    lines = (" ".join(line.split()) for line in "".join(parts).split("\n"))
    return [line for line in lines if line]


def _text(el: Tag | None) -> str | None:
    """One-line text; whitespace between inline elements is kept (collapsed to one space)."""
    if el is None:
        return None
    return " ".join(_lines(el)) or None


def _column_map(table: Tag) -> dict[str, int]:
    """Map column names to indexes; defaults apply only when no header can be read at all."""
    headers = [_text(th) or "" for th in table.select("thead th")]
    if not headers:
        return dict(_DEFAULT_COLUMNS)
    return {name: headers.index(name) for name in _DEFAULT_COLUMNS if name in headers}


def _cell(cells: list[Tag], index: int | None) -> Tag | None:
    return cells[index] if index is not None and index < len(cells) else None


def _opt_datetime(text: str | None, now: datetime | None) -> datetime | None:
    """Lenient wrapper: one odd date cell must not break the whole page."""
    if not text or text == "-":
        return None
    try:
        return parse_ee_datetime(text, now)
    except ValueError:
        logger.warning("Unparseable ee-class date %r; leaving it as None.", text)
        return None


def _parse_score(text: str | None) -> float | None:
    if text is None or text in _NO_SCORE:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _is_graded(score_text: str | None) -> bool:
    return score_text is not None and score_text not in _NO_SCORE


def _list_status(submitted: bool, graded: bool) -> AssignmentStatus:
    # A draft cannot be seen on the list page; DRAFTED only comes from the detail page.
    if graded:
        return AssignmentStatus.GRADED
    return AssignmentStatus.SUBMITTED if submitted else AssignmentStatus.NOT_SUBMITTED


def parse_assignments(
    html: str,
    course_id: str,
    base_url: str = DEFAULT_BASE_URL,
    now: datetime | None = None,
) -> list[Assignment]:
    """Parse `/course/homeworkList/{course_id}` into assignments.

    `course_id` is supplied by the caller because the list page has no reliable course id.
    A draft ("作業編輯中") is not visible in the list, so `status` is never DRAFTED here; that
    state is only available from `parse_assignment_detail`.

    `now` only matters for year-less dates (`MM-DD HH:MM`), which take the nearest year to `now`.

    Raises:
        ValueError: if `#homeworkListTable` is missing (e.g. a no-permission page). A table
            that only holds a `noData` row is a valid empty list and returns `[]`.
    """
    base = base_url or DEFAULT_BASE_URL
    soup = BeautifulSoup(html, "lxml")
    table = soup.select_one("#homeworkListTable")
    if table is None:
        raise ValueError("Not an assignment list page: #homeworkListTable not found")
    columns = _column_map(table)
    assignments: list[Assignment] = []

    for row in table.select("tbody tr"):
        cells = row.find_all("td", recursive=False)
        link = row.select_one('a[href^="/course/homework/"]')
        match = _ASSIGNMENT_HREF.match(str(link.get("href"))) if link else None
        if link is None or match is None:
            continue

        title = _text(link.select_one("span.text")) or " ".join(
            str(link.get("title") or "").split()
        )
        score_text = _text(_cell(cells, columns.get("分數")))
        score = _parse_score(score_text)
        submit_cell = _cell(cells, columns.get("繳交"))
        submitted = submit_cell is not None and submit_cell.select_one(".fa-check") is not None

        assignments.append(
            Assignment(
                id=match.group(1),
                title=title or _text(link) or "",
                url=urljoin(base, str(link.get("href"))),
                due_at=_opt_datetime(_text(_cell(cells, columns.get("期限"))), now),
                score=score,
                status=_list_status(submitted, _is_graded(score_text)),
                course_id=course_id,
            )
        )

    return assignments


def _detail_fields(root: Tag) -> dict[str, Tag]:
    fields: dict[str, Tag] = {}
    for dt in root.select(".fs-description dl.dl-horizontal > dt"):
        dd = dt.find_next_sibling("dd")
        if isinstance(dd, Tag):
            fields[dt.get_text(strip=True)] = dd
    return fields


def _parse_attachments(root: Tag, base_url: str) -> list[Attachment]:
    attachments: list[Attachment] = []
    for link in root.select('.fs-filelist a[href^="/filedownload/"]'):
        name = next(link.stripped_strings, None)
        if not name:
            continue
        href = str(link.get("href"))
        id_match = _FILE_HREF.match(href)
        hint = link.select_one(".fs-hint")
        size = hint.get_text(strip=True).removeprefix("(").removesuffix(")").strip() if hint else ""
        attachments.append(
            Attachment(
                id=id_match.group(1) if id_match else None,
                filename=name,
                download_url=urljoin(base_url, href),
                file_size=size or None,
            )
        )
    return attachments


def _detail_course_id(soup: BeautifulSoup) -> str:
    for pattern in (_COURSE_ASSIGNMENT_LIST_HREF, _COURSE_HREF):
        for link in soup.select('a[href^="/course/"]'):
            if match := pattern.match(str(link.get("href"))):
                return match.group(1)
    raise ValueError("Course id not found: no /course/homeworkList/{id} link on the page")


def _parse_weight(text: str | None) -> float | None:
    if text is None:
        return None
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*%", text)
    return float(match.group(1)) / 100 if match else None


def _parse_count(text: str | None) -> int | None:
    match = re.match(r"(\d+)", text) if text else None
    return int(match.group(1)) if match else None


def _parse_allow_late(text: str | None) -> bool | None:
    return {"是": True, "否": False}.get(text) if text else None


def _is_detail_drafted(root: Tag) -> bool:
    return any(
        "作業編輯中" in notice.get_text() and notice.find_parent(class_="fs-description") is None
        for notice in root.select(".fs-text-notice.text-center")
    )


def parse_assignment_detail(
    html: str,
    assignment_id: str,
    base_url: str = DEFAULT_BASE_URL,
    now: datetime | None = None,
) -> Assignment:
    """Parse a single `/course/homework/{id}` page.

    The course id is read from the page's `/course/homeworkList/{id}` (or `/course/{id}`)
    link; `ValueError` is raised if the page is not an assignment page or has no such link.

    `content` is the description as Markdown (absolute URLs, `ajaxAuth` removed). `score` is
    read from `.fs-report.thin > .inline-block > .report > .number`, or `None` if absent or
    non-numeric.

    `status` is decided in this order (drafts are not visible in the list page):
    1. `GRADED` if `.fs-report.thin > .inline-block > .report > .number` has a grade;
    2. `DRAFTED` if a `.fs-text-notice.text-center` outside `.fs-description` says "作業編輯中";
    3. `SUBMITTED` if the button area (`.text-center.fs-margin-default`) says "修改我的作業";
    4. `NOT_SUBMITTED` otherwise.
    """
    base = base_url or DEFAULT_BASE_URL
    soup = BeautifulSoup(html, "lxml")
    root = soup.select_one(".app-course_homework-show")
    if root is None:
        raise ValueError("Not an assignment page: .app-course_homework-show not found")
    course_id = _detail_course_id(soup)
    title = _text(root.select_one(".fs-page-header .title"))
    if title is None:
        raise ValueError("Assignment title not found: .fs-page-header .title is missing")

    fields = _detail_fields(root)
    content_el = fields.get("說明")
    content = html_to_markdown(content_el, base) if content_el else None

    score_text = _text(root.select_one(".fs-report.thin > .inline-block > .report > .number"))
    score = _parse_score(score_text)

    status: AssignmentStatus = AssignmentStatus.NOT_SUBMITTED
    button_area = root.select_one(".text-center.fs-margin-default")
    if _is_graded(score_text):
        status = AssignmentStatus.GRADED
    elif _is_detail_drafted(root):
        status = AssignmentStatus.DRAFTED
    elif button_area and "修改我的作業" in button_area.get_text():
        status = AssignmentStatus.SUBMITTED

    return Assignment(
        id=assignment_id,
        course_id=course_id,
        title=title,
        url=urljoin(base, f"/course/homework/{assignment_id}"),
        due_at=_opt_datetime(_text(fields.get("繳交期限")), now),
        allow_late=_parse_allow_late(_text(fields.get("允許遲交"))),
        weight=_parse_weight(_text(fields.get("成績比重"))),
        submitted_count=_parse_count(_text(fields.get("已繳交"))),
        content=content,
        status=status,
        score=score,
        attachments=_parse_attachments(root, base),
    )

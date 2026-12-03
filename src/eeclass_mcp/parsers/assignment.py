"""HTML parsers for NCU ee-class homework pages (list and detail)."""

import logging
import re
from datetime import datetime
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from eeclass_mcp.models.assignment import Assignment, AssignmentStatus
from eeclass_mcp.models.attachment import Attachment

from ._time import parse_ee_datetime

logger = logging.getLogger(__name__)

# Assignment.url is HttpUrl, so relative hrefs must be resolved against an absolute base.
DEFAULT_BASE_URL = "https://ncueeclass.ncu.edu.tw"

_HOMEWORK_HREF = re.compile(r"^/course/homework/(\d+)")
_COURSE_HOMEWORK_LIST_HREF = re.compile(r"^/course/homeworkList/(\d+)")
_COURSE_HREF = re.compile(r"^/course/(\d+)$")
_NO_SCORE = {"", "-", "尚未批改"}

# Fallback positions in /course/homeworkList when the thead cannot be read.
_DEFAULT_COLUMNS = {"名稱": 1, "開放繳交": 4, "期限": 5, "繳交": 6, "分數": 7}


def _text(el: Tag | None) -> str | None:
    if el is None:
        return None
    text = el.get_text(strip=True)
    return text or None


def _column_map(table: Tag) -> dict[str, int]:
    headers = [th.get_text(strip=True) for th in table.select("thead th")]
    found = {name: headers.index(name) for name in _DEFAULT_COLUMNS if name in headers}
    return {**_DEFAULT_COLUMNS, **found}


def _cell(cells: list[Tag], index: int) -> Tag | None:
    return cells[index] if index < len(cells) else None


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
    # DRAFTED is not derived: no fixture shows a draft, so its markup is unknown.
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
    `now` only matters for year-less dates (`MM-DD HH:MM`), which take the year of `now`.
    """
    soup = BeautifulSoup(html, "lxml")
    table = soup.select_one("#homeworkListTable")
    if table is None:
        return []
    columns = _column_map(table)
    assignments: list[Assignment] = []

    for row in table.select("tbody tr"):
        cells = row.find_all("td", recursive=False)
        link = row.select_one('a[href^="/course/homework/"]')
        match = _HOMEWORK_HREF.match(str(link.get("href"))) if link else None
        if link is None or match is None:
            continue

        title = _text(link.select_one("span.text")) or str(link.get("title") or "")
        score_text = _text(_cell(cells, columns["分數"]))
        score = _parse_score(score_text)
        submit_cell = _cell(cells, columns["繳交"])
        submitted = submit_cell is not None and submit_cell.select_one(".fa-check") is not None

        assignments.append(
            Assignment(
                id=match.group(1),
                title=title or link.get_text(strip=True),
                url=urljoin(base_url, str(link.get("href"))),
                due_at=_opt_datetime(_text(_cell(cells, columns["期限"])), now),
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
        if name:
            attachments.append(
                Attachment(filename=name, download_url=urljoin(base_url, str(link.get("href"))))
            )
    return attachments


def _detail_course_id(soup: BeautifulSoup) -> str:
    for pattern in (_COURSE_HOMEWORK_LIST_HREF, _COURSE_HREF):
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


def parse_assignment_detail(
    html: str,
    assignment_id: str,
    base_url: str = DEFAULT_BASE_URL,
    now: datetime | None = None,
) -> Assignment:
    """Parse a single `/course/homework/{id}` page.

    The course id is read from the page's `/course/homeworkList/{id}` (or `/course/{id}`)
    link; `ValueError` is raised if the page is not a homework page or has no such link.
    """
    soup = BeautifulSoup(html, "lxml")
    root = soup.select_one(".app-course_homework-show")
    if root is None:
        raise ValueError("Not a homework page: .app-course_homework-show not found")
    course_id = _detail_course_id(soup)
    title = _text(root.select_one(".fs-page-header .title"))
    if title is None:
        raise ValueError("Homework title not found: .fs-page-header .title is missing")

    fields = _detail_fields(root)
    content_el = fields.get("說明")
    content = "\n".join(content_el.stripped_strings) if content_el else None

    return Assignment(
        id=assignment_id,
        course_id=course_id,
        title=title,
        url=urljoin(base_url, f"/course/homework/{assignment_id}"),
        due_at=_opt_datetime(_text(fields.get("繳交期限")), now),
        allow_late=_parse_allow_late(_text(fields.get("允許遲交"))),
        weight=_parse_weight(_text(fields.get("成績比重"))),
        submitted_count=_parse_count(_text(fields.get("已繳交"))),
        content=content or None,
        attachments=_parse_attachments(root, base_url),
    )

"""HTML parsers for NCU ee-class quiz pages (list and detail)."""

import logging
import re
from datetime import datetime
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Tag

from eeclass_mcp.models.quiz import Quiz

from ._time import parse_ee_datetime
from .course import DEFAULT_BASE_URL

logger = logging.getLogger(__name__)

_EXAM_PATH = re.compile(r"/course/exam/(\d+)/?")
_COURSE_HREF = re.compile(r"^/course/(\d+)$")
_COURSE_EXAM_LIST_HREF = re.compile(r"^/course/examList/(\d+)$")
_NUMBER = re.compile(r"\d+(?:\.\d+)?")

# Fallback positions in /course/examList when the thead cannot be read.
_DEFAULT_COLUMNS = {"名稱": 1, "期限": 2, "分數": 3}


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


def _opt_number(text: str | None) -> float | None:
    """Plain number -> float; blank, `-` or anything non-numeric -> None."""
    if text is None or not re.fullmatch(_NUMBER, text.strip()):
        return None
    return float(text)


def _exam_id(href: str) -> str | None:
    """'/course/exam/12953?ajaxAuth=...' -> '12953'. Only the path is checked, so absolute URLs
    work and links such as '/course/exam/12953/report' are not taken as a quiz."""
    match = _EXAM_PATH.fullmatch(urlsplit(href.strip()).path)
    return match.group(1) if match else None


def _quiz_url(base_url: str, quiz_id: str) -> str:
    return urljoin(base_url or DEFAULT_BASE_URL, f"/course/exam/{quiz_id}")


def _parse_weight(text: str | None) -> float | None:
    if text is None:
        return None
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*%", text.strip())
    return float(match.group(1)) / 100 if match else None


def parse_quizzes(
    html: str,
    course_id: str,
    base_url: str = DEFAULT_BASE_URL,
    now: datetime | None = None,
) -> list[Quiz]:
    """Parse `/course/examList/{course_id}` into quizzes.

    `course_id` is supplied by the caller because the list page has no reliable course id.
    `now` only matters for year-less dates (`MM-DD HH:MM`), see `parse_ee_datetime`.

    Raises:
        ValueError: if the page has no `#examListTable` (not a quiz list page).
    """
    soup = BeautifulSoup(html, "lxml")
    table = soup.select_one("#examListTable")
    if table is None:
        raise ValueError("Not a quiz list page: #examListTable not found")
    columns = _column_map(table)
    quizzes: list[Quiz] = []

    for row in table.select("tbody tr"):
        if row.get("role") == "noData":
            continue
        cells = row.find_all("td", recursive=False)
        link, quiz_id = next(
            ((a, qid) for a in row.select("a[href]") if (qid := _exam_id(str(a["href"])))),
            (None, None),
        )
        if link is None or quiz_id is None:
            continue
        title = (
            _text(link.select_one("span.text"))
            or " ".join(str(link.get("title") or "").split())
            or link.get_text(strip=True)
        )
        if not title:
            logger.warning("Quiz %s has no title; skipping.", quiz_id)
            continue
        quizzes.append(
            Quiz(
                id=quiz_id,
                course_id=course_id,
                title=title,
                url=_quiz_url(base_url, quiz_id),
                due_at=_opt_datetime(_text(_cell(cells, columns["期限"])), now),
                score=_opt_number(_text(_cell(cells, columns["分數"]))),
            )
        )

    return quizzes


def _detail_fields(root: Tag) -> dict[str, Tag]:
    fields: dict[str, Tag] = {}
    for dt in root.select(".fs-description dl.dl-horizontal > dt"):
        dd = dt.find_next_sibling("dd")
        if isinstance(dd, Tag):
            fields[dt.get_text(strip=True)] = dd
    return fields


def _detail_course_id(soup: BeautifulSoup) -> str:
    for pattern in (_COURSE_EXAM_LIST_HREF, _COURSE_HREF):
        for link in soup.select('a[href^="/course/"]'):
            if match := pattern.match(str(link.get("href"))):
                return match.group(1)
    raise ValueError("Course id not found: no /course/{id} or /course/examList/{id} link")


def _split_period(text: str | None) -> tuple[str | None, str | None]:
    if text is None:
        return None, None
    start, sep, end = text.partition("~")
    if not sep:
        return text.strip() or None, None
    return start.strip() or None, end.strip() or None


def parse_quiz_detail(
    html: str,
    quiz_id: str,
    base_url: str = DEFAULT_BASE_URL,
    now: datetime | None = None,
) -> Quiz:
    """Parse a single `/course/exam/{id}` page.

    The course id is read from the page's `/course/{id}` (or `/course/examList/{id}`) link.
    `due_at` is the end of the quiz period, or the `期限` field when the page has one.

    Raises:
        ValueError: if the page is not a quiz page, or has no course link or title.
    """
    soup = BeautifulSoup(html, "lxml")
    root = soup.select_one(".app-course_exam-show")
    if root is None:
        raise ValueError("Not a quiz page: .app-course_exam-show not found")
    course_id = _detail_course_id(soup)
    title = _text(root.select_one(".fs-page-header .title"))
    if title is None:
        raise ValueError("Quiz title not found: .fs-page-header .title is missing")

    fields = _detail_fields(root)
    start_text, end_text = _split_period(_text(fields.get("測驗期間")))
    start_at = _opt_datetime(start_text, now)
    end_at = _opt_datetime(end_text, now)
    deadline = _opt_datetime(_text(fields.get("期限")), now)

    return Quiz(
        id=quiz_id,
        course_id=course_id,
        title=title,
        url=_quiz_url(base_url, quiz_id),
        due_at=deadline or end_at,
        start_at=start_at,
        end_at=end_at,
        weight=_parse_weight(_text(fields.get("成績比重"))),
        full_score=_opt_number(_text(fields.get("滿分"))),
        pass_score=_opt_number(_text(fields.get("及格"))),
    )

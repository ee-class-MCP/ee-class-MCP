"""HTML parsers for NCU ee-class course lists.

- ``parse_courses``: ``/dashboard``. The 我的課程 block (``.app-dashboard-show``) holds one
  ``.fs-imageEx`` card per current-semester course, whose ``.fs-hint`` lines read
  ``老師: A, B``, ``班級: ...`` and ``代碼: CE3006*``. The page has no semester label, so
  ``semester`` stays None. Use ``parse_history_courses`` when the semester is needed.
- ``parse_history_courses``: ``/dashboard/historyCourse``. ``table#myCourseHistoryTable``
  lists every semester with 學期 (e.g. ``1151``), 課程代碼, 課程名稱 and 教師 columns.

Both raise ``ValueError`` when given another page (an error page, the login page after the
session expired, ...), so such pages are not mistaken for "no courses".
"""

import logging
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Tag

from eeclass_mcp.models.course import Course

logger = logging.getLogger(__name__)

# Course.url is HttpUrl, so relative hrefs must be resolved against an absolute base.
DEFAULT_BASE_URL = "https://ncueeclass.ncu.edu.tw"

# The 我的課程 module of /dashboard. Present even when the user has no course this semester.
_DASHBOARD_MARKER = ".app-dashboard-show"

_COURSE_HREF_RE = re.compile(r"/course/(\d+)/?")
# ee-class separates co-instructors with ", "; also accept full-width separators.
_INSTRUCTOR_SPLIT_RE = re.compile(r"\s*[,，、]\s*")
# Header text of the history table columns we read.
_HISTORY_COLUMNS = {
    "semester": "學期",
    "code": "課程代碼",
    "name": "課程名稱",
    "instructor": "教師",
}


def _extract_after_colon(text: str) -> str:
    """Return the trimmed value after ':' or '：'."""
    for sep in (":", "："):
        if sep in text:
            return text.split(sep, 1)[1].strip()
    return text.strip()


def _split_instructors(text: str) -> list[str]:
    return [name for name in _INSTRUCTOR_SPLIT_RE.split(text) if name]


def _course_id(href: str) -> str | None:
    """'/course/40286' -> '40286'; other links such as '/course/homework/1' -> None.

    Absolute URLs, query strings and fragments are accepted: only the path is checked.
    """
    match = _COURSE_HREF_RE.fullmatch(urlsplit(href.strip()).path)
    return match.group(1) if match else None


def _course_url(base: str, course_id: str) -> str:
    return urljoin(base, f"/course/{course_id}")


def _clean(text: str) -> str:
    return " ".join(text.split())


def parse_courses(html: str, base_url: str = DEFAULT_BASE_URL) -> list[Course]:
    """Parse the current semester's course cards from the ee-class dashboard.

    Raises ValueError if the page is not the dashboard.
    """
    soup = BeautifulSoup(html, "lxml")
    block = soup.select_one(_DASHBOARD_MARKER)
    if block is None:
        raise ValueError(f"Not a dashboard page: {_DASHBOARD_MARKER} not found.")

    base = base_url or DEFAULT_BASE_URL
    courses: list[Course] = []

    for card in block.select("ul.clearfix > li .fs-imageEx"):
        link_el = card.select_one(".fs-label a[href]") or card.select_one('a[href*="/course/"]')
        if link_el is None:
            continue

        href = str(link_el.get("href", ""))
        course_id = _course_id(href)
        if course_id is None:
            continue

        label_el = card.select_one(".fs-label a") or link_el
        name = _clean(label_el.get_text())
        if not name:
            continue

        instructors: list[str] = []
        code: str | None = None

        for hint_div in card.select(".fs-hint > div"):
            text = _clean(hint_div.get_text())
            if not text:
                continue
            if text.startswith(("老師:", "老師：", "Teacher:", "Instructor:")):
                instructors = _split_instructors(_extract_after_colon(text))
            elif text.startswith(("代碼:", "代碼：", "Code:", "Course Code:")):
                code = _extract_after_colon(text) or None

        if not code:
            logger.warning("Course %s (%s) missing course code; skipping.", course_id, name)
            continue

        courses.append(
            Course(
                id=course_id,
                code=code,
                name=name,
                instructor=instructors,
                url=_course_url(base, course_id),
            )
        )

    return courses


def _cell_text(cell: Tag) -> str:
    # Long values are cut by CSS (text-overflow) but stay complete in the text and in the
    # span's title; prefer the title when present.
    span = cell.select_one("span[title]")
    return _clean(str(span["title"]) if span else cell.get_text())


def parse_history_courses(html: str, base_url: str = DEFAULT_BASE_URL) -> list[Course]:
    """Parse every semester's courses from ``/dashboard/historyCourse``, newest first.

    Raises ValueError if the page has no course history table or its columns are unknown.
    """
    soup = BeautifulSoup(html, "lxml")
    table = soup.select_one("table#myCourseHistoryTable")
    if table is None:
        raise ValueError("Not a course history page: table#myCourseHistoryTable not found.")

    headers = [_clean(th.get_text()) for th in table.select("thead th")]
    try:
        index = {key: headers.index(label) for key, label in _HISTORY_COLUMNS.items()}
    except ValueError as exc:
        raise ValueError(f"Unexpected course history columns: {headers}") from exc

    base = base_url or DEFAULT_BASE_URL
    courses: list[Course] = []
    for row in table.select("tbody > tr"):
        cells = row.find_all("td", recursive=False)
        if len(cells) < len(headers):
            continue  # e.g. a "no data" row spanning all columns

        link = cells[index["name"]].select_one("a[href]")
        course_id = _course_id(str(link.get("href", ""))) if link else None
        if link is None or course_id is None:
            continue

        name = _clean(link.get_text()) or _clean(str(link.get("title", "")))
        code = _cell_text(cells[index["code"]])
        if not code or not name:
            logger.warning("History course %s missing code or name; skipping.", course_id)
            continue

        # check if the semester contains only digits; if not, save the semester as `None`.
        semester_text = _cell_text(cells[index["semester"]]) or None
        if semester_text and not semester_text.isdigit():
            semester_text = None

        courses.append(
            Course(
                id=course_id,
                code=code,
                name=name,
                instructor=_split_instructors(_cell_text(cells[index["instructor"]])),
                semester=semester_text,
                url=_course_url(base, course_id),
            )
        )

    return courses

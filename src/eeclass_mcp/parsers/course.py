"""HTML parser for the NCU ee-class course list (``/dashboard``).

Each enrolled course is a ``.fs-imageEx`` card whose ``.fs-hint`` lines read
``老師: A, B``, ``班級: ...`` and ``代碼: CE3006*``. The page has no semester label.
"""

import logging
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from eeclass_mcp.models.course import Course

logger = logging.getLogger(__name__)

# Course.url is HttpUrl, so relative hrefs must be resolved against an absolute base.
DEFAULT_BASE_URL = "https://ncueeclass.ncu.edu.tw"

_COURSE_ID_RE = re.compile(r"/course/(\d+)")
# ee-class separates co-instructors with ", "; also accept full-width separators.
_INSTRUCTOR_SPLIT_RE = re.compile(r"\s*[,，、]\s*")


def _extract_after_colon(text: str) -> str:
    """Return the trimmed value after ':' or '：'."""
    for sep in (":", "："):
        if sep in text:
            return text.split(sep, 1)[1].strip()
    return text.strip()


def _split_instructors(text: str) -> list[str]:
    return [name for name in _INSTRUCTOR_SPLIT_RE.split(text) if name]


def parse_courses(html: str, base_url: str = DEFAULT_BASE_URL) -> list[Course]:
    """Parse course cards from the ee-class dashboard HTML into ``Course`` models."""
    soup = BeautifulSoup(html, "lxml")
    base = base_url or DEFAULT_BASE_URL
    courses: list[Course] = []

    for card in soup.select("ul.clearfix > li .fs-imageEx"):
        link_el = card.select_one(".fs-label a[href]") or card.select_one('a[href*="/course/"]')
        if link_el is None:
            continue

        href = str(link_el.get("href", "")).strip()
        match = _COURSE_ID_RE.search(href)
        if not match:
            continue
        course_id = match.group(1)

        label_el = card.select_one(".fs-label a") or link_el
        name = " ".join(label_el.get_text().split())
        if not name:
            continue

        instructors: list[str] = []
        code: str | None = None

        for hint_div in card.select(".fs-hint > div"):
            text = " ".join(hint_div.get_text().split())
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
                url=urljoin(base, href),
            )
        )

    return courses

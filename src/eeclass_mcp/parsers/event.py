"""HTML parser for the ee-class dashboard "latest events" table (``#recentEventTable``)."""

import logging
import re
from datetime import datetime
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from eeclass_mcp.models.event import Event, EventType

from ._time import parse_ee_datetime
from .assignment import DEFAULT_BASE_URL

logger = logging.getLogger(__name__)

# Item link → event type. homework and exam paths are seen in real pages; the questionnaire
# path is a GUESS (no real sample yet) following the same /course/<kind>/<id> pattern.
_ITEM_HREFS: tuple[tuple[re.Pattern[str], EventType], ...] = (
    (re.compile(r"^/course/homework/(\d+)"), EventType.HOMEWORK),
    (re.compile(r"^/course/exam/(\d+)"), EventType.EXAM),
    (re.compile(r"^/course/questionnaire/(\d+)"), EventType.QUESTIONNAIRE),
)
_COURSE_HREF = re.compile(r"^/course/(\d+)$")


def _match_item(row: Tag) -> tuple[Tag, str, EventType] | None:
    for a in row.select("a[href]"):
        href = str(a["href"])
        for pattern, event_type in _ITEM_HREFS:
            if m := pattern.match(href):
                return a, m.group(1), event_type
    return None


def _course_id(row: Tag) -> str | None:
    for a in row.select("a[href]"):
        if m := _COURSE_HREF.match(str(a["href"])):
            return m.group(1)
    return None


def parse_events(
    html: str, base_url: str = DEFAULT_BASE_URL, now: datetime | None = None
) -> list[Event]:
    """Parse ``/dashboard/latestEvent`` into events, in page order.

    Rows that cannot be turned into a valid ``Event`` (unknown item link, missing course link,
    missing or unparseable due date) are skipped with a log message.

    ``now`` is the reference time for a year-less ``MM-DD HH:MM`` due date (the real page shows
    full dates, so it rarely matters); it is passed to :func:`parse_ee_datetime`. Defaults to the
    current time.

    Raises:
        ValueError: if the page has no ``#recentEventTable``.
    """
    soup = BeautifulSoup(html, "lxml")
    table = soup.select_one("#recentEventTable")
    if table is None:
        raise ValueError("#recentEventTable not found; not a latest-events page")

    events: list[Event] = []
    for row in table.select("tbody tr"):
        if row.get("id") == "noData":
            continue
        item = _match_item(row)
        if item is None:
            logger.debug("Skipping event row with unrecognised item link.")
            continue
        link, item_id, event_type = item

        course_id = _course_id(row)
        if course_id is None:
            logger.warning("Skipping %s %s: no course link in row.", event_type.value, item_id)
            continue

        date_div = row.select_one("td.col-date div")
        due_text = str(date_div.get("title") or "").strip() if date_div else ""
        if not due_text:
            logger.warning("Skipping %s %s: no due date.", event_type.value, item_id)
            continue
        try:
            due_at = parse_ee_datetime(due_text, now=now)
        except ValueError:
            logger.warning("Skipping %s %s: bad due date %r.", event_type.value, item_id, due_text)
            continue

        title_el = link.select_one("span.text") or link
        # Join text nodes with a space so "<b>HW</b> <i>1</i>" stays "HW 1", not "HW1".
        title = " ".join(title_el.get_text(" ", strip=True).split())
        if not title:
            logger.warning("Skipping %s %s: no title.", event_type.value, item_id)
            continue
        events.append(
            Event(
                id=item_id,
                course_id=course_id,
                title=title,
                type=event_type,
                due_at=due_at,
                url=urljoin(base_url, str(link["href"])),
            )
        )
    return events

"""Fetch the raw HTML of ee-class pages.

All page fetching is centralised here; parsing lives in ``parsers/``.
Maintained by the Headless Browser team.
"""

import logging
import re

from eeclass_mcp.client.protocol import EeClassClient, EeClassClientError

logger = logging.getLogger(__name__)

_LATEST_EVENT_PATH = "/dashboard/latestEvent"

_HOMEWORK_LIST_MARKER = re.compile(r"""\bid\s*=\s*["']homeworkListTable["']""")
_HOMEWORK_PAGE_MARKER = re.compile(r"""\bclass\s*=\s*["'][^"']*\bapp-course_homework-show\b""")
_LATEST_EVENT_MARKER = re.compile(r"""\bid\s*=\s*["']recentEventTable["']""")


_ID_PATTERN = re.compile(r"[0-9]+")


def _validate_id(value: str, name: str) -> str:
    # IDs are ASCII digit strings (model standard v1). str.isdigit() is avoided because it also
    # accepts full-width and other Unicode digits; the strict pattern blocks path injection
    # such as "../1" or "1/2". int and bool are rejected rather than coerced.
    if not isinstance(value, str) or not _ID_PATTERN.fullmatch(value):
        raise ValueError(f"{name} must be a string of ASCII digits, got {value!r}")
    return value


def _homework_list_path(course_id: str) -> str:
    """Path of one course's homework list page. ``course_id`` is an ASCII digit string."""
    return f"/course/homeworkList/{_validate_id(course_id, 'course_id')}"


def _homework_path(homework_id: str) -> str:
    """Path of a single homework page. ``homework_id`` is an ASCII digit string."""
    return f"/course/homework/{_validate_id(homework_id, 'homework_id')}"


async def _fetch_checked(
    client: EeClassClient, path: str, marker: re.Pattern[str], description: str
) -> str:
    html = await client.get_html(path)
    logger.debug("Fetched %s (%d chars)", path, len(html))
    # The client only does this minimal check: it blocks the permission/error pages ee-class
    # returns with HTTP 200 (e.g. a course the user is not enrolled in), which parsers would
    # otherwise turn into silently empty results. Validating the page structure itself is the
    # parser's job.
    if not marker.search(html):
        raise EeClassClientError(
            f"Response for {path} does not look like {description}; "
            "the page may be an error or permission page."
        )
    return html


async def fetch_homework_list_html(client: EeClassClient, course_id: str) -> str:
    """Fetch the homework list page HTML of a course."""
    return await _fetch_checked(
        client, _homework_list_path(course_id), _HOMEWORK_LIST_MARKER, "a homework list page"
    )


async def fetch_homework_html(client: EeClassClient, homework_id: str) -> str:
    """Fetch the HTML of a single homework page."""
    return await _fetch_checked(
        client, _homework_path(homework_id), _HOMEWORK_PAGE_MARKER, "a homework page"
    )


async def fetch_latest_event_html(client: EeClassClient) -> str:
    """Fetch the dashboard's upcoming events/deadlines HTML."""
    return await _fetch_checked(
        client, _LATEST_EVENT_PATH, _LATEST_EVENT_MARKER, "the latest events page"
    )

"""Fetch the raw HTML of ee-class course list pages.

Maintained by the Headless Browser team. Parsing lives in ``parsers/course.py``.

- ``/dashboard``: course cards of the current semester only, without a semester label.
- ``/dashboard/historyCourse``: every semester in one table (the term filter defaults to
  "全部" and the page is not paginated), with a 學期 column such as ``1151``.
"""

import logging
import re

from eeclass_mcp.client.protocol import EeClassClient, EeClassClientError

logger = logging.getLogger(__name__)

DASHBOARD_PATH = "/dashboard"
HISTORY_COURSE_PATH = "/dashboard/historyCourse"

# Other /dashboard/* pages share body-dashboard, so match the layout class exactly.
_DASHBOARD_MARKER = re.compile(r"""<body[^>]*\bbody-layout-dashboard\b""")
_HISTORY_COURSE_MARKER = re.compile(r"""\bid\s*=\s*["']myCourseHistoryTable["']""")


async def _fetch_checked(
    client: EeClassClient, path: str, marker: re.Pattern[str], description: str
) -> str:
    html = await client.get_html(path)
    logger.debug("Fetched %s (%d chars)", path, len(html))
    # ee-class can answer 200 with an error page; parsing that would silently yield no courses.
    if not marker.search(html):
        raise EeClassClientError(
            f"Response for {path} does not look like {description}; "
            "the page may be an error or login page."
        )
    return html


async def fetch_dashboard_html(client: EeClassClient) -> str:
    """Fetch the dashboard, which lists the current semester's courses."""
    return await _fetch_checked(client, DASHBOARD_PATH, _DASHBOARD_MARKER, "the dashboard")


async def fetch_history_course_html(client: EeClassClient) -> str:
    """Fetch the course history page, which lists every semester's courses."""
    return await _fetch_checked(
        client, HISTORY_COURSE_PATH, _HISTORY_COURSE_MARKER, "the course history page"
    )

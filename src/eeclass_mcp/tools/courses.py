"""MCP tools for querying enrolled courses."""

import logging

from mcp.server.mcpserver import Context, MCPServer

from eeclass_mcp.app_context import get_app_context
from eeclass_mcp.client.course import fetch_dashboard_html, fetch_history_course_html
from eeclass_mcp.models.course import Course
from eeclass_mcp.parsers.course import parse_courses, parse_history_courses

logger = logging.getLogger(__name__)


async def list_courses(ctx: Context, semester: str | None = None) -> list[Course]:
    """List courses enrolled by the current user on NCU ee-class.

    Args:
        semester: Optional semester code: ROC academic year + term, e.g. "1151" for
            115學年度第1學期 or "1142" for 114學年度第2學期. Omit it to get the current
            semester's courses.
    """
    app = get_app_context(ctx)
    base_url = app.settings.base_url

    if not semester:
        # The dashboard only shows the current semester and carries no semester label.
        html = await fetch_dashboard_html(app.client)
        courses = parse_courses(html, base_url=base_url)
    else:
        html = await fetch_history_course_html(app.client)
        courses = [
            c for c in parse_history_courses(html, base_url=base_url) if c.semester == semester
        ]

    logger.debug("Parsed %d courses (semester=%s).", len(courses), semester)
    return courses


def register(mcp: MCPServer) -> None:
    """Register course-related tools on the MCPServer."""
    mcp.tool()(list_courses)

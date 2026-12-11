"""MCP tools for querying enrolled courses."""

import logging

from mcp.server.mcpserver import Context, MCPServer

from eeclass_mcp.app_context import get_app_context
from eeclass_mcp.models.course import Course
from eeclass_mcp.parsers.course import parse_courses, parse_history_courses

logger = logging.getLogger(__name__)


async def list_courses(
    ctx: Context, semester: str | None = None, title: str | None = None
) -> list[Course]:
    """List courses enrolled by the current user on NCU ee-class.
    Grabs history courses and list the course in the semester if semester argument is filled.
    If semester input is None,return the course in current semester instead.
    Then filter with title argument.

    Args:
        semester: Optional semester filter (e.g. "1141").
        title: Optional title filter(not case-sensitive) (e.g. "compiler").
        Returns the current semester's courses if both omitted.
    """
    app = get_app_context(ctx)
    if semester:
        html = await app.client.get_html("/dashboard/historyCourse")
        courses = parse_history_courses(html, base_url=app.settings.base_url)
        courses = [c for c in courses if c.semester and semester in c.semester]
    else:
        html = await app.client.get_html("/dashboard")
        courses = parse_courses(html, base_url=app.settings.base_url)
    if title:
        courses = [c for c in courses if title.lower() in c.name.lower()]

    logger.debug("Parsed %d courses (semester=%s)(title = %s).", len(courses), semester, title)
    return courses


async def list_history_courses(ctx: Context, title: str | None = None) -> list[Course]:
    """List the history courses enrolled by the current user on NCU ee-class.

    Args:
        title: Optional title filter(not case-sensitive) (e.g. "compiler").
        Returns all courses if omitted.
    """
    app = get_app_context(ctx)
    html = await app.client.get_html("/dashboard/historyCourse")
    courses = parse_history_courses(html, base_url=app.settings.base_url)
    if title:
        courses = [c for c in courses if title.lower() in c.name.lower()]

    logger.debug("Parsed %d courses.", len(courses))
    return courses


def register(mcp: MCPServer) -> None:
    """Register course-related tools on the MCPServer."""
    mcp.tool()(list_courses)
    mcp.tool()(list_history_courses)

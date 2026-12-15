"""MCP tools for querying enrolled courses."""

import logging

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from eeclass_mcp.app_context import get_app_context
from eeclass_mcp.models.course import Course
from eeclass_mcp.parsers.course import parse_courses, parse_history_courses

logger = logging.getLogger(__name__)


def _fix_semester(semester: str) -> str | None:
    """Keep the format of semester with only digits: "114-1" -> "1141". 
    Returns None if there are no digits."""
    s = "".join(c for c in semester if c.isdigit())
    if s == "":
        return None
    return s


async def list_courses(
    ctx: Context, semester: str | None = None, title: str | None = None
) -> list[Course]:
    """List all of the courses enrolled by the current user on NCU ee-class.
        have two arguments to filter the courses.
    Args:
        semester: Optional semester filter (e.g. "1141").
        title: Optional title filter(not case-sensitive) (e.g. "compiler").
        Returns all of the user's courses if both omitted.
    """
    app = get_app_context(ctx)
    html = await app.client.get_html("/dashboard/historyCourse")
    courses = parse_history_courses(html, base_url=app.settings.base_url)
    if semester:
        semester = _fix_semester(semester)
        if semester is None:
            raise ToolError("semester must contain digits, e.g. '1141' or '114-1'")
        courses = [c for c in courses if c.semester and semester in c.semester]
    if title:
        courses = [c for c in courses if title.lower() in c.name.lower()]

    logger.debug("Parsed %d courses (semester=%s)(title = %s).", len(courses), semester, title)
    return courses


async def list_current_courses(ctx: Context, title: str | None = None) -> list[Course]:
    """List the courses in the current semester enrolled by the current user on NCU ee-class.

    Args:
        title: Optional title filter(not case-sensitive) (e.g. "compiler").
        Returns all courses in current semester if omitted.
    """
    app = get_app_context(ctx)
    html = await app.client.get_html("/dashboard")
    courses = parse_courses(html, base_url=app.settings.base_url)
    if title:
        courses = [c for c in courses if title.lower() in c.name.lower()]

    logger.debug("Parsed %d courses.", len(courses))
    return courses


def register(mcp: MCPServer) -> None:
    """Register course-related tools on the MCPServer."""
    mcp.tool()(list_courses)
    mcp.tool()(list_current_courses)

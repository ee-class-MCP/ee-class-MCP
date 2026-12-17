"""MCP tools for querying course assignments."""

import logging

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from eeclass_mcp.app_context import get_app_context
from eeclass_mcp.client.protocol import (
    AuthenticationError,
    EeClassClientError,
    SessionExpiredError,
)
from eeclass_mcp.client.routes import fetch_assignment_html
from eeclass_mcp.models.assignment import Assignment
from eeclass_mcp.parsers.assignment import parse_assignment_detail, parse_assignments

logger = logging.getLogger(__name__)


async def get_course_assignments(ctx: Context, course_id: int) -> list[Assignment]:
    """Get assignments and submission statuses for a specific NCU ee-class course.

    Args:
        course_id: The course ID on ee-class.
    """
    app = get_app_context(ctx)
    # TODO(mcp-team): Confirm the exact ee-class course homework list path.
    html = await app.client.get_html(f"/course/homeworkList/{course_id}")
    assignments = parse_assignments(html, course_id=str(course_id), base_url=app.settings.base_url)

    logger.debug("Parsed %d assignments for course %d.", len(assignments), course_id)
    return assignments


async def get_assignment_detail(ctx: Context, assignment_id: int) -> Assignment:
    """Get full details, description, and attachment links for a single assignment.

    Use this after ``get_course_assignments`` to read the assignment prompt
    (``content``) and obtain ``attachments[].download_url`` for
    ``download_attachment``.

    Args:
        assignment_id: The assignment ID on ee-class.
    """
    app = get_app_context(ctx)
    aid = str(assignment_id)
    try:
        html = await fetch_assignment_html(app.client, aid)
        assignment = parse_assignment_detail(
            html, assignment_id=aid, base_url=app.settings.base_url
        )
    except AuthenticationError as exc:
        raise ToolError(
            f"Not logged in. Call get_auth_status, then login if needed, and retry. ({exc})"
        ) from None
    except SessionExpiredError as exc:
        raise ToolError(f"Session expired. Call login and retry this tool once. ({exc})") from None
    except (EeClassClientError, ValueError) as exc:
        logger.warning("get_assignment_detail(%s) failed: %s", aid, exc)
        raise ToolError(f"Could not read assignment {aid}: {exc}") from None

    logger.debug(
        "Parsed assignment %s (%d attachments).",
        aid,
        len(assignment.attachments),
    )
    return assignment


def register(mcp: MCPServer) -> None:
    """Register assignment-related tools on the MCPServer."""
    mcp.tool()(get_course_assignments)
    mcp.tool()(get_assignment_detail)

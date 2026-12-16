"""MCP tools for saving, submitting, withdrawing, and deleting assignment submissions."""

import logging
from collections.abc import Awaitable, Callable

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from eeclass_mcp.app_context import get_app_context
from eeclass_mcp.client.protocol import (
    AssignmentAlreadySubmittedError,
    AssignmentNotEditableError,
    AttachmentFileNotFoundError,
    AttachmentPolicyRequiredError,
    AttachmentTooLargeError,
    AuthenticationError,
    DraftNotDeletableError,
    EeClassClientError,
    EmptySubmissionError,
    NotGroupLeaderError,
    SessionExpiredError,
)
from eeclass_mcp.models.assignment_submission import (
    AssignmentSubmissionResult,
    ExistingAttachmentPolicy,
)

logger = logging.getLogger(__name__)

_ERROR_GUIDANCE: dict[type[EeClassClientError], str] = {
    AuthenticationError: "Not logged in. Call get_auth_status, then login if needed, and retry.",
    SessionExpiredError: "Session expired. Call login and retry this tool once.",
    AssignmentNotEditableError: (
        "This assignment can no longer be edited (deadline passed or locked). "
        "Tell the user it cannot be modified."
    ),
    NotGroupLeaderError: (
        "Only the group leader can submit this group assignment. "
        "Tell the user to ask the group leader to do it."
    ),
    AttachmentFileNotFoundError: (
        "A given file path does not exist on the server. Check the path and retry."
    ),
    AttachmentTooLargeError: (
        "A given file exceeds the 500 MB per-file limit. Remove or shrink it and retry."
    ),
    AssignmentAlreadySubmittedError: (
        "This assignment is already submitted. Call withdraw_assignment first "
        "if it needs to be edited."
    ),
    DraftNotDeletableError: "This draft cannot be deleted in its current state.",
    AttachmentPolicyRequiredError: (
        "The assignment already has attachments and new files were given; set "
        "existing_attachment_policy to 'keep_and_add' or 'replace_all' and retry."
    ),
    EmptySubmissionError: (
        "No title, content, or attachments were given, and there is no existing draft to submit."
    ),
}


async def _run(
    action: str, call: Callable[[], Awaitable[AssignmentSubmissionResult]]
) -> AssignmentSubmissionResult:
    try:
        return await call()
    except EeClassClientError as e:
        logger.warning("%s failed: %s", action, type(e).__name__)
        guidance = _ERROR_GUIDANCE.get(type(e))
        raise ToolError(f"{guidance} ({e})" if guidance else str(e)) from None
    except Exception:
        logger.error("%s failed with an unexpected error.", action, exc_info=True)
        raise ToolError(f"{action} could not be completed due to a server/client error.") from None


async def save_assignment_draft(
    ctx: Context,
    assignment_id: int,
    title: str | None = None,
    content: str | None = None,
    file_paths: list[str] | None = None,
    existing_attachment_policy: ExistingAttachmentPolicy | None = None,
) -> AssignmentSubmissionResult:
    """Save an assignment as a draft without submitting it.

    Omitted fields (title/content/file_paths) keep their current saved value.
    Use this instead of submit_assignment to save progress without sending it
    in for grading yet.

    Args:
        assignment_id: The assignment ID on ee-class.
        title: Draft title. Required on the very first save.
        content: Draft text content, as shown in the ee-class editor.
        file_paths: Local file paths to attach (each must exist, max 500 MB).
        existing_attachment_policy: Required ("keep_and_add" or "replace_all")
            only when the assignment already has attachments AND file_paths is given.
    """
    app = get_app_context(ctx)
    return await _run(
        "save_assignment_draft",
        lambda: app.client.save_assignment_draft(
            str(assignment_id),
            title=title,
            content=content,
            file_paths=file_paths,
            existing_attachment_policy=existing_attachment_policy,
        ),
    )


async def submit_assignment(
    ctx: Context,
    assignment_id: int,
    title: str | None = None,
    content: str | None = None,
    file_paths: list[str] | None = None,
    existing_attachment_policy: ExistingAttachmentPolicy | None = None,
) -> AssignmentSubmissionResult:
    """Submit an assignment for grading.

    Call with no optional arguments to submit the existing draft as-is. Pass
    title/content/file_paths to save those first and then submit in one call.
    A submitted assignment must be withdrawn (withdraw_assignment) before it
    can be edited or re-drafted; this tool does not withdraw automatically.

    Args:
        assignment_id: The assignment ID on ee-class.
        title: Title to save before submitting, if changed.
        content: Content to save before submitting, if changed.
        file_paths: Local file paths to attach before submitting (max 500 MB each).
        existing_attachment_policy: Required ("keep_and_add" or "replace_all")
            only when the assignment already has attachments AND file_paths is given.
    """
    app = get_app_context(ctx)
    return await _run(
        "submit_assignment",
        lambda: app.client.submit_assignment(
            str(assignment_id),
            title=title,
            content=content,
            file_paths=file_paths,
            existing_attachment_policy=existing_attachment_policy,
        ),
    )


async def withdraw_assignment(ctx: Context, assignment_id: int) -> AssignmentSubmissionResult:
    """Withdraw (recall) an already-submitted assignment so it can be edited again.

    After withdrawing, the assignment returns to the drafted state; existing
    attachments are kept but cannot be deleted individually until resubmitted.

    Args:
        assignment_id: The assignment ID on ee-class.
    """
    app = get_app_context(ctx)
    return await _run(
        "withdraw_assignment", lambda: app.client.withdraw_assignment(str(assignment_id))
    )


async def delete_assignment_draft(ctx: Context, assignment_id: int) -> AssignmentSubmissionResult:
    """Delete an assignment's unsubmitted draft.

    Only works while the assignment is in the drafted (not yet submitted) state.

    Args:
        assignment_id: The assignment ID on ee-class.
    """
    app = get_app_context(ctx)
    return await _run(
        "delete_assignment_draft", lambda: app.client.delete_assignment_draft(str(assignment_id))
    )


def register(mcp: MCPServer) -> None:
    """Register assignment-submission tools on the MCPServer."""
    mcp.tool()(save_assignment_draft)
    mcp.tool()(submit_assignment)
    mcp.tool()(withdraw_assignment)
    mcp.tool()(delete_assignment_draft)

"""Unit tests for assignment submission tools, with a mocked EeClassClient."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from eeclass_mcp.app_context import AppContext
from eeclass_mcp.client.protocol import (
    AssignmentAlreadySubmittedError,
    AssignmentNotEditableError,
    AttachmentPolicyRequiredError,
    AttachmentTooLargeError,
    DraftNotDeletableError,
    EeClassClient,
    NotGroupLeaderError,
    SessionExpiredError,
)
from eeclass_mcp.config import Settings
from eeclass_mcp.models.assignment import AssignmentStatus
from eeclass_mcp.models.assignment_submission import (
    AssignmentSubmissionAction,
    AssignmentSubmissionResult,
    ExistingAttachmentPolicy,
)
from eeclass_mcp.tools.submissions import (
    delete_assignment_draft,
    save_assignment_draft,
    submit_assignment,
    withdraw_assignment,
)

ASSIGNMENT_ID = 71213


def _make_ctx(client) -> SimpleNamespace:
    app = AppContext(settings=Settings(_env_file=None), client=client)
    return SimpleNamespace(request_context=SimpleNamespace(lifespan_context=app))


@pytest.fixture
def mock_client() -> MagicMock:
    return MagicMock(spec=EeClassClient)


@pytest.fixture
def ctx(mock_client):
    return _make_ctx(mock_client)


def _result(action: AssignmentSubmissionAction, **overrides) -> AssignmentSubmissionResult:
    defaults = dict(
        assignment_id=str(ASSIGNMENT_ID),
        action=action,
        status=AssignmentStatus.DRAFTED,
        report_id=None,
        title="hw1",
        content="hello",
        attachments=[],
        can_delete_draft=True,
        message="ok",
    )
    defaults.update(overrides)
    return AssignmentSubmissionResult(**defaults)


# ---------- save_assignment_draft ----------
async def test_save_draft_success(ctx, mock_client):
    expected = _result(AssignmentSubmissionAction.SAVE_DRAFT)
    mock_client.save_assignment_draft.return_value = expected

    result = await save_assignment_draft(ctx, ASSIGNMENT_ID, title="hw1", content="hello")

    mock_client.save_assignment_draft.assert_awaited_once_with(
        str(ASSIGNMENT_ID),
        title="hw1",
        content="hello",
        file_paths=None,
        existing_attachment_policy=None,
    )
    assert result == expected


async def test_save_draft_passes_attachment_policy(ctx, mock_client):
    mock_client.save_assignment_draft.return_value = _result(AssignmentSubmissionAction.SAVE_DRAFT)

    await save_assignment_draft(
        ctx,
        ASSIGNMENT_ID,
        file_paths=["/tmp/report.pdf"],
        existing_attachment_policy=ExistingAttachmentPolicy.REPLACE_ALL,
    )

    mock_client.save_assignment_draft.assert_awaited_once_with(
        str(ASSIGNMENT_ID),
        title=None,
        content=None,
        file_paths=["/tmp/report.pdf"],
        existing_attachment_policy=ExistingAttachmentPolicy.REPLACE_ALL,
    )


async def test_save_draft_attachment_policy_required_raises_tool_error(ctx, mock_client):
    mock_client.save_assignment_draft.side_effect = AttachmentPolicyRequiredError(
        "existing_attachment_policy required"
    )

    with pytest.raises(ToolError, match="existing_attachment_policy"):
        await save_assignment_draft(ctx, ASSIGNMENT_ID, file_paths=["/tmp/a.pdf"])


async def test_save_draft_file_too_large_raises_tool_error(ctx, mock_client):
    mock_client.save_assignment_draft.side_effect = AttachmentTooLargeError("too big")

    with pytest.raises(ToolError, match="500 MB"):
        await save_assignment_draft(ctx, ASSIGNMENT_ID, file_paths=["/tmp/big.zip"])


async def test_save_draft_unexpected_error_raises_tool_error(ctx, mock_client):
    mock_client.save_assignment_draft.side_effect = RuntimeError("disk full")

    with pytest.raises(ToolError):
        await save_assignment_draft(ctx, ASSIGNMENT_ID, title="hw1")


# ---------- submit_assignment ----------
async def test_submit_with_no_args_submits_existing_draft(ctx, mock_client):
    expected = _result(AssignmentSubmissionAction.SUBMIT, status=AssignmentStatus.SUBMITTED)
    mock_client.submit_assignment.return_value = expected

    result = await submit_assignment(ctx, ASSIGNMENT_ID)

    mock_client.submit_assignment.assert_awaited_once_with(
        str(ASSIGNMENT_ID),
        title=None,
        content=None,
        file_paths=None,
        existing_attachment_policy=None,
    )
    assert result.status == AssignmentStatus.SUBMITTED


async def test_submit_not_group_leader_raises_tool_error(ctx, mock_client):
    mock_client.submit_assignment.side_effect = NotGroupLeaderError("not leader")

    with pytest.raises(ToolError, match="group leader"):
        await submit_assignment(ctx, ASSIGNMENT_ID)


async def test_submit_already_submitted_raises_tool_error(ctx, mock_client):
    mock_client.submit_assignment.side_effect = AssignmentAlreadySubmittedError("already")

    with pytest.raises(ToolError, match="withdraw_assignment"):
        await submit_assignment(ctx, ASSIGNMENT_ID)


async def test_submit_not_editable_raises_tool_error(ctx, mock_client):
    mock_client.submit_assignment.side_effect = AssignmentNotEditableError("locked")

    with pytest.raises(ToolError, match="no longer be edited"):
        await submit_assignment(ctx, ASSIGNMENT_ID)


async def test_submit_session_expired_raises_tool_error(ctx, mock_client):
    mock_client.submit_assignment.side_effect = SessionExpiredError("expired")

    with pytest.raises(ToolError, match="login"):
        await submit_assignment(ctx, ASSIGNMENT_ID)


# ---------- withdraw_assignment ----------
async def test_withdraw_success(ctx, mock_client):
    expected = _result(AssignmentSubmissionAction.WITHDRAW, status=AssignmentStatus.DRAFTED)
    mock_client.withdraw_assignment.return_value = expected

    result = await withdraw_assignment(ctx, ASSIGNMENT_ID)

    mock_client.withdraw_assignment.assert_awaited_once_with(str(ASSIGNMENT_ID))
    assert result == expected


async def test_withdraw_unexpected_error_raises_tool_error(ctx, mock_client):
    mock_client.withdraw_assignment.side_effect = RuntimeError("network down")

    with pytest.raises(ToolError):
        await withdraw_assignment(ctx, ASSIGNMENT_ID)


# ---------- delete_assignment_draft ----------
async def test_delete_draft_success(ctx, mock_client):
    expected = _result(
        AssignmentSubmissionAction.DELETE_DRAFT,
        status=AssignmentStatus.NOT_SUBMITTED,
        report_id=None,
        title=None,
        content=None,
        can_delete_draft=False,
    )
    mock_client.delete_assignment_draft.return_value = expected

    result = await delete_assignment_draft(ctx, ASSIGNMENT_ID)

    mock_client.delete_assignment_draft.assert_awaited_once_with(str(ASSIGNMENT_ID))
    assert result.report_id is None


async def test_delete_draft_not_deletable_raises_tool_error(ctx, mock_client):
    mock_client.delete_assignment_draft.side_effect = DraftNotDeletableError("cannot delete")

    with pytest.raises(ToolError, match="cannot be deleted"):
        await delete_assignment_draft(ctx, ASSIGNMENT_ID)

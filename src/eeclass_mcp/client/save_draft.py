"""Save an assignment draft without submitting it (spec 008)."""

from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from pathlib import Path

from eeclass_mcp.client.protocol import (
    AssignmentSubmissionAction,
    AssignmentSubmissionResult,
    EeClassClientError,
    ExistingAttachmentPolicy,
    ReportState,
)
from eeclass_mcp.client.report_form import (
    GetHtml,
    ReportForm,
    check_local_files,
    fill_report_form,
    locate_form,
    read_report_contents,
    report_path,
)
from eeclass_mcp.client.report_state import detect_report_state
from eeclass_mcp.client.routes import _assignment_path
from eeclass_mcp.models.assignment import AssignmentStatus

OpenForm = Callable[[str, str], AbstractAsyncContextManager[ReportForm]]
"""Open the report form from a page path by pressing the named button on it."""


async def save_draft(
    get_html: GetHtml,
    open_form: OpenForm,
    assignment_id: str,
    *,
    title: str | None = None,
    content: str | None = None,
    file_paths: Sequence[Path | str] | None = None,
    existing_attachment_policy: ExistingAttachmentPolicy | None = None,
) -> AssignmentSubmissionResult:
    """Create or update the draft of one assignment; see ``EeClassClient.save_assignment_draft``."""
    _assignment_path(assignment_id)  # validates the id before anything else
    files = check_local_files(file_paths)
    if existing_attachment_policy is not None:
        existing_attachment_policy = ExistingAttachmentPolicy(existing_attachment_policy)
    where = await locate_form(get_html, assignment_id, AssignmentSubmissionAction.SAVE_DRAFT)
    # On the report page the attachments are listed; the first-time form has none to compare.
    expected = None
    if where.state.report_id:
        expected = len(read_report_contents(where.page_html).attachments)
    async with open_form(where.page_path, where.button) as form:
        await fill_report_form(
            form,
            title=title,
            content=content,
            files=files,
            policy=existing_attachment_policy,
            expected_attachments=expected,
        )
        report_id = await form.save()
    saved_page = await get_html(report_path(report_id))
    saved = detect_report_state(saved_page)
    if saved.state not in (ReportState.DRAFT, ReportState.WITHDRAWN_DRAFT):
        raise EeClassClientError(
            f"After saving, report {report_id} is in state {saved.state}, not a draft"
        )
    contents = read_report_contents(saved_page)
    return AssignmentSubmissionResult(
        assignment_id=assignment_id,
        action=AssignmentSubmissionAction.SAVE_DRAFT,
        status=AssignmentStatus.DRAFTED,
        report_id=report_id,
        title=contents.title,
        content=contents.content,
        attachments=contents.attachments,
        can_delete_draft=saved.state is ReportState.DRAFT,
        message=f"Saved draft of assignment {assignment_id} without submitting it.",
    )

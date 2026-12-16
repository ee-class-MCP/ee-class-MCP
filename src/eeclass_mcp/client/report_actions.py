"""Submit an assignment, withdraw a submission, or delete a draft (spec 009)."""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from eeclass_mcp.client.protocol import (
    AssignmentSubmissionAction,
    AssignmentSubmissionResult,
    AuthenticationError,
    EeClassClientError,
    EmptySubmissionError,
    ExistingAttachmentPolicy,
    ReportState,
    SessionExpiredError,
)
from eeclass_mcp.client.report_form import (
    GetHtml,
    PressOutcome,
    check_local_files,
    locate_form,
    read_report_contents,
    report_path,
)
from eeclass_mcp.client.report_state import detect_report_state
from eeclass_mcp.client.routes import _assignment_path
from eeclass_mcp.client.save_draft import OpenForm, save_draft
from eeclass_mcp.models.assignment import AssignmentStatus

PressButton = Callable[[str, str, str], Awaitable[PressOutcome]]
"""Open a page path, press the named button and accept only the given confirmation text.

Raises when nothing was sent to ee-class; once the confirmation is accepted it always returns.
"""


@dataclass(frozen=True)
class _Step:
    button: str
    confirm_text: str
    expected: tuple[ReportState, ...]
    status: AssignmentStatus
    done: str


_STEPS = {
    AssignmentSubmissionAction.SUBMIT: _Step(
        "繳交",
        "確定要送出繳交?",
        (ReportState.SUBMITTED_WITHDRAWABLE, ReportState.SUBMITTED_NOT_WITHDRAWABLE),
        AssignmentStatus.SUBMITTED,
        "Submitted",
    ),
    AssignmentSubmissionAction.WITHDRAW: _Step(
        "收回作業",
        "收回作業繼續修改?",
        (ReportState.WITHDRAWN_DRAFT,),
        AssignmentStatus.DRAFTED,
        "Withdrew",
    ),
    AssignmentSubmissionAction.DELETE_DRAFT: _Step(
        "刪除",
        "確定要刪除嗎?",
        # EXPIRED also means "no report": the deadline may pass while a late draft is deleted.
        (ReportState.NOT_SUBMITTED, ReportState.EXPIRED),
        AssignmentStatus.NOT_SUBMITTED,
        "Deleted the draft of",
    ),
}


async def submit(
    get_html: GetHtml,
    open_form: OpenForm,
    press: PressButton,
    assignment_id: str,
    *,
    title: str | None = None,
    content: str | None = None,
    file_paths: Sequence[Path | str] | None = None,
    existing_attachment_policy: ExistingAttachmentPolicy | None = None,
) -> AssignmentSubmissionResult:
    """Submit one assignment; see ``EeClassClient.submit_assignment``."""
    _assignment_path(assignment_id)  # validates the id before anything else
    files = check_local_files(file_paths)
    if existing_attachment_policy is not None:
        existing_attachment_policy = ExistingAttachmentPolicy(existing_attachment_policy)
    if title or content is not None or files:
        try:
            draft = await save_draft(
                get_html,
                open_form,
                assignment_id,
                title=title,
                content=content,
                file_paths=files,
                existing_attachment_policy=existing_attachment_policy,
            )
        except Exception as error:
            kind = type(error) if isinstance(error, EeClassClientError) else EeClassClientError
            raise kind(f"Not submitted, 繳交 was not pressed: {_describe(error)}") from error
        saved_report_id = draft.report_id
        page_path = report_path(str(saved_report_id))
    else:
        where = await locate_form(get_html, assignment_id, AssignmentSubmissionAction.SUBMIT)
        contents = read_report_contents(where.page_html)
        if where.state.state is ReportState.NOT_SUBMITTED or not (
            contents.content_html or contents.attachments
        ):
            raise EmptySubmissionError(
                f"Assignment {assignment_id} has no saved content or attachments to submit"
            )
        saved_report_id = None
        page_path = where.page_path
    return await _press_and_read_back(
        get_html,
        press,
        assignment_id,
        AssignmentSubmissionAction.SUBMIT,
        page_path,
        saved_report_id,
    )


async def withdraw(
    get_html: GetHtml, press: PressButton, assignment_id: str
) -> AssignmentSubmissionResult:
    """Withdraw one submission; see ``EeClassClient.withdraw_assignment``."""
    action = AssignmentSubmissionAction.WITHDRAW
    where = await locate_form(get_html, assignment_id, action)
    return await _press_and_read_back(get_html, press, assignment_id, action, where.page_path)


async def delete_draft(
    get_html: GetHtml, press: PressButton, assignment_id: str
) -> AssignmentSubmissionResult:
    """Delete the draft of one assignment; see ``EeClassClient.delete_assignment_draft``."""
    action = AssignmentSubmissionAction.DELETE_DRAFT
    where = await locate_form(get_html, assignment_id, action)
    return await _press_and_read_back(get_html, press, assignment_id, action, where.page_path)


def _error_type(error: Exception) -> type[EeClassClientError]:
    """Keep the login errors callers react to; everything else is a plain client error."""
    if isinstance(error, (AuthenticationError, SessionExpiredError)):
        return type(error)
    return EeClassClientError


def _describe(error: Exception) -> str:
    return str(error) or type(error).__name__  # httpx timeouts have no message


async def _press_and_read_back(
    get_html: GetHtml,
    press: PressButton,
    assignment_id: str,
    action: AssignmentSubmissionAction,
    page_path: str,
    saved_report_id: str | None = None,
) -> AssignmentSubmissionResult:
    """Press the action's button on the report page and judge it by the state read afterwards.

    ``saved_report_id`` is the draft this call has just written; errors then say it was kept.
    """
    step = _STEPS[action]
    deleting = action is AssignmentSubmissionAction.DELETE_DRAFT
    saved = f"內容已存成暫存 (report {saved_report_id}). " if saved_report_id else ""
    not_submitted = (
        f"內容已存成暫存、尚未繳交 (report {saved_report_id}). " if saved_report_id else ""
    )
    try:
        outcome = await press(page_path, step.button, step.confirm_text)
    except Exception as error:
        raise _error_type(error)(f"{not_submitted}{_describe(error)}") from error

    details = f" ee-class said: {outcome.refusal}" if outcome.refusal else ""
    details += f" ({outcome.note})" if outcome.note else ""
    try:
        # A deleted report has no page of its own any more.
        page_html = await get_html(_assignment_path(assignment_id) if deleting else page_path)
        after = detect_report_state(page_html)
        if after.state is ReportState.UNKNOWN:
            raise EeClassClientError(after.reason)
    except Exception as error:
        raise _error_type(error)(
            f"{saved}已按下、結果未確認，請先查看作業狀態: pressed {step.button} on assignment "
            f"{assignment_id} but could not read its state: {_describe(error)}.{details}"
        ) from error
    if outcome.refusal or after.state not in step.expected:
        # Only a page that still shows a draft proves that nothing was submitted.
        still_draft = after.state in (ReportState.DRAFT, ReportState.WITHDRAWN_DRAFT)
        raise EeClassClientError(
            f"{not_submitted if still_draft else saved}Pressed {step.button} but assignment "
            f"{assignment_id} is now in state {after.state}.{details}"
        )
    message = f"{step.done} assignment {assignment_id}."
    if deleting:
        return AssignmentSubmissionResult(
            assignment_id=assignment_id, action=action, status=step.status, message=message
        )
    contents = read_report_contents(page_html)
    return AssignmentSubmissionResult(
        assignment_id=assignment_id,
        action=action,
        status=step.status,
        report_id=after.report_id,
        title=contents.title,
        content=contents.content,
        attachments=contents.attachments,
        message=message,
    )

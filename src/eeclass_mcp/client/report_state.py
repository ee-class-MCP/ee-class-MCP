"""Detect the submission state of an assignment from page HTML, without any network access."""

import re
from urllib.parse import urlsplit

from bs4 import BeautifulSoup, Tag

from eeclass_mcp.client.protocol import (
    AssignmentAlreadySubmittedError,
    AssignmentNotEditableError,
    AssignmentSubmissionAction,
    DraftNotDeletableError,
    EeClassClientError,
    NotGroupLeaderError,
    OperationAvailability,
    OperationCheck,
    ReportState,
    ReportStateResult,
)

_SUBMIT_FORM = "交作業"
_VIEW_OR_EDIT = "檢視 / 修改我的作業"
_VIEW_ONLY = "檢視我的作業"
_EDIT = "編輯"
_SUBMIT = "繳交"
_DELETE = "刪除"
_WITHDRAW = "收回作業"

_GRADING_RESULT = "批改結果"
_NO_SCORE = ("", "-", "尚未批改")

_DRAFT_NOTICE = "作業編輯中，尚未繳交"
_SUBMITTED_NOTICE = "此作業已繳交"
_BLOCKING_HINTS = {
    "此作業為小組作業，只有組長能夠繳交": ReportState.NOT_GROUP_LEADER,
    "這份作業設為不允許遲交，已經過了繳交期限，無法交作業": ReportState.EXPIRED,
}


def _operations(
    save: OperationCheck, submit: OperationCheck, withdraw: OperationCheck, delete: OperationCheck
) -> dict[AssignmentSubmissionAction, OperationCheck]:
    return {
        AssignmentSubmissionAction.SAVE_DRAFT: save,
        AssignmentSubmissionAction.SUBMIT: submit,
        AssignmentSubmissionAction.WITHDRAW: withdraw,
        AssignmentSubmissionAction.DELETE_DRAFT: delete,
    }


def _yes(button: str) -> OperationCheck:
    return OperationCheck(OperationAvailability.AVAILABLE, button=button)


def _no(error: type[EeClassClientError] | None) -> OperationCheck:
    return OperationCheck(OperationAvailability.UNAVAILABLE, error)


_READ_REPORT = OperationCheck(OperationAvailability.NEEDS_REPORT_PAGE, button=_VIEW_OR_EDIT)
_ALREADY_SUBMITTED = _no(AssignmentAlreadySubmittedError)
_NOT_EDITABLE = _no(AssignmentNotEditableError)
_NOT_DELETABLE = _no(DraftNotDeletableError)
_NOT_LEADER = _no(NotGroupLeaderError)
_UNKNOWN = _no(EeClassClientError)
_CLOSED = _operations(_NOT_EDITABLE, _NOT_EDITABLE, _NOT_EDITABLE, _NOT_DELETABLE)

_OPERATIONS = {
    ReportState.NOT_SUBMITTED: _operations(
        _yes(_SUBMIT_FORM), _yes(_SUBMIT_FORM), _NOT_EDITABLE, _NOT_DELETABLE
    ),
    ReportState.DRAFT: _operations(_yes(_EDIT), _yes(_SUBMIT), _NOT_EDITABLE, _yes(_DELETE)),
    ReportState.WITHDRAWN_DRAFT: _operations(
        _yes(_EDIT), _yes(_SUBMIT), _NOT_EDITABLE, _NOT_DELETABLE
    ),
    ReportState.DRAFT_UNCONFIRMED: _operations(
        _yes(_VIEW_OR_EDIT), _yes(_VIEW_OR_EDIT), _NOT_EDITABLE, _READ_REPORT
    ),
    ReportState.SUBMITTED_UNCONFIRMED: _operations(
        _no(None), _no(None), _READ_REPORT, _NOT_DELETABLE
    ),
    ReportState.SUBMITTED_WITHDRAWABLE: _operations(
        _ALREADY_SUBMITTED, _ALREADY_SUBMITTED, _yes(_WITHDRAW), _NOT_DELETABLE
    ),
    ReportState.SUBMITTED_NOT_WITHDRAWABLE: _CLOSED,
    ReportState.LOCKED: _CLOSED,
    ReportState.NOT_GROUP_LEADER: _operations(_NOT_LEADER, _NOT_LEADER, _NOT_LEADER, _NOT_LEADER),
    ReportState.EXPIRED: _CLOSED,
    ReportState.UNKNOWN: _operations(_UNKNOWN, _UNKNOWN, _UNKNOWN, _UNKNOWN),
}


_REPORT_PAGE_ID = re.compile(r"report\.([0-9]+)")
_REPORT_PATH = re.compile(r"/homework/report/([0-9]+)/?")
_REPORT_QUERY = re.compile(r"[?&]reportId=([0-9]+)")


class _UnrecognizedPageError(Exception):
    """The page does not match any known state; the message says why."""


def detect_report_state(html: str) -> ReportStateResult:
    """Detect the submission state from an assignment page or a report page.

    Accepts the HTML of ``/course/homework/{id}`` or ``/homework/report/{report_id}/`` (Chinese
    interface). Anything else, or a page whose notices and buttons do not fit a known state,
    gives ``ReportState.UNKNOWN`` with a ``reason`` instead of a guess.
    """
    soup = BeautifulSoup(html, "lxml")
    try:
        state, report_id = _read_page(soup)
    except _UnrecognizedPageError as error:
        return ReportStateResult(
            state=ReportState.UNKNOWN,
            operations=_OPERATIONS[ReportState.UNKNOWN],
            reason=str(error),
        )
    return ReportStateResult(state=state, operations=_OPERATIONS[state], report_id=report_id)


def _read_page(soup: BeautifulSoup) -> tuple[ReportState, str | None]:
    if root := soup.select_one("body.body-course-homework .app-course_homework-show"):
        return _read_homework_page(root)
    # The edit form iframe has the same data-page-id, so the body class is needed as well.
    body = soup.select_one("body.body-report-report")
    if body and (match := _REPORT_PAGE_ID.fullmatch(str(body.get("data-page-id")))):
        return _read_report_page(body), match[1]
    raise _UnrecognizedPageError("Not an assignment page or a report page")


def _read_homework_page(root: Tag) -> tuple[ReportState, str | None]:
    # Only direct children: the assignment description is nested deeper and may repeat any text.
    # Other buttons such as "已交名單" may sit next to the assignment button.
    buttons = [
        button
        for button in root.select(":scope > .text-center.fs-margin-default > a.btn")
        if _text(button) in (_SUBMIT_FORM, _VIEW_OR_EDIT, _VIEW_ONLY)
    ]
    if not buttons and (result := _grading_result_link(root)):
        report = _REPORT_QUERY.search(str(result.get("data-url")))
        return ReportState.LOCKED, report[1] if report else None
    if len(buttons) != 1:
        raise _UnrecognizedPageError(f"Expected one known assignment button, found {len(buttons)}")
    button = buttons[0]
    label = _text(button)
    disabled = _is_disabled(button)
    notice = " ".join(_text(el) for el in root.select(":scope > .fs-text-notice.text-center"))

    if label == _SUBMIT_FORM and not notice:
        hint = " ".join(_text(el) for el in root.select(":scope > .fs-hint.text-center"))
        blocked = _BLOCKING_HINTS.get(hint)
        if disabled and blocked:
            return blocked, None
        if not disabled and not blocked:
            return ReportState.NOT_SUBMITTED, None
        raise _UnrecognizedPageError(f"{label!r} (disabled={disabled}) does not fit hint {hint!r}")

    report = _REPORT_PATH.fullmatch(urlsplit(str(button.get("href"))).path)
    if report and not disabled:
        if label == _VIEW_ONLY:
            return ReportState.LOCKED, report[1]
        if label == _VIEW_OR_EDIT and notice == _DRAFT_NOTICE:
            return ReportState.DRAFT_UNCONFIRMED, report[1]
        if label == _VIEW_OR_EDIT and not notice:
            return ReportState.SUBMITTED_UNCONFIRMED, report[1]
    raise _UnrecognizedPageError(
        f"Unexpected assignment button {label!r} (disabled={disabled}, "
        f"has report link={report is not None}) with notice {notice!r}"
    )


def _grading_result_link(root: Tag) -> Tag | None:
    """Link to the grading result, or ``None`` unless the page also shows a score."""
    score = root.select_one(":scope > .fs-text-center > .fs-report .number")
    if score is None or _text(score) in _NO_SCORE:
        return None
    links = root.select(":scope > .fs-text-center > a")
    return next((link for link in links if _text(link) == _GRADING_RESULT), None)


def _read_report_page(body: Tag) -> ReportState:
    # The student's own text lives in other modules, so only these two are read.
    alert = body.select_one(".app-homework_report-xbox_alert")
    title = body.select_one(".app-homework_report-xbox_title")
    if alert is None or title is None:
        raise _UnrecognizedPageError("The notice or title area of the report page is missing")

    # The toolbar is rendered twice (desktop and mobile); both must offer the same tools.
    toolbars = [
        [(_text(tool), _is_disabled(tool)) for tool in bar.select("a")]
        for bar in title.select(".fs-tools")
    ]
    tools = toolbars[0] if toolbars else []
    if any(toolbar != tools for toolbar in toolbars):
        raise _UnrecognizedPageError(f"Report page toolbars disagree: {toolbars}")

    buttons = [(_text(el.extract()), _is_disabled(el)) for el in alert.select("button")]
    notice = _text(alert)
    if not notice and not buttons and not tools:
        return ReportState.LOCKED
    if notice == _DRAFT_NOTICE and buttons == [(_SUBMIT, False)]:
        if tools == [(_EDIT, False), (_DELETE, False)]:
            return ReportState.DRAFT
        if tools == [(_EDIT, False)]:
            return ReportState.WITHDRAWN_DRAFT
    if notice == _SUBMITTED_NOTICE and not tools:
        if buttons == [(_WITHDRAW, False)]:
            return ReportState.SUBMITTED_WITHDRAWABLE
        if buttons == [(_WITHDRAW, True)]:
            return ReportState.SUBMITTED_NOT_WITHDRAWABLE
    raise _UnrecognizedPageError(
        f"Report page notice {notice!r}, buttons {buttons} and tools {tools} do not fit together"
    )


def _is_disabled(element: Tag) -> bool:
    return element.has_attr("disabled") or "disabled" in element.get("class", [])


def _text(element: Tag) -> str:
    return element.get_text(" ", strip=True).strip("() ")

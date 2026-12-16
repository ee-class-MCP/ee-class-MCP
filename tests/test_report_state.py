"""Offline tests for detecting the submission state of an assignment from page HTML (#46)."""

from pathlib import Path

import pytest
from bs4 import BeautifulSoup

from eeclass_mcp.client.protocol import (
    AssignmentAlreadySubmittedError,
    AssignmentNotEditableError,
    AssignmentSubmissionAction,
    DraftNotDeletableError,
    EeClassClientError,
    NotGroupLeaderError,
    OperationAvailability,
    ReportState,
    ReportStateResult,
)
from eeclass_mcp.client.report_state import detect_report_state

FIXTURES_DIR = Path(__file__).parent / "fixtures"

SAVE = AssignmentSubmissionAction.SAVE_DRAFT
SUBMIT = AssignmentSubmissionAction.SUBMIT
WITHDRAW = AssignmentSubmissionAction.WITHDRAW
DELETE = AssignmentSubmissionAction.DELETE_DRAFT

YES = OperationAvailability.AVAILABLE
NO = OperationAvailability.UNAVAILABLE
READ_REPORT = OperationAvailability.NEEDS_REPORT_PAGE


def _load(name: str) -> str:
    return (FIXTURES_DIR / name).read_text(encoding="utf-8")


def _detect(name: str) -> ReportStateResult:
    return detect_report_state(_load(name))


def _availability(result: ReportStateResult) -> dict[AssignmentSubmissionAction, str]:
    return {action: check.availability for action, check in result.operations.items()}


def test_fr001_not_submitted_homework_page() -> None:
    result = _detect("course_homework_76640_not_submitted.html")

    assert result.state is ReportState.NOT_SUBMITTED
    assert result.report_id is None
    assert _availability(result) == {SAVE: YES, SUBMIT: YES, WITHDRAW: NO, DELETE: NO}


def test_fr002_deletable_draft_report_page() -> None:
    result = _detect("homework_report_76640_draft.html")

    assert result.state is ReportState.DRAFT
    assert result.report_id == "1898030"
    assert _availability(result) == {SAVE: YES, SUBMIT: YES, WITHDRAW: NO, DELETE: YES}


def test_fr003_withdrawable_submission_report_page() -> None:
    result = _detect("homework_report_76598_submitted.html")

    assert result.state is ReportState.SUBMITTED_WITHDRAWABLE
    assert result.report_id == "1896773"
    assert _availability(result) == {SAVE: NO, SUBMIT: NO, WITHDRAW: YES, DELETE: NO}


def test_fr004_graded_report_page() -> None:
    result = _detect("homework_report_73959_submitted.html")

    assert result.state is ReportState.SUBMITTED_NOT_WITHDRAWABLE
    assert result.report_id == "1850078"
    assert _availability(result) == {SAVE: NO, SUBMIT: NO, WITHDRAW: NO, DELETE: NO}


def test_fr005_withdrawn_report_page() -> None:
    result = _detect("homework_report_76598_withdrawn.html")

    assert result.state is ReportState.WITHDRAWN_DRAFT
    assert result.report_id == "1896773"
    assert _availability(result) == {SAVE: YES, SUBMIT: YES, WITHDRAW: NO, DELETE: NO}


@pytest.mark.parametrize(
    "name", ["course_homework_75556_locked.html", "homework_report_75556_locked.html"]
)
def test_fr006_locked_pages(name: str) -> None:
    result = _detect(name)

    assert result.state is ReportState.LOCKED
    assert result.report_id == "1855108"
    assert _availability(result) == {SAVE: NO, SUBMIT: NO, WITHDRAW: NO, DELETE: NO}


def test_fr007_group_assignment_non_leader() -> None:
    result = _detect("course_homework_77063_non_leader.html")

    assert result.state is ReportState.NOT_GROUP_LEADER
    assert result.report_id is None
    assert _availability(result) == {SAVE: NO, SUBMIT: NO, WITHDRAW: NO, DELETE: NO}


def test_fr008_expired_without_late_submission() -> None:
    result = _detect("course_homework_74049_expired.html")

    assert result.state is ReportState.EXPIRED
    assert result.report_id is None
    assert _availability(result) == {SAVE: NO, SUBMIT: NO, WITHDRAW: NO, DELETE: NO}


def test_fr009_draft_homework_page_defers_deletion_to_report_page() -> None:
    result = _detect("course_homework_76640_draft.html")

    assert result.state is ReportState.DRAFT_UNCONFIRMED
    assert result.report_id == "1898030"
    assert _availability(result) == {SAVE: YES, SUBMIT: YES, WITHDRAW: NO, DELETE: READ_REPORT}


def test_fr009_submitted_homework_page_defers_withdrawal_to_report_page() -> None:
    result = _detect("course_homework_73959_submitted.html")

    assert result.state is ReportState.SUBMITTED_UNCONFIRMED
    assert result.report_id == "1850078"
    assert _availability(result) == {SAVE: NO, SUBMIT: NO, WITHDRAW: READ_REPORT, DELETE: NO}


@pytest.mark.parametrize(
    ("name", "save", "submit", "withdraw", "delete"),
    [
        (
            "course_homework_76640_not_submitted.html",
            None,
            None,
            AssignmentNotEditableError,
            DraftNotDeletableError,
        ),
        ("homework_report_76640_draft.html", None, None, AssignmentNotEditableError, None),
        (
            "homework_report_76598_withdrawn.html",
            None,
            None,
            AssignmentNotEditableError,
            DraftNotDeletableError,
        ),
        (
            "homework_report_76598_submitted.html",
            AssignmentAlreadySubmittedError,
            AssignmentAlreadySubmittedError,
            None,
            DraftNotDeletableError,
        ),
        (
            "homework_report_73959_submitted.html",
            AssignmentNotEditableError,
            AssignmentNotEditableError,
            AssignmentNotEditableError,
            DraftNotDeletableError,
        ),
        (
            "course_homework_75556_locked.html",
            AssignmentNotEditableError,
            AssignmentNotEditableError,
            AssignmentNotEditableError,
            DraftNotDeletableError,
        ),
        (
            "course_homework_71213.html",
            AssignmentNotEditableError,
            AssignmentNotEditableError,
            AssignmentNotEditableError,
            DraftNotDeletableError,
        ),
        (
            "homework_report_75556_locked.html",
            AssignmentNotEditableError,
            AssignmentNotEditableError,
            AssignmentNotEditableError,
            DraftNotDeletableError,
        ),
        (
            "course_homework_74049_expired.html",
            AssignmentNotEditableError,
            AssignmentNotEditableError,
            AssignmentNotEditableError,
            DraftNotDeletableError,
        ),
        (
            "course_homework_77063_non_leader.html",
            NotGroupLeaderError,
            NotGroupLeaderError,
            NotGroupLeaderError,
            NotGroupLeaderError,
        ),
        ("course_homework_76640_draft.html", None, None, AssignmentNotEditableError, None),
        # Submitted, but whether "already submitted" or "not editable" applies to saving depends
        # on the withdraw button, which only the report page shows.
        ("course_homework_73959_submitted.html", None, None, None, DraftNotDeletableError),
    ],
)
def test_fr010_error_for_each_unavailable_operation(
    name: str,
    save: type[EeClassClientError] | None,
    submit: type[EeClassClientError] | None,
    withdraw: type[EeClassClientError] | None,
    delete: type[EeClassClientError] | None,
) -> None:
    errors = {action: check.error for action, check in _detect(name).operations.items()}

    assert errors == {SAVE: save, SUBMIT: submit, WITHDRAW: withdraw, DELETE: delete}


@pytest.mark.parametrize(
    ("name", "buttons"),
    [
        ("course_homework_76640_not_submitted.html", {SAVE: "交作業", SUBMIT: "交作業"}),
        (
            "homework_report_76640_draft.html",
            {SAVE: "編輯", SUBMIT: "繳交", DELETE: "刪除"},
        ),
        ("homework_report_76598_withdrawn.html", {SAVE: "編輯", SUBMIT: "繳交"}),
        (
            "course_homework_76640_draft.html",
            {
                SAVE: "檢視 / 修改我的作業",
                SUBMIT: "檢視 / 修改我的作業",
                DELETE: "檢視 / 修改我的作業",
            },
        ),
        ("course_homework_73959_submitted.html", {WITHDRAW: "檢視 / 修改我的作業"}),
        ("homework_report_76598_submitted.html", {WITHDRAW: "收回作業"}),
        ("homework_report_73959_submitted.html", {}),
        ("course_homework_75556_locked.html", {}),
        ("course_homework_71213.html", {}),
        ("homework_report_75556_locked.html", {}),
        ("course_homework_77063_non_leader.html", {}),
        ("course_homework_74049_expired.html", {}),
    ],
)
def test_fr013_button_to_press(name: str, buttons: dict[AssignmentSubmissionAction, str]) -> None:
    operations = _detect(name).operations

    assert {action: check.button for action, check in operations.items() if check.button} == buttons


def _assert_unknown(html: str) -> None:
    result = detect_report_state(html)

    assert result.state is ReportState.UNKNOWN
    assert result.reason
    assert _availability(result) == {SAVE: NO, SUBMIT: NO, WITHDRAW: NO, DELETE: NO}
    assert {check.error for check in result.operations.values()} == {EeClassClientError}


LOGIN_PAGE = (
    "<html><body class='body-index body-layout-login' data-page-id='index.login'>"
    "<form><input name='account'><button>登入</button></form></body></html>"
)


@pytest.mark.parametrize("html", ["", "   ", "媒體不存在", "<html></html>", LOGIN_PAGE])
def test_fr011_other_html_is_unknown(html: str) -> None:
    _assert_unknown(html)


@pytest.mark.parametrize(
    "name",
    [
        "filedownload_forbidden.html",
        "course_40286.html",
        "course_homeworkList_40286.html",
        "homework_editReport_76640_create.html",
        "homework_editReport_76598_edit.html",
    ],
)
def test_fr011_other_ee_class_pages_are_unknown(name: str) -> None:
    _assert_unknown(_load(name))


def _replace(html: str, old: str, new: str, count: int) -> str:
    assert html.count(old) == count
    return html.replace(old, new)


NOT_SUBMITTED_PAGE = "course_homework_76640_not_submitted.html"
DRAFT_PAGE = "course_homework_76640_draft.html"
NON_LEADER_PAGE = "course_homework_77063_non_leader.html"
BUTTON_AREA = "<div   class='text-center fs-margin-default'   >"
NON_LEADER_HINT = "( 此作業為小組作業，只有組長能夠繳交 )"


@pytest.mark.parametrize(
    ("name", "old", "new"),
    [
        pytest.param(
            NOT_SUBMITTED_PAGE, "<span class='text '>交作業", "<span>Submit", id="unknown-button"
        ),
        pytest.param(NOT_SUBMITTED_PAGE, BUTTON_AREA, "<div>", id="no-button"),
        pytest.param(
            NOT_SUBMITTED_PAGE,
            BUTTON_AREA,
            BUTTON_AREA + "<a class='btn'>檢視我的作業</a>",
            id="two-buttons",
        ),
        pytest.param(NON_LEADER_PAGE, NON_LEADER_HINT, "( 其他原因 )", id="unknown-hint"),
        pytest.param(NON_LEADER_PAGE, NON_LEADER_HINT, "", id="disabled-without-hint"),
        pytest.param(NON_LEADER_PAGE, "btn-primary disabled", "btn-primary", id="enabled-but-hint"),
        pytest.param(DRAFT_PAGE, "/homework/report/1898030/", "####", id="no-report-link"),
        pytest.param(DRAFT_PAGE, "(作業編輯中，尚未繳交)", "(其他提示)", id="unknown-notice"),
        pytest.param(DRAFT_PAGE, "檢視 / 修改我的作業", "交作業", id="draft-without-report"),
    ],
)
def test_fr011_unexpected_homework_page_is_unknown(name: str, old: str, new: str) -> None:
    _assert_unknown(_replace(_load(name), old, new, 1))


DRAFT_REPORT = "homework_report_76640_draft.html"
GRADED_REPORT = "homework_report_73959_submitted.html"
LOCKED_REPORT = "homework_report_75556_locked.html"


@pytest.mark.parametrize(
    ("name", "old", "new", "count"),
    [
        pytest.param(DRAFT_REPORT, "<span class='text '>編輯", "<span>", 2, id="no-edit"),
        pytest.param(DRAFT_REPORT, "作業編輯中，尚未繳交", "", 1, id="buttons-without-notice"),
        pytest.param(DRAFT_REPORT, "作業編輯中，尚未繳交", "此作業已繳交", 1, id="mismatch"),
        pytest.param(DRAFT_REPORT, "作業編輯中，尚未繳交", "其他提示", 1, id="unknown-notice"),
        pytest.param(
            DRAFT_REPORT, "<span class='text '>繳交", "<span>收回作業", 1, id="wrong-button"
        ),
        pytest.param(
            DRAFT_REPORT,
            '"btn  btn-primary"',
            '"btn btn-primary disabled"',
            1,
            id="submit-disabled",
        ),
        pytest.param(
            DRAFT_REPORT, 'class="btn  btn-primary"', "disabled", 1, id="submit-disabled-attribute"
        ),
        pytest.param(
            DRAFT_REPORT,
            "</a></li> <li ><span class='delimiter'></span><a ",
            "</a></li> <li ><a class='disabled' ",
            2,
            id="delete-disabled",
        ),
        pytest.param(
            DRAFT_REPORT,
            "<div class='fs-mobile-tools clearfix'>",
            "<div><span class='fs-tools'><a>編輯</a></span>",
            1,
            id="toolbars-disagree",
        ),
        pytest.param(
            GRADED_REPORT, "<span class='text '>收回作業", "<span>", 1, id="no-withdraw-button"
        ),
        pytest.param(
            LOCKED_REPORT, "app-homework_report-xbox_alert", "renamed", 1, id="no-notice-module"
        ),
        pytest.param(
            LOCKED_REPORT, "app-homework_report-xbox_title", "renamed", 1, id="no-title-module"
        ),
    ],
)
def test_fr011_inconsistent_report_page_is_unknown(
    name: str, old: str, new: str, count: int
) -> None:
    _assert_unknown(_replace(_load(name), old, new, count))


MISLEADING_CONTENT = """
<div>(作業編輯中，尚未繳交) 此作業已繳交 收回作業 刪除 編輯 繳交 交作業 檢視我的作業</div>
<div class='fs-text-notice text-center'>(作業編輯中，尚未繳交)</div>
<div class='alert alert-info'>此作業已繳交 <button class='btn'>收回作業</button></div>
<span class='fs-tools'><ul><li><a href='#'>編輯</a></li><li><a href='#'>刪除</a></li></ul></span>
<div class='text-center fs-margin-default'><a class='btn' href='####'>交作業</a></div>
<div class='fs-p fs-hint text-center'>( 此作業為小組作業，只有組長能夠繳交 )</div>
"""


@pytest.mark.parametrize(
    ("name", "content_selector"),
    [
        ("course_homework_76640_not_submitted.html", ".fs-description dl"),
        ("course_homework_76640_draft.html", ".fs-description dl"),
        ("course_homework_73959_submitted.html", ".fs-description dl"),
        ("course_homework_75556_locked.html", ".fs-description dl"),
        ("course_homework_71213.html", ".fs-description dl"),
        ("course_homework_77063_non_leader.html", ".fs-description dl"),
        ("course_homework_74049_expired.html", ".fs-description dl"),
        ("homework_report_76640_draft.html", ".app-homework_report-xbox_doc"),
        ("homework_report_76598_submitted.html", ".app-homework_report-xbox_doc"),
        ("homework_report_73959_submitted.html", ".app-homework_report-xbox_doc"),
        ("homework_report_76598_withdrawn.html", ".app-homework_report-xbox_doc"),
        ("homework_report_75556_locked.html", ".app-homework_report-xbox_doc"),
    ],
)
def test_fr014_state_wording_in_content_is_ignored(name: str, content_selector: str) -> None:
    soup = BeautifulSoup(_load(name), "lxml")
    container = soup.select_one(content_selector)
    assert container is not None
    container.append(BeautifulSoup(f"<dd>{MISLEADING_CONTENT}</dd>", "html.parser"))
    html = str(soup)
    assert html.count("只有組長能夠繳交") > _load(name).count("只有組長能夠繳交")

    expected = _detect(name)
    assert expected.state is not ReportState.UNKNOWN
    assert detect_report_state(html) == expected


def test_fr009_unrelated_button_next_to_the_assignment_button_is_ignored() -> None:
    # This real page also offers "已交名單 (16)" beside "檢視 / 修改我的作業".
    result = _detect("course_homework_75575.html")

    assert result.state is ReportState.SUBMITTED_UNCONFIRMED
    assert result.report_id == "1857908"


@pytest.mark.parametrize(
    ("old", "new"),
    [
        pytest.param("<div class='number'>10</div>", "<div class='number'>-</div>", id="no-score"),
        pytest.param("<span class='text '>批改結果", "<span>其他", id="no-result-link"),
    ],
)
def test_fr011_no_assignment_button_and_not_graded_is_unknown(old: str, new: str) -> None:
    _assert_unknown(_replace(_load("course_homework_71213.html"), old, new, 1))


def test_fr006_graded_homework_page_without_assignment_button_is_locked() -> None:
    result = _detect("course_homework_71213.html")

    assert result.state is ReportState.LOCKED
    assert result.report_id == "1842020"
    assert _availability(result) == {SAVE: NO, SUBMIT: NO, WITHDRAW: NO, DELETE: NO}

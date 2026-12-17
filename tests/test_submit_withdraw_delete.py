"""Offline tests for submitting, withdrawing and deleting a draft (spec 009).

``FakeSite`` serves the de-identified fixtures and stands in for the browser that presses a button;
the form itself is the ``FakeForm`` of the spec 008 tests.
"""

import asyncio
import http.server
import inspect
import re
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from bs4 import BeautifulSoup
from playwright.async_api import Browser, Page, Route, async_playwright
from playwright.async_api import Error as PlaywrightError

from eeclass_mcp.client.browser_form import open_and_press, press_report_button
from eeclass_mcp.client.http_client import HttpxEeClassClient
from eeclass_mcp.client.protocol import (
    AssignmentAlreadySubmittedError,
    AssignmentNotEditableError,
    AssignmentSubmissionAction,
    AssignmentSubmissionResult,
    AttachmentFileNotFoundError,
    AttachmentPolicyRequiredError,
    AttachmentTooLargeError,
    AuthenticationError,
    DraftNotDeletableError,
    EeClassClient,
    EeClassClientError,
    EmptySubmissionError,
    ExistingAttachmentPolicy,
    NotGroupLeaderError,
    ReportState,
    SessionExpiredError,
    SubmissionAttachment,
)
from eeclass_mcp.client.report_actions import delete_draft, submit, withdraw
from eeclass_mcp.client.report_form import (
    FormAttachment,
    PressOutcome,
    read_report_contents,
    text_to_content_html,
)
from eeclass_mcp.client.save_draft import save_draft
from eeclass_mcp.config import Settings
from eeclass_mcp.models.assignment import AssignmentStatus
from live_submission import (
    CONTENTS_TEST_TEXT,
    CONTENTS_TEST_TITLE,
    require_live_assignment_id,
    run_contents_scenario,
    run_delete_scenario,
    run_submit_scenario,
)
from test_save_draft import (
    BASE,
    CountingAuth,
    FakeBrowser,
    FakeForm,
    FakePages,
    fixture,
    http_client,
    small_file,
)

ASSIGNMENT = "/course/homework/76640"
REPORT = "/homework/report/1898030/"

DRAFT = {
    ASSIGNMENT: fixture("course_homework_76640_draft.html"),
    REPORT: fixture("homework_report_76640_draft.html"),
}
NOT_SUBMITTED = {ASSIGNMENT: fixture("course_homework_76640_not_submitted.html")}


class FakeSite(FakePages):
    """Pages that change to ``after`` when a button is pressed."""

    def __init__(
        self,
        pages: dict[str, str] | None = None,
        after: dict[str, str] | None = None,
        outcome: PressOutcome | Exception | None = None,
    ) -> None:
        super().__init__(dict(pages or {}))
        self.after = after or {}
        self.outcome = outcome or PressOutcome()
        self.pressed: list[tuple[str, str, str]] = []
        self.browser = FakeBrowser(FakeForm())

    async def press(self, page_path: str, button: str, confirm_text: str) -> PressOutcome:
        self.pressed.append((page_path, button, confirm_text))
        if isinstance(self.outcome, Exception):
            raise self.outcome
        self.pages |= self.after
        return self.outcome


async def run_submit(
    site: FakeSite, assignment_id: str = "76640", **kwargs: object
) -> AssignmentSubmissionResult:
    return await submit(site.get_html, site.browser.open_form, site.press, assignment_id, **kwargs)


async def run_withdraw(site: FakeSite, assignment_id: str = "76640") -> AssignmentSubmissionResult:
    return await withdraw(site.get_html, site.press, assignment_id)


async def run_delete(site: FakeSite, assignment_id: str = "76640") -> AssignmentSubmissionResult:
    return await delete_draft(site.get_html, site.press, assignment_id)


async def run_write_and_submit(
    site: FakeSite, assignment_id: str = "76640"
) -> AssignmentSubmissionResult:
    return await run_submit(site, assignment_id, content="x")


Run = Callable[..., Awaitable[AssignmentSubmissionResult]]
ALL_RUNS = [run_submit, run_write_and_submit, run_withdraw, run_delete]


# --- FR-012: assignment_id and authentication ---


@pytest.mark.parametrize("run", ALL_RUNS)
@pytest.mark.parametrize("bad_id", ["", "../1", "1/2", "１２", "12a", 12, None])
async def test_fr012_non_digit_assignment_id_raises_before_network(
    run: Run, bad_id: object
) -> None:
    site = FakeSite()
    with pytest.raises(ValueError):
        await run(site, bad_id)
    assert (site.requests, site.browser.opened, site.pressed) == ([], [], [])


@pytest.mark.parametrize("run", ALL_RUNS)
@pytest.mark.parametrize("error", [AuthenticationError, SessionExpiredError])
async def test_fr012_auth_errors_propagate_without_pressing(
    run: Run, error: type[Exception], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def failing_get_html(path: str) -> str:
        raise error("login required")

    site = FakeSite()
    monkeypatch.setattr(site, "get_html", failing_get_html)
    with pytest.raises(error):
        await run(site)
    assert (site.browser.opened, site.pressed) == ([], [])


@pytest.mark.parametrize("run", ALL_RUNS)
async def test_fr012_login_page_is_not_taken_as_assignment_page(run: Run) -> None:
    login = "<html><body class='body-index-login'><form id='login_form'></form></body></html>"
    site = FakeSite({ASSIGNMENT: login})
    with pytest.raises(EeClassClientError):
        await run(site)
    assert (site.browser.opened, site.pressed) == ([], [])


# --- FR-003: local input checks before any request ---


async def test_fr003_missing_file_or_directory_raises_before_network(tmp_path: Path) -> None:
    site = FakeSite(DRAFT)
    for path in (tmp_path / "missing.pdf", tmp_path):
        with pytest.raises(AttachmentFileNotFoundError):
            await run_submit(site, file_paths=[path])
    assert (site.requests, site.pressed) == ([], [])


async def test_fr003_file_over_500_mib_raises_before_network(tmp_path: Path) -> None:
    big = tmp_path / "big.bin"
    with big.open("wb") as handle:
        handle.truncate(524288001)
    site = FakeSite(DRAFT)
    with pytest.raises(AttachmentTooLargeError):
        await run_submit(site, file_paths=[small_file(tmp_path), big])
    assert (site.requests, site.pressed) == ([], [])


async def test_fr003_bad_argument_types_raise_before_network(tmp_path: Path) -> None:
    site = FakeSite(DRAFT)
    with pytest.raises(TypeError):
        await run_submit(site, file_paths=str(small_file(tmp_path)))
    with pytest.raises(ValueError):
        await run_submit(site, existing_attachment_policy="merge")
    assert (site.requests, site.pressed) == ([], [])


# --- FR-004: state check before pressing anything ---

SUBMITTED_ASSIGNMENT = fixture("course_homework_73959_submitted.html")
SUBMITTED_REPORT = "/homework/report/1850078/"
WITHDRAWABLE = {
    ASSIGNMENT: SUBMITTED_ASSIGNMENT,
    SUBMITTED_REPORT: fixture("homework_report_76598_submitted.html"),
}
GRADED = {
    ASSIGNMENT: SUBMITTED_ASSIGNMENT,
    SUBMITTED_REPORT: fixture("homework_report_73959_submitted.html"),
}
WITHDRAWN = {
    ASSIGNMENT: DRAFT[ASSIGNMENT],
    REPORT: fixture("homework_report_76598_withdrawn.html").replace("1896773", "1898030"),
}
LOCKED = {ASSIGNMENT: fixture("course_homework_75556_locked.html")}
GRADED_NO_BUTTON = {ASSIGNMENT: fixture("course_homework_71213.html")}
EXPIRED = {ASSIGNMENT: fixture("course_homework_74049_expired.html")}
NON_LEADER = {ASSIGNMENT: fixture("course_homework_77063_non_leader.html")}


@pytest.mark.parametrize(
    ("runs", "pages", "error"),
    [
        ([run_submit, run_write_and_submit], WITHDRAWABLE, AssignmentAlreadySubmittedError),
        ([run_submit, run_write_and_submit, run_withdraw], GRADED, AssignmentNotEditableError),
        ([run_submit, run_write_and_submit, run_withdraw], LOCKED, AssignmentNotEditableError),
        (
            [run_submit, run_write_and_submit, run_withdraw],
            GRADED_NO_BUTTON,
            AssignmentNotEditableError,
        ),
        ([run_submit, run_write_and_submit, run_withdraw], EXPIRED, AssignmentNotEditableError),
        ([run_withdraw], NOT_SUBMITTED, AssignmentNotEditableError),
        ([run_withdraw], DRAFT, AssignmentNotEditableError),
        ([run_withdraw], WITHDRAWN, AssignmentNotEditableError),
        ([run_delete], NOT_SUBMITTED, DraftNotDeletableError),
        ([run_delete], WITHDRAWN, DraftNotDeletableError),
        ([run_delete], WITHDRAWABLE, DraftNotDeletableError),
        ([run_delete], GRADED, DraftNotDeletableError),
        ([run_delete], LOCKED, DraftNotDeletableError),
        ([run_delete], EXPIRED, DraftNotDeletableError),
        (ALL_RUNS, NON_LEADER, NotGroupLeaderError),
    ],
)
async def test_fr004_unavailable_state_raises_without_pressing(
    runs: list[Run], pages: dict[str, str], error: type[Exception]
) -> None:
    for run in runs:
        site = FakeSite(pages)
        with pytest.raises(error):
            await run(site)
        assert (site.browser.opened, site.pressed) == ([], []), run.__name__


@pytest.mark.parametrize("run", ALL_RUNS)
async def test_fr004_unrecognised_page_raises_client_error_with_reason(run: Run) -> None:
    site = FakeSite({ASSIGNMENT: fixture("dashboard.html")})
    with pytest.raises(EeClassClientError, match="Not an assignment page") as raised:
        await run(site)
    assert type(raised.value) is EeClassClientError
    assert (site.browser.opened, site.pressed) == ([], [])


# --- FR-001: submit the saved draft as it is ---

SUBMITTED = {
    ASSIGNMENT: SUBMITTED_ASSIGNMENT.replace("1850078", "1898030"),
    REPORT: fixture("homework_report_76598_submitted.html").replace("1896773", "1898030"),
}
SUBMIT_PRESS = (REPORT, "繳交", "確定要送出繳交?")
ATTACHMENT = "submission_76598.zip"


@pytest.mark.parametrize("before", [DRAFT, WITHDRAWN], ids=["draft", "withdrawn"])
@pytest.mark.parametrize("kwargs", [{}, {"title": "", "file_paths": []}], ids=["omitted", "empty"])
async def test_fr001_direct_submit_hands_in_the_saved_draft(
    before: dict[str, str], kwargs: dict[str, object]
) -> None:
    site = FakeSite(before, after=SUBMITTED)

    result = await run_submit(site, **kwargs)

    assert site.browser.opened == []
    assert site.pressed == [SUBMIT_PRESS]
    assert result.assignment_id == "76640"
    assert result.action is AssignmentSubmissionAction.SUBMIT
    assert result.status is AssignmentStatus.SUBMITTED
    assert result.can_delete_draft is False
    # Read from the submitted page (homework_report_76598_submitted.html).
    assert result.report_id == "1898030"
    assert result.title == "使用者01_BA3 code 暫存區"
    assert result.content == ""
    assert [a.filename for a in result.attachments] == [ATTACHMENT]


# --- FR-002: write first, then submit ---


@pytest.mark.parametrize(
    ("before", "opened"),
    [
        (NOT_SUBMITTED | {REPORT: DRAFT[REPORT]}, (ASSIGNMENT, "交作業")),
        (DRAFT, (REPORT, "編輯")),
        (WITHDRAWN, (REPORT, "編輯")),
    ],
    ids=["not-submitted", "draft", "withdrawn"],
)
async def test_fr002_content_is_saved_before_submitting(
    before: dict[str, str], opened: tuple[str, str]
) -> None:
    site = FakeSite(before, after=SUBMITTED)
    if before is WITHDRAWN:
        site.browser.form.attachments = [FormAttachment("1", ATTACHMENT)]

    result = await run_submit(site, title="新標題", content="新內容")

    assert site.browser.opened == [opened]
    assert site.browser.form.calls == ["set_title", "set_content", "save"]
    assert site.pressed == [SUBMIT_PRESS]
    assert result.action is AssignmentSubmissionAction.SUBMIT
    assert result.status is AssignmentStatus.SUBMITTED
    assert result.can_delete_draft is False
    assert [a.filename for a in result.attachments] == [ATTACHMENT]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"title": "新標題"},
        {"content": ""},
        {"files": ["new.pdf"], "existing_attachment_policy": "keep_and_add"},
        {"files": ["new.pdf"], "existing_attachment_policy": "replace_all"},
    ],
    ids=["title", "clear-content", "keep", "replace"],
)
async def test_fr002_submit_writes_the_same_form_as_saving_a_draft(
    tmp_path: Path, kwargs: dict[str, object]
) -> None:
    arguments = dict(kwargs)
    if names := arguments.pop("files", None):
        arguments["file_paths"] = [small_file(tmp_path, name) for name in names]

    def filled_form() -> FakeForm:
        return FakeForm("舊標題", "舊內容", [FormAttachment("1", ATTACHMENT)])

    saving = FakeSite(WITHDRAWN)
    saving.browser.form = filled_form()
    await save_draft(saving.get_html, saving.browser.open_form, "76640", **arguments)
    submitting = FakeSite(WITHDRAWN, after=SUBMITTED)
    submitting.browser.form = filled_form()
    await run_submit(submitting, **arguments)

    assert await submitting.browser.form.read() == await saving.browser.form.read()
    assert submitting.browser.form.calls == saving.browser.form.calls
    assert submitting.pressed == [SUBMIT_PRESS]


# --- FR-003: nothing is written or pressed when the input would be refused ---


async def test_fr003_direct_submit_without_a_draft_is_empty() -> None:
    site = FakeSite(NOT_SUBMITTED)
    with pytest.raises(EmptySubmissionError):
        await run_submit(site)
    assert (site.browser.opened, site.pressed) == ([], [])


async def test_fr003_direct_submit_of_an_empty_draft_is_empty() -> None:
    empty = DRAFT[REPORT].replace("<div>test</div>", "")
    site = FakeSite(DRAFT | {REPORT: empty})
    with pytest.raises(EmptySubmissionError):
        await run_submit(site)
    assert site.pressed == []


async def test_fr003_direct_submit_of_an_image_only_draft_is_not_empty() -> None:
    image = DRAFT[REPORT].replace("<div>test</div>", "<img src='/sysdata/x.png'>")
    site = FakeSite(DRAFT | {REPORT: image}, after=SUBMITTED)
    await run_submit(site)
    assert site.pressed == [SUBMIT_PRESS]


async def test_fr003_title_only_on_an_unsubmitted_assignment_is_empty() -> None:
    site = FakeSite(NOT_SUBMITTED)
    with pytest.raises(EmptySubmissionError):
        await run_submit(site, title="只有標題")
    assert (site.browser.form.calls, site.pressed) == ([], [])


async def test_fr003_new_files_without_policy_change_nothing(tmp_path: Path) -> None:
    site = FakeSite(WITHDRAWN)
    old = [FormAttachment("1", ATTACHMENT)]
    site.browser.form = FakeForm("舊標題", "舊內容", old)
    with pytest.raises(AttachmentPolicyRequiredError):
        await run_submit(site, title="新", content="新", file_paths=[small_file(tmp_path)])
    assert (site.browser.form.calls, site.pressed) == ([], [])
    assert site.browser.form.attachments == old


# --- FR-005: withdraw ---


async def test_fr005_withdraw_returns_the_draft_shown_after_withdrawing() -> None:
    site = FakeSite(SUBMITTED, after=WITHDRAWN)
    before = read_report_contents(SUBMITTED[REPORT])

    result = await run_withdraw(site)

    assert site.pressed == [(REPORT, "收回作業", "收回作業繼續修改?")]
    assert result.action is AssignmentSubmissionAction.WITHDRAW
    assert result.status is AssignmentStatus.DRAFTED
    assert result.can_delete_draft is False
    assert result.report_id == "1898030"
    assert (result.title, result.content) == (before.title, before.content)
    assert [a.filename for a in result.attachments] == [ATTACHMENT]


# --- FR-006: delete the draft ---


@pytest.mark.parametrize("after", [NOT_SUBMITTED, EXPIRED], ids=["open", "past-deadline"])
async def test_fr006_delete_returns_not_submitted_without_report(after: dict[str, str]) -> None:
    site = FakeSite(DRAFT, after=after)

    result = await run_delete(site)

    assert site.pressed == [(REPORT, "刪除", "確定要刪除嗎?")]
    assert result.action is AssignmentSubmissionAction.DELETE_DRAFT
    assert result.status is AssignmentStatus.NOT_SUBMITTED
    assert (result.report_id, result.title, result.content) == (None, None, None)
    assert result.attachments == []
    assert result.can_delete_draft is False


# --- FR-009: only the state read afterwards decides ---

ACTIONS = [
    (run_submit, DRAFT, SUBMITTED, "draft"),
    (run_withdraw, SUBMITTED, WITHDRAWN, "submitted_withdrawable"),
    (run_delete, DRAFT, NOT_SUBMITTED, "draft_unconfirmed"),
]


@pytest.mark.parametrize(("run", "before", "after", "state"), ACTIONS)
async def test_fr009_matching_state_is_success_even_if_the_page_did_not_move(
    run: Run, before: dict[str, str], after: dict[str, str], state: str
) -> None:
    site = FakeSite(before, after=after, outcome=PressOutcome(note="the page did not move on"))
    await run(site)
    assert len(site.pressed) == 1


@pytest.mark.parametrize(("run", "before", "after", "state"), ACTIONS)
async def test_fr009_unchanged_state_is_an_error_naming_the_state(
    run: Run, before: dict[str, str], after: dict[str, str], state: str
) -> None:
    site = FakeSite(before, outcome=PressOutcome(note="the page did not move on"))
    with pytest.raises(EeClassClientError, match=rf"\b{state}\b.*the page did not move on"):
        await run(site)
    assert len(site.pressed) == 1


async def test_fr009_withdraw_into_a_deletable_draft_is_not_the_expected_state() -> None:
    site = FakeSite(SUBMITTED, after=DRAFT)
    with pytest.raises(EeClassClientError, match=r"\bdraft\b"):
        await run_withdraw(site)


# --- FR-008 / FR-009: an alert after the confirmation is never a success ---


@pytest.mark.parametrize(("run", "before", "after", "state"), ACTIONS)
async def test_fr008_alert_after_confirming_raises_with_its_text_and_the_state(
    run: Run, before: dict[str, str], after: dict[str, str], state: str
) -> None:
    site = FakeSite(before, outcome=PressOutcome(refusal="作業已截止，無法操作"))
    with pytest.raises(EeClassClientError, match="作業已截止，無法操作") as raised:
        await run(site)
    assert state in str(raised.value)
    assert len(site.pressed) == 1


async def test_fr008_alert_is_an_error_even_if_the_state_changed() -> None:
    site = FakeSite(DRAFT, after=SUBMITTED, outcome=PressOutcome(refusal="連線失敗"))
    with pytest.raises(EeClassClientError, match="連線失敗") as raised:
        await run_submit(site)
    assert "submitted_withdrawable" in str(raised.value)


# --- FR-010: saved but not submitted ---

SAVED_NOT_SUBMITTED = "內容已存成暫存、尚未繳交"


@pytest.mark.parametrize(
    ("outcome", "reason"),
    [
        (PressOutcome(refusal="作業已截止，無法繳交"), "作業已截止，無法繳交"),
        (PressOutcome(note="the page did not move on"), "the page did not move on"),
        (EeClassClientError("unexpected confirmation '其他視窗'"), "其他視窗"),
        (RuntimeError("browser gone"), "browser gone"),
    ],
    ids=["alert", "state-unchanged", "not-confirmed", "other-error"],
)
async def test_fr010_failed_submit_after_saving_says_content_is_saved(
    outcome: PressOutcome | Exception, reason: str
) -> None:
    site = FakeSite(NOT_SUBMITTED | {REPORT: DRAFT[REPORT]}, outcome=outcome)
    with pytest.raises(EeClassClientError) as raised:
        await run_submit(site, content="新內容")
    assert type(raised.value) is EeClassClientError
    for expected in (SAVED_NOT_SUBMITTED, "1898030", reason):
        assert expected in str(raised.value)
    # Neither restored nor deleted: one save, one press of 繳交, nothing else.
    assert site.browser.form.calls == ["set_content", "save"]
    assert site.pressed == [SUBMIT_PRESS]


async def test_fr010_direct_submit_retries_after_a_failed_submit() -> None:
    site = FakeSite(DRAFT, outcome=PressOutcome(refusal="忙碌中"))
    with pytest.raises(EeClassClientError):
        await run_submit(site, content="新內容")
    site.after, site.outcome = SUBMITTED, PressOutcome()
    assert (await run_submit(site)).status is AssignmentStatus.SUBMITTED


async def test_fr010_direct_submit_failure_does_not_claim_content_was_written() -> None:
    site = FakeSite(DRAFT, outcome=PressOutcome(refusal="忙碌中"))
    with pytest.raises(EeClassClientError) as raised:
        await run_submit(site)
    assert "內容已存" not in str(raised.value)


async def test_fr010_failed_write_does_not_press_submit_or_claim_it_was_saved(
    tmp_path: Path,
) -> None:
    site = FakeSite(NOT_SUBMITTED)
    site.browser.form.fail_upload = True
    with pytest.raises(EeClassClientError, match="upload failed") as raised:
        await run_submit(site, file_paths=[small_file(tmp_path)])
    assert "內容已存" not in str(raised.value)
    assert site.pressed == []


async def test_fr010_session_expired_before_pressing_keeps_its_type() -> None:
    site = FakeSite(DRAFT, outcome=SessionExpiredError("log in again"))
    with pytest.raises(SessionExpiredError, match=SAVED_NOT_SUBMITTED):
        await run_submit(site, content="新內容")


# --- FR-011: pressed, but the result could not be read ---

UNCONFIRMED = "已按下、結果未確認，請先查看作業狀態"


class LosingSite(FakeSite):
    """Every page request after the press fails with ``error`` (or returns a strange page)."""

    def __init__(self, pages: dict[str, str], error: Exception | None, **kwargs: object) -> None:
        super().__init__(pages, **kwargs)
        self.error = error

    async def get_html(self, path: str) -> str:
        if not self.pressed:
            return await super().get_html(path)
        if self.error is not None:
            raise self.error
        return fixture("dashboard.html")


@pytest.mark.parametrize(("run", "before"), [(a[0], a[1]) for a in ACTIONS])
@pytest.mark.parametrize(
    ("error", "expected_type"),
    [
        (httpx.ConnectError("no network"), EeClassClientError),
        (httpx.ReadTimeout(""), EeClassClientError),
        (EeClassClientError("HTTP 500"), EeClassClientError),
        (SessionExpiredError("expired"), SessionExpiredError),
        (AuthenticationError("rejected"), AuthenticationError),
        (None, EeClassClientError),
    ],
    ids=["disconnected", "timeout", "http-500", "expired", "login-rejected", "strange-page"],
)
async def test_fr011_unreadable_result_is_reported_as_unconfirmed(
    run: Run, before: dict[str, str], error: Exception | None, expected_type: type[Exception]
) -> None:
    site = LosingSite(before, error)
    with pytest.raises(EeClassClientError, match=UNCONFIRMED) as raised:
        await run(site)
    assert type(raised.value) is expected_type
    assert "尚未繳交" not in str(raised.value)
    assert len(site.pressed) == 1


async def test_fr011_unconfirmed_submit_after_saving_does_not_say_not_submitted() -> None:
    site = LosingSite(DRAFT, httpx.ConnectError("no network"))
    with pytest.raises(EeClassClientError, match=UNCONFIRMED) as raised:
        await run_submit(site, content="新內容")
    message = str(raised.value)
    assert "內容已存成暫存" in message
    assert "1898030" in message
    assert "尚未繳交" not in message


async def test_fr011_unconfirmed_result_still_reports_the_alert() -> None:
    site = LosingSite(
        DRAFT, httpx.ConnectError("no network"), outcome=PressOutcome(refusal="連線失敗")
    )
    with pytest.raises(EeClassClientError, match=UNCONFIRMED) as raised:
        await run_submit(site)
    assert "連線失敗" in str(raised.value)


async def test_fr010_connection_lost_while_writing_says_submit_was_not_pressed() -> None:
    class LosingAfterSave(FakeSite):
        async def get_html(self, path: str) -> str:
            if self.browser.form.saved:
                raise httpx.ConnectError("no network")
            return await super().get_html(path)

    site = LosingAfterSave(DRAFT)
    with pytest.raises(EeClassClientError, match="繳交 was not pressed.*no network") as raised:
        await run_submit(site, content="新內容")
    assert "內容已存" not in str(raised.value)
    assert site.pressed == []


# --- FR-007 / FR-008 / FR-009 in a real browser ---
# Local Chromium shows the de-identified report pages; nothing reaches ee-class. The site's own
# scripts (jQuery, fs.post) are not in the fixtures, so ``ON_CLICK`` replays what the inline click
# handlers of those pages do: confirm, then alert on refusal or move on.

ON_CLICK = """<script>
for (const el of document.querySelectorAll(
    '.app-homework_report-xbox_alert button, .app-homework_report-xbox_title .fs-tools a')) {
  el.addEventListener('click', (event) => {
    event.preventDefault();
    window.name += el.textContent.trim() + ';';
    SCRIPT
  });
}
</script></body>"""
# The site's script, style and image files are not in the fixtures; asking for them only costs time.
SITE_FILES = re.compile(r"<script[^>]*\bsrc=[^>]*>\s*</script>|<link\b[^>]*>|<img\b[^>]*>")


def clickable(report: str, script: str) -> str:
    return SITE_FILES.sub("", report).replace("</body>", ON_CLICK.replace("SCRIPT", script))


BUTTONS = [
    (DRAFT[REPORT], "繳交", "確定要送出繳交?"),
    (SUBMITTED[REPORT], "收回作業", "收回作業繼續修改?"),
    (DRAFT[REPORT], "刪除", "確定要刪除嗎?"),
]
each_button = pytest.mark.parametrize(
    ("report", "button", "text"), BUTTONS, ids=["submit", "withdraw", "delete"]
)


@pytest.fixture
async def page() -> AsyncIterator[Page]:
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        try:
            yield await browser.new_page()
        finally:
            await browser.close()


async def show(page: Page, report: str, script: str) -> None:
    """Show ``report`` at its usual address, running ``script`` when one of its buttons is hit."""

    async def handle(route: Route) -> None:
        path = route.request.url.removeprefix(BASE)
        if path == REPORT:
            body = clickable(report, script)
            await route.fulfill(body=body, content_type="text/html; charset=utf-8")
        elif path in ("/moved", "/course/homework/76640"):
            await route.fulfill(body="moved", content_type="text/html")
        else:
            await route.abort()

    await page.route("**/*", handle)
    await page.goto(f"{BASE}{REPORT}")


@each_button
async def test_fr007_expected_confirmation_is_accepted(
    page: Page, report: str, button: str, text: str
) -> None:
    await show(page, report, f"if (confirm('{text}')) {{ location.href = '/moved'; }}")
    outcome = await press_report_button(page, button, text, timeout_ms=5000)
    assert outcome == PressOutcome()
    assert page.url == f"{BASE}/moved"
    assert await page.evaluate("window.name") == f"{button};"


@each_button
async def test_fr007_other_confirmation_is_cancelled_and_reported(
    page: Page, report: str, button: str, text: str
) -> None:
    script = "window.name += confirm('確定要清空全部作業?') ? 'yes' : 'no';"
    await show(page, report, script)
    with pytest.raises(EeClassClientError, match="確定要清空全部作業?"):
        await press_report_button(page, button, text, timeout_ms=5000)
    assert await page.evaluate("window.name") == f"{button};no"


async def test_fr007_confirmation_of_another_operation_is_cancelled(page: Page) -> None:
    await show(page, DRAFT[REPORT], "window.name += confirm('確定要刪除嗎?') ? 'yes' : 'no';")
    with pytest.raises(EeClassClientError, match="確定要刪除嗎?"):
        await press_report_button(page, "繳交", "確定要送出繳交?", timeout_ms=5000)
    assert await page.evaluate("window.name") == "繳交;no"


async def test_fr007_expected_text_after_an_unknown_window_is_not_accepted(page: Page) -> None:
    script = "confirm('其他'); window.name += confirm('確定要送出繳交?') ? 'yes' : 'no';"
    await show(page, DRAFT[REPORT], script)
    with pytest.raises(EeClassClientError, match="其他"):
        await press_report_button(page, "繳交", "確定要送出繳交?", timeout_ms=5000)
    assert await page.evaluate("window.name") == "繳交;no"


async def test_fr007_second_confirmation_is_cancelled_and_reported(page: Page) -> None:
    script = "if (confirm('確定要送出繳交?')) { window.name += confirm('已逾期，仍要繳交?'); }"
    await show(page, DRAFT[REPORT], script)
    outcome = await press_report_button(page, "繳交", "確定要送出繳交?", timeout_ms=5000)
    assert outcome.refusal == "已逾期，仍要繳交?"
    assert await page.evaluate("window.name") == "繳交;false"


@each_button
async def test_fr008_alert_after_confirming_is_returned_without_waiting(
    page: Page, report: str, button: str, text: str
) -> None:
    script = f"if (confirm('{text}')) {{ setTimeout(() => alert('伺服器拒絕'), 200); }}"
    await show(page, report, script)
    started = time.monotonic()
    outcome = await press_report_button(page, button, text, timeout_ms=20000)
    assert outcome.refusal == "伺服器拒絕"
    assert time.monotonic() - started < 10


async def test_fr008_alert_instead_of_confirmation_raises(page: Page) -> None:
    await show(page, DRAFT[REPORT], "alert('無法送出，請填寫內容或上傳檔案')")
    with pytest.raises(EeClassClientError, match="無法送出，請填寫內容或上傳檔案"):
        await press_report_button(page, "繳交", "確定要送出繳交?", timeout_ms=5000)


@pytest.mark.parametrize(
    ("script", "note"),
    [("confirm('確定要送出繳交?')", "did not move on"), ("", "no confirmation window")],
    ids=["confirmed-but-still", "no-window"],
)
async def test_fr009_page_that_does_not_move_is_noted_not_judged(
    page: Page, script: str, note: str
) -> None:
    await show(page, DRAFT[REPORT], script)
    outcome = await press_report_button(page, "繳交", "確定要送出繳交?", timeout_ms=1000)
    assert outcome.refusal is None
    assert note in str(outcome.note)


async def test_fr009_browser_closed_after_confirming_is_noted_not_raised(page: Page) -> None:
    await show(page, DRAFT[REPORT], "if (confirm('確定要送出繳交?')) { window.name += 'sent'; }")

    async def close_after_the_press() -> None:
        while "sent" not in await page.evaluate("window.name"):
            await asyncio.sleep(0.05)
        await page.close()

    closing = asyncio.create_task(close_after_the_press())
    outcome = await press_report_button(page, "繳交", "確定要送出繳交?", timeout_ms=2000)
    await closing
    assert outcome.refusal is None
    assert outcome.note


async def test_fr004_button_missing_in_the_browser_is_an_error(page: Page) -> None:
    # The state may have changed since it was read; text in the student's content is no button.
    content = "<a href='/moved'>刪除</a><button>刪除</button>"
    report = WITHDRAWN[REPORT].replace(
        '<div class="fs-block-body list-margin">',
        f'<div class="fs-block-body list-margin">{content}',
    )
    assert content in report
    await show(page, report, "")
    with pytest.raises(EeClassClientError, match="刪除"):
        await press_report_button(page, "刪除", "確定要刪除嗎?", timeout_ms=1000)
    assert page.url == f"{BASE}{REPORT}"


# --- FR-013: the client the server uses offers the three methods of the protocol ---


@pytest.mark.parametrize(
    "name", ["submit_assignment", "withdraw_assignment", "delete_assignment_draft"]
)
def test_fr013_httpx_client_matches_protocol_signature(name: str) -> None:
    method = getattr(HttpxEeClassClient, name)
    assert inspect.signature(method) == inspect.signature(getattr(EeClassClient, name))
    assert inspect.iscoroutinefunction(method)


class LocalEeClass:
    """A local server that behaves like one ee-class assignment, to run the whole client."""

    def __init__(self, pages: dict[str, str], moves: dict[str, dict[str, str]]) -> None:
        self.pages = dict(pages)
        self.moves = moves
        self.cookies: list[str] = []
        self.posts: list[str] = []
        self.expired_in_browser = False

    def respond(self, method: str, path: str, cookie: str) -> tuple[int, str]:
        self.cookies.append(cookie)
        if method == "POST":
            action = path.removeprefix("/do/")
            self.posts.append(action)
            self.pages |= self.moves[action]
            return 200, "{}"
        return (200, self.pages[path]) if path in self.pages else (404, "missing")


# What the real inline handlers do: confirm, POST, then reload or go to the assignment page.
LOCAL_CLICK = """
const steps = {'繳交': ['確定要送出繳交?', 'submit'], '收回作業': ['收回作業繼續修改?', 'retake'],
               '刪除': ['確定要刪除嗎?', 'delete']};
const [text, action] = steps[el.textContent.trim()];
if (confirm(text)) {
  fetch('/do/' + action, {method: 'POST'}).then(() => {
    if (action === 'delete') { location = '/course/homework/76640'; } else { location.reload(); }
  });
}"""


@contextmanager
def serving(site: LocalEeClass) -> Iterator[str]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def answer(self) -> None:
            browser = "Mozilla" in self.headers.get("User-Agent", "")
            if browser and site.expired_in_browser and not self.path.startswith("/index/login"):
                self.send_response(302)
                self.send_header("Location", f"/index/login?next={self.path}")
                self.end_headers()
                return
            status, html = site.respond(self.command, self.path, self.headers.get("Cookie", ""))
            body = clickable(html, LOCAL_CLICK).encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = answer  # noqa: N815 - names required by BaseHTTPRequestHandler

        def log_message(self, *args: object) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()


MOVES = {"submit": SUBMITTED, "retake": WITHDRAWN, "delete": NOT_SUBMITTED}


def client_for(base: str) -> HttpxEeClassClient:
    settings = Settings(
        _env_file=None, username="u", password="p", base_url=base, request_timeout=10
    )
    return HttpxEeClassClient(settings, CountingAuth())


async def test_fr013_client_submits_withdraws_and_resubmits_through_the_browser(
    capsys: pytest.CaptureFixture[str],
) -> None:
    site = LocalEeClass(DRAFT, MOVES)
    with serving(site) as base:
        client = client_for(base)
        try:
            submitted = await client.submit_assignment("76640")
            withdrawn = await client.withdraw_assignment("76640")
            with pytest.raises(DraftNotDeletableError):
                await client.delete_assignment_draft("76640")
            resubmitted = await client.submit_assignment("76640")
        finally:
            await client.close()
    assert site.posts == ["submit", "retake", "submit"]
    assert submitted.status is resubmitted.status is AssignmentStatus.SUBMITTED
    assert withdrawn.status is AssignmentStatus.DRAFTED
    assert withdrawn.attachments == submitted.attachments
    assert all("PHPSESSID=fake" in cookie for cookie in site.cookies)
    assert capsys.readouterr().out == ""  # CON-010: stdout belongs to the MCP protocol


async def test_fr013_client_deletes_a_draft_through_the_browser() -> None:
    site = LocalEeClass(DRAFT, MOVES)
    with serving(site) as base:
        client = client_for(base)
        try:
            result = await client.delete_assignment_draft("76640")
        finally:
            await client.close()
    assert site.posts == ["delete"]
    assert result.status is AssignmentStatus.NOT_SUBMITTED


async def test_fr012_browser_sent_to_the_login_page_is_an_expired_session() -> None:
    site = LocalEeClass(DRAFT, MOVES)
    site.expired_in_browser = True
    with serving(site) as base:
        client = client_for(base)
        try:
            with pytest.raises(SessionExpiredError) as raised:
                await client.submit_assignment("76640")
        finally:
            await client.close()
    assert site.posts == []
    assert "fake" not in str(raised.value)


async def test_fr013_client_checks_id_and_files_before_logging_in(tmp_path: Path) -> None:
    auth = CountingAuth()
    client = http_client(auth)
    for call in (
        client.submit_assignment("../1"),
        client.withdraw_assignment("../1"),
        client.delete_assignment_draft("../1"),
    ):
        with pytest.raises(ValueError):
            await call
    with pytest.raises(AttachmentFileNotFoundError):
        await client.submit_assignment("76640", file_paths=[tmp_path / "missing.pdf"])
    assert auth.logins == 0
    await client.close()


async def test_fr011_browser_failing_to_close_does_not_hide_the_press(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def close_then_fail(browser: Browser, **kwargs: object) -> None:
        await original(browser, **kwargs)
        raise PlaywrightError("close failed")

    original = Browser.close
    monkeypatch.setattr(Browser, "close", close_then_fail)
    site = LocalEeClass(DRAFT, MOVES)
    with serving(site) as base:
        outcome = await open_and_press(base, {}, REPORT, "繳交", "確定要送出繳交?", timeout_ms=5000)
    assert site.posts == ["submit"]
    assert outcome == PressOutcome()


# --- Guards of the live tests (FR-014 / FR-015, CON-008 / CON-009), checked offline ---

TEST_FILE = "eeclass_mcp_test_20261216_120000.txt"
LIVE_PAGES = {
    ReportState.DRAFT: (DRAFT[ASSIGNMENT], DRAFT[REPORT].replace("<div>test</div>", "")),
    ReportState.WITHDRAWN_DRAFT: (WITHDRAWN[ASSIGNMENT], WITHDRAWN[REPORT]),
    ReportState.SUBMITTED_WITHDRAWABLE: (SUBMITTED[ASSIGNMENT], SUBMITTED[REPORT]),
    ReportState.SUBMITTED_NOT_WITHDRAWABLE: (SUBMITTED[ASSIGNMENT], GRADED[SUBMITTED_REPORT]),
}


FAKE_ASSIGNMENT_ID = "75167"


class FakeLiveClient:
    """Fake assignment state machine; ``broken`` names methods that fail."""

    def __init__(
        self,
        state: ReportState,
        files: list[str] | None = None,
        content: str = "",
        assignment_id: str = FAKE_ASSIGNMENT_ID,
    ) -> None:
        self.state = state
        self.files = list(files or [])
        self.content = content
        self.assignment_id = assignment_id
        self.calls: list[str] = []
        self.broken: dict[str, Exception] = {}
        self.fail_after: dict[str, Exception] = {}
        self.unreadable_after: str | None = None

    async def get_html(self, path: str) -> str:
        if self.unreadable_after in self.calls:
            raise EeClassClientError("no network")
        if self.state in LIVE_PAGES:
            assignment, report = LIVE_PAGES[self.state]
        else:
            names = {
                ReportState.NOT_SUBMITTED: "course_homework_76640_not_submitted.html",
                ReportState.LOCKED: "course_homework_75556_locked.html",
                ReportState.UNKNOWN: "dashboard.html",
            }
            assignment, report = fixture(names[self.state]), ""
        if path == f"/course/homework/{self.assignment_id}":
            return assignment
        if self.state is ReportState.LOCKED:
            return fixture("homework_report_75556_locked.html")
        assert path == REPORT
        soup = BeautifulSoup(report, "lxml")
        items = "".join(f"<li><a href='/filedownload/1'>{name}</a></li>" for name in self.files)
        attachments = soup.select_one(".app-homework_report-xbox_doc_attachList")
        attachments.clear()
        attachments.append(
            BeautifulSoup(f"<div class='fs-filelist'><ul>{items}</ul></div>", "html.parser")
        )
        body = soup.select_one(".app-homework_report-xbox_doc .fs-block-body")
        body.append(BeautifulSoup(self.content, "html.parser"))
        return str(soup)

    def _do(self, name: str, assignment_id: str, state: ReportState) -> None:
        assert assignment_id == self.assignment_id
        self.calls.append(name)
        if error := self.broken.get(name):
            raise error
        self.state = state
        if error := self.fail_after.pop(name, None):
            raise error

    def _result(
        self, action: AssignmentSubmissionAction, status: AssignmentStatus
    ) -> AssignmentSubmissionResult:
        return AssignmentSubmissionResult(
            assignment_id=self.assignment_id,
            action=action,
            status=status,
            report_id=None if status is AssignmentStatus.NOT_SUBMITTED else "1898030",
            attachments=[SubmissionAttachment(filename=name) for name in self.files],
        )

    def _upload(self, kwargs: dict[str, object]) -> None:
        if paths := kwargs.get("file_paths"):
            assert kwargs["existing_attachment_policy"] is ExistingAttachmentPolicy.KEEP_AND_ADD
            self.files += [path.name for path in paths]

    async def save_assignment_draft(
        self, assignment_id: str, **kwargs: object
    ) -> AssignmentSubmissionResult:
        self._do("save", assignment_id, ReportState.DRAFT)
        self._upload(kwargs)
        return self._result(AssignmentSubmissionAction.SAVE_DRAFT, AssignmentStatus.DRAFTED)

    async def submit_assignment(
        self, assignment_id: str, **kwargs: object
    ) -> AssignmentSubmissionResult:
        self._upload(kwargs)
        self._do(
            "write+submit" if kwargs else "submit",
            assignment_id,
            ReportState.SUBMITTED_WITHDRAWABLE,
        )
        return self._result(AssignmentSubmissionAction.SUBMIT, AssignmentStatus.SUBMITTED)

    async def withdraw_assignment(self, assignment_id: str) -> AssignmentSubmissionResult:
        self._do("withdraw", assignment_id, ReportState.WITHDRAWN_DRAFT)
        return self._result(AssignmentSubmissionAction.WITHDRAW, AssignmentStatus.DRAFTED)

    async def delete_assignment_draft(self, assignment_id: str) -> AssignmentSubmissionResult:
        if self.state is not ReportState.DRAFT:
            self.calls.append("refused delete")
            raise DraftNotDeletableError("no delete button")
        self._do("delete", assignment_id, ReportState.NOT_SUBMITTED)
        self.files = []
        return self._result(AssignmentSubmissionAction.DELETE_DRAFT, AssignmentStatus.NOT_SUBMITTED)


async def test_live_delete_saves_a_test_draft_first_when_not_submitted(tmp_path: Path) -> None:
    client = FakeLiveClient(ReportState.NOT_SUBMITTED)
    await run_delete_scenario(client, BASE, tmp_path, FAKE_ASSIGNMENT_ID)
    assert client.calls == ["save", "delete"]
    assert client.state is ReportState.NOT_SUBMITTED


async def test_live_delete_removes_a_draft_holding_only_test_files(tmp_path: Path) -> None:
    client = FakeLiveClient(ReportState.DRAFT, [TEST_FILE, "eeclass_mcp_test_2.txt"])
    await run_delete_scenario(client, BASE, tmp_path, FAKE_ASSIGNMENT_ID)
    assert client.calls == ["delete"]


@pytest.mark.parametrize(
    ("files", "content"),
    [
        ([TEST_FILE, "final_project.zip"], ""),
        (["my_eeclass_mcp_test_1.txt"], ""),
        ([TEST_FILE], "<div>我的說明</div>"),
        ([TEST_FILE], "<img src='/x.png'>"),
        ([], ""),
    ],
    ids=["own-file", "prefix-not-at-start", "own-text", "own-image", "nothing-listed"],
)
async def test_live_delete_never_touches_anything_but_test_files(
    tmp_path: Path, files: list[str], content: str
) -> None:
    client = FakeLiveClient(ReportState.DRAFT, files, content)
    with pytest.raises(pytest.fail.Exception, match="75167"):
        await run_delete_scenario(client, BASE, tmp_path, FAKE_ASSIGNMENT_ID)
    assert client.calls == []


async def test_live_delete_is_skipped_for_a_withdrawn_draft(tmp_path: Path) -> None:
    client = FakeLiveClient(ReportState.WITHDRAWN_DRAFT, [TEST_FILE])
    with pytest.raises(pytest.skip.Exception, match="刪除"):
        await run_delete_scenario(client, BASE, tmp_path, FAKE_ASSIGNMENT_ID)
    assert client.calls == []


@pytest.mark.parametrize(
    "state",
    [
        ReportState.SUBMITTED_WITHDRAWABLE,
        ReportState.SUBMITTED_NOT_WITHDRAWABLE,
        ReportState.LOCKED,
        ReportState.UNKNOWN,
    ],
)
@pytest.mark.parametrize("scenario", ["delete", "submit"])
async def test_live_tests_stop_at_once_in_any_other_starting_state(
    tmp_path: Path, scenario: str, state: ReportState
) -> None:
    client = FakeLiveClient(state, [TEST_FILE])
    run = run_delete_scenario if scenario == "delete" else run_submit_scenario
    with pytest.raises(pytest.fail.Exception, match=state.value):
        await run(client, BASE, tmp_path, FAKE_ASSIGNMENT_ID)
    assert client.calls == []


async def test_live_submit_does_not_start_from_a_draft_that_can_still_be_deleted(
    tmp_path: Path,
) -> None:
    # Submitting would remove the delete button before FR-014 could use it.
    client = FakeLiveClient(ReportState.DRAFT, [TEST_FILE])
    with pytest.raises(pytest.fail.Exception, match="FR-014"):
        await run_submit_scenario(client, BASE, tmp_path, FAKE_ASSIGNMENT_ID)
    assert client.calls == []


@pytest.mark.parametrize(
    ("state", "files"),
    [(ReportState.NOT_SUBMITTED, []), (ReportState.WITHDRAWN_DRAFT, ["final_project.zip"])],
)
async def test_live_submit_runs_two_rounds_and_ends_withdrawn(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], state: ReportState, files: list[str]
) -> None:
    client = FakeLiveClient(state, files)
    await run_submit_scenario(client, BASE, tmp_path, FAKE_ASSIGNMENT_ID)
    assert client.calls == ["write+submit", "withdraw", "refused delete", "submit", "withdraw"]
    assert client.state is ReportState.WITHDRAWN_DRAFT
    assert client.files[:-1] == files
    assert client.files[-1].startswith("eeclass_mcp_test_")
    assert "withdrawn_draft" in capsys.readouterr().out


@pytest.mark.parametrize("step", ["write+submit", "submit"])
async def test_live_submit_failing_while_submitted_withdraws_once_and_still_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], step: str
) -> None:
    client = FakeLiveClient(ReportState.WITHDRAWN_DRAFT)
    client.fail_after[step] = EeClassClientError("original failure")
    with pytest.raises(EeClassClientError, match="original failure"):
        await run_submit_scenario(client, BASE, tmp_path, FAKE_ASSIGNMENT_ID)
    assert client.calls[-2:] == [step, "withdraw"]
    assert client.state is ReportState.WITHDRAWN_DRAFT
    assert "withdrawn_draft" in capsys.readouterr().out


async def test_live_submit_failing_in_a_draft_presses_nothing_more(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    client = FakeLiveClient(ReportState.WITHDRAWN_DRAFT)
    client.broken["write+submit"] = EeClassClientError("original failure")
    with pytest.raises(EeClassClientError, match="original failure"):
        await run_submit_scenario(client, BASE, tmp_path, FAKE_ASSIGNMENT_ID)
    assert client.calls == ["write+submit"]
    assert "withdrawn_draft" in capsys.readouterr().out


async def test_live_submit_that_cannot_be_withdrawn_prints_the_address(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    client = FakeLiveClient(ReportState.WITHDRAWN_DRAFT)
    client.broken["withdraw"] = EeClassClientError("withdraw refused")
    with pytest.raises(EeClassClientError, match="withdraw refused"):
        await run_submit_scenario(client, BASE, tmp_path, FAKE_ASSIGNMENT_ID)
    assert client.calls == ["write+submit", "withdraw", "withdraw"]
    printed = capsys.readouterr().out
    for expected in ("submitted_withdrawable", f"{BASE}/course/homework/75167", "收回作業"):
        assert expected in printed


async def test_live_submit_with_unreadable_state_prints_the_address(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    client = FakeLiveClient(ReportState.WITHDRAWN_DRAFT)
    client.unreadable_after = "write+submit"
    with pytest.raises(EeClassClientError, match="no network"):
        await run_submit_scenario(client, BASE, tmp_path, FAKE_ASSIGNMENT_ID)
    assert client.calls == ["write+submit"]
    printed = capsys.readouterr().out
    assert f"{BASE}/course/homework/75167" in printed
    assert "收回作業" in printed


async def test_live_submit_interrupted_by_the_user_is_withdrawn_too(tmp_path: Path) -> None:
    client = FakeLiveClient(ReportState.WITHDRAWN_DRAFT)
    client.fail_after["submit"] = asyncio.CancelledError()  # type: ignore[assignment]
    with pytest.raises(asyncio.CancelledError):
        await run_submit_scenario(client, BASE, tmp_path, FAKE_ASSIGNMENT_ID)
    assert client.state is ReportState.WITHDRAWN_DRAFT


# --- Guards of the live contents test (spec 010 FR-001 / FR-002, CON-002 / CON-003) ---

OWN_TITLE = "使用者01_Final Project"


class FakeContentsClient(FakeLiveClient):
    """Also keeps title and content; ``fail_on_save`` / ``garble_on_save`` count the saves."""

    def __init__(
        self,
        state: ReportState = ReportState.WITHDRAWN_DRAFT,
        files: list[str] | None = None,
        content: str = "",
        title: str | None = OWN_TITLE,
    ) -> None:
        super().__init__(state, [TEST_FILE] if files is None else files, content)
        self.title = title
        self.saves: list[dict[str, object]] = []
        self.fail_on_save: dict[int, BaseException] = {}
        self.garble_on_save: int | None = None
        self.residue_on_save: int | None = None
        self.title_ignored_on_save: int | None = None
        self.on_failure: Callable[[], None] | None = None
        """Runs when a save fails, to change what the restore then reads."""
        self.page_override: str | None = None
        self.read_error: Exception | None = None

    async def get_html(self, path: str) -> str:
        if self.read_error:
            raise self.read_error
        if self.page_override is not None:
            return self.page_override
        page = await super().get_html(path)
        if path != REPORT:
            return page
        soup = BeautifulSoup(page, "lxml")
        header = soup.select_one(".app-homework_report-xbox_title .fs-page-header .title")
        if self.title is None:
            header.decompose()
        else:
            header.string = self.title
        return str(soup)

    async def save_assignment_draft(
        self, assignment_id: str, **kwargs: object
    ) -> AssignmentSubmissionResult:
        self.saves.append(kwargs)
        self._do("save", assignment_id, self.state)  # saving keeps a draft a draft
        if error := self.fail_on_save.get(len(self.saves)):
            if self.on_failure:
                self.on_failure()
            raise error
        if kwargs.get("title") and len(self.saves) != self.title_ignored_on_save:
            self.title = str(kwargs["title"])
        if kwargs.get("content") is not None:
            self.content = text_to_content_html(str(kwargs["content"]))
        if paths := kwargs.get("file_paths"):
            assert kwargs["existing_attachment_policy"] is ExistingAttachmentPolicy.REPLACE_ALL
            self.files = [path.name for path in paths]
        if len(self.saves) == self.garble_on_save:
            self.content = "<div>garbled</div>"
        if len(self.saves) == self.residue_on_save:
            self.content = "<p></p>"  # no text, but the content is not blank
        contents = read_report_contents(await self.get_html(REPORT))
        return AssignmentSubmissionResult(
            assignment_id=assignment_id,
            action=AssignmentSubmissionAction.SAVE_DRAFT,
            status=AssignmentStatus.DRAFTED,
            report_id="1898030",
            title=contents.title,
            content=contents.content,
            attachments=contents.attachments,
        )


def _contents_now(client: FakeContentsClient) -> tuple[str | None, str, list[str]]:
    return client.title, client.content, client.files


@pytest.mark.parametrize("state", [ReportState.WITHDRAWN_DRAFT, ReportState.DRAFT])
async def test_live_contents_writes_replaces_and_clears_then_keeps_the_title(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], state: ReportState
) -> None:
    client = FakeContentsClient(state, [TEST_FILE, "eeclass_mcp_test_2.txt"])
    await run_contents_scenario(client, BASE, tmp_path, FAKE_ASSIGNMENT_ID)

    first, second, third = client.saves
    assert first == {"title": CONTENTS_TEST_TITLE, "content": CONTENTS_TEST_TEXT}
    assert list(second) == ["file_paths", "existing_attachment_policy"]
    assert second["existing_attachment_policy"] is ExistingAttachmentPolicy.REPLACE_ALL
    assert third == {"title": OWN_TITLE, "content": ""}
    title, content, files = _contents_now(client)
    assert (title, content) == (OWN_TITLE, "")
    assert len(files) == 1
    assert files[0].startswith("eeclass_mcp_test_")
    assert files[0] not in (TEST_FILE, "eeclass_mcp_test_2.txt")
    assert client.calls == ["save", "save", "save"]
    assert client.state is state
    printed = capsys.readouterr().out
    assert OWN_TITLE in printed
    assert files[0] in printed


def test_live_contents_sample_text_has_what_fr001_asks_for() -> None:
    for piece in ("\n\n", "  ", "<b>", "<", ">", "&", "&amp;", '"'):
        assert piece in CONTENTS_TEST_TEXT
    assert CONTENTS_TEST_TITLE.startswith("eeclass_mcp_test_")
    assert CONTENTS_TEST_TEXT.startswith("eeclass_mcp_test_")


@pytest.mark.parametrize(
    "state",
    [
        ReportState.NOT_SUBMITTED,
        ReportState.SUBMITTED_WITHDRAWABLE,
        ReportState.SUBMITTED_NOT_WITHDRAWABLE,
        ReportState.LOCKED,
        ReportState.UNKNOWN,
    ],
)
async def test_live_contents_stops_in_any_other_starting_state(
    tmp_path: Path, state: ReportState
) -> None:
    client = FakeContentsClient(state)
    with pytest.raises(pytest.fail.Exception, match=state.value):
        await run_contents_scenario(client, BASE, tmp_path, FAKE_ASSIGNMENT_ID)
    assert client.calls == []


@pytest.mark.parametrize(
    ("files", "content", "title", "reason"),
    [
        ([], "", OWN_TITLE, "附件"),
        (["final_project.zip"], "", OWN_TITLE, "final_project.zip"),
        ([TEST_FILE, "final_project.zip"], "", OWN_TITLE, "final_project.zip"),
        (["my_eeclass_mcp_test_1.txt"], "", OWN_TITLE, "my_eeclass_mcp_test_1.txt"),
        ([TEST_FILE], "<div>我的說明</div>", OWN_TITLE, "內容不是空白"),
        ([TEST_FILE], "<img src='/x.png'>", OWN_TITLE, "內容不是空白"),
        ([TEST_FILE], "", None, "讀不到標題"),
        ([TEST_FILE], "", "eeclass_mcp_test_標題", "標題"),
    ],
    ids=[
        "no-attachment",
        "own-file",
        "own-file-among-test-files",
        "prefix-not-at-start",
        "own-text",
        "own-image",
        "no-title",
        "title-left-by-a-failed-run",
    ],
)
async def test_live_contents_never_writes_over_the_users_own_work(
    tmp_path: Path, files: list[str], content: str, title: str | None, reason: str
) -> None:
    client = FakeContentsClient(ReportState.WITHDRAWN_DRAFT, files, content, title)
    with pytest.raises(pytest.fail.Exception, match=reason) as failure:
        await run_contents_scenario(client, BASE, tmp_path, FAKE_ASSIGNMENT_ID)
    assert "75167" in str(failure.value)
    assert client.calls == []


async def test_live_contents_prints_the_original_title_before_the_first_write(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    client = FakeContentsClient()
    client.fail_on_save = {
        1: EeClassClientError("save refused"),
        2: EeClassClientError("save refused"),
    }
    with pytest.raises(EeClassClientError, match="save refused"):
        await run_contents_scenario(client, BASE, tmp_path, FAKE_ASSIGNMENT_ID)
    assert f"原標題：{OWN_TITLE}" in capsys.readouterr().out


async def test_live_contents_failing_after_the_first_write_restores_title_and_content(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    client = FakeContentsClient()
    client.fail_on_save = {2: EeClassClientError("save refused")}
    with pytest.raises(EeClassClientError, match="save refused"):
        await run_contents_scenario(client, BASE, tmp_path, FAKE_ASSIGNMENT_ID)
    assert client.saves[-1] == {"title": OWN_TITLE, "content": ""}
    assert len(client.saves) == 3
    assert _contents_now(client) == (OWN_TITLE, "", [TEST_FILE])
    printed = capsys.readouterr().out
    assert f"{BASE}/course/homework/75167" in printed
    assert "withdrawn_draft" in printed


async def test_live_contents_page_not_matching_stops_and_clears_only_the_content(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The title is already back to the original, so only the content is cleared; files stay.
    client = FakeContentsClient()
    client.garble_on_save = 3
    with pytest.raises(AssertionError):
        await run_contents_scenario(client, BASE, tmp_path, FAKE_ASSIGNMENT_ID)
    assert len(client.saves) == 4
    assert client.saves[-1] == {"content": ""}
    title, content, files = _contents_now(client)
    assert (title, content) == (OWN_TITLE, "")
    assert len(files) == 1
    assert f"{BASE}/course/homework/75167" in capsys.readouterr().out


async def test_live_contents_first_step_not_matching_does_not_go_on(tmp_path: Path) -> None:
    client = FakeContentsClient()
    client.garble_on_save = 1
    with pytest.raises(AssertionError):
        await run_contents_scenario(client, BASE, tmp_path, FAKE_ASSIGNMENT_ID)
    assert len(client.saves) == 2  # step 1 and the restore; no new file was uploaded
    assert "file_paths" not in client.saves[-1]
    assert _contents_now(client) == (OWN_TITLE, "", [TEST_FILE])


async def test_live_contents_restore_failing_still_fails_and_prints_the_address(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    client = FakeContentsClient()
    client.fail_on_save = {
        2: EeClassClientError("save refused"),
        3: EeClassClientError("save refused"),
    }
    with pytest.raises(EeClassClientError, match="save refused"):
        await run_contents_scenario(client, BASE, tmp_path, FAKE_ASSIGNMENT_ID)
    assert len(client.saves) == 3
    printed = capsys.readouterr().out
    assert "沒有復原成功" in printed
    assert f"{BASE}/course/homework/75167" in printed


async def test_live_contents_interrupted_by_the_user_is_restored_too(tmp_path: Path) -> None:
    client = FakeContentsClient()
    client.fail_on_save = {2: asyncio.CancelledError()}
    with pytest.raises(asyncio.CancelledError):
        await run_contents_scenario(client, BASE, tmp_path, FAKE_ASSIGNMENT_ID)
    assert client.saves[-1] == {"title": OWN_TITLE, "content": ""}


def _after_restore_failed(printed: str) -> str:
    assert "沒有復原成功" in printed
    return printed[printed.index("沒有復原成功") :]


async def test_live_contents_empty_tags_left_after_clearing_fail_and_are_cleared(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    client = FakeContentsClient()
    client.residue_on_save = 3
    with pytest.raises(AssertionError):
        await run_contents_scenario(client, BASE, tmp_path, FAKE_ASSIGNMENT_ID)
    assert len(client.saves) == 4
    assert client.saves[-1] == {"content": ""}
    assert client.content == ""
    assert "沒有復原成功" not in capsys.readouterr().out


def _login_page(client: FakeContentsClient) -> None:
    client.page_override = "<html><body><form action='/index/login'><input name='account'></form>"


def _unknown_page(client: FakeContentsClient) -> None:
    client.page_override = "<html><body>temporary error page</body></html>"


def _read_fails(client: FakeContentsClient) -> None:
    client.read_error = SessionExpiredError("login page")


def _becomes(state: ReportState) -> Callable[[FakeContentsClient], None]:
    def change(client: FakeContentsClient) -> None:
        client.state = state

    return change


@pytest.mark.parametrize(
    "what_happens",
    [
        _unknown_page,
        _login_page,
        _read_fails,
        _becomes(ReportState.SUBMITTED_WITHDRAWABLE),
        _becomes(ReportState.NOT_SUBMITTED),
        _becomes(ReportState.UNKNOWN),
    ],
    ids=["unknown-page", "login-page", "read-raises", "submitted", "not-submitted", "unknown"],
)
async def test_live_contents_restore_writes_nothing_unless_it_reads_the_draft(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    what_happens: Callable[[FakeContentsClient], None],
) -> None:
    client = FakeContentsClient()
    client.fail_on_save = {2: EeClassClientError("save refused")}
    client.on_failure = lambda: what_happens(client)
    with pytest.raises(EeClassClientError, match="save refused"):
        await run_contents_scenario(client, BASE, tmp_path, FAKE_ASSIGNMENT_ID)
    assert len(client.saves) == 2  # step 1 and the failed step 2; the restore wrote nothing
    assert f"原標題：{OWN_TITLE}" in _after_restore_failed(capsys.readouterr().out)


async def test_live_contents_restore_write_failing_names_the_original_title(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    client = FakeContentsClient()
    client.fail_on_save = {
        2: EeClassClientError("save refused"),
        3: EeClassClientError("restore refused"),
    }
    with pytest.raises(EeClassClientError, match="save refused"):
        await run_contents_scenario(client, BASE, tmp_path, FAKE_ASSIGNMENT_ID)
    assert len(client.saves) == 3
    assert f"原標題：{OWN_TITLE}" in _after_restore_failed(capsys.readouterr().out)


async def test_live_contents_restore_that_leaves_the_test_title_is_not_a_success(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    client = FakeContentsClient()
    client.fail_on_save = {2: EeClassClientError("save refused")}
    client.title_ignored_on_save = 3
    with pytest.raises(EeClassClientError, match="save refused"):
        await run_contents_scenario(client, BASE, tmp_path, FAKE_ASSIGNMENT_ID)
    assert client.saves[-1] == {"title": OWN_TITLE, "content": ""}
    assert client.title == CONTENTS_TEST_TITLE
    assert f"原標題：{OWN_TITLE}" in _after_restore_failed(capsys.readouterr().out)


def test_require_live_assignment_id_reads_env_and_dotenv_and_skips_when_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("EECLASS_TEST_ASSIGNMENT_ID", raising=False)

    with pytest.raises(pytest.skip.Exception, match="EECLASS_TEST_ASSIGNMENT_ID"):
        require_live_assignment_id()

    monkeypatch.setenv("EECLASS_TEST_ASSIGNMENT_ID", "   ")
    with pytest.raises(pytest.skip.Exception, match="EECLASS_TEST_ASSIGNMENT_ID"):
        require_live_assignment_id()

    monkeypatch.setenv("EECLASS_TEST_ASSIGNMENT_ID", " 99999 ")
    assert require_live_assignment_id() == "99999"

    monkeypatch.delenv("EECLASS_TEST_ASSIGNMENT_ID", raising=False)
    (tmp_path / ".env").write_text("EECLASS_TEST_ASSIGNMENT_ID=88888\n", encoding="utf-8")
    assert require_live_assignment_id() == "88888"


async def test_live_scenarios_use_passed_assignment_id(tmp_path: Path) -> None:
    client = FakeLiveClient(ReportState.NOT_SUBMITTED, assignment_id="99999")
    await run_delete_scenario(client, BASE, tmp_path, "99999")
    assert client.calls == ["save", "delete"]
    assert client.state is ReportState.NOT_SUBMITTED

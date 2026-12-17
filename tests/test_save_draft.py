"""Offline tests for saving an assignment draft (spec 008).

The browser is replaced by ``FakeForm`` and the HTTP layer by ``FakePages``; page HTML comes from
the de-identified fixtures in ``tests/fixtures``.
"""

import http.server
import inspect
import threading
import zipfile
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

import httpx
import pytest
from playwright.async_api import Page, Route, async_playwright

from eeclass_mcp.client.browser_form import (
    attach_report_form,
    open_report_form,
    upload_timeout_ms,
)
from eeclass_mcp.client.http_client import HttpxEeClassClient
from eeclass_mcp.client.protocol import (
    MAX_ATTACHMENT_SIZE_BYTES,
    AssignmentAlreadySubmittedError,
    AssignmentNotEditableError,
    AssignmentSubmissionAction,
    AttachmentFileNotFoundError,
    AttachmentPolicyRequiredError,
    AttachmentTooLargeError,
    AuthenticationError,
    EeClassClient,
    EeClassClientError,
    EmptySubmissionError,
    ExistingAttachmentPolicy,
    NotGroupLeaderError,
    SessionExpiredError,
    SubmissionAttachment,
)
from eeclass_mcp.client.report_form import (
    FormAttachment,
    FormSnapshot,
    content_html_to_text,
    text_to_content_html,
)
from eeclass_mcp.client.save_draft import save_draft
from eeclass_mcp.config import Settings
from eeclass_mcp.models.assignment import AssignmentStatus

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class FakePages:
    """Serves fixture HTML by path and records every request."""

    def __init__(self, pages: dict[str, str] | None = None) -> None:
        self.pages = pages or {}
        self.requests: list[str] = []

    async def get_html(self, path: str) -> str:
        self.requests.append(path)
        if path not in self.pages:
            raise EeClassClientError(f"no fake page for {path}")
        return self.pages[path]


class FakeForm:
    """In-memory stand-in for the ee-class report form; records every change."""

    def __init__(
        self,
        title: str = "使用者01_Final Project",
        content_html: str = "",
        attachments: list[FormAttachment] | None = None,
        report_id: str = "1898030",
    ) -> None:
        self.title = title
        self.content_html = content_html
        self.attachments = list(attachments or [])
        self.report_id = report_id
        self.calls: list[str] = []
        self.saved = False
        self.fail_upload = False

    async def read(self) -> FormSnapshot:
        return FormSnapshot(self.title, self.content_html, list(self.attachments))

    async def set_title(self, title: str) -> None:
        self.calls.append("set_title")
        self.title = title

    async def set_content_html(self, html: str) -> None:
        self.calls.append("set_content")
        self.content_html = html

    async def upload(self, paths: list[Path]) -> None:
        self.calls.append("upload")
        if self.fail_upload:
            raise EeClassClientError("upload failed")
        start = len(self.attachments)
        for index, path in enumerate(paths):
            self.attachments.append(FormAttachment(f"new{start + index}", path.name))

    async def delete(self, attachment_ids: list[str]) -> None:
        self.calls.append("delete")
        self.attachments = [a for a in self.attachments if a.id not in attachment_ids]

    async def save(self) -> str:
        self.calls.append("save")
        self.saved = True
        return self.report_id


class FakeBrowser:
    """Opens ``FakeForm`` and records the page the form was opened from."""

    def __init__(self, form: FakeForm) -> None:
        self.form = form
        self.opened: list[tuple[str, str]] = []

    @asynccontextmanager
    async def open_form(self, page_path: str, button: str) -> AsyncIterator[FakeForm]:
        self.opened.append((page_path, button))
        yield self.form


async def run(
    pages: FakePages, browser: FakeBrowser, assignment_id: str = "76640", **kwargs: object
):
    return await save_draft(pages.get_html, browser.open_form, assignment_id, **kwargs)


def small_file(tmp_path: Path, name: str = "hw.pdf") -> Path:
    path = tmp_path / name
    path.write_bytes(b"test")
    return path


# --- FR-012: assignment_id validation ---


@pytest.mark.parametrize("bad_id", ["", "../1", "1/2", "１２", "12a", 12, None])
async def test_fr012_non_digit_assignment_id_raises_value_error_before_network(
    bad_id: object,
) -> None:
    pages, browser = FakePages(), FakeBrowser(FakeForm())
    with pytest.raises(ValueError):
        await run(pages, browser, bad_id)  # type: ignore[arg-type]
    assert pages.requests == []
    assert browser.opened == []


# --- FR-005: local file checks before any request ---


async def test_fr005_missing_file_raises_before_network(tmp_path: Path) -> None:
    pages, browser = FakePages(), FakeBrowser(FakeForm())
    with pytest.raises(AttachmentFileNotFoundError):
        await run(pages, browser, file_paths=[tmp_path / "missing.pdf"])
    assert pages.requests == []
    assert browser.opened == []


async def test_fr005_directory_raises_file_not_found(tmp_path: Path) -> None:
    pages, browser = FakePages(), FakeBrowser(FakeForm())
    with pytest.raises(AttachmentFileNotFoundError):
        await run(pages, browser, file_paths=[str(tmp_path)])
    assert pages.requests == []


async def test_fr005_file_over_500_mib_raises_too_large_before_network(tmp_path: Path) -> None:
    big = tmp_path / "big.bin"
    with big.open("wb") as handle:
        handle.truncate(524288001)
    pages, browser = FakePages(), FakeBrowser(FakeForm())
    with pytest.raises(AttachmentTooLargeError):
        await run(pages, browser, file_paths=[small_file(tmp_path), big])
    assert pages.requests == []
    assert browser.opened == []


async def test_fr005_file_exactly_500_mib_is_accepted(tmp_path: Path) -> None:
    assert MAX_ATTACHMENT_SIZE_BYTES == 524288000
    exact = tmp_path / "exact.bin"
    with exact.open("wb") as handle:
        handle.truncate(524288000)
    pages = FakePages(
        {
            "/course/homework/76640": fixture("course_homework_76640_not_submitted.html"),
            "/homework/report/1898030/": fixture("homework_report_76640_draft.html"),
        }
    )
    browser = FakeBrowser(FakeForm())
    await run(pages, browser, file_paths=[exact])
    assert browser.form.calls == ["upload", "save"]


# --- FR-003: state check before opening the form ---


@pytest.mark.parametrize(
    ("assignment_page", "report_pages", "error"),
    [
        (
            "course_homework_73959_submitted.html",
            {"/homework/report/1850078/": "homework_report_76598_submitted.html"},
            AssignmentAlreadySubmittedError,
        ),
        (
            "course_homework_73959_submitted.html",
            {"/homework/report/1850078/": "homework_report_73959_submitted.html"},
            AssignmentNotEditableError,
        ),
        ("course_homework_75556_locked.html", {}, AssignmentNotEditableError),
        ("course_homework_74049_expired.html", {}, AssignmentNotEditableError),
        ("course_homework_71213.html", {}, AssignmentNotEditableError),
        ("course_homework_77063_non_leader.html", {}, NotGroupLeaderError),
    ],
)
async def test_fr003_unavailable_state_raises_without_opening_form(
    assignment_page: str, report_pages: dict[str, str], error: type[Exception]
) -> None:
    pages = FakePages(
        {"/course/homework/76640": fixture(assignment_page)}
        | {path: fixture(name) for path, name in report_pages.items()}
    )
    browser = FakeBrowser(FakeForm())
    with pytest.raises(error):
        await run(pages, browser)
    assert browser.opened == []
    assert pages.requests == ["/course/homework/76640", *report_pages]


async def test_fr003_unrecognised_page_raises_client_error_with_reason() -> None:
    pages = FakePages({"/course/homework/76640": fixture("dashboard.html")})
    browser = FakeBrowser(FakeForm())
    with pytest.raises(EeClassClientError) as raised:
        await run(pages, browser)
    assert type(raised.value) is EeClassClientError
    assert "Not an assignment page or a report page" in str(raised.value)
    assert browser.opened == []


# --- FR-011: authentication errors from the page fetch ---


@pytest.mark.parametrize("error", [AuthenticationError, SessionExpiredError])
async def test_fr011_auth_errors_propagate_without_opening_form(
    error: type[Exception],
) -> None:
    async def failing_get_html(path: str) -> str:
        raise error("login required")

    browser = FakeBrowser(FakeForm())
    with pytest.raises(error):
        await save_draft(failing_get_html, browser.open_form, "76640")
    assert browser.opened == []


async def test_fr011_login_page_is_not_taken_as_assignment_page() -> None:
    login_page = "<html><body class='body-index-login'><form id='loginForm'></form></body></html>"
    pages = FakePages({"/course/homework/76640": login_page})
    browser = FakeBrowser(FakeForm())
    with pytest.raises(EeClassClientError):
        await run(pages, browser)
    assert browser.opened == []


# --- FR-001 / FR-002 / FR-010: create or update the draft, report what the page shows ---

NOT_SUBMITTED_PAGES = {
    "/course/homework/76640": "course_homework_76640_not_submitted.html",
    "/homework/report/1898030/": "homework_report_76640_draft.html",
}


def fake_pages(names: dict[str, str]) -> FakePages:
    return FakePages({path: fixture(name) for path, name in names.items()})


async def test_fr001_first_draft_uses_create_form_and_keeps_default_title(tmp_path: Path) -> None:
    pages = fake_pages(NOT_SUBMITTED_PAGES)
    form = FakeForm(title="使用者01_Final Project")
    browser = FakeBrowser(form)

    result = await run(pages, browser, file_paths=[small_file(tmp_path)])

    assert browser.opened == [("/course/homework/76640", "交作業")]
    assert form.calls == ["upload", "save"]
    assert form.title == "使用者01_Final Project"
    assert result.action is AssignmentSubmissionAction.SAVE_DRAFT
    assert result.status is AssignmentStatus.DRAFTED
    assert result.report_id == "1898030"
    assert result.assignment_id == "76640"


async def test_fr001_content_only_creates_draft(tmp_path: Path) -> None:
    pages = fake_pages(NOT_SUBMITTED_PAGES)
    browser = FakeBrowser(FakeForm())
    result = await run(pages, browser, content="test")
    assert browser.form.calls == ["set_content", "save"]
    assert result.report_id == "1898030"


async def test_fr002_draft_is_edited_from_report_page_keeping_omitted_fields() -> None:
    pages = fake_pages(
        {
            "/course/homework/76640": "course_homework_76640_draft.html",
            "/homework/report/1898030/": "homework_report_76640_draft.html",
        }
    )
    form = FakeForm(title="舊標題", content_html="舊內容")
    browser = FakeBrowser(form)

    result = await run(pages, browser, title="新標題")

    assert browser.opened == [("/homework/report/1898030/", "編輯")]
    assert form.calls == ["set_title", "save"]
    assert form.title == "新標題"
    assert form.content_html == "舊內容"
    assert result.report_id == "1898030"


async def test_fr002_withdrawn_draft_is_edited_and_keeps_attachments(tmp_path: Path) -> None:
    pages = fake_pages(
        {
            "/course/homework/76640": "course_homework_76640_draft.html",
            "/homework/report/1898030/": "homework_report_76598_withdrawn.html",
            "/homework/report/1896773/": "homework_report_76598_withdrawn.html",
        }
    )
    old = FormAttachment("1", "submission_76598.zip")
    form = FakeForm(attachments=[old], report_id="1896773")
    browser = FakeBrowser(form)

    result = await run(pages, browser, content="補充說明")

    assert browser.opened == [("/homework/report/1898030/", "編輯")]
    assert form.calls == ["set_content", "save"]
    assert form.attachments == [old]
    assert result.report_id == "1896773"


async def test_fr010_result_is_read_from_saved_report_page() -> None:
    pages = fake_pages(NOT_SUBMITTED_PAGES)
    browser = FakeBrowser(FakeForm())

    result = await run(pages, browser, title="呼叫端標題", content="test")

    # Values come from homework_report_76640_draft.html, not from the caller's input.
    assert result.title == "第 1 組_Final Project: Implementation"
    assert result.content == "test"
    assert result.attachments == []
    assert result.can_delete_draft is True


async def test_fr010_withdrawn_draft_cannot_be_deleted_and_lists_attachments() -> None:
    pages = fake_pages(
        {
            "/course/homework/76640": "course_homework_76640_draft.html",
            "/homework/report/1898030/": "homework_report_76598_withdrawn.html",
            "/homework/report/1896773/": "homework_report_76598_withdrawn.html",
        }
    )
    form = FakeForm(attachments=[FormAttachment("1", "submission_76598.zip")], report_id="1896773")

    result = await run(pages, FakeBrowser(form), content="x")

    assert result.can_delete_draft is False
    assert result.attachments == [
        SubmissionAttachment(
            filename="submission_76598.zip",
            file_size="64.6 MB",
            download_url="/filedownload/9000003",
        )
    ]


async def test_fr010_saved_page_not_in_draft_state_is_an_error() -> None:
    pages = fake_pages(
        {
            "/course/homework/76640": "course_homework_76640_not_submitted.html",
            "/homework/report/1898030/": "homework_report_76598_submitted.html",
        }
    )
    with pytest.raises(EeClassClientError):
        await run(pages, FakeBrowser(FakeForm()), content="x")


# --- FR-004: plain-text content survives the round trip ---


def draft_page_with_content(content_html: str) -> str:
    page = fixture("homework_report_76640_draft.html")
    original = "<div>test</div>"
    assert page.count(original) == 1
    return page.replace(original, content_html)


async def test_fr004_plain_text_with_newlines_and_html_characters_round_trips() -> None:
    text = "第一行\n<b>不是粗體</b> & &amp; 'q' \"d\"\n\n第四行"
    form = FakeForm()

    class SavingPages(FakePages):
        async def get_html(self, path: str) -> str:
            if path == "/homework/report/1898030/":
                self.pages[path] = draft_page_with_content(form.content_html)
            return await super().get_html(path)

    pages = SavingPages(
        {"/course/homework/76640": fixture(NOT_SUBMITTED_PAGES["/course/homework/76640"])}
    )

    result = await run(pages, FakeBrowser(form), content=text)

    assert "<b>" not in form.content_html
    assert result.content == text


def test_fr004_content_html_is_escaped_text() -> None:
    assert text_to_content_html("a < b & c\nd") == "a &lt; b &amp; c<br>d"
    assert text_to_content_html("") == ""


# --- FR-015: explicit empty strings ---


async def test_fr015_empty_content_clears_existing_content_when_attachments_remain() -> None:
    pages = draft_pages("a.pdf")
    form = FakeForm(content_html="舊內容", attachments=[FormAttachment("1", "a.pdf")])

    await run(pages, FakeBrowser(form), content="")

    assert form.calls == ["set_content", "save"]
    assert form.content_html == ""


async def test_fr015_empty_title_keeps_page_title() -> None:
    pages = fake_pages(NOT_SUBMITTED_PAGES)
    form = FakeForm(title="使用者01_Final Project")

    await run(pages, FakeBrowser(form), title="", content="x")

    assert form.calls == ["set_content", "save"]
    assert form.title == "使用者01_Final Project"


# --- FR-006 / FR-007: existing attachments ---

DRAFT_PAGES = {
    "/course/homework/76640": "course_homework_76640_draft.html",
    "/homework/report/1898030/": "homework_report_76640_draft.html",
}


EMPTY_ATTACH_LIST = (
    "<div  class='module app-homework_report app-homework_report-xbox_doc_attachList ' ></div>"
)


def draft_pages(*filenames: str) -> FakePages:
    """DRAFT_PAGES whose report page lists ``filenames``, marked up like the withdrawn fixture."""
    items = "".join(
        f"<li class=' clearfix'><div class='text'><a href='/filedownload/900000{n}'>"
        f"<span class='text '>{name} <span class='fs-hint'>(1 KB)</span></span></a></div></li>"
        for n, name in enumerate(filenames)
    )
    attach_list = EMPTY_ATTACH_LIST.replace(
        "></div>", f"><div class='fs-list fs-filelist '><ul class=''>{items}</ul></div></div>"
    )
    pages = fake_pages(DRAFT_PAGES)
    report = pages.pages["/homework/report/1898030/"]
    assert report.count(EMPTY_ATTACH_LIST) == 1
    pages.pages["/homework/report/1898030/"] = report.replace(EMPTY_ATTACH_LIST, attach_list)
    return pages


def draft_form() -> FakeForm:
    return FakeForm(
        title="舊標題",
        content_html="舊內容",
        attachments=[FormAttachment("11", "old1.pdf"), FormAttachment("12", "old2.pdf")],
    )


async def test_fr006_new_files_without_policy_raise_before_any_change(tmp_path: Path) -> None:
    form = draft_form()
    with pytest.raises(AttachmentPolicyRequiredError):
        await run(
            draft_pages("old1.pdf", "old2.pdf"),
            FakeBrowser(form),
            title="新標題",
            content="新內容",
            file_paths=[small_file(tmp_path)],
        )
    assert form.calls == []
    assert form.title == "舊標題"
    assert form.content_html == "舊內容"
    assert [a.filename for a in form.attachments] == ["old1.pdf", "old2.pdf"]


async def test_fr006_existing_attachments_without_new_files_need_no_policy() -> None:
    form = draft_form()
    await run(draft_pages("old1.pdf", "old2.pdf"), FakeBrowser(form), title="新標題")
    assert form.calls == ["set_title", "save"]


async def test_fr007_keep_and_add_keeps_old_attachments(tmp_path: Path) -> None:
    form = draft_form()
    await run(
        draft_pages("old1.pdf", "old2.pdf"),
        FakeBrowser(form),
        file_paths=[small_file(tmp_path, "new.pdf")],
        existing_attachment_policy=ExistingAttachmentPolicy.KEEP_AND_ADD,
    )
    assert form.calls == ["upload", "save"]
    assert [a.filename for a in form.attachments] == ["old1.pdf", "old2.pdf", "new.pdf"]


async def test_fr007_replace_all_leaves_only_new_files_deleting_after_upload(
    tmp_path: Path,
) -> None:
    form = draft_form()
    await run(
        draft_pages("old1.pdf", "old2.pdf"),
        FakeBrowser(form),
        file_paths=[small_file(tmp_path, "new.pdf")],
        existing_attachment_policy=ExistingAttachmentPolicy.REPLACE_ALL,
    )
    # CON-004: old files are deleted only after every new file is listed in the form.
    assert form.calls == ["upload", "delete", "save"]
    assert [a.filename for a in form.attachments] == ["new.pdf"]


async def test_con004_failed_upload_keeps_old_attachments_and_does_not_save(
    tmp_path: Path,
) -> None:
    form = draft_form()
    form.fail_upload = True
    with pytest.raises(EeClassClientError):
        await run(
            draft_pages("old1.pdf", "old2.pdf"),
            FakeBrowser(form),
            file_paths=[small_file(tmp_path, "new.pdf")],
            existing_attachment_policy=ExistingAttachmentPolicy.REPLACE_ALL,
        )
    assert form.calls == ["upload"]
    assert [a.filename for a in form.attachments] == ["old1.pdf", "old2.pdf"]
    assert form.saved is False


@pytest.mark.parametrize(
    "attachments",
    [
        [FormAttachment("", "locked1.pdf"), FormAttachment("", "locked2.pdf")],
        [FormAttachment("11", "old1.pdf"), FormAttachment("", "locked.pdf")],
    ],
    ids=["none-deletable", "half-deletable"],
)
async def test_fr007_replace_all_with_undeletable_old_attachment_raises_before_any_change(
    tmp_path: Path, attachments: list[FormAttachment]
) -> None:
    form = FakeForm(title="舊標題", content_html="舊內容", attachments=attachments)
    with pytest.raises(EeClassClientError, match="no delete button"):
        await run(
            draft_pages(*[a.filename for a in attachments]),
            FakeBrowser(form),
            title="新標題",
            content="新內容",
            file_paths=[small_file(tmp_path, "new.pdf")],
            existing_attachment_policy=ExistingAttachmentPolicy.REPLACE_ALL,
        )
    assert form.calls == []
    assert (form.title, form.content_html, form.attachments) == ("舊標題", "舊內容", attachments)


async def test_fr007_policy_given_as_plain_string_is_honoured(tmp_path: Path) -> None:
    form = draft_form()
    await run(
        draft_pages("old1.pdf", "old2.pdf"),
        FakeBrowser(form),
        file_paths=[small_file(tmp_path, "new.pdf")],
        existing_attachment_policy="replace_all",
    )
    assert [a.filename for a in form.attachments] == ["new.pdf"]


async def test_fr007_unknown_policy_raises_before_network(tmp_path: Path) -> None:
    pages, browser = FakePages(), FakeBrowser(draft_form())
    with pytest.raises(ValueError):
        await run(
            pages, browser, file_paths=[small_file(tmp_path)], existing_attachment_policy="merge"
        )
    assert pages.requests == []


async def test_fr005_single_string_instead_of_list_raises_before_network(tmp_path: Path) -> None:
    pages, browser = FakePages(), FakeBrowser(FakeForm())
    with pytest.raises(TypeError):
        await run(pages, browser, file_paths=str(small_file(tmp_path)))
    assert pages.requests == []


# --- FR-008: empty reports are not saved ---


async def test_fr008_no_content_and_no_attachments_raises_without_saving() -> None:
    form = FakeForm(content_html="")
    with pytest.raises(EmptySubmissionError):
        await run(fake_pages(NOT_SUBMITTED_PAGES), FakeBrowser(form), title="只有標題")
    assert form.calls == []


async def test_fr008_clearing_the_only_content_raises_without_saving() -> None:
    form = FakeForm(content_html="舊內容")
    with pytest.raises(EmptySubmissionError):
        await run(fake_pages(DRAFT_PAGES), FakeBrowser(form), content="")
    assert form.calls == []
    assert form.content_html == "舊內容"


# --- FR-009: refused or unfinished save in the browser ---
# A local Chromium loads hand-written pages served through ``page.route``; nothing reaches
# ee-class. They copy only the element ids and labels of homework_editReport_76598_edit.html
# that the form driver relies on.

BASE = "https://eeclass.test"

REPORT_PAGE = """<html><body>
<div class="app-homework_report-xbox_title"><div class="fs-tools">
<a href="#" onclick="var f=document.createElement('iframe');
 f.src='/homework/editReport/?id=1';document.body.appendChild(f);return false;">
 <span class="text">編輯</span></a>
</div></div>
</body></html>"""


def form_page(save_script: str, upload_html: str = "") -> str:
    return f"""<html><body>
<form id="media-edit-form">
 <input type="text" name="title" value="使用者01_BA3">
 <textarea id="media-edit-form_content" name="content"></textarea>
 <div id="media-edit-form_collapse_filelist"></div>
 <button type="button" onclick="{save_script}"><span class="text">暫存</span></button>
</form>{upload_html}</body></html>"""


@pytest.fixture
async def page() -> AsyncIterator[Page]:
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        try:
            yield await browser.new_page()
        finally:
            await browser.close()


async def serve(page: Page, save_script: str, upload_html: str = "") -> None:
    async def handle(route: Route) -> None:
        path = route.request.url.removeprefix(BASE)
        if path.startswith("/homework/editReport/"):
            body = form_page(save_script, upload_html)
        else:
            body = REPORT_PAGE
        await route.fulfill(body=body, content_type="text/html; charset=utf-8")

    await page.route(f"{BASE}/**", handle)
    await page.goto(f"{BASE}/homework/report/1/")


async def test_fr009_alert_after_save_raises_with_alert_text(page: Page) -> None:
    await serve(page, "alert('無法送出，請填寫內容或上傳檔案')")
    form = await attach_report_form(page, "編輯", timeout_ms=3000)
    with pytest.raises(EeClassClientError, match="無法送出，請填寫內容或上傳檔案"):
        await form.save()


async def test_fr009_no_return_to_report_page_raises_instead_of_waiting(page: Page) -> None:
    await serve(page, "")
    form = await attach_report_form(page, "編輯", timeout_ms=1500)
    with pytest.raises(EeClassClientError, match="report page"):
        await form.save()


async def test_fr009_return_to_report_page_gives_report_id(page: Page) -> None:
    await serve(page, "top.location.href='/homework/report/1898030/'")
    form = await attach_report_form(page, "編輯", timeout_ms=3000)
    assert await form.save() == "1898030"


@pytest.mark.parametrize(
    "target",
    [
        "/index/login?next=/homework/report/1898030/",
        "/index/login?next=%2Fhomework%2Freport%2F1898030%2F",
        "/index/error#/homework/report/1898030/",
        "/x/homework/report/1898030/",
    ],
)
async def test_fr009_report_path_only_in_query_or_fragment_is_not_a_return(
    page: Page, target: str
) -> None:
    await serve(page, f"top.location.href='{target}'")
    form = await attach_report_form(page, "編輯", timeout_ms=1500)
    with pytest.raises(EeClassClientError, match="report page"):
        await form.save()


async def test_fr009_report_page_with_query_still_gives_report_id(page: Page) -> None:
    await serve(page, "top.location.href='/homework/report/1898030/?tab=1#top'")
    form = await attach_report_form(page, "編輯", timeout_ms=3000)
    assert await form.save() == "1898030"


@pytest.mark.parametrize(
    "decoy", ["/decoy/?next=/homework/editReport/", "/decoy/#/homework/editReport/?id=1"]
)
async def test_fr009_frame_with_form_path_only_in_query_or_fragment_is_not_the_form(
    page: Page, decoy: str
) -> None:
    # The decoy frame even holds a form, so only its URL path can tell it apart.
    report = REPORT_PAGE.replace("/homework/editReport/?id=1", decoy)

    async def handle(route: Route) -> None:
        path = route.request.url.removeprefix(BASE)
        body = form_page("") if path.startswith("/decoy/") else report
        await route.fulfill(body=body, content_type="text/html; charset=utf-8")

    await page.route(f"{BASE}/**", handle)
    await page.goto(f"{BASE}/homework/report/1/")
    with pytest.raises(EeClassClientError, match="did not open the report form"):
        await attach_report_form(page, "編輯", timeout_ms=1500)


@contextmanager
def local_ee_class() -> Iterator[str]:
    """A local server: the form under /homework/editReport/, the report page elsewhere."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - name required by BaseHTTPRequestHandler
            editing = self.path.startswith("/homework/editReport/")
            body = (form_page("") if editing else REPORT_PAGE).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()


@pytest.mark.parametrize(
    "page_path", ["/homework/report/1/?next=/index/login", "/homework/report/1/#/index/login"]
)
async def test_fr011_login_path_only_in_query_or_fragment_is_not_a_login_page(
    page_path: str,
) -> None:
    with local_ee_class() as base:
        async with open_report_form(base, {}, page_path, "編輯", timeout_ms=3000) as form:
            assert (await form.read()).title == "使用者01_BA3"


@pytest.mark.parametrize("page_path", ["/index/login?next=/homework/report/1/", "/Index/Login"])
async def test_fr011_redirect_to_login_page_raises_session_expired(page_path: str) -> None:
    with local_ee_class() as base, pytest.raises(SessionExpiredError):
        async with open_report_form(base, {}, page_path, "編輯", timeout_ms=3000):
            pass


# --- FR-013: the client the server uses offers the method with the protocol's signature ---


class CountingAuth:
    def __init__(self) -> None:
        self.logins = 0

    async def login(
        self, username: str | None = None, password: str | None = None
    ) -> dict[str, str]:
        self.logins += 1
        return {"PHPSESSID": "fake"}


def http_client(auth: CountingAuth) -> HttpxEeClassClient:
    settings = Settings(_env_file=None, username="u", password="p", base_url=BASE)
    return HttpxEeClassClient(settings, auth, http_client=httpx.AsyncClient(base_url=BASE))


def test_fr013_httpx_client_satisfies_protocol() -> None:
    assert isinstance(http_client(CountingAuth()), EeClassClient)


async def test_export_eeclass_cookies_filters_external_domains_and_none_values() -> None:
    client = http_client(CountingAuth())
    try:
        client._client.cookies.set("PHPSESSID", "ee-session", domain="eeclass.test")
        client._client.cookies.set("SUB", "sub-cookie", domain=".eeclass.test")
        client._client.cookies.set("PHPSESSID", "evil-session", domain="other.example")
        client._client.cookies.set("EMPTY", None, domain="eeclass.test")  # type: ignore[arg-type]

        assert client._export_eeclass_cookies() == {
            "PHPSESSID": "ee-session",
            "SUB": "sub-cookie",
        }
    finally:
        await client.close()


def test_fr013_httpx_client_save_draft_matches_protocol_signature() -> None:
    assert inspect.signature(HttpxEeClassClient.save_assignment_draft) == inspect.signature(
        EeClassClient.save_assignment_draft
    )
    assert inspect.iscoroutinefunction(HttpxEeClassClient.save_assignment_draft)


async def test_fr013_httpx_client_checks_id_and_files_before_logging_in(tmp_path: Path) -> None:
    auth = CountingAuth()
    client = http_client(auth)
    with pytest.raises(ValueError):
        await client.save_assignment_draft("../1")
    with pytest.raises(AttachmentFileNotFoundError):
        await client.save_assignment_draft("76640", file_paths=[tmp_path / "missing.pdf"])
    assert auth.logins == 0
    await client.close()


async def test_fr006_form_listing_fewer_attachments_than_report_page_raises_before_changes(
    tmp_path: Path,
) -> None:
    # The report page lists one attachment, but the form has not loaded it (yet).
    pages = fake_pages(
        {
            "/course/homework/76640": "course_homework_76640_draft.html",
            "/homework/report/1898030/": "homework_report_76598_withdrawn.html",
        }
    )
    form = FakeForm(attachments=[])
    with pytest.raises(EeClassClientError, match="attachment"):
        await run(pages, FakeBrowser(form), file_paths=[small_file(tmp_path)])
    assert form.calls == []


# --- Upload through the 上傳檔案 dialog (FR-001 / FR-007; FR-014 run failed with 0 listed) ---
# Same ids, classes and labels as the uploadModal in homework_editReport_76598_edit.html. The real
# behaviour lives in ee-class's uploadArea.js / fmc.js, which the fixtures do not include; this
# page encodes the assumption that files only count when the dialog is open, and reach the form
# list once the finished upload's 關閉 button is pressed.
UPLOAD_DIALOG = """
<button id="open-upload" type="button"><span class="text">上傳檔案</span></button>
<div id="media-edit-form_content_uploadModal" class="fs-uploadModal modal fade choosable"
     style="display:none">
 <button type="button" class="close" data-dismiss="modal">&times;</button>
 <div id="media-edit-form_content_uploadModal-area" class="fs-uploadArea">
  <ul class="files-container"></ul>
  <input type="file" name="files[]" multiple>
 </div>
 <div class="buttons text-center" hidden>
  <button type="button" class="btn btn-primary btn-xs close-btn"><span>關閉</span></button>
 </div>
</div>
<script>
 const modal = document.getElementById('media-edit-form_content_uploadModal');
 const input = modal.querySelector('input[type=file]');
 const pending = modal.querySelector('.files-container');
 document.getElementById('open-upload').onclick = () => { modal.style.display = 'block'; };
 input.onchange = () => {
  if (modal.style.display !== 'block' || UPLOAD_NEVER_FINISHES) { return; }
  for (const file of input.files) {
   const li = document.createElement('li'); li.textContent = file.name; pending.appendChild(li);
  }
  modal.querySelector('.buttons').hidden = false;
 };
 modal.querySelector('.close-btn').onclick = () => {
  modal.style.display = 'none';
  const list = document.getElementById('media-edit-form_collapse_filelist');
  const ul = list.querySelector('ul') || list.appendChild(document.createElement('ul'));
  for (const li of [...pending.children]) {
   const item = document.createElement('li');
   item.innerHTML = '<a href="#">' + li.textContent + '</a>' +
     '<button type="button" class="close" data-role="delete" data-id="9">x</button>';
   ul.appendChild(item); li.remove();
  }
 };
</script>"""


async def test_upload_goes_through_the_upload_dialog(page: Page, tmp_path: Path) -> None:
    await serve(page, "", UPLOAD_DIALOG.replace("UPLOAD_NEVER_FINISHES", "false"))
    form = await attach_report_form(page, "編輯", timeout_ms=3000, upload_timeout_ms=3000)

    await form.upload([small_file(tmp_path, "new.txt")])

    assert [a.filename for a in (await form.read()).attachments] == ["new.txt"]


async def test_upload_timeout_reports_what_the_dialog_shows(page: Page, tmp_path: Path) -> None:
    await serve(page, "", UPLOAD_DIALOG.replace("UPLOAD_NEVER_FINISHES", "true"))
    form = await attach_report_form(page, "編輯", timeout_ms=3000, upload_timeout_ms=1500)

    with pytest.raises(EeClassClientError, match="upload dialog visible=True"):
        await form.upload([small_file(tmp_path, "new.txt")])


def test_upload_timeout_grows_with_file_size(tmp_path: Path) -> None:
    # 60 s for any upload plus 1 s per MB (1 MB/s or faster); 4 bytes -> 60 s.
    assert upload_timeout_ms([small_file(tmp_path)]) == 60_000
    big = tmp_path / "big.bin"
    with big.open("wb") as handle:
        handle.truncate(10_000_000)
    assert upload_timeout_ms([small_file(tmp_path), big]) == 70_000


async def test_failure_saves_screenshot_and_trace_without_cookies(tmp_path: Path) -> None:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - name required by BaseHTTPRequestHandler
            body = REPORT_PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    secret = "secret-cookie-value-123"
    try:
        with pytest.raises(EeClassClientError) as raised:
            # The page has 編輯 but no 交作業, so opening the form fails.
            async with open_report_form(
                base,
                {"PHPSESSID": secret},
                "/homework/report/1/",
                "交作業",
                timeout_ms=1500,
                artifacts_dir=tmp_path / "artifacts",
            ):
                pass
    finally:
        server.shutdown()

    notes = " ".join(raised.value.__notes__)
    screenshot = tmp_path / "artifacts" / "report_form_failure.png"
    trace = tmp_path / "artifacts" / "report_form_trace.zip"
    assert str(screenshot) in notes
    assert str(trace) in notes
    assert screenshot.stat().st_size > 0
    with zipfile.ZipFile(trace) as archive:
        for name in archive.namelist():
            assert secret.encode() not in archive.read(name), name
    assert secret not in str(raised.value) + notes


# --- The form editor (010 FR-001 first live run: "did not accept the new content") ---
# A minimal stand-in for ee-class's fmc.js and rteditor.js, behaving as the originals were seen to
# offline: fmc.setValue has no case for an editor field and does nothing; the editor is written
# through fs.rteditor.setValue and read through fmc.getEditor; reading back rewrites the HTML
# (<br> as "\r\n<br />\r\n", quotes as entities, leading spaces dropped) but keeps the text.
EDITOR = """
<script>
 const stored = {};
 window.EDITOR_BEHAVIOUR = 'EDITOR_MODE';
 window.fmc = {
  setValue(id, value) {},
  getEditor(formId, id) {
   const name = document.querySelector('#' + formId + ' [name=' + id + ']').id;
   return {id: id, value: fs.rteditor.getValue(name)};
  },
 };
 window.fs = {rteditor: {
  setValue(name, html) {
   if (EDITOR_BEHAVIOUR === 'ignores') { return; }
   let value = html.replace(/^[ \\u00a0]+/, '').split('<br>').join('\\r\\n<br />\\r\\n')
    .replace(/^\\r\\n/, '').replace(/\\r\\n$/, '')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
   if (EDITOR_BEHAVIOUR === 'loses-text') { value = value.slice(0, -1); }
   if (EDITOR_BEHAVIOUR === 'adds-text') { value = value + 'x'; }
   stored[name] = value;
  },
  getValue(name) {
   const value = stored[name] || '';
   return value.replace(/<[^>]*>/g, '').trim() === '' ? '' : value;
  },
 }};
</script>"""

EDITOR_SAMPLE = (
    "eeclass_mcp_test_內容\n第二行  中間兩個空白\n\n"
    "<b>不是粗體</b> 1 < 2 > 0 & &amp; \"雙引號\" '單引號'"
)


async def test_editor_gets_the_text_through_rteditor_and_keeps_it(page: Page) -> None:
    await serve(page, "", EDITOR.replace("EDITOR_MODE", "keeps-text"))
    form = await attach_report_form(page, "編輯", timeout_ms=3000)

    await form.set_content_html(text_to_content_html(EDITOR_SAMPLE))

    assert content_html_to_text((await form.read()).content_html) == EDITOR_SAMPLE


async def test_editor_cleared_reads_back_empty(page: Page) -> None:
    await serve(page, "", EDITOR.replace("EDITOR_MODE", "keeps-text"))
    form = await attach_report_form(page, "編輯", timeout_ms=3000)
    await form.set_content_html(text_to_content_html("舊內容"))

    await form.set_content_html("")

    assert (await form.read()).content_html == ""


@pytest.mark.parametrize("behaviour", ["ignores", "loses-text", "adds-text"])
async def test_editor_not_holding_the_text_raises(page: Page, behaviour: str) -> None:
    await serve(page, "", EDITOR.replace("EDITOR_MODE", behaviour))
    form = await attach_report_form(page, "編輯", timeout_ms=3000)
    with pytest.raises(EeClassClientError, match="editor"):
        await form.set_content_html(text_to_content_html("第一行\n第二行"))


async def test_editor_dropping_leading_spaces_is_accepted(page: Page) -> None:
    # The editor drops spaces at the start of the content, as when typing into the page.
    await serve(page, "", EDITOR.replace("EDITOR_MODE", "keeps-text"))
    form = await attach_report_form(page, "編輯", timeout_ms=3000)
    await form.set_content_html(text_to_content_html(" 頭空白"))
    assert content_html_to_text((await form.read()).content_html) == "頭空白"


@pytest.mark.parametrize(
    ("editor_html", "text"),
    [
        # Read back from the original editor (rte_try.py, 2026-12-16).
        ("第一行\r\n<br />\r\n第二行", "第一行\n第二行"),
        ("a\r\n<br />\r\n<br />\r\nb", "a\n\nb"),
        ("尾端換行\r\n<br />", "尾端換行\n"),
        ("<br />\r\n開頭換行", "\n開頭換行"),
        ("&quot;雙&quot; &#39;單&#39;", "\"雙\" '單'"),
        ("中間  兩個空白", "中間  兩個空白"),
        # Typed into the page: Enter makes a <div> per line.
        ("<div>第一行</div>\r\n<div>第二行</div>", "第一行\n第二行"),
        ("<div>a</div>\r\n<div><br /></div>\r\n<div>b</div>", "a\n\nb"),
        ("<div>單行</div>", "單行"),
        ("<div>a</div><div>b</div>", "a\nb"),
        ("x<div>a</div>y", "x\na\ny"),
    ],
)
def test_editor_html_reads_as_the_text_shown(editor_html: str, text: str) -> None:
    assert content_html_to_text(editor_html) == text


@pytest.mark.parametrize("blank", ["   ", "\u00a0", "\n\t"])
async def test_fr008_whitespace_only_content_raises_without_attachments(blank: str) -> None:
    form = FakeForm(content_html="舊內容")
    with pytest.raises(EmptySubmissionError):
        await run(fake_pages(DRAFT_PAGES), FakeBrowser(form), content=blank)
    assert form.calls == []


async def test_fr008_whitespace_only_content_clears_when_attachment_remains() -> None:
    form = FakeForm(content_html="舊內容", attachments=[FormAttachment("1", "a.pdf")])
    await run(
        draft_pages("a.pdf"),
        FakeBrowser(form),
        content=" \n\u00a0 ",
    )
    assert form.content_html == ""


async def test_attach_report_form_ignores_decoy_edit_link_in_content(page: Page) -> None:
    decoy = '<div class="app-homework_report-xbox_doc"><a href="#">編輯</a></div>'
    html = REPORT_PAGE.replace("<body>", f"<body>{decoy}")

    async def handle(route: Route) -> None:
        path = route.request.url.removeprefix(BASE)
        body = form_page("") if path.startswith("/homework/editReport/") else html
        await route.fulfill(body=body, content_type="text/html; charset=utf-8")

    await page.route(f"{BASE}/**", handle)
    await page.goto(f"{BASE}/homework/report/1/")
    form = await attach_report_form(page, "編輯", timeout_ms=3000)
    assert (await form.read()).title == "使用者01_BA3"


async def test_attach_report_form_raises_immediately_on_alert(page: Page) -> None:
    html = """<html><body>
<div class="app-homework_report-xbox_title"><div class="fs-tools">
<a href="#" onclick="alert('作業已截止'); return false;"><span class="text">編輯</span></a>
</div></div>
</body></html>"""

    async def handle(route: Route) -> None:
        await route.fulfill(body=html, content_type="text/html; charset=utf-8")

    await page.route(f"{BASE}/**", handle)
    await page.goto(f"{BASE}/homework/report/1/")
    with pytest.raises(EeClassClientError, match="作業已截止"):
        await attach_report_form(page, "編輯", timeout_ms=5000)


async def test_unexpected_confirm_during_save_is_dismissed_and_reported(page: Page) -> None:
    await serve(page, "confirm('非預期視窗')")
    form = await attach_report_form(page, "編輯", timeout_ms=3000)
    with pytest.raises(EeClassClientError, match="非預期視窗"):
        await form.save()

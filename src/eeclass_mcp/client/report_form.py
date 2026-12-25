"""Fill the ee-class report form (交作業 / 編輯作業) without knowing how the page is driven.

Saving a draft (spec 008) and submitting with new content (spec 009) share this module, so both
check local files, keep omitted fields, handle existing attachments, and reject empty reports the
same way. The browser itself sits behind ``ReportForm``; ``browser_form`` implements it.
"""

import html
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from bs4 import BeautifulSoup

from eeclass_mcp.client.protocol import (
    MAX_ATTACHMENT_SIZE_BYTES,
    AssignmentSubmissionAction,
    AttachmentFileNotFoundError,
    AttachmentPolicyRequiredError,
    AttachmentTooLargeError,
    EeClassClientError,
    EmptySubmissionError,
    ExistingAttachmentPolicy,
    OperationAvailability,
    ReportState,
    ReportStateResult,
)
from eeclass_mcp.client.report_state import detect_report_state
from eeclass_mcp.client.routes import _assignment_path
from eeclass_mcp.models.assignment import SubmissionAttachment

GetHtml = Callable[[str], Awaitable[str]]


@dataclass(frozen=True)
class FormAttachment:
    """An attachment listed in the form; ``id`` is what its delete button removes."""

    id: str
    filename: str


@dataclass(frozen=True)
class FormSnapshot:
    """What the form currently holds."""

    title: str
    content_html: str
    attachments: list[FormAttachment]


class ReportForm(Protocol):
    """The open ``#media-edit-form``; every call acts on the live page."""

    async def read(self) -> FormSnapshot: ...

    async def set_title(self, title: str) -> None: ...

    async def set_content_html(self, html: str) -> None: ...

    async def upload(self, paths: list[Path]) -> None:
        """Upload the files and return once all of them are listed in the form."""
        ...

    async def delete(self, attachment_ids: list[str]) -> None: ...

    async def save(self) -> str:
        """Press 暫存 and return the report id of the saved draft."""
        ...


@dataclass(frozen=True)
class PressOutcome:
    """What the page did after a button was pressed; the result is judged by reading it again."""

    refusal: str | None = None
    """Text of an alert shown after the confirmation was accepted."""
    note: str | None = None
    """Anything else unexpected, such as the page not moving on."""


def check_local_files(file_paths: Sequence[Path | str] | None) -> list[Path]:
    """Check every file exists and is within 500 MiB; done before any request (A4)."""
    if isinstance(file_paths, (str, Path)):
        raise TypeError("file_paths must be a list of paths, not a single path")
    paths = [Path(path) for path in file_paths or []]
    for path in paths:
        if not path.is_file():
            raise AttachmentFileNotFoundError(f"Attachment is not an existing file: {path}")
        size = path.stat().st_size
        if size > MAX_ATTACHMENT_SIZE_BYTES:
            raise AttachmentTooLargeError(
                f"Attachment {path.name} is {size} bytes; the limit is "
                f"{MAX_ATTACHMENT_SIZE_BYTES} bytes"
            )
    return paths


async def fill_report_form(
    form: ReportForm,
    *,
    title: str | None,
    content: str | None,
    files: list[Path],
    policy: ExistingAttachmentPolicy | None,
    expected_attachments: int | None = None,
) -> None:
    """Write the caller's values into the form; fields left as ``None`` keep the page value.

    ``expected_attachments`` is how many attachments the report page lists; the form loads them
    separately, so a different count means it is not ready and nothing may be decided from it.
    Everything is checked before the first change, so a refused call leaves the form untouched.
    """
    current = await form.read()
    old_ids = [attachment.id for attachment in current.attachments]
    if expected_attachments is not None and len(old_ids) != expected_attachments:
        raise EeClassClientError(
            f"The form lists {len(old_ids)} attachment(s) but the report page lists "
            f"{expected_attachments}; not changing anything"
        )
    if files and old_ids and policy is None:
        raise AttachmentPolicyRequiredError(
            f"The report already has {len(old_ids)} attachment(s); choose keep_and_add or "
            "replace_all to upload new files"
        )
    replace = bool(files) and policy == ExistingAttachmentPolicy.REPLACE_ALL
    if replace and "" in old_ids:
        raise EeClassClientError(
            "An existing attachment has no delete button; not changing anything"
        )
    if content is None:
        content_html = current.content_html
    elif content.strip(" \t\r\n\u00a0") == "":
        content_html = ""
    else:
        content_html = text_to_content_html(content)
    attachment_count = (0 if replace else len(old_ids)) + len(files)
    if content_html == "" and attachment_count == 0:
        raise EmptySubmissionError("Neither content nor attachments would remain on the report")

    if title:  # Q18: an empty title keeps the page value, like an omitted one
        await form.set_title(title)
    if content is not None:
        await form.set_content_html(content_html)
    if files:
        await form.upload(files)
    if replace:
        # CON-004: old files go only after every new file is listed, whether the delete button
        # removes the file on the server at once or only when the form is saved.
        await form.delete(old_ids)


def report_path(report_id: str) -> str:
    return f"/homework/report/{report_id}/"


_NEEDS_REPORT_PAGE = (ReportState.DRAFT_UNCONFIRMED, ReportState.SUBMITTED_UNCONFIRMED)


@dataclass(frozen=True)
class OpenFormFrom:
    """Where the form opens: the page path and the button to press on it."""

    page_path: str
    button: str
    state: ReportStateResult
    page_html: str


async def locate_form(
    get_html: GetHtml, assignment_id: str, action: AssignmentSubmissionAction
) -> OpenFormFrom:
    """Check ``action`` is possible now and find where to open the form (007 FR-010).

    Raises the error 007 assigns to the state instead of guessing.
    """
    path = _assignment_path(assignment_id)
    page_html = await get_html(path)
    state = detect_report_state(page_html)
    # The assignment page cannot tell a deletable draft or a withdrawable submission apart.
    if state.state in _NEEDS_REPORT_PAGE and state.report_id:
        path = report_path(state.report_id)
        page_html = await get_html(path)
        state = detect_report_state(page_html)
    check = state.operations[action]
    if check.availability is not OperationAvailability.AVAILABLE or check.button is None:
        error = check.error or EeClassClientError
        reason = f": {state.reason}" if state.reason else ""
        raise error(
            f"Cannot {action.value} assignment {assignment_id} in state {state.state}{reason}"
        )
    return OpenFormFrom(path, check.button, state, page_html)


def text_to_content_html(text: str) -> str:
    """Plain text as editor HTML: characters escaped, line breaks as ``<br>`` (A2)."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "<br>".join(html.escape(line, quote=False) for line in lines)


_SOURCE_LINE_BREAK = re.compile(r"\r\n|\r|\n")
_LINE_BLOCKS = ("div", "p")


def content_html_to_text(content_html: str) -> str:
    """The text the editor shows for ``content_html``: the inverse of ``text_to_content_html``.

    Line breaks in the HTML source are the editor's formatting (it writes ``<br>`` as
    ``"\r\n<br />\r\n"``); lines come from ``<br>`` and from the ``<div>`` each Enter makes.
    The outer whitespace is the page template's.
    shortcut: blocks nested inside blocks and other block tags are not separated into lines.
    """
    soup = BeautifulSoup(_SOURCE_LINE_BREAK.sub("", content_html.strip()), "lxml")
    for line_break in soup.find_all("br"):
        parent = line_break.parent
        if parent.name in _LINE_BLOCKS and len(parent.contents) == 1:
            line_break.extract()  # <div><br></div> is one empty line, made by the div itself
        else:
            line_break.replace_with("\n")
    for block in soup.find_all(_LINE_BLOCKS):
        if block.previous_sibling is not None:
            block.insert_before("\n")
        following = block.next_sibling
        if following is not None and getattr(following, "name", None) not in _LINE_BLOCKS:
            block.insert_after("\n")
    return soup.get_text()


@dataclass(frozen=True)
class ReportContents:
    """Title, content and attachments shown on a report page."""

    title: str | None
    content: str | None
    attachments: list[SubmissionAttachment]
    content_html: str | None
    """Raw content; unlike ``content`` it is not empty when there is only an image."""


def read_report_contents(page_html: str) -> ReportContents:
    """Read what the student handed in from ``/homework/report/{report_id}/`` (FR-010)."""
    soup = BeautifulSoup(page_html, "lxml")
    title = soup.select_one(".app-homework_report-xbox_title .fs-page-header .title")
    body = soup.select_one(".app-homework_report-xbox_doc .fs-block-body")
    attachments = []
    for link in soup.select(".app-homework_report-xbox_doc_attachList .fs-filelist li a"):
        hint = link.select_one(".fs-hint")
        size = hint.extract().get_text(strip=True).strip("()") if hint else ""
        attachments.append(
            SubmissionAttachment(
                filename=link.get_text(strip=True),
                file_size=size or None,
                download_url=str(link.get("href")) if link.get("href") else None,
            )
        )
    return ReportContents(
        title=title.get_text(strip=True) if title else None,
        content=content_html_to_text(body.decode_contents()) if body else None,
        attachments=attachments,
        content_html=body.decode_contents().strip() if body else None,
    )

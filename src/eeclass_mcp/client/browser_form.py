"""Drive the ee-class report form (``#media-edit-form``) in headless Chromium.

The form only works with its own JavaScript (chunked uploads, attachment list, 暫存 checks), so it
is opened the way a student does: press 交作業 or 編輯 and work inside the iframe that appears.
Implements ``report_form.ReportForm``; only the integration test exercises it against ee-class.
"""

import asyncio
import json
import re
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import BrowserContext, Dialog, Frame, Page, async_playwright
from playwright.async_api import Error as PlaywrightError

from eeclass_mcp.client.protocol import EeClassClientError, SessionExpiredError
from eeclass_mcp.client.report_form import (
    FormAttachment,
    FormSnapshot,
    PressOutcome,
    content_html_to_text,
)
from eeclass_mcp.client.report_state import _REPORT_PATH

_FORM = "#media-edit-form"
_FILE_LIST = "#media-edit-form_collapse_filelist li"
_UPLOAD_MODAL = "#media-edit-form_content_uploadModal"
_UPLOAD_BUTTON = re.compile(r"^\s*上傳檔案\s*$")
_UPLOAD_BASE_MS = 60_000
_UPLOAD_BYTES_PER_MS = 1_000  # assume at least 1 MB/s
_POLL_SECONDS = 0.1
_EDIT_PATH = "/homework/editReport/"
_LOGIN_PATH = "/index/login"
# Only the page's own buttons: the student's content may contain links with the same text.
_FORM_OPEN_BUTTONS = (
    ".app-course_homework-show > .text-center.fs-margin-default > a.btn:visible, "
    ".app-homework_report-xbox_title .fs-tools a:visible"
)
_REPORT_BUTTONS = (
    ".app-homework_report-xbox_alert button:visible, "
    ".app-homework_report-xbox_title .fs-tools a:visible"
)
_DELETE_ATTACHMENT_CONFIRM = re.compile(r"^確定要刪除\s*.+\s*嗎[？?]$")

# The page checks the editor through fmc.getEditor; the textarea is the fallback without fmc.
_READ_CONTENT = """() => {
    const editor = window.fmc && fmc.getEditor ? fmc.getEditor('media-edit-form', 'content') : null;
    return editor ? editor.value : document.querySelector('#media-edit-form_content').value;
}"""
# fmc.setValue does nothing for an editor field; the editor itself is fs.rteditor (rteditor.js).
_WRITE_CONTENT = """(html) => {
    const textarea = document.querySelector('#media-edit-form_content');
    if (window.fs && fs.rteditor && fs.rteditor.setValue) {
        fs.rteditor.setValue(textarea.id, html);
    } else {
        textarea.value = html;
    }
}"""
_OUTER_SPACES = " \u00a0"  # the editor drops them at the start, as when typing into the page


def _url_path(url: str) -> str:
    """Only the path counts: a query such as ``next=/homework/...`` names another page."""
    return urlsplit(url).path


class BrowserReportForm:
    """``ReportForm`` backed by the form iframe of a Playwright page."""

    def __init__(
        self, page: Page, frame: Frame, timeout_ms: float, upload_timeout_ms: float | None
    ):
        self._page = page
        self._frame = frame
        self._timeout_ms = timeout_ms
        self._upload_timeout_ms = upload_timeout_ms
        self._alerts: list[str] = []
        self._navigated: list[str] = []
        self._expecting_delete_confirm = False
        page.on("dialog", self._on_dialog)
        page.on("framenavigated", self._on_navigated)

    async def _on_dialog(self, dialog: Dialog) -> None:
        # Only deleting an attachment expects a confirmation dialog; dismiss anything else.
        if (
            dialog.type == "confirm"
            and self._expecting_delete_confirm
            and _DELETE_ATTACHMENT_CONFIRM.match(dialog.message.strip())
        ):
            await dialog.accept()
            return
        self._alerts.append(dialog.message)
        await dialog.dismiss()

    def _on_navigated(self, frame: Frame) -> None:
        if frame == self._page.main_frame:
            self._navigated.append(frame.url)

    async def read(self) -> FormSnapshot:
        title = await self._frame.input_value(f"{_FORM} input[name='title']")
        content = await self._frame.evaluate(_READ_CONTENT)
        return FormSnapshot(title, content or "", await self._attachments())

    async def _attachments(self) -> list[FormAttachment]:
        items = await self._frame.locator(_FILE_LIST).all()
        attachments = []
        for item in items:
            delete = item.locator("[data-role='delete']")
            attachment_id = await delete.get_attribute("data-id") if await delete.count() else ""
            name = (await item.locator("a").first.inner_text()).strip()
            attachments.append(FormAttachment(attachment_id or "", name))
        return attachments

    async def set_title(self, title: str) -> None:
        await self._frame.fill(f"{_FORM} input[name='title']", title)

    async def set_content_html(self, html: str) -> None:
        await self._frame.evaluate(_WRITE_CONTENT, html)
        held = await self._frame.evaluate(_READ_CONTENT) or ""
        # The editor rewrites the HTML (line breaks, quotes as entities), so the text is compared.
        if html == "":
            accepted = held == ""
        else:
            wanted = content_html_to_text(html).strip(_OUTER_SPACES)
            accepted = held != "" and content_html_to_text(held).strip(_OUTER_SPACES) == wanted
        if not accepted:
            raise EeClassClientError("The form editor did not accept the new content")

    async def upload(self, paths: list[Path]) -> None:
        """Upload like a student: open 上傳檔案, choose the files, close the dialog when done."""
        expected = len(await self._attachments()) + len(paths)
        modal = self._frame.locator(_UPLOAD_MODAL)
        await self._frame.locator("button:visible", has_text=_UPLOAD_BUTTON).first.click()
        await modal.wait_for(state="visible", timeout=self._timeout_ms)
        await modal.locator("input[type='file']").set_input_files([str(p) for p in paths])

        timeout_ms = self._upload_timeout_ms or upload_timeout_ms(paths)
        deadline = time.monotonic() + timeout_ms / 1000
        close = modal.locator(".close-btn")
        while (listed := await self._frame.locator(_FILE_LIST).count()) != expected:
            self._raise_on_alert("upload")
            if await close.is_visible():  # shown once the dialog has finished uploading
                await close.click()
            if time.monotonic() > deadline:
                raise EeClassClientError(
                    f"The form lists {listed} attachment(s) {timeout_ms / 1000:g} s after "
                    f"upload, expected {expected}; {await self._upload_dialog_state()}"
                )
            await asyncio.sleep(_POLL_SECONDS)
        if await modal.is_visible():
            dismiss = close if await close.is_visible() else modal.locator("[data-dismiss='modal']")
            await dismiss.first.click()

        listed_names = {attachment.filename for attachment in await self._attachments()}
        missing = [path.name for path in paths if path.name not in listed_names]
        if missing:
            raise EeClassClientError(f"Uploaded files are not listed in the form: {missing}")

    async def _upload_dialog_state(self) -> str:
        """What the upload dialog shows, for the error message (file names, no page tokens)."""
        modal = self._frame.locator(_UPLOAD_MODAL)
        pending = await modal.locator(".files-container li").all_inner_texts()
        bar = modal.locator(".progress-bar")
        progress = await bar.first.get_attribute("style") if await bar.count() else None
        return (
            f"upload dialog visible={await modal.is_visible()}, "
            f"dialog files={[' '.join(text.split()) for text in pending]}, progress={progress!r}"
        )

    async def delete(self, attachment_ids: list[str]) -> None:
        if "" in attachment_ids:
            raise EeClassClientError("An existing attachment has no delete button")
        self._expecting_delete_confirm = True
        try:
            for attachment_id in attachment_ids:
                remaining = len(await self._attachments()) - 1
                # The id comes from the page, so it is quoted rather than pasted into the selector.
                await self._frame.click(
                    f"[data-role='delete'][data-id={json.dumps(attachment_id)}]"
                )
                await self._wait_for_count(remaining, self._timeout_ms, "delete")
        finally:
            self._expecting_delete_confirm = False

    async def _wait_for_count(self, count: int, timeout_ms: float, step: str) -> None:
        deadline = time.monotonic() + timeout_ms / 1000
        while (listed := await self._frame.locator(_FILE_LIST).count()) != count:
            self._raise_on_alert(step)
            if time.monotonic() > deadline:
                raise EeClassClientError(
                    f"The form lists {listed} attachment(s) after {step}, expected {count}"
                )
            await asyncio.sleep(_POLL_SECONDS)

    def _raise_on_alert(self, step: str) -> None:
        if self._alerts:
            raise EeClassClientError(f"ee-class refused the {step}: {' / '.join(self._alerts)}")

    async def save(self) -> str:
        self._alerts.clear()
        self._navigated.clear()
        await self._frame.locator(f"{_FORM} button", has_text="暫存").click()
        deadline = time.monotonic() + self._timeout_ms / 1000
        while True:
            self._raise_on_alert("save")
            for url in self._navigated:
                if match := _REPORT_PATH.fullmatch(_url_path(url)):
                    await self._page.wait_for_load_state()
                    return match[1]
            if time.monotonic() > deadline:
                raise EeClassClientError(
                    f"After pressing 暫存 the browser did not return to a report page within "
                    f"{self._timeout_ms / 1000:g} s"
                )
            await asyncio.sleep(_POLL_SECONDS)


async def attach_report_form(
    page: Page,
    button: str,
    *,
    timeout_ms: float = 30_000,
    upload_timeout_ms: float | None = None,
) -> BrowserReportForm:
    """Press ``button`` (交作業 or 編輯) on the loaded page and return the form it opens.

    ``upload_timeout_ms`` of ``None`` sizes the upload wait by the files (``upload_timeout_ms``).
    """
    label = re.compile(rf"^\s*{re.escape(button)}\s*$")
    alerts: list[str] = []

    async def on_dialog(dialog: Dialog) -> None:
        alerts.append(dialog.message)
        with suppress(PlaywrightError):
            await dialog.dismiss()

    page.on("dialog", on_dialog)
    try:
        try:
            await page.locator(_FORM_OPEN_BUTTONS, has_text=label).first.click(timeout=timeout_ms)
            deadline = time.monotonic() + timeout_ms / 1000
            while True:
                if alerts:
                    raise EeClassClientError(f"ee-class refused {button!r}: {' / '.join(alerts)}")
                if _url_path(page.url).lower().startswith(_LOGIN_PATH):
                    raise SessionExpiredError(
                        "ee-class asked to log in again while opening the form"
                    )
                frames = [f for f in page.frames if _url_path(f.url).startswith(_EDIT_PATH)]
                if frames:
                    break
                if time.monotonic() > deadline:
                    raise EeClassClientError(f"Pressing {button!r} did not open the report form")
                await asyncio.sleep(_POLL_SECONDS)
            frame = frames[0]
            await frame.wait_for_selector(_FORM, timeout=timeout_ms)
            # The existing attachments are fetched by the page after it loads.
            await page.wait_for_load_state("networkidle", timeout=timeout_ms)
            if alerts:
                raise EeClassClientError(f"ee-class refused {button!r}: {' / '.join(alerts)}")
            if _url_path(page.url).lower().startswith(_LOGIN_PATH):
                raise SessionExpiredError("ee-class asked to log in again while opening the form")
        except PlaywrightError as error:
            raise EeClassClientError(f"Could not open the report form: {error}") from error
    finally:
        page.remove_listener("dialog", on_dialog)
    return BrowserReportForm(page, frame, timeout_ms, upload_timeout_ms)


async def press_report_button(
    page: Page, button: str, confirm_text: str, *, timeout_ms: float = 30_000
) -> PressOutcome:
    """Press 繳交, 收回作業 or 刪除 on the loaded report page, accepting only ``confirm_text``.

    Raises when nothing was sent: the button is missing, or another window came up and was
    cancelled. Once the confirmation is accepted it always returns, because the request may have
    reached ee-class and only reading the page again can tell.
    """
    accepted = False
    unexpected: list[str] = []
    moved = False

    async def on_dialog(dialog: Dialog) -> None:
        nonlocal accepted
        expected = dialog.type == "confirm" and dialog.message.strip() == confirm_text
        # Recorded before answering, so a lost browser cannot hide that the press went through.
        accept = expected and not accepted and not unexpected
        if accept:
            accepted = True
        else:
            unexpected.append(dialog.message)
        with suppress(PlaywrightError):
            await (dialog.accept() if accept else dialog.dismiss())

    def on_navigated(frame: Frame) -> None:
        nonlocal moved
        if accepted and frame == page.main_frame:
            moved = True

    page.on("dialog", on_dialog)
    page.on("framenavigated", on_navigated)
    label = re.compile(rf"^\s*{re.escape(button)}\s*$")
    try:
        await page.locator(_REPORT_BUTTONS, has_text=label).first.click(timeout=timeout_ms)
    except PlaywrightError as error:
        if not accepted and not unexpected:
            raise EeClassClientError(f"Could not press {button!r}: {error}") from error

    deadline = time.monotonic() + timeout_ms / 1000
    while not moved and not unexpected and time.monotonic() < deadline:
        await asyncio.sleep(_POLL_SECONDS)
    if unexpected:
        text = " / ".join(unexpected)
        if not accepted:
            raise EeClassClientError(
                f"Pressing {button!r} showed {text!r} instead of {confirm_text!r}; cancelled, "
                "nothing was sent"
            )
        return PressOutcome(refusal=text)
    if moved:
        return PressOutcome()
    waited = f"within {timeout_ms / 1000:g} s"
    if not accepted:
        return PressOutcome(note=f"no confirmation window appeared {waited}")
    return PressOutcome(note=f"the page did not move on {waited} after confirming")


@asynccontextmanager
async def _open_page(
    base_url: str,
    cookies: Mapping[str, str],
    page_path: str,
    *,
    headless: bool,
    timeout_ms: float,
    artifacts_dir: Path | None,
) -> AsyncIterator[Page]:
    """Open ``page_path`` with the session ``cookies``.

    With ``artifacts_dir``, a failure saves a screenshot and a Playwright trace there and adds
    their paths to the error as a note. Tracing starts after the cookies are set and records no
    network snapshots, so the cookies stay out of the trace.
    """
    async with async_playwright() as playwright:
        try:
            browser = await playwright.chromium.launch(headless=headless)
        except PlaywrightError as error:
            raise EeClassClientError(f"Could not start Chromium: {error}") from error
        context = None
        page = None
        try:
            try:
                context = await browser.new_context()
                await context.add_cookies(
                    [{"name": n, "value": v, "url": base_url} for n, v in cookies.items()]
                )
                if artifacts_dir:
                    await context.tracing.start(screenshots=True, snapshots=False)
                page = await context.new_page()
                await page.goto(f"{base_url}{page_path}", timeout=timeout_ms)
            except PlaywrightError as error:
                raise EeClassClientError(f"Could not open {page_path}: {error}") from error
            if _url_path(page.url).lower().startswith(_LOGIN_PATH):
                raise SessionExpiredError("ee-class asked to log in again while opening the form")
            yield page
        except Exception as error:
            if artifacts_dir and context is not None:
                await _save_artifacts(error, context, page, artifacts_dir)
            raise
        finally:
            await browser.close()


@asynccontextmanager
async def open_report_form(
    base_url: str,
    cookies: Mapping[str, str],
    page_path: str,
    button: str,
    *,
    headless: bool = True,
    timeout_ms: float = 30_000,
    artifacts_dir: Path | None = None,
) -> AsyncIterator[BrowserReportForm]:
    """Open ``page_path`` (see ``_open_page``) and press ``button`` to open the form."""
    async with _open_page(
        base_url,
        cookies,
        page_path,
        headless=headless,
        timeout_ms=timeout_ms,
        artifacts_dir=artifacts_dir,
    ) as page:
        form = await attach_report_form(page, button, timeout_ms=timeout_ms)
        try:
            yield form
        except PlaywrightError as error:
            raise EeClassClientError(
                f"The browser failed while filling the form: {error}"
            ) from error


async def open_and_press(
    base_url: str,
    cookies: Mapping[str, str],
    page_path: str,
    button: str,
    confirm_text: str,
    *,
    headless: bool = True,
    timeout_ms: float = 30_000,
    artifacts_dir: Path | None = None,
) -> PressOutcome:
    """Open the report page (see ``_open_page``) and press a button (``press_report_button``)."""
    outcome = None
    try:
        async with _open_page(
            base_url,
            cookies,
            page_path,
            headless=headless,
            timeout_ms=timeout_ms,
            artifacts_dir=artifacts_dir,
        ) as page:
            outcome = await press_report_button(page, button, confirm_text, timeout_ms=timeout_ms)
    except PlaywrightError as error:
        # Failing to close the browser must not hide that the button was already pressed.
        if outcome is None:
            raise EeClassClientError(f"The browser failed on {page_path}: {error}") from error
    return outcome


async def _save_artifacts(
    error: Exception, context: BrowserContext, page: Page | None, directory: Path
) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    screenshot = directory / "report_form_failure.png"
    trace = directory / "report_form_trace.zip"
    saved = []
    try:
        if page is not None:
            await page.screenshot(path=screenshot, full_page=True)
            saved.append(f"screenshot: {screenshot}")
        await context.tracing.stop(path=trace)
        saved.append(f"trace (open with `uv run playwright show-trace`): {trace}")
    except PlaywrightError as artifact_error:
        saved.append(f"could not save all browser artifacts: {artifact_error}")
    error.add_note("Browser artifacts -> " + "; ".join(saved))


def upload_timeout_ms(paths: list[Path]) -> float:
    """How long uploading ``paths`` may take: 60 s plus 1 s per MB."""
    total = sum(path.stat().st_size for path in paths)
    return _UPLOAD_BASE_MS + total // _UPLOAD_BYTES_PER_MS

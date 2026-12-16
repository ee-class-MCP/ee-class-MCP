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
from contextlib import asynccontextmanager
from pathlib import Path

from playwright.async_api import Dialog, Frame, Page, async_playwright
from playwright.async_api import Error as PlaywrightError

from eeclass_mcp.client.protocol import EeClassClientError, SessionExpiredError
from eeclass_mcp.client.report_form import FormAttachment, FormSnapshot

_FORM = "#media-edit-form"
_FILE_LIST = "#media-edit-form_collapse_filelist li"
_FILE_INPUT = "#media-edit-form_content_uploadModal-area input[type='file']"
_REPORT_URL = re.compile(r"/homework/report/([0-9]+)/?(?:[?#]|$)")
_POLL_SECONDS = 0.1

# The page checks the editor through fmc.getEditor; the textarea is the fallback without fmc.
_READ_CONTENT = """() => {
    const editor = window.fmc && fmc.getEditor ? fmc.getEditor('media-edit-form', 'content') : null;
    return editor ? editor.value : document.querySelector('#media-edit-form_content').value;
}"""
_WRITE_CONTENT = """(html) => {
    document.querySelector('#media-edit-form_content').value = html;
    if (window.fmc && fmc.setValue) { fmc.setValue('content', html); }
}"""


class BrowserReportForm:
    """``ReportForm`` backed by the form iframe of a Playwright page."""

    def __init__(self, page: Page, frame: Frame, timeout_ms: float, upload_timeout_ms: float):
        self._page = page
        self._frame = frame
        self._timeout_ms = timeout_ms
        self._upload_timeout_ms = upload_timeout_ms
        self._alerts: list[str] = []
        self._navigated: list[str] = []
        page.on("dialog", self._on_dialog)
        page.on("framenavigated", self._on_navigated)

    async def _on_dialog(self, dialog: Dialog) -> None:
        # Deleting an attachment may ask for confirmation; any alert means the page refused.
        if dialog.type == "confirm":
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
        if (await self._frame.evaluate(_READ_CONTENT) or "") != html:
            raise EeClassClientError("The form editor did not accept the new content")

    async def upload(self, paths: list[Path]) -> None:
        expected = len(await self._attachments()) + len(paths)
        await self._frame.set_input_files(_FILE_INPUT, [str(path) for path in paths])
        await self._wait_for_count(expected, self._upload_timeout_ms, "upload")
        listed = {attachment.filename for attachment in await self._attachments()}
        missing = [path.name for path in paths if path.name not in listed]
        if missing:
            raise EeClassClientError(f"Uploaded files are not listed in the form: {missing}")

    async def delete(self, attachment_ids: list[str]) -> None:
        if "" in attachment_ids:
            raise EeClassClientError("An existing attachment has no delete button")
        for attachment_id in attachment_ids:
            remaining = len(await self._attachments()) - 1
            # The id comes from the page, so it is quoted rather than pasted into the selector.
            await self._frame.click(f"[data-role='delete'][data-id={json.dumps(attachment_id)}]")
            await self._wait_for_count(remaining, self._timeout_ms, "delete")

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
                if match := _REPORT_URL.search(url):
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
    upload_timeout_ms: float = 600_000,
) -> BrowserReportForm:
    """Press ``button`` (交作業 or 編輯) on the loaded page and return the form it opens."""
    label = re.compile(rf"^\s*{re.escape(button)}\s*$")
    try:
        await page.locator("a:visible, button:visible", has_text=label).first.click(
            timeout=timeout_ms
        )
        deadline = time.monotonic() + timeout_ms / 1000
        while not (frames := [f for f in page.frames if "/homework/editReport/" in f.url]):
            if time.monotonic() > deadline:
                raise EeClassClientError(f"Pressing {button!r} did not open the report form")
            await asyncio.sleep(_POLL_SECONDS)
        frame = frames[0]
        await frame.wait_for_selector(_FORM, timeout=timeout_ms)
        # The existing attachments are fetched by the page after it loads.
        await page.wait_for_load_state("networkidle", timeout=timeout_ms)
    except PlaywrightError as error:
        raise EeClassClientError(f"Could not open the report form: {error}") from error
    return BrowserReportForm(page, frame, timeout_ms, upload_timeout_ms)


@asynccontextmanager
async def open_report_form(
    base_url: str,
    cookies: Mapping[str, str],
    page_path: str,
    button: str,
    *,
    headless: bool = True,
    timeout_ms: float = 30_000,
) -> AsyncIterator[BrowserReportForm]:
    """Open ``page_path`` with the session ``cookies`` and press ``button`` to open the form."""
    async with async_playwright() as playwright:
        try:
            browser = await playwright.chromium.launch(headless=headless)
        except PlaywrightError as error:
            raise EeClassClientError(f"Could not start Chromium: {error}") from error
        try:
            try:
                context = await browser.new_context()
                await context.add_cookies(
                    [{"name": n, "value": v, "url": base_url} for n, v in cookies.items()]
                )
                page = await context.new_page()
                await page.goto(f"{base_url}{page_path}", timeout=timeout_ms)
            except PlaywrightError as error:
                raise EeClassClientError(f"Could not open {page_path}: {error}") from error
            if "/index/login" in page.url.lower():
                raise SessionExpiredError("ee-class asked to log in again while opening the form")
            form = await attach_report_form(page, button, timeout_ms=timeout_ms)
            try:
                yield form
            except PlaywrightError as error:
                raise EeClassClientError(
                    f"The browser failed while filling the form: {error}"
                ) from error
        finally:
            await browser.close()

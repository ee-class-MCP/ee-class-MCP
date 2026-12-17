"""What the live tests do to the configured test assignment (spec 009 FR-014 / FR-015, spec 010).

Kept apart from the live tests so that ``test_submit_withdraw_delete.py`` can check the guards
offline with a fake client. Printing is fine here: nothing in ``tests/`` runs inside the server.
"""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pytest
from pydantic_settings import BaseSettings, SettingsConfigDict

from eeclass_mcp.client.protocol import (
    AssignmentSubmissionResult,
    DraftNotDeletableError,
    EeClassClient,
    ExistingAttachmentPolicy,
    ReportState,
)
from eeclass_mcp.client.report_form import ReportContents, read_report_contents, report_path
from eeclass_mcp.client.report_state import detect_report_state
from eeclass_mcp.models.assignment import AssignmentStatus

TEST_FILE_PREFIX = "eeclass_mcp_test_"
_SUBMITTED = (
    ReportState.SUBMITTED_UNCONFIRMED,
    ReportState.SUBMITTED_WITHDRAWABLE,
    ReportState.SUBMITTED_NOT_WITHDRAWABLE,
)


class _LiveTestConfig(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="EECLASS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    test_assignment_id: str = ""


def require_live_assignment_id() -> str:
    """Return EECLASS_TEST_ASSIGNMENT_ID from env or .env, or skip the live test."""
    assignment_id = _LiveTestConfig().test_assignment_id.strip()
    if not assignment_id:
        pytest.skip("EECLASS_TEST_ASSIGNMENT_ID is not configured")
    return assignment_id


@dataclass(frozen=True)
class LiveReport:
    """The assignment as the pages show it now."""

    state: ReportState
    page_html: str
    contents: ReportContents

    @property
    def filenames(self) -> list[str]:
        return [attachment.filename for attachment in self.contents.attachments]


async def read_live(client: EeClassClient, assignment_id: str) -> LiveReport:
    page_html = await client.get_html(f"/course/homework/{assignment_id}")
    found = detect_report_state(page_html)
    if found.report_id:
        page_html = await client.get_html(report_path(found.report_id))
        found = detect_report_state(page_html)
    return LiveReport(found.state, page_html, read_report_contents(page_html))


def _new_test_file(directory: Path) -> Path:
    path = directory / f"{TEST_FILE_PREFIX}{datetime.now():%Y%m%d_%H%M%S}.txt"
    path.write_text("ee-class MCP spec 009 integration test file\n", encoding="utf-8")
    return path


def _check_only_test_files(live: LiveReport, assignment_id: str, refusal: str = "不刪除") -> None:
    """Q22: deleting cannot be undone, so anything that is not ours stops the test."""
    names = live.filenames
    ours = bool(names) and all(name.startswith(TEST_FILE_PREFIX) for name in names)
    if not ours or live.contents.content_html != "":
        pytest.fail(
            f"作業 {assignment_id} 的暫存不只有測試檔（附件 {names}，"
            f"內容{'空白' if live.contents.content_html == '' else '不是空白'}），{refusal}"
        )


async def run_delete_scenario(
    client: EeClassClient, base_url: str, directory: Path, assignment_id: str
) -> None:
    """FR-014: delete a draft that holds nothing but test files."""
    start = await read_live(client, assignment_id)
    if start.state is ReportState.WITHDRAWN_DRAFT:
        pytest.skip(
            f"作業 {assignment_id} 是收回後的暫存，頁面沒有「刪除」鍵；不動作業，刪除只有離線驗證"
        )
    if start.state not in (ReportState.NOT_SUBMITTED, ReportState.DRAFT):
        pytest.fail(f"作業 {assignment_id} 起始狀態是 {start.state}，不動作業")
    if start.state is ReportState.DRAFT:
        _check_only_test_files(start, assignment_id)
    try:
        if start.state is ReportState.NOT_SUBMITTED:
            await client.save_assignment_draft(
                assignment_id,
                file_paths=[_new_test_file(directory)],
                existing_attachment_policy=ExistingAttachmentPolicy.KEEP_AND_ADD,
            )
            _check_only_test_files(await read_live(client, assignment_id), assignment_id)
        result = await client.delete_assignment_draft(assignment_id)
        assert result.status is AssignmentStatus.NOT_SUBMITTED
        assert result.report_id is None
        end = await read_live(client, assignment_id)
        assert end.state is ReportState.NOT_SUBMITTED
        print(f"最後狀態：{end.state}")
    except BaseException:
        await _print_last_state(client, base_url, assignment_id)
        raise


async def run_submit_scenario(
    client: EeClassClient, base_url: str, directory: Path, assignment_id: str
) -> None:
    """FR-015: submit with a new file, withdraw, try to delete, submit as is, withdraw."""
    start = await read_live(client, assignment_id)
    if start.state is ReportState.DRAFT:
        pytest.fail(f"作業 {assignment_id} 還有「刪除」鍵，請先跑 FR-014；不動作業")
    if start.state not in (ReportState.NOT_SUBMITTED, ReportState.WITHDRAWN_DRAFT):
        pytest.fail(f"作業 {assignment_id} 起始狀態是 {start.state}，不動作業")
    test_file = _new_test_file(directory)
    expected = [*start.filenames, test_file.name]
    if start.state is ReportState.NOT_SUBMITTED:
        expected = [test_file.name]

    async def check(text: str, state: ReportState) -> None:
        live = await read_live(client, assignment_id)
        assert live.state is state
        assert text in live.page_html
        assert live.filenames == expected

    # From here on a submitted state is this test's own doing (CON-009).
    try:
        result = await client.submit_assignment(
            assignment_id,
            file_paths=[test_file],
            existing_attachment_policy=ExistingAttachmentPolicy.KEEP_AND_ADD,
        )
        assert result.status is AssignmentStatus.SUBMITTED
        await check("此作業已繳交", ReportState.SUBMITTED_WITHDRAWABLE)

        result = await client.withdraw_assignment(assignment_id)
        assert result.status is AssignmentStatus.DRAFTED
        assert result.can_delete_draft is False
        await check("作業編輯中，尚未繳交", ReportState.WITHDRAWN_DRAFT)

        with pytest.raises(DraftNotDeletableError):
            await client.delete_assignment_draft(assignment_id)

        result = await client.submit_assignment(assignment_id)
        assert result.status is AssignmentStatus.SUBMITTED
        await check("此作業已繳交", ReportState.SUBMITTED_WITHDRAWABLE)

        result = await client.withdraw_assignment(assignment_id)
        assert result.status is AssignmentStatus.DRAFTED
        await check("作業編輯中，尚未繳交", ReportState.WITHDRAWN_DRAFT)
        print(f"最後狀態：{ReportState.WITHDRAWN_DRAFT}，附件：{expected}")
    except BaseException:  # also Ctrl+C: the assignment must not silently stay submitted
        await _withdraw_once_if_submitted(client, assignment_id)
        await _print_last_state(client, base_url, assignment_id)
        raise


CONTENTS_TEST_TITLE = f"{TEST_FILE_PREFIX}標題"
CONTENTS_TEST_TEXT = (
    f"{TEST_FILE_PREFIX}內容\n"
    "第二行  中間兩個空白\n"
    "\n"
    "<b>不是粗體</b> 1 < 2 > 0 & &amp; \"雙引號\" '單引號'"
)


async def run_contents_scenario(
    client: EeClassClient, base_url: str, directory: Path, assignment_id: str
) -> None:
    """Spec 010 FR-001: write title and text, replace the files, clear the text (never submits)."""
    start = await read_live(client, assignment_id)
    if start.state not in (ReportState.DRAFT, ReportState.WITHDRAWN_DRAFT):
        pytest.fail(f"作業 {assignment_id} 起始狀態是 {start.state}，不寫入")
    _check_only_test_files(start, assignment_id, "不寫入")
    original = start.contents.title
    if not original or original.startswith(TEST_FILE_PREFIX):
        pytest.fail(
            f"作業 {assignment_id} 讀不到標題或標題是測試標記開頭（{original!r}），"
            "上次可能沒復原、原標題已無從得知；不寫入"
        )
    print(f"原標題：{original}")

    async def check(result: AssignmentSubmissionResult, title: str, text: str, files: list[str]):
        live = await read_live(client, assignment_id)
        for seen in (
            (live.state, live.contents.title, live.contents.content, live.filenames),
            (live.state, result.title, result.content, [a.filename for a in result.attachments]),
        ):
            assert seen == (start.state, title, text, files)
        if text == "":  # text alone misses tags left without text, such as an empty <p>
            assert live.contents.content_html == ""

    try:
        result = await client.save_assignment_draft(
            assignment_id, title=CONTENTS_TEST_TITLE, content=CONTENTS_TEST_TEXT
        )
        await check(result, CONTENTS_TEST_TITLE, CONTENTS_TEST_TEXT, start.filenames)

        test_file = _new_test_file(directory)
        result = await client.save_assignment_draft(
            assignment_id,
            file_paths=[test_file],
            existing_attachment_policy=ExistingAttachmentPolicy.REPLACE_ALL,
        )
        await check(result, CONTENTS_TEST_TITLE, CONTENTS_TEST_TEXT, [test_file.name])

        result = await client.save_assignment_draft(assignment_id, title=original, content="")
        await check(result, original, "", [test_file.name])
        print(f"最後狀態：{start.state}，標題：{original}，附件：{[test_file.name]}")
    except BaseException:  # also Ctrl+C: test text must not stay on the user's assignment
        await _restore_once(client, start.state, original, assignment_id)
        await _print_last_contents(client, base_url, assignment_id)
        raise


def _not_restorable(live: LiveReport, state: ReportState) -> str | None:
    """Why the page cannot be judged or written safely; ``None`` when it is the draft."""
    if live.state is not state:
        return f"狀態是 {live.state}，不是 {state}"
    if live.contents.title is None or live.contents.content_html is None:
        return "讀不到標題或內容"
    return None


async def _restore_once(
    client: EeClassClient, state: ReportState, original: str, assignment_id: str
) -> None:
    """CON-003: put back a test title and clear the content; never touch the attachments.

    Writes only to the draft it can read, and says so plainly when the page is not restored.
    """
    try:
        live = await read_live(client, assignment_id)
        problem = _not_restorable(live, state)
        if problem is None:
            changes: dict[str, str] = {}
            if live.contents.title.startswith(TEST_FILE_PREFIX):
                changes["title"] = original
            if live.contents.content_html != "":
                changes["content"] = ""
            if not changes:
                return
            print(f"測試失敗，嘗試復原一次：{sorted(changes)}")
            await client.save_assignment_draft(assignment_id, **changes)
            live = await read_live(client, assignment_id)
            problem = _not_restorable(live, state)
            if problem is None and live.contents.title.startswith(TEST_FILE_PREFIX):
                problem = "寫入後標題仍是測試標記開頭"
            if problem is None and live.contents.content_html != "":
                problem = "寫入後內容不是空白"
    except Exception as error:
        problem = f"{type(error).__name__}: {error}"
    if problem:
        print(f"沒有復原成功：{problem}；原標題：{original}，請手動改回標題並清空內容")


async def _print_last_contents(client: EeClassClient, base_url: str, assignment_id: str) -> None:
    try:
        live = await read_live(client, assignment_id)
        content = {None: "讀不到", "": "空白"}.get(live.contents.content_html, "不是空白")
        print(
            f"最後狀態：{live.state}，標題：{live.contents.title}，內容{content}，"
            f"附件：{live.filenames}"
        )
    except Exception as error:
        print(f"讀不到最後狀態：{error}")
    print(f"請打開 {base_url.rstrip('/')}/course/homework/{assignment_id} 確認標題與內容")


async def _withdraw_once_if_submitted(client: EeClassClient, assignment_id: str) -> None:
    try:
        if (await read_live(client, assignment_id)).state in _SUBMITTED:
            print("測試失敗時作業停在已繳交，嘗試收回一次")
            await client.withdraw_assignment(assignment_id)
    except Exception as error:
        print(f"沒有收回成功：{error}")


async def _print_last_state(client: EeClassClient, base_url: str, assignment_id: str) -> None:
    try:
        state = (await read_live(client, assignment_id)).state
    except Exception as error:
        print(f"讀不到最後狀態：{error}")
        state = ReportState.UNKNOWN
    print(f"最後狀態：{state}")
    if state in (*_SUBMITTED, ReportState.UNKNOWN):
        print(
            f"請手動打開 {base_url.rstrip('/')}/course/homework/{assignment_id} 查看，"
            "若顯示已繳交，請按「收回作業」"
        )

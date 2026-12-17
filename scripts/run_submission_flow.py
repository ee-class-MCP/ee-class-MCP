"""Interactive & CLI headless flow for ee-class assignments.

Supports both testing (submit + immediate withdraw) and real submissions
(local files, custom title, custom text content, save draft, submit, withdraw,
delete draft), plus printing ready-to-paste MCP client configuration.

Usage:
    uv run python scripts/run_submission_flow.py
    uv run python scripts/run_submission_flow.py --list-only
    uv run python scripts/run_submission_flow.py --print-mcp-config
    uv run python scripts/run_submission_flow.py --assignment-id 75167 \\
        --action submit --file ./report.pdf --title "期末報告"
    ./start.command
"""

import argparse
import asyncio
import json
import os
import shlex
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from eeclass_mcp.client.auth import PlaywrightAuthProvider
from eeclass_mcp.client.http_client import HttpxEeClassClient
from eeclass_mcp.client.protocol import (
    AssignmentSubmissionResult,
    EeClassClientError,
    ExistingAttachmentPolicy,
    ReportState,
)
from eeclass_mcp.client.report_form import read_report_contents, report_path
from eeclass_mcp.client.report_state import detect_report_state
from eeclass_mcp.client.routes import fetch_assignment_list_html
from eeclass_mcp.config import Settings
from eeclass_mcp.models.assignment import Assignment
from eeclass_mcp.models.course import Course
from eeclass_mcp.parsers.assignment import parse_assignments
from eeclass_mcp.parsers.course import parse_courses

TEST_FILE_PREFIX = "eeclass_mcp_test_"
_SUBMITTED = (
    ReportState.SUBMITTED_UNCONFIRMED,
    ReportState.SUBMITTED_WITHDRAWABLE,
    ReportState.SUBMITTED_NOT_WITHDRAWABLE,
)
_EDITABLE = (ReportState.NOT_SUBMITTED, ReportState.DRAFT, ReportState.WITHDRAWN_DRAFT)
_WRITE_ACTIONS = ("submit_withdraw", "submit", "save_draft")
_ACTION_LABELS = {
    "submit_withdraw": "測試流程：繳交後立即收回",
    "submit": "正式繳交作業（不收回）",
    "save_draft": "僅儲存草稿（不繳交）",
    "withdraw": "收回已繳交作業",
    "delete_draft": "刪除草稿",
}
_MENU_OPTIONS = (
    ("1", "submit_withdraw", _ACTION_LABELS["submit_withdraw"]),
    ("2", "submit", _ACTION_LABELS["submit"]),
    ("3", "save_draft", _ACTION_LABELS["save_draft"]),
    ("4", "withdraw", _ACTION_LABELS["withdraw"]),
    ("5", "delete_draft", _ACTION_LABELS["delete_draft"]),
)


@dataclass(frozen=True)
class SubmissionInputs:
    """Validated user inputs for save_draft / submit / submit_withdraw."""

    file_paths: list[Path]
    title: str | None
    content: str | None
    policy: ExistingAttachmentPolicy | None
    use_temp_test_file: bool = False


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run headless ee-class login -> pick assignment -> submit / draft / withdraw -> logout."
        )
    )
    parser.add_argument(
        "--assignment-id",
        help="Skip interactive selection and target this assignment ID directly.",
    )
    parser.add_argument(
        "--action",
        choices=tuple(_ACTION_LABELS),
        help="Operation to perform (if omitted, choose interactively).",
    )
    parser.add_argument(
        "--file",
        action="append",
        dest="files",
        default=[],
        help="Local file path to attach (repeatable).",
    )
    parser.add_argument("--title", help="Custom submission title.")
    content_group = parser.add_mutually_exclusive_group()
    content_group.add_argument("--content", help="Custom plain-text submission body.")
    content_group.add_argument(
        "--content-file",
        help="Read plain-text submission body (UTF-8) from a local file.",
    )
    parser.add_argument(
        "--policy",
        choices=[
            ExistingAttachmentPolicy.KEEP_AND_ADD.value,
            ExistingAttachmentPolicy.REPLACE_ALL.value,
        ],
        help="Attachment policy when uploading new files while existing attachments are present.",
    )
    parser.add_argument(
        "--test-file",
        action="store_true",
        help="Attach an auto-generated temporary eeclass_mcp_test_*.txt file.",
    )
    parser.add_argument(
        "--list-only",
        action="store_true",
        help="Log in, list all current-semester courses and assignments, then log out.",
    )
    parser.add_argument(
        "--show-browser",
        action="store_true",
        help="Launch Chromium visibly (overrides EECLASS_HEADLESS=true).",
    )
    parser.add_argument(
        "--print-mcp-config",
        action="store_true",
        help="Print MCP client JSON configuration for this repository and exit.",
    )
    return parser.parse_args()


def _print_mcp_config() -> None:
    repo_root = str(Path(__file__).resolve().parent.parent)
    config = {
        "mcpServers": {
            "eeclass-mcp": {
                "command": "uv",
                "args": ["--directory", repo_root, "run", "eeclass-mcp"],
            }
        }
    }
    print(json.dumps(config, indent=2, ensure_ascii=False))


def _load_settings(show_browser: bool) -> Settings:
    settings = Settings()
    if show_browser:
        settings.headless = False
    if not settings.username.strip() or not settings.password.get_secret_value():
        print("找不到登入帳密！請先建立並編輯 .env 檔案：")
        print("  cp .env.example .env")
        print("  # 在 .env 中填入 EECLASS_USERNAME 與 EECLASS_PASSWORD")
        raise SystemExit(1)
    return settings


def _resolve_existing_file(raw_path: str) -> Path:
    path = Path(raw_path).expanduser().resolve()
    if not path.is_file():
        raise ValueError(f"找不到檔案或不是一般檔案：{raw_path}")
    return path


def _parse_file_paths(raw: str) -> list[Path]:
    if not raw.strip():
        return []
    if os.name == "nt":
        tokens = [token.strip("\"'") for token in shlex.split(raw, posix=False)]
    else:
        tokens = shlex.split(raw)
    return [_resolve_existing_file(token) for token in tokens if token]


def _read_text_file(raw_path: str) -> str:
    path = _resolve_existing_file(raw_path)
    return path.read_text(encoding="utf-8")


async def _collect_assignments(
    client: HttpxEeClassClient, base_url: str
) -> list[tuple[Course, Assignment]]:
    dashboard_html = await client.get_html("/dashboard")
    courses = parse_courses(dashboard_html, base_url)
    items: list[tuple[Course, Assignment]] = []
    for course in courses:
        try:
            list_html = await fetch_assignment_list_html(client, course.id)
            assignments = parse_assignments(list_html, course_id=course.id, base_url=base_url)
        except (EeClassClientError, ValueError) as exc:
            print(f"  （略過課程 {course.name} [{course.id}]：{exc}）")
            continue
        for assignment in assignments:
            items.append((course, assignment))
    return items


async def _inspect_assignment(
    client: HttpxEeClassClient, assignment_id: str
) -> tuple[ReportState, str | None, str | None, list[str]]:
    page_html = await client.get_html(f"/course/homework/{assignment_id}")
    found = detect_report_state(page_html)
    if not found.report_id:
        return found.state, None, None, []
    report_html = await client.get_html(report_path(found.report_id))
    report_found = detect_report_state(report_html)
    contents = read_report_contents(report_html)
    attachments = [a.filename for a in contents.attachments]
    return report_found.state, contents.title, contents.content, attachments


def _print_assignments(items: list[tuple[Course, Assignment]]) -> None:
    print()
    for idx, (course, assignment) in enumerate(items, start=1):
        due = assignment.due_at.strftime("%Y-%m-%d %H:%M") if assignment.due_at else "無期限"
        print(
            f"  [{idx}] [{assignment.id}] ({course.name}) {assignment.title} "
            f"| 狀態={assignment.status} | 期限={due}"
        )
    print()


def _pick_assignment(items: list[tuple[Course, Assignment]]) -> tuple[str, str] | None:
    _print_assignments(items)
    while True:
        try:
            raw = input("請輸入要操作的作業編號（輸入 q 僅登出離開）：").strip()
        except EOFError:
            return None
        if not raw or raw.lower() == "q":
            return None
        if raw.isdigit():
            index = int(raw)
            if 1 <= index <= len(items):
                course, assignment = items[index - 1]
                return assignment.id, f"({course.name}) {assignment.title}"
        print(f"請輸入 1 到 {len(items)} 之間的數字，或輸入 q 離開。")


def _pick_action(state: ReportState) -> str | None:
    default_key = "4" if state is ReportState.SUBMITTED_WITHDRAWABLE else "1"
    print("\n請選擇要執行的動作：")
    for key, _, label in _MENU_OPTIONS:
        suffix = "（預設）" if key == default_key else ""
        print(f"  [{key}] {label}{suffix}")
    print("  [q] 取消並登出")

    mapping = {key: action for key, action, _ in _MENU_OPTIONS}
    while True:
        try:
            raw = input(f"請輸入選項（直接按 Enter 選 [{default_key}]）：").strip().lower()
        except EOFError:
            return None
        if raw == "q":
            return None
        chosen = default_key if raw == "" else mapping.get(raw)
        if chosen is not None:
            return chosen
        print("無效選項，請輸入 1-5 或 q。")


def _prompt_files() -> list[Path]:
    while True:
        try:
            raw = input(
                "要上傳的本機檔案路徑（可直接從 Finder 拖進視窗，多檔以空白分隔；留空則不選檔）："
            )
        except EOFError:
            return []
        try:
            return _parse_file_paths(raw)
        except ValueError as exc:
            print(f"路徑有誤：{exc}")


def _prompt_content() -> str | None:
    while True:
        try:
            raw = input("內文（留空保留目前內文；輸入 @檔案路徑 可從 UTF-8 文字檔讀取）：")
        except EOFError:
            return None
        if raw == "":
            return None
        if raw.startswith("@"):
            try:
                return _read_text_file(raw[1:].strip())
            except (OSError, UnicodeDecodeError, ValueError) as exc:
                print(f"讀取內文檔案失敗：{exc}")
                continue
        return raw


def _prompt_policy(existing_files: list[str]) -> ExistingAttachmentPolicy:
    print(f"\n此作業目前已有附件：{existing_files}")
    print("  [1] keep_and_add：保留原有附件並新增（預設）")
    print("  [2] replace_all：取代全部原有附件")
    while True:
        try:
            raw = input("請選擇附件處理方式（直接按 Enter 選 [1]）：").strip()
        except EOFError:
            return ExistingAttachmentPolicy.KEEP_AND_ADD
        if raw in ("", "1"):
            return ExistingAttachmentPolicy.KEEP_AND_ADD
        if raw == "2":
            return ExistingAttachmentPolicy.REPLACE_ALL
        print("請輸入 1 或 2。")


def _has_submission_payload(
    inputs: SubmissionInputs, current_content: str | None, existing_files: list[str]
) -> bool:
    has_new_files = bool(inputs.file_paths) or inputs.use_temp_test_file
    keeps_existing_files = (
        bool(existing_files) and inputs.policy is not ExistingAttachmentPolicy.REPLACE_ALL
    )
    final_content = inputs.content if inputs.content is not None else (current_content or "")
    return has_new_files or keeps_existing_files or bool(final_content.strip())


def _prompt_empty_submission_choice(action: str) -> str:
    default_key = "2" if action == "submit_withdraw" else "1"
    print(
        "\n此作業目前沒有已儲存的內文或附件，"
        "ee-class 規定至少需要「上傳檔案」或「輸入內文」才能送出："
    )
    print("  [1] 重新輸入檔案或內文")
    print(f"  [2] 改用自動產生的暫存測試檔（{TEST_FILE_PREFIX}*.txt）")
    print("  [q] 取消並登出")
    while True:
        try:
            raw = input(f"請選擇（直接按 Enter 選 [{default_key}]）：").strip().lower()
        except EOFError:
            return "q"
        choice = default_key if raw == "" else raw
        if choice in ("1", "2", "q"):
            return choice
        print("請輸入 1、2 或 q。")


def _collect_submission_inputs(
    args: argparse.Namespace,
    action: str,
    current_content: str | None,
    existing_files: list[str],
) -> SubmissionInputs | None:
    cli_content: str | None = args.content
    if args.content_file is not None:
        cli_content = _read_text_file(args.content_file)

    cli_provided = any(
        [
            bool(args.files),
            args.title is not None,
            cli_content is not None,
            args.test_file,
        ]
    )
    if cli_provided:
        file_paths = [_resolve_existing_file(p) for p in args.files]
        has_files = bool(file_paths) or args.test_file
        if args.policy:
            policy: ExistingAttachmentPolicy | None = ExistingAttachmentPolicy(args.policy)
        elif has_files and existing_files:
            policy = ExistingAttachmentPolicy.KEEP_AND_ADD
        else:
            policy = None
        inputs = SubmissionInputs(
            file_paths=file_paths,
            title=args.title,
            content=cli_content,
            policy=policy,
            use_temp_test_file=args.test_file,
        )
        if not _has_submission_payload(inputs, current_content, existing_files):
            raise ValueError(
                "此作業目前沒有已儲存的內文或附件，"
                "請至少提供 --file、--content、--content-file 或 --test-file。"
            )
        return inputs

    while True:
        file_paths = _prompt_files()
        try:
            raw_title = input("標題（留空保留目前／預設標題）：")
        except EOFError:
            raw_title = ""
        title = raw_title if raw_title != "" else None
        content = _prompt_content()

        use_temp_test_file = False
        provisional = SubmissionInputs(
            file_paths=file_paths,
            title=title,
            content=content,
            policy=ExistingAttachmentPolicy(args.policy) if args.policy else None,
            use_temp_test_file=False,
        )
        if not _has_submission_payload(provisional, current_content, existing_files):
            choice = _prompt_empty_submission_choice(action)
            if choice == "1":
                continue
            if choice == "q":
                return None
            use_temp_test_file = True

        has_files = bool(file_paths) or use_temp_test_file
        if args.policy and has_files and existing_files:
            policy = ExistingAttachmentPolicy(args.policy)
        elif has_files and existing_files:
            policy = _prompt_policy(existing_files)
        else:
            policy = None

        return SubmissionInputs(
            file_paths=file_paths,
            title=title,
            content=content,
            policy=policy,
            use_temp_test_file=use_temp_test_file,
        )


def _validate_state_for_action(state: ReportState, action: str, assignment_id: str) -> bool:
    if action in _WRITE_ACTIONS and state not in _EDITABLE:
        print(f"作業 [{assignment_id}] 目前狀態為 {state}，無法儲存或繳交，已停止。")
        return False
    if action == "withdraw" and state is not ReportState.SUBMITTED_WITHDRAWABLE:
        print(f"作業 [{assignment_id}] 目前狀態為 {state}，無法收回，已停止。")
        return False
    if action == "delete_draft" and state is not ReportState.DRAFT:
        print(f"作業 [{assignment_id}] 目前狀態為 {state}，沒有可刪除的草稿，已停止。")
        return False
    return True


def _print_summary(
    target_id: str,
    target_label: str,
    action: str,
    state: ReportState,
    inputs: SubmissionInputs | None,
) -> None:
    print("\n--- 執行確認 ---")
    print(f"  目標作業：[{target_id}] {target_label}")
    print(f"  目前狀態：{state}")
    print(f"  執行動作：{_ACTION_LABELS[action]}")
    if inputs is not None:
        if inputs.use_temp_test_file:
            file_desc = [*map(str, inputs.file_paths), f"<暫存測試檔 {TEST_FILE_PREFIX}*.txt>"]
        elif inputs.file_paths:
            file_desc = [str(p) for p in inputs.file_paths]
        else:
            file_desc = ["（不上傳新檔案）"]
        print(f"  標題設定：{inputs.title if inputs.title is not None else '（保留原標題）'}")
        if inputs.content is None:
            content_desc = "（保留原內文）"
        else:
            preview = inputs.content.replace("\n", " ")[:40]
            ellipsis = "..." if len(inputs.content) > 40 else ""
            content_desc = f"{preview!r}{ellipsis}（共 {len(inputs.content)} 字元）"
        print(f"  內文設定：{content_desc}")
        print(f"  上傳檔案：{file_desc}")
        if inputs.policy is not None:
            print(f"  附件策略：{inputs.policy.value}")
    if action in ("submit_withdraw", "submit") and state is ReportState.DRAFT:
        print("  注意：首次繳交後，ee-class 會移除「刪除草稿」按鈕。")
    print("----------------")


def _print_result(label: str, result: AssignmentSubmissionResult) -> None:
    print(
        f"{label}：status={result.status}，"
        f"標題={result.title!r}，"
        f"附件={[a.filename for a in result.attachments]}"
    )


async def _withdraw_if_submitted(
    client: HttpxEeClassClient, assignment_id: str, base_url: str
) -> None:
    url = f"{base_url.rstrip('/')}/course/homework/{assignment_id}"
    try:
        state, _, _, _ = await _inspect_assignment(client, assignment_id)
        if state in _SUBMITTED:
            print("執行中斷或失敗時作業停在已繳交，正在嘗試自動收回...")
            await client.withdraw_assignment(assignment_id)
            state, _, _, _ = await _inspect_assignment(client, assignment_id)
        print(f"最後狀態：{state}")
    except Exception as exc:
        print(f"自動檢查／收回失敗：{exc}")
        state = ReportState.UNKNOWN

    if state in (*_SUBMITTED, ReportState.UNKNOWN):
        print(f"請手動打開 {url} 確認狀態，若仍顯示已繳交請按「收回作業」。")


async def _execute_write_action(
    client: HttpxEeClassClient,
    target_id: str,
    action: str,
    inputs: SubmissionInputs,
    base_url: str,
) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        upload_paths = list(inputs.file_paths)
        if inputs.use_temp_test_file:
            test_file = Path(tmp) / f"{TEST_FILE_PREFIX}{datetime.now():%Y%m%d_%H%M%S}.txt"
            test_file.write_text("ee-class MCP submission test\n", encoding="utf-8")
            upload_paths.append(test_file)

        file_args: list[Path] | None = upload_paths or None
        if action == "save_draft":
            print("[4/5] 正在儲存草稿...")
            saved = await client.save_assignment_draft(
                target_id,
                title=inputs.title,
                content=inputs.content,
                file_paths=file_args,
                existing_attachment_policy=inputs.policy,
            )
            _print_result("已儲存草稿", saved)
            return

        if action == "submit":
            print("[4/5] 正在正式繳交作業...")
            submitted = await client.submit_assignment(
                target_id,
                title=inputs.title,
                content=inputs.content,
                file_paths=file_args,
                existing_attachment_policy=inputs.policy,
            )
            _print_result("已繳交", submitted)
            return

        try:
            print("[4/5] 正在繳交並測試收回作業...")
            submitted = await client.submit_assignment(
                target_id,
                title=inputs.title,
                content=inputs.content,
                file_paths=file_args,
                existing_attachment_policy=inputs.policy,
            )
            _print_result("已繳交", submitted)
            withdrawn = await client.withdraw_assignment(target_id)
            _print_result("已收回", withdrawn)
            if inputs.use_temp_test_file:
                print(f"提醒：正式繳交前請記得移除測試附件（檔名以 {TEST_FILE_PREFIX} 開頭）。")
        except BaseException:
            await _withdraw_if_submitted(client, target_id, base_url)
            raise


async def run_flow(args: argparse.Namespace) -> int:
    if args.print_mcp_config:
        _print_mcp_config()
        return 0

    settings = _load_settings(args.show_browser)
    client = HttpxEeClassClient(settings, PlaywrightAuthProvider(settings))
    logged_in = False

    try:
        print("[1/5] 正在登入 ee-class...")
        await client.login(settings.username, settings.password.get_secret_value())
        logged_in = True
        print("已登入。")

        if args.list_only or not args.assignment_id:
            print("[2/5] 正在取得本學期課程與作業列表...")
            items = await _collect_assignments(client, settings.base_url)
            if not items:
                print("目前沒有找到任何作業。")
                return 0
            if args.list_only:
                _print_assignments(items)
                return 0
            picked = _pick_assignment(items)
            if picked is None:
                print("已取消作業操作，準備登出。")
                return 0
            target_id, target_label = picked
        else:
            target_id = args.assignment_id.strip()
            target_label = f"作業 {target_id}"
            print(f"[2/5] 已指定目標作業：{target_id}")

        state, current_title, current_content, existing_files = await _inspect_assignment(
            client, target_id
        )
        print(
            f"\n[3/5] 目前作業狀態：{state}\n"
            f"  目前標題：{current_title or '（無）'}\n"
            f"  目前內文：{current_content if current_content is not None else '（無）'}\n"
            f"  現有附件：{existing_files or '無'}"
        )

        action = args.action or _pick_action(state)
        if action is None:
            print("已取消作業操作，準備登出。")
            return 0

        if not _validate_state_for_action(state, action, target_id):
            return 1

        inputs: SubmissionInputs | None = None
        if action in _WRITE_ACTIONS:
            try:
                inputs = _collect_submission_inputs(args, action, current_content, existing_files)
            except (OSError, UnicodeDecodeError, ValueError) as exc:
                print(f"輸入參數有誤：{exc}")
                return 1
            if inputs is None:
                print("已取消作業操作，準備登出。")
                return 0

        _print_summary(target_id, target_label, action, state, inputs)
        try:
            confirm = input("確認執行請輸入 y（其他鍵取消）：")
        except EOFError:
            confirm = ""
        if confirm.strip().lower() != "y":
            print("已取消作業操作，準備登出。")
            return 0

        if inputs is not None:
            await _execute_write_action(client, target_id, action, inputs, settings.base_url)
        elif action == "withdraw":
            print("[4/5] 正在收回作業...")
            _print_result("已收回", await client.withdraw_assignment(target_id))
        elif action == "delete_draft":
            print("[4/5] 正在刪除草稿...")
            _print_result("已刪除草稿", await client.delete_assignment_draft(target_id))

        return 0
    except EeClassClientError as exc:
        print(f"操作失敗：{exc}")
        return 1
    finally:
        if logged_in:
            print("[5/5] 正在登出...")
            try:
                await client.logout()
                print("已登出。")
            except Exception as exc:
                print(f"登出時發生錯誤：{exc}")
        await client.close()


def main() -> int:
    args = _parse_args()
    try:
        return asyncio.run(run_flow(args))
    except KeyboardInterrupt:
        print("\n使用者中斷執行。")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())

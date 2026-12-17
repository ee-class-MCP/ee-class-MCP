"""Interactive headless flow: login -> find assignment -> submit -> withdraw -> logout.

Usage:
    uv run python scripts/run_submission_flow.py
    uv run python scripts/run_submission_flow.py --list-only
    uv run python scripts/run_submission_flow.py --assignment-id 75167 --show-browser
    ./start.command
"""

import argparse
import asyncio
import tempfile
from datetime import datetime
from pathlib import Path

from eeclass_mcp.client.auth import PlaywrightAuthProvider
from eeclass_mcp.client.http_client import HttpxEeClassClient
from eeclass_mcp.client.protocol import EeClassClientError, ExistingAttachmentPolicy, ReportState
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


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Run headless ee-class login -> pick assignment -> submit -> withdraw -> logout."
        )
    )
    parser.add_argument(
        "--assignment-id",
        help="Skip interactive selection and target this assignment ID directly.",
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
    return parser.parse_args()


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
) -> tuple[ReportState, list[str]]:
    page_html = await client.get_html(f"/course/homework/{assignment_id}")
    found = detect_report_state(page_html)
    if not found.report_id:
        return found.state, []
    report_html = await client.get_html(report_path(found.report_id))
    report_found = detect_report_state(report_html)
    attachments = [a.filename for a in read_report_contents(report_html).attachments]
    return report_found.state, attachments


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
            raw = input("請輸入要測試的作業編號（輸入 q 僅登出離開）：").strip()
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


async def _withdraw_if_submitted(
    client: HttpxEeClassClient, assignment_id: str, base_url: str
) -> None:
    url = f"{base_url.rstrip('/')}/course/homework/{assignment_id}"
    try:
        state, _ = await _inspect_assignment(client, assignment_id)
        if state in _SUBMITTED:
            print("執行中斷或失敗時作業停在已繳交，正在嘗試自動收回...")
            await client.withdraw_assignment(assignment_id)
            state, _ = await _inspect_assignment(client, assignment_id)
        print(f"最後狀態：{state}")
    except Exception as exc:
        print(f"自動檢查／收回失敗：{exc}")
        state = ReportState.UNKNOWN

    if state in (*_SUBMITTED, ReportState.UNKNOWN):
        print(f"請手動打開 {url} 確認狀態，若仍顯示已繳交請按「收回作業」。")


async def run_flow(args: argparse.Namespace) -> int:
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

        state, existing_files = await _inspect_assignment(client, target_id)
        print(f"目前作業狀態：{state}，現有附件：{existing_files or '無'}")
        if state not in _EDITABLE:
            print(f"作業 [{target_id}] 目前狀態為 {state}，不適合進行測試繳交，已停止。")
            return 1
        if state is ReportState.DRAFT:
            print("注意：首次繳交並收回後，ee-class 會移除「刪除草稿」按鈕。")

        try:
            confirm = input(
                f"即將對 [{target_id}] {target_label} 上傳測試檔並繳交，接著立即收回。\n"
                "確認執行請輸入 y（其他鍵取消）："
            )
        except EOFError:
            confirm = ""
        if confirm.strip().lower() != "y":
            print("已取消作業操作，準備登出。")
            return 0

        try:
            with tempfile.TemporaryDirectory() as tmp:
                test_file = Path(tmp) / f"{TEST_FILE_PREFIX}{datetime.now():%Y%m%d_%H%M%S}.txt"
                test_file.write_text("ee-class MCP submission & withdraw test\n", encoding="utf-8")

                print("[3/5] 正在上傳測試檔並繳交作業...")
                submitted = await client.submit_assignment(
                    target_id,
                    file_paths=[test_file],
                    existing_attachment_policy=ExistingAttachmentPolicy.KEEP_AND_ADD,
                )
                print(
                    f"已繳交：status={submitted.status}，"
                    f"附件={[a.filename for a in submitted.attachments]}"
                )

            print("[4/5] 正在收回作業...")
            withdrawn = await client.withdraw_assignment(target_id)
            print(
                f"已收回：status={withdrawn.status}，"
                f"附件={[a.filename for a in withdrawn.attachments]}"
            )
            print(f"提醒：正式繳交前請記得移除測試附件（檔名以 {TEST_FILE_PREFIX} 開頭）。")
        except BaseException:
            await _withdraw_if_submitted(client, target_id, settings.base_url)
            raise

        return 0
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

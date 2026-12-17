"""End-to-end AI homework pipeline for NCU ee-class.

Pipeline:
  1. Log in to ee-class (using .env credentials) and check LLM API key.
  2. Fetch current-semester courses and assignments (or target --assignment-id).
  3. Read full assignment prompt (``get_assignment_detail`` logic) and download attachments.
  4. Extract text (and send PDF/images natively on Gemini) to generate the homework solution.
  5. Show preview -> confirm with user (or --auto-submit / --draft-only / --dry-run) -> submit.
  6. Log out cleanly.

Usage:
    uv run python scripts/auto_homework_pipeline.py
    uv run python scripts/auto_homework_pipeline.py --assignment-id 77249 --dry-run
    uv run python scripts/auto_homework_pipeline.py --assignment-id 77249 --auto-submit
"""

import argparse
import asyncio
import base64
import json
import mimetypes
import os
import re
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from xml.etree import ElementTree as ET

import httpx

from eeclass_mcp.client.auth import PlaywrightAuthProvider
from eeclass_mcp.client.http_client import HttpxEeClassClient
from eeclass_mcp.client.protocol import EeClassClientError, ExistingAttachmentPolicy, ReportState
from eeclass_mcp.client.report_form import read_report_contents, report_path
from eeclass_mcp.client.report_state import detect_report_state
from eeclass_mcp.client.routes import fetch_assignment_html, fetch_assignment_list_html
from eeclass_mcp.config import Settings
from eeclass_mcp.models.assignment import Assignment
from eeclass_mcp.models.course import Course
from eeclass_mcp.parsers.assignment import parse_assignment_detail, parse_assignments
from eeclass_mcp.parsers.course import parse_courses

_DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
_DEFAULT_OPENAI_MODEL = "gpt-4o-mini"
_DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
_EDITABLE = (ReportState.NOT_SUBMITTED, ReportState.DRAFT, ReportState.WITHDRAWN_DRAFT)
_TEXT_EXTS = frozenset(
    {
        ".txt",
        ".md",
        ".py",
        ".c",
        ".h",
        ".cpp",
        ".hpp",
        ".java",
        ".js",
        ".ts",
        ".tsx",
        ".json",
        ".yaml",
        ".yml",
        ".csv",
        ".html",
        ".xml",
        ".sql",
        ".sh",
    }
)
_GEMINI_INLINE_EXTS = frozenset({".pdf", ".png", ".jpg", ".jpeg"})
_MAX_GEMINI_INLINE_BYTES = 5 * 1024 * 1024


@dataclass(frozen=True)
class LlmConfig:
    """Resolved LLM provider settings."""

    provider: Literal["gemini", "openai"]
    api_key: str
    model: str
    base_url: str


@dataclass(frozen=True)
class GeneratedHomework:
    """Structured homework output produced by the LLM."""

    title: str | None
    content: str
    attachment_filename: str | None = None
    attachment_content: str | None = None


def _parse_dotenv(env_path: Path | None) -> dict[str, str]:
    if env_path is None or not env_path.is_file():
        return {}
    values: dict[str, str] = {}
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def resolve_llm_config(
    env_path: Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> LlmConfig:
    """Resolve Gemini or OpenAI-compatible LLM credentials from env and ``.env``."""
    merged = _parse_dotenv(env_path)
    merged.update(os.environ if environ is None else environ)

    def get(name: str) -> str:
        return merged.get(name, "").strip()

    raw_provider = get("LLM_PROVIDER").lower()
    gemini_key = get("GEMINI_API_KEY")
    openai_key = get("OPENAI_API_KEY")
    generic_key = get("LLM_API_KEY")
    base_url = get("LLM_BASE_URL")
    model = get("LLM_MODEL")

    if raw_provider in ("", "auto"):
        if gemini_key or "generativelanguage" in base_url:
            provider: Literal["gemini", "openai"] = "gemini"
        elif openai_key or generic_key:
            provider = "openai"
        else:
            raise ValueError(
                "尚未設定 AI 模型 API Key。請在 .env 加入 GEMINI_API_KEY 或 OPENAI_API_KEY"
                "（或使用外部 AI Agent 搭配 setup_mcp 自動接線）。"
            )
    elif raw_provider in ("gemini", "openai"):
        provider = raw_provider  # type: ignore[assignment]
    else:
        raise ValueError(f"不支援的 LLM_PROVIDER={raw_provider!r}（僅支援 auto、gemini、openai）。")

    if provider == "gemini":
        api_key = gemini_key or generic_key
        if not api_key:
            raise ValueError("已指定 LLM_PROVIDER=gemini，但未設定 GEMINI_API_KEY 或 LLM_API_KEY。")
        return LlmConfig(
            provider="gemini",
            api_key=api_key,
            model=model or _DEFAULT_GEMINI_MODEL,
            base_url=base_url or "https://generativelanguage.googleapis.com/v1beta",
        )

    api_key = openai_key or generic_key
    if not api_key:
        raise ValueError("已指定 LLM_PROVIDER=openai，但未設定 OPENAI_API_KEY 或 LLM_API_KEY。")
    return LlmConfig(
        provider="openai",
        api_key=api_key,
        model=model or _DEFAULT_OPENAI_MODEL,
        base_url=base_url or _DEFAULT_OPENAI_BASE_URL,
    )


def _extract_docx_text(path: Path) -> str | None:
    try:
        with zipfile.ZipFile(path) as zf:
            xml_bytes = zf.read("word/document.xml")
    except OSError, KeyError, zipfile.BadZipFile:
        return None
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return None

    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    paragraphs: list[str] = []
    for para in root.findall(".//w:p", ns):
        texts = [node.text for node in para.findall(".//w:t", ns) if node.text]
        if texts:
            paragraphs.append("".join(texts))
    return "\n".join(paragraphs)


def extract_attachment_text(path: Path, max_chars: int = 20_000) -> str | None:
    """Extract readable text from plain text, code, or ``.docx`` attachments."""
    if not path.is_file():
        return None
    suffix = path.suffix.lower()
    text: str | None = None
    if suffix in _TEXT_EXTS:
        text = path.read_text(encoding="utf-8", errors="replace")
    elif suffix == ".docx":
        text = _extract_docx_text(path)
    if text is None:
        return None
    text = text.strip()
    if len(text) > max_chars:
        return text[:max_chars] + "\n...（內容過長已截斷）"
    return text


def build_homework_prompt(
    course_name: str,
    assignment: Assignment,
    extracted_attachments: list[tuple[str, str]],
    extra_instruction: str | None = None,
) -> str:
    """Build a structured prompt instructing the LLM to return JSON homework output."""
    parts = [
        "你是一位嚴謹的大學課程助教與學生助手，請根據以下作業資訊完成作業。",
        f"課程名稱：{course_name}",
        f"作業標題：{assignment.title}",
        f"繳交期限：{assignment.due_at or '未標示'}",
        "",
        "【作業說明】",
        assignment.content or "（頁面無文字說明，請參考附件）",
    ]
    if extracted_attachments:
        parts.append("")
        parts.append("【已擷取的作業附件內容】")
        for filename, body in extracted_attachments:
            parts.append(f"--- 附件：{filename} ---")
            parts.append(body)

    if extra_instruction and extra_instruction.strip():
        parts.append("")
        parts.append(f"【使用者額外要求】\n{extra_instruction.strip()}")

    parts.extend(
        [
            "",
            "請嚴格只回傳一個 JSON 物件（不要多餘前言），格式如下：",
            "{",
            '  "title": "作業報告標題（字串，若無特殊需求可沿用或精簡原作業標題）",',
            '  "content": "完整作業解答本文（純文字或條列清楚的說明）",',
            '  "attachment_filename": '
            '"若需要附檔繳交填檔名如 solution.py 或 report.md，否則填 null",',
            '  "attachment_content": "對應 attachment_filename 的完整檔案內容，若無附檔則填 null"',
            "}",
        ]
    )
    return "\n".join(parts)


def parse_llm_homework_response(raw_text: str, fallback_title: str) -> GeneratedHomework:
    """Parse JSON homework output from the LLM, falling back cleanly to plain text."""
    cleaned = raw_text.strip()
    fenced = re.match(r"^```(?:json)?\s*\n(.*?)\n```$", cleaned, re.DOTALL | re.IGNORECASE)
    candidate = fenced.group(1).strip() if fenced else cleaned

    if not candidate.startswith("{"):
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start != -1 and end > start:
            candidate = candidate[start : end + 1]

    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError:
        return GeneratedHomework(title=fallback_title, content=cleaned)

    if not isinstance(parsed, dict) or not isinstance(parsed.get("content"), str):
        return GeneratedHomework(title=fallback_title, content=cleaned)

    raw_title = parsed.get("title")
    title = (
        raw_title.strip() if isinstance(raw_title, str) and raw_title.strip() else fallback_title
    )
    content = parsed["content"].strip()

    raw_filename = parsed.get("attachment_filename")
    raw_file_body = parsed.get("attachment_content")
    filename: str | None = None
    file_body: str | None = None
    if isinstance(raw_filename, str) and isinstance(raw_file_body, str) and raw_file_body.strip():
        basename = Path(raw_filename.replace("\\", "/")).name.strip()
        if basename and basename not in (".", ".."):
            filename = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", basename)
            file_body = raw_file_body

    return GeneratedHomework(
        title=title,
        content=content,
        attachment_filename=filename,
        attachment_content=file_body,
    )


async def call_gemini(
    cfg: LlmConfig,
    prompt: str,
    binary_files: list[Path] | None = None,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> str:
    """Call Google Gemini ``generateContent`` API and return the text response."""
    parts: list[dict[str, object]] = [{"text": prompt}]
    for file_path in binary_files or []:
        if (
            file_path.is_file()
            and file_path.suffix.lower() in _GEMINI_INLINE_EXTS
            and file_path.stat().st_size <= _MAX_GEMINI_INLINE_BYTES
        ):
            mime, _ = mimetypes.guess_type(file_path.name)
            encoded = base64.b64encode(file_path.read_bytes()).decode("ascii")
            parts.append(
                {
                    "inlineData": {
                        "mimeType": mime or "application/octet-stream",
                        "data": encoded,
                    }
                }
            )

    url = f"{cfg.base_url.rstrip('/')}/models/{cfg.model}:generateContent"
    headers = {"x-goog-api-key": cfg.api_key, "Content-Type": "application/json"}
    payload = {"contents": [{"parts": parts}]}

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=120.0)
    try:
        response = await client.post(url, headers=headers, json=payload)
        response.raise_for_status()
        data = response.json()
    finally:
        if owns_client:
            await client.aclose()

    try:
        text_parts = data["candidates"][0]["content"]["parts"]
        return "".join(part.get("text", "") for part in text_parts).strip()
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError(f"Gemini 回應格式異常：{data}") from exc


async def call_openai_compatible(
    cfg: LlmConfig,
    prompt: str,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> str:
    """Call OpenAI-compatible ``/chat/completions`` endpoint and return assistant content."""
    url = f"{cfg.base_url.rstrip('/')}/chat/completions"
    headers = {"Authorization": f"Bearer {cfg.api_key}", "Content-Type": "application/json"}
    payload = {
        "model": cfg.model,
        "messages": [{"role": "user", "content": prompt}],
    }

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=120.0)
    try:
        response = await client.post(url, headers=headers, json=payload)
        response.raise_for_status()
        data = response.json()
    finally:
        if owns_client:
            await client.aclose()

    try:
        return str(data["choices"][0]["message"]["content"]).strip()
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError(f"OpenAI API 回應格式異常：{data}") from exc


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "One-click AI homework pipeline: login -> fetch assignment -> generate -> submit."
        )
    )
    parser.add_argument("--assignment-id", help="Target assignment ID directly.")
    parser.add_argument("--instruction", help="Extra instruction passed to the LLM.")
    parser.add_argument(
        "--save-as-file",
        help="Also write generated content to this filename and upload it as an attachment.",
    )
    parser.add_argument(
        "--auto-submit",
        action="store_true",
        help="Submit immediately without asking for confirmation.",
    )
    parser.add_argument(
        "--draft-only",
        action="store_true",
        help="Save generated homework as a draft instead of submitting.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Generate and print homework output without saving or submitting on ee-class.",
    )
    parser.add_argument(
        "--show-browser",
        action="store_true",
        help="Launch Chromium visibly (overrides EECLASS_HEADLESS=true).",
    )
    return parser.parse_args()


def _load_eeclass_settings(show_browser: bool) -> Settings:
    settings = Settings()
    if show_browser:
        settings.headless = False
    if not settings.username.strip() or not settings.password.get_secret_value():
        raise ValueError(
            "尚未設定 ee-class 帳號密碼，請先執行 setup_mcp 或在 .env 填入 "
            "EECLASS_USERNAME 與 EECLASS_PASSWORD。"
        )
    return settings


async def _collect_assignments(
    client: HttpxEeClassClient, base_url: str
) -> list[tuple[Course, Assignment]]:
    courses = parse_courses(await client.get_html("/dashboard"), base_url)
    items: list[tuple[Course, Assignment]] = []
    for course in courses:
        try:
            html = await fetch_assignment_list_html(client, course.id)
            assignments = parse_assignments(html, course_id=course.id, base_url=base_url)
        except (EeClassClientError, ValueError) as exc:
            print(f"  （略過課程 {course.name} [{course.id}]：{exc}）")
            continue
        for assignment in assignments:
            items.append((course, assignment))
    return items


def _pick_assignment(items: list[tuple[Course, Assignment]]) -> tuple[Course, Assignment] | None:
    print()
    for idx, (course, assignment) in enumerate(items, start=1):
        due = assignment.due_at.strftime("%Y-%m-%d %H:%M") if assignment.due_at else "無期限"
        print(
            f"  [{idx}] [{assignment.id}] ({course.name}) {assignment.title} "
            f"| 狀態={assignment.status} | 期限={due}"
        )
    print()
    while True:
        try:
            raw = input("請輸入要讓 AI 完成的作業編號（輸入 q 取消）：").strip()
        except EOFError:
            return None
        if not raw or raw.lower() == "q":
            return None
        if raw.isdigit() and 1 <= int(raw) <= len(items):
            return items[int(raw) - 1]
        print(f"請輸入 1 到 {len(items)} 之間的數字，或輸入 q 離開。")


async def _inspect_report(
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


def _choose_submit_mode(args: argparse.Namespace) -> Literal["submit", "draft", "cancel"]:
    if args.auto_submit:
        return "draft" if args.draft_only else "submit"
    try:
        if args.draft_only:
            ans = input("確認將以上 AI 生成內容存成草稿？請輸入 y（其他鍵取消）：").strip().lower()
            return "draft" if ans == "y" else "cancel"
        ans = (
            input("確認正式繳交請輸入 y，改存草稿請輸入 d，取消請輸入 n（預設 n）：")
            .strip()
            .lower()
        )
    except EOFError:
        return "cancel"
    if ans == "y":
        return "submit"
    if ans == "d":
        return "draft"
    return "cancel"


async def run_pipeline(args: argparse.Namespace) -> int:
    repo_root = Path(__file__).resolve().parent.parent
    try:
        settings = _load_eeclass_settings(args.show_browser)
        llm_cfg = resolve_llm_config(repo_root / ".env")
    except ValueError as exc:
        print(f"設定不完整：{exc}")
        return 1

    print(
        f"[1/6] 已載入設定（AI 模型：{llm_cfg.provider} / {llm_cfg.model}），正在登入 ee-class..."
    )
    client = HttpxEeClassClient(settings, PlaywrightAuthProvider(settings))
    logged_in = False

    try:
        await client.login(settings.username, settings.password.get_secret_value())
        logged_in = True
        print("已登入。")

        print("[2/6] 正在取得作業資訊...")
        course_name = "課程作業"
        if args.assignment_id:
            target_id = args.assignment_id.strip()
        else:
            items = await _collect_assignments(client, settings.base_url)
            if not items:
                print("目前沒有找到任何作業。")
                return 0
            picked = _pick_assignment(items)
            if picked is None:
                print("已取消，準備登出。")
                return 0
            course, listed = picked
            course_name = course.name
            target_id = listed.id

        print(f"[3/6] 正在讀取作業 [{target_id}] 題目說明與附件...")
        detail_html = await fetch_assignment_html(client, target_id)
        detail = parse_assignment_detail(detail_html, target_id, settings.base_url)
        state, existing_files = await _inspect_report(client, target_id)
        if not args.dry_run and state not in _EDITABLE:
            print(f"作業 [{target_id}] 目前狀態為 {state}，無法儲存或繳交，已停止。")
            return 1

        downloaded_paths: list[Path] = []
        for att in detail.attachments:
            downloaded = await client.download_file(str(att.download_url), filename=att.filename)
            downloaded_paths.append(downloaded.saved_path)
            print(f"  已下載附件：{downloaded.saved_path}")

        extracted: list[tuple[str, str]] = []
        binary_for_gemini: list[Path] = []
        for path in downloaded_paths:
            text = extract_attachment_text(path)
            if text is not None:
                extracted.append((path.name, text))
            elif llm_cfg.provider == "gemini" and path.suffix.lower() in _GEMINI_INLINE_EXTS:
                binary_for_gemini.append(path)
            else:
                print(f"  （附件 {path.name} 為二進位格式，無法自動擷取文字）")

        extra_instruction = args.instruction
        if extra_instruction is None and not args.auto_submit:
            try:
                raw_hint = input("補充給 AI 的作答要求（可留空直接按 Enter）：").strip()
            except EOFError:
                raw_hint = ""
            extra_instruction = raw_hint or None

        prompt = build_homework_prompt(course_name, detail, extracted, extra_instruction)
        print(f"[4/6] 正在呼叫 {llm_cfg.provider} ({llm_cfg.model}) 生成作業...")
        if llm_cfg.provider == "gemini":
            raw_reply = await call_gemini(llm_cfg, prompt, binary_for_gemini)
        else:
            raw_reply = await call_openai_compatible(llm_cfg, prompt)

        generated = parse_llm_homework_response(raw_reply, fallback_title=detail.title)

        upload_files: list[Path] = []
        out_dir = settings.download_dir / f"generated_{target_id}"
        if args.save_as_file:
            out_dir.mkdir(parents=True, exist_ok=True)
            safe_name = Path(args.save_as_file.replace("\\", "/")).name
            out_path = out_dir / safe_name
            out_path.write_text(generated.attachment_content or generated.content, encoding="utf-8")
            upload_files.append(out_path)
        elif generated.attachment_filename and generated.attachment_content:
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path = out_dir / generated.attachment_filename
            out_path.write_text(generated.attachment_content, encoding="utf-8")
            upload_files.append(out_path)

        print("\n=== AI 生成作業預覽 ===")
        print(f"目標作業：[{target_id}] {detail.title}")
        print(f"生成標題：{generated.title}")
        print(f"目前附件：{existing_files or '無'}")
        print(f"預計上傳附件：{[str(p) for p in upload_files] or '無（僅文字內文）'}")
        print("--- 內文預覽 ---")
        print(generated.content[:1500])
        if len(generated.content) > 1500:
            print(f"...（共 {len(generated.content)} 字元）")
        print("======================")

        if args.dry_run:
            print("[5/6] --dry-run 模式：僅預覽生成結果，未寫入 ee-class。")
            return 0

        mode = _choose_submit_mode(args)
        if mode == "cancel":
            print("[5/6] 已取消送出。")
            return 0

        policy = ExistingAttachmentPolicy.KEEP_AND_ADD if upload_files and existing_files else None
        file_args: list[Path] | None = upload_files or None
        if mode == "draft":
            print("[5/6] 正在儲存作業草稿...")
            result = await client.save_assignment_draft(
                target_id,
                title=generated.title,
                content=generated.content,
                file_paths=file_args,
                existing_attachment_policy=policy,
            )
            print(
                f"已儲存草稿：status={result.status}，"
                f"附件={[a.filename for a in result.attachments]}"
            )
        else:
            print("[5/6] 正在正式繳交作業...")
            result = await client.submit_assignment(
                target_id,
                title=generated.title,
                content=generated.content,
                file_paths=file_args,
                existing_attachment_policy=policy,
            )
            print(
                f"已正式繳交：status={result.status}，"
                f"附件={[a.filename for a in result.attachments]}"
            )
        return 0
    except (EeClassClientError, httpx.HTTPError, ValueError) as exc:
        print(f"執行失敗：{exc}")
        return 1
    finally:
        if logged_in:
            print("[6/6] 正在登出...")
            try:
                await client.logout()
                print("已登出。")
            except Exception as exc:
                print(f"登出時發生錯誤：{exc}")
        await client.close()


def main() -> int:
    args = _parse_args()
    try:
        return asyncio.run(run_pipeline(args))
    except KeyboardInterrupt:
        print("\n使用者中斷執行。")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())

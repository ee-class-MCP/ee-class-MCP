"""End-to-end AI homework pipeline for NCU ee-class.

One-click flow:
  1. Ensure ``.env`` credentials and resolve AI backend (LLM API key or local AI Agent CLI:
     ``agy``, ``claude``, ``codex``, ``gemini``).
  2. Log in to ee-class and let the user pick an assignment (or use ``--assignment-id``).
  3. Read full assignment prompt and download attachments.
  4. Generate homework content / attachment via the resolved AI backend.
  5. Save generated files locally and automatically open them for user review/editing.
  6. Ask confirmation (``y`` submit, ``d`` draft, ``n`` cancel), re-read any user edits,
     submit to ee-class, and log out.

Usage:
    uv run python scripts/auto_homework_pipeline.py
    uv run python scripts/auto_homework_pipeline.py --backend agy --assignment-id 77249
    uv run python scripts/auto_homework_pipeline.py --assignment-id 77249 --dry-run
    uv run python scripts/auto_homework_pipeline.py --assignment-id 77249 --auto-submit
"""

import argparse
import asyncio
import base64
import contextlib
import getpass
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import zipfile
from collections.abc import Callable, Mapping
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
_PLACEHOLDER_USERNAMES = {"", "your_student_id"}
_PLACEHOLDER_PASSWORDS = {"", "your_password"}
_CLI_AGENTS: tuple[tuple[Literal["agy", "claude", "codex", "gemini-cli"], str], ...] = (
    ("agy", "agy"),
    ("claude", "claude"),
    ("codex", "codex"),
    ("gemini-cli", "gemini"),
)
_CLI_PROVIDER_NAMES = frozenset(name for name, _ in _CLI_AGENTS)
_ALL_BACKENDS = ("auto", "agy", "claude", "codex", "gemini-cli", "gemini", "openai")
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
_MAX_CLI_INLINE_PROMPT_CHARS = 6000

ProviderName = Literal["gemini", "openai", "agy", "claude", "codex", "gemini-cli"]


@dataclass(frozen=True)
class LlmConfig:
    """Resolved AI backend settings (API or local CLI agent)."""

    provider: ProviderName
    api_key: str = ""
    model: str = ""
    base_url: str = ""
    cli_path: str = ""


@dataclass(frozen=True)
class GeneratedHomework:
    """Structured homework output produced by the AI backend."""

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


def _write_env_credentials(
    env_path: Path, username: str, password: str, example_path: Path | None = None
) -> None:
    if env_path.is_file():
        lines = env_path.read_text(encoding="utf-8").splitlines()
    elif example_path is not None and example_path.is_file():
        lines = example_path.read_text(encoding="utf-8").splitlines()
    else:
        lines = []

    updated: list[str] = []
    saw_user = False
    saw_pass = False
    for line in lines:
        stripped = line.lstrip()
        if stripped.startswith("EECLASS_USERNAME="):
            updated.append(f"EECLASS_USERNAME={username}")
            saw_user = True
        elif stripped.startswith("EECLASS_PASSWORD="):
            updated.append(f"EECLASS_PASSWORD={password}")
            saw_pass = True
        else:
            updated.append(line)
    if not saw_user:
        updated.append(f"EECLASS_USERNAME={username}")
    if not saw_pass:
        updated.append(f"EECLASS_PASSWORD={password}")

    env_path.write_text("\n".join(updated) + "\n", encoding="utf-8")
    with contextlib.suppress(OSError):
        os.chmod(env_path, 0o600)


def _ensure_eeclass_env(repo_root: Path) -> None:
    """Prompt to create/populate ``.env`` if ee-class credentials are missing."""
    env_path = repo_root / ".env"
    values = _parse_dotenv(env_path)
    username = os.environ.get("EECLASS_USERNAME") or values.get("EECLASS_USERNAME", "")
    password = os.environ.get("EECLASS_PASSWORD") or values.get("EECLASS_PASSWORD", "")
    if username.strip() not in _PLACEHOLDER_USERNAMES and password not in _PLACEHOLDER_PASSWORDS:
        return

    print("首次設定：尚未偵測到 ee-class 登入帳密，請先輸入（將只存在本機 .env）：")
    try:
        new_user = input("  學號（EECLASS_USERNAME）：").strip()
        new_pass = getpass.getpass("  密碼（EECLASS_PASSWORD，輸入時不顯示）：")
    except EOFError as exc:
        raise ValueError("尚未設定 .env 帳密，無法登入 ee-class。") from exc
    if not new_user or not new_pass:
        raise ValueError("學號或密碼為空，請在 .env 填入 EECLASS_USERNAME 與 EECLASS_PASSWORD。")

    _write_env_credentials(env_path, new_user, new_pass, example_path=repo_root / ".env.example")
    print("  已儲存帳密至 .env。\n")


def _detect_cli_agent(which: Callable[[str], str | None]) -> LlmConfig | None:
    for provider, executable in _CLI_AGENTS:
        found = which(executable)
        if found:
            return LlmConfig(provider=provider, cli_path=found)
    return None


def resolve_llm_config(
    env_path: Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] = shutil.which,
    preferred_backend: str = "auto",
) -> LlmConfig:
    """Resolve an AI backend from API keys in ``.env``/env or installed local Agent CLIs."""
    merged = _parse_dotenv(env_path)
    merged.update(os.environ if environ is None else environ)

    def get(name: str) -> str:
        return merged.get(name, "").strip()

    backend = (preferred_backend if preferred_backend != "auto" else "") or get("LLM_PROVIDER")
    backend = backend.lower() or "auto"
    gemini_key = get("GEMINI_API_KEY")
    openai_key = get("OPENAI_API_KEY")
    generic_key = get("LLM_API_KEY")
    base_url = get("LLM_BASE_URL")
    model = get("LLM_MODEL")

    if backend == "auto":
        if gemini_key or "generativelanguage" in base_url:
            provider: ProviderName = "gemini"
        elif openai_key or generic_key:
            provider = "openai"
        else:
            cli_cfg = _detect_cli_agent(which)
            if cli_cfg is not None:
                return cli_cfg
            raise ValueError(
                "找不到可用的 AI 後端：請在 .env 設定 GEMINI_API_KEY / OPENAI_API_KEY，"
                "或在本機安裝 agy / claude / codex / gemini CLI。"
            )
    elif backend in ("gemini", "openai", "agy", "claude", "codex", "gemini-cli"):
        provider = backend  # type: ignore[assignment]
    else:
        raise ValueError(f"不支援的後端 {backend!r}（可選：{', '.join(_ALL_BACKENDS)}）。")

    if provider in _CLI_PROVIDER_NAMES:
        exe = dict(_CLI_AGENTS)[provider]  # type: ignore[index]
        cli_path = which(exe)
        if not cli_path:
            raise ValueError(f"已指定後端 {provider}，但在系統 PATH 找不到 `{exe}` 指令。")
        return LlmConfig(provider=provider, cli_path=cli_path)

    if provider == "gemini":
        api_key = gemini_key or generic_key
        if not api_key:
            raise ValueError("已指定 gemini，但未設定 GEMINI_API_KEY 或 LLM_API_KEY。")
        return LlmConfig(
            provider="gemini",
            api_key=api_key,
            model=model or _DEFAULT_GEMINI_MODEL,
            base_url=base_url or "https://generativelanguage.googleapis.com/v1beta",
        )

    api_key = openai_key or generic_key
    if not api_key:
        raise ValueError("已指定 openai，但未設定 OPENAI_API_KEY 或 LLM_API_KEY。")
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
    *,
    attachment_paths: list[Path] | None = None,
) -> str:
    """Build a structured prompt instructing the AI backend to return JSON homework output."""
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

    if attachment_paths:
        parts.append("")
        parts.append("【本機已下載的作業附件路徑（若有二進位檔如 PDF/圖片可直接讀取）】")
        for path in attachment_paths:
            parts.append(f"- {path}")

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
    """Parse JSON homework output from the AI backend, falling back cleanly to plain text."""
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


def build_cli_agent_command(cfg: LlmConfig, prompt: str) -> list[str]:
    """Build the non-interactive print/exec argv for a local AI Agent CLI."""
    if cfg.provider == "agy":
        return [cfg.cli_path, "--output-format", "text", f"--print={prompt}"]
    if cfg.provider == "claude":
        return [cfg.cli_path, "-p", prompt]
    if cfg.provider == "codex":
        return [cfg.cli_path, "exec", prompt]
    if cfg.provider == "gemini-cli":
        return [cfg.cli_path, "-p", prompt]
    raise ValueError(f"不支援的 CLI agent：{cfg.provider}")


async def call_cli_agent(cfg: LlmConfig, prompt: str, brief_path: Path, cwd: Path) -> str:
    """Invoke an installed local AI Agent CLI non-interactively and return its output."""
    brief_path.parent.mkdir(parents=True, exist_ok=True)
    brief_path.write_text(prompt, encoding="utf-8")

    effective_prompt = prompt
    if len(prompt) > _MAX_CLI_INLINE_PROMPT_CHARS:
        effective_prompt = (
            f"請讀取檔案 {brief_path} 裡的完整作業說明與附件資訊，"
            "完成作業後嚴格依照檔案最後規定的 JSON 格式只輸出一個 JSON 物件。"
        )

    cmd = build_cli_agent_command(cfg, effective_prompt)
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=str(cwd),
    )
    stdout_bytes, stderr_bytes = await proc.communicate()
    stdout = stdout_bytes.decode("utf-8", errors="replace").strip()
    stderr = stderr_bytes.decode("utf-8", errors="replace").strip()
    if proc.returncode != 0:
        detail = stderr or stdout or f"exit code {proc.returncode}"
        raise ValueError(f"本機 AI Agent（{cfg.provider}）執行失敗：{detail}")
    if not stdout:
        raise ValueError(f"本機 AI Agent（{cfg.provider}）沒有回傳任何內容。")
    return stdout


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


def open_file_in_os(path: Path) -> bool:
    """Open ``path`` with the OS default viewer/editor for user inspection."""
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
            return True
        if sys.platform == "win32":
            startfile = getattr(os, "startfile", None)
            if startfile is not None:
                startfile(str(path))
                return True
            return False
        subprocess.Popen(["xdg-open", str(path)])
        return True
    except OSError:
        return False


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "One-click AI homework pipeline: login -> fetch -> generate -> open -> submit."
        )
    )
    parser.add_argument("--assignment-id", help="Target assignment ID directly.")
    parser.add_argument("--instruction", help="Extra instruction passed to the AI.")
    parser.add_argument(
        "--backend",
        choices=_ALL_BACKENDS,
        default="auto",
        help="AI backend to use (default: auto-detect API key or local agy/claude/codex/gemini).",
    )
    parser.add_argument(
        "--save-as-file",
        help="Also write generated content to this filename and upload it as an attachment.",
    )
    parser.add_argument(
        "--no-open",
        action="store_true",
        help="Do not automatically open the generated file in the OS default viewer.",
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
            "尚未設定 ee-class 帳號密碼，請在 .env 填入 EECLASS_USERNAME 與 EECLASS_PASSWORD。"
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
        _ensure_eeclass_env(repo_root)
        settings = _load_eeclass_settings(args.show_browser)
        llm_cfg = resolve_llm_config(repo_root / ".env", preferred_backend=args.backend)
    except ValueError as exc:
        print(f"設定不完整：{exc}")
        return 1

    backend_desc = llm_cfg.model or llm_cfg.cli_path
    print(f"[1/6] 已載入設定（AI 後端：{llm_cfg.provider} / {backend_desc}），正在登入 ee-class...")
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
            elif llm_cfg.provider in _CLI_PROVIDER_NAMES:
                print(f"  （將附件路徑交由 {llm_cfg.provider} 直接讀取：{path.name}）")
            else:
                print(f"  （附件 {path.name} 為二進位格式，無法自動擷取文字）")

        extra_instruction = args.instruction
        if extra_instruction is None and not args.auto_submit:
            try:
                raw_hint = input("補充給 AI 的作答要求（可留空直接按 Enter）：").strip()
            except EOFError:
                raw_hint = ""
            extra_instruction = raw_hint or None

        prompt = build_homework_prompt(
            course_name,
            detail,
            extracted,
            extra_instruction,
            attachment_paths=downloaded_paths if llm_cfg.provider in _CLI_PROVIDER_NAMES else None,
        )
        print(f"[4/6] 正在自動執行 AI prompt（{llm_cfg.provider}）生成作業...")
        out_dir = settings.download_dir / f"generated_{target_id}"
        if llm_cfg.provider == "gemini":
            raw_reply = await call_gemini(llm_cfg, prompt, binary_for_gemini)
        elif llm_cfg.provider == "openai":
            raw_reply = await call_openai_compatible(llm_cfg, prompt)
        else:
            raw_reply = await call_cli_agent(
                llm_cfg, prompt, out_dir / "assignment_brief.md", cwd=repo_root
            )

        generated = parse_llm_homework_response(raw_reply, fallback_title=detail.title)

        out_dir.mkdir(parents=True, exist_ok=True)
        content_file = out_dir / "submission_content.txt"
        content_file.write_text(generated.content, encoding="utf-8")

        upload_files: list[Path] = []
        if args.save_as_file:
            safe_name = Path(args.save_as_file.replace("\\", "/")).name
            out_path = out_dir / safe_name
            out_path.write_text(generated.attachment_content or generated.content, encoding="utf-8")
            upload_files.append(out_path)
        elif generated.attachment_filename and generated.attachment_content:
            out_path = out_dir / generated.attachment_filename
            out_path.write_text(generated.attachment_content, encoding="utf-8")
            upload_files.append(out_path)

        review_target = upload_files[0] if upload_files else content_file

        print("\n=== AI 生成作業預覽 ===")
        print(f"目標作業：[{target_id}] {detail.title}")
        print(f"生成標題：{generated.title}")
        print(f"目前附件：{existing_files or '無'}")
        print(f"產生檔案：{review_target}")
        print(f"預計上傳附件：{[str(p) for p in upload_files] or '無（僅文字內文）'}")
        print("--- 內文預覽 ---")
        print(generated.content[:1500])
        if len(generated.content) > 1500:
            print(f"...（共 {len(generated.content)} 字元）")
        print("======================")

        if not args.no_open and not args.auto_submit:
            if open_file_in_os(review_target):
                print(f"已自動開啟產生的檔案供你確認／微調：{review_target}")
            else:
                print(f"請自行開啟檢查檔案：{review_target}")

        if args.dry_run:
            print("[5/6] --dry-run 模式：僅預覽並開啟生成檔案，未寫入 ee-class。")
            return 0

        mode = _choose_submit_mode(args)
        if mode == "cancel":
            print("[5/6] 已取消送出。")
            return 0

        final_content = generated.content
        if review_target == content_file and content_file.is_file():
            edited = content_file.read_text(encoding="utf-8").strip()
            if edited:
                final_content = edited

        policy = ExistingAttachmentPolicy.KEEP_AND_ADD if upload_files and existing_files else None
        file_args: list[Path] | None = upload_files or None
        if mode == "draft":
            print("[5/6] 正在儲存作業草稿...")
            result = await client.save_assignment_draft(
                target_id,
                title=generated.title,
                content=final_content,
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
                content=final_content,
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

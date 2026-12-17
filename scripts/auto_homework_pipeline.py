"""End-to-end AI homework pipeline for NCU ee-class.

One-click flow:
  1. Ensure ``.env`` credentials and resolve AI backend (LLM API key or local AI Agent CLI:
     ``agy``, ``claude``, ``codex``, ``gemini``).
  2. Log in to ee-class and let the user pick an assignment (or use ``--assignment-id``).
  3. Read full assignment prompt and download attachments.
  4. Apply editable LaTeX system prompt (``scripts/prompts/homework_latex_system.txt``),
     generate LaTeX output, save ``.tex``, and compile to A4 ``.pdf``.
  5. Print full readable homework content directly in the terminal (no surprise pop-up).
  6. Wait for user confirmation (``y`` submit PDF, ``d`` save draft, ``o`` open PDF, ``n`` cancel),
     then submit and log out.

Usage:
    uv run python scripts/auto_homework_pipeline.py
    uv run python scripts/auto_homework_pipeline.py --backend agy --effort medium
    uv run python scripts/auto_homework_pipeline.py --assignment-id 77249 --dry-run
    uv run python scripts/auto_homework_pipeline.py --assignment-id 77249 --auto-submit
"""

import argparse
import asyncio
import base64
import contextlib
import getpass
import html as html_lib
import json
import mimetypes
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import zipfile
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from xml.etree import ElementTree as ET

import httpx
from playwright.async_api import async_playwright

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
_DEFAULT_SYSTEM_PROMPT_PATH = (
    Path(__file__).resolve().parent / "prompts" / "homework_latex_system.txt"
)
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
_LATEX_COMPILERS = ("tectonic", "xelatex", "lualatex", "pdflatex")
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
    effort: str = ""


@dataclass(frozen=True)
class GeneratedHomework:
    """Structured homework output produced by the AI backend."""

    title: str
    summary: str
    latex: str
    content: str = ""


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


_CLI_DISPLAY_NAMES: dict[ProviderName, str] = {
    "agy": "Antigravity CLI (agy)",
    "claude": "Claude Code CLI (claude)",
    "codex": "OpenAI Codex CLI (codex)",
    "gemini-cli": "Gemini CLI (gemini)",
    "gemini": "Google Gemini API",
    "openai": "OpenAI / 相容 API",
}


def _detect_cli_agent(which: Callable[[str], str | None], effort: str = "") -> LlmConfig | None:
    for provider, executable in _CLI_AGENTS:
        found = which(executable)
        if found:
            return LlmConfig(provider=provider, cli_path=found, effort=effort)
    return None


def list_available_backends(
    env_path: Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] = shutil.which,
    effort: str = "",
) -> list[tuple[str, LlmConfig]]:
    """Return all detected AI backends (local Agent CLIs and configured API keys)."""
    merged = _parse_dotenv(env_path)
    merged.update(os.environ if environ is None else environ)

    def get(name: str) -> str:
        return merged.get(name, "").strip()

    available: list[tuple[str, LlmConfig]] = []
    for provider, executable in _CLI_AGENTS:
        cli_path = which(executable)
        if cli_path:
            label = f"{_CLI_DISPLAY_NAMES[provider]} -> {cli_path}"
            available.append(
                (label, LlmConfig(provider=provider, cli_path=cli_path, effort=effort))
            )

    gemini_key = get("GEMINI_API_KEY")
    openai_key = get("OPENAI_API_KEY")
    generic_key = get("LLM_API_KEY")
    base_url = get("LLM_BASE_URL")
    model = get("LLM_MODEL")

    if gemini_key or ("generativelanguage" in base_url and generic_key):
        api_key = gemini_key or generic_key
        resolved_model = model or _DEFAULT_GEMINI_MODEL
        available.append(
            (
                f"{_CLI_DISPLAY_NAMES['gemini']} ({resolved_model})",
                LlmConfig(
                    provider="gemini",
                    api_key=api_key,
                    model=resolved_model,
                    base_url=base_url or "https://generativelanguage.googleapis.com/v1beta",
                ),
            )
        )

    if openai_key or (generic_key and "generativelanguage" not in base_url):
        api_key = openai_key or generic_key
        resolved_model = model or _DEFAULT_OPENAI_MODEL
        available.append(
            (
                f"{_CLI_DISPLAY_NAMES['openai']} ({resolved_model})",
                LlmConfig(
                    provider="openai",
                    api_key=api_key,
                    model=resolved_model,
                    base_url=base_url or _DEFAULT_OPENAI_BASE_URL,
                ),
            )
        )

    return available


def _playwright_cache_dir(
    *, platform: str | None = None, environ: Mapping[str, str] | None = None
) -> Path:
    env = os.environ if environ is None else environ
    custom = env.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if custom and custom != "0":
        return Path(custom).expanduser()
    plat = platform or sys.platform
    home = Path.home()
    if plat == "darwin":
        return home / "Library" / "Caches" / "ms-playwright"
    if plat == "win32":
        local_app = env.get("LOCALAPPDATA")
        base = Path(local_app) if local_app else home / "AppData" / "Local"
        return base / "ms-playwright"
    return home / ".cache" / "ms-playwright"


def _check_playwright_chromium(
    repo_root: Path,
    *,
    platform: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> bool:
    cache_dir = _playwright_cache_dir(platform=platform, environ=environ)
    if cache_dir.is_dir() and any(
        p.is_dir() and p.name.startswith(("chromium-", "chromium_headless_shell-"))
        for p in cache_dir.iterdir()
    ):
        return True
    return (repo_root / ".venv" / ".playwright_ready").is_file()


def check_environment(
    repo_root: Path,
    *,
    environ: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] = shutil.which,
) -> dict[str, object]:
    """Check runtime prerequisites and print a clear ``[0/6]`` startup summary."""
    env_map = os.environ if environ is None else environ
    env_path = repo_root / ".env"
    dotenv_vals = _parse_dotenv(env_path)
    username = (env_map.get("EECLASS_USERNAME") or dotenv_vals.get("EECLASS_USERNAME", "")).strip()
    password = env_map.get("EECLASS_PASSWORD") or dotenv_vals.get("EECLASS_PASSWORD", "")
    eeclass_ready = (
        username not in _PLACEHOLDER_USERNAMES and password not in _PLACEHOLDER_PASSWORDS
    )

    python_ok = sys.version_info >= (3, 14)
    chromium_ready = _check_playwright_chromium(repo_root, environ=env_map)
    backends = list_available_backends(env_path, environ=env_map, which=which)
    pdf_compiler = next((c for c in _LATEX_COMPILERS if which(c)), None)
    pdf_engine = pdf_compiler or ("playwright" if chromium_ready else "missing")

    print("[0/6] 環境檢查：")
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    print(f"  {'[OK]' if python_ok else '[ERR]'} Python：{py_ver}（需求 >= 3.14）")
    env_msg = "已設定" if eeclass_ready else "尚未設定"
    print(f"  {'[OK]' if eeclass_ready else '[ERR]'} .env 登入帳密：{env_msg}")
    pw_msg = "已安裝" if chromium_ready else "未偵測到（請執行 uv run playwright install chromium）"
    print(f"  {'[OK]' if chromium_ready else '[WARN]'} Playwright Chromium：{pw_msg}")
    if backends:
        names = "、".join(_CLI_DISPLAY_NAMES[cfg.provider] for _, cfg in backends)
        print(f"  [OK] 可用 AI Agent / API：{names}")
    else:
        print("  [WARN] 可用 AI Agent / API：未偵測到（僅可使用 [2] 上傳本機檔案）")
    pdf_desc = f"本機 {pdf_compiler}" if pdf_compiler else "內建 Playwright Chromium 轉檔"
    print(f"  {'[OK]' if pdf_engine != 'missing' else '[WARN]'} PDF 轉檔引擎：{pdf_desc}\n")

    return {
        "python_ok": python_ok,
        "eeclass_ready": eeclass_ready,
        "chromium_ready": chromium_ready,
        "backends": backends,
        "pdf_engine": pdf_engine,
    }


def _pick_ai_backend(
    env_path: Path | None,
    *,
    effort: str = "",
    environ: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] = shutil.which,
) -> LlmConfig | None:
    backends = list_available_backends(env_path, environ=environ, which=which, effort=effort)
    if not backends:
        raise ValueError(
            "偵測不到任何可用的 AI Agent 或 API Key；"
            "請安裝 agy / claude / codex / gemini CLI，或在 .env 填入 "
            "GEMINI_API_KEY / OPENAI_API_KEY（若要上傳自己的檔案請改選 [2]）。"
        )

    detected_providers = {cfg.provider for _, cfg in backends}
    missing = [
        _CLI_DISPLAY_NAMES[name]
        for name in ("agy", "claude", "codex", "gemini-cli", "gemini", "openai")
        if name not in detected_providers
    ]

    print("\n請選擇要使用的 AI Agent / 模型後端：")
    for idx, (label, _cfg) in enumerate(backends, start=1):
        suffix = "（預設）" if idx == 1 else ""
        print(f"  [{idx}] {label}{suffix}")
    if missing:
        print(f"  （未偵測到：{'、'.join(missing)}）")
    print("  [q] 取消並登出")

    while True:
        try:
            ans = input(f"請選擇 [1-{len(backends)}/q]（直接按 Enter 選 [1]）：").strip().lower()
        except EOFError:
            return None
        if ans == "":
            return backends[0][1]
        if ans in ("q", "n"):
            return None
        if ans.isdigit() and 1 <= int(ans) <= len(backends):
            return backends[int(ans) - 1][1]
        print(f"請輸入 1 到 {len(backends)} 之間的數字，或輸入 q 離開。")


def resolve_llm_config(
    env_path: Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] = shutil.which,
    preferred_backend: str = "auto",
    effort: str = "",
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
            cli_cfg = _detect_cli_agent(which, effort)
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
        return LlmConfig(provider=provider, cli_path=cli_path, effort=effort)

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


def load_system_prompt(path: Path | None = None) -> str:
    """Load the LaTeX homework system prompt from ``path`` or the default prompt file."""
    target = path or _DEFAULT_SYSTEM_PROMPT_PATH
    if not target.is_file():
        raise ValueError(f"找不到系統提示詞檔案：{target}")
    text = target.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"系統提示詞檔案是空的：{target}")
    return text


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
    system_prompt: str | None = None,
    attachment_paths: list[Path] | None = None,
) -> str:
    """Build the full prompt combining the LaTeX system prompt and assignment context."""
    parts = [
        system_prompt or load_system_prompt(),
        "",
        "=== 作業資訊 ===",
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
        parts.append("【未擷取文字的本機二進位附件路徑（如有需要可直接讀取）】")
        for path in attachment_paths:
            parts.append(f"- {path}")

    if extra_instruction and extra_instruction.strip():
        parts.append("")
        parts.append(f"【使用者額外要求】\n{extra_instruction.strip()}")

    return "\n".join(parts)


def _escape_latex_text(text: str) -> str:
    replacements = (
        ("\\", r"\textbackslash{}"),
        ("&", r"\&"),
        ("%", r"\%"),
        ("$", r"\$"),
        ("#", r"\#"),
        ("_", r"\_"),
        ("{", r"\{"),
        ("}", r"\}"),
    )
    out = text
    for old, new in replacements:
        out = out.replace(old, new)
    return out


def wrap_plain_text_as_latex(title: str, body: str) -> str:
    """Wrap plain text into a minimal valid LaTeX document."""
    safe_title = _escape_latex_text(title)
    paragraphs = [_escape_latex_text(p.strip()) for p in body.strip().split("\n\n") if p.strip()]
    joined = "\n\n".join(paragraphs) or "（無內容）"
    return (
        "\\documentclass[12pt,a4paper]{article}\n"
        "\\usepackage{amsmath,amssymb}\n"
        f"\\title{{{safe_title}}}\n"
        "\\author{}\n"
        "\\date{\\today}\n"
        "\\begin{document}\n"
        "\\maketitle\n\n"
        f"{joined}\n\n"
        "\\end{document}\n"
    )


def parse_llm_homework_response(raw_text: str, fallback_title: str) -> GeneratedHomework:
    """Parse JSON (``title``, ``summary``, ``latex``) or raw LaTeX from the AI output."""
    cleaned = raw_text.strip()
    fenced = re.match(r"^```(?:json|latex|tex)?\s*\n(.*?)\n```$", cleaned, re.DOTALL | re.I)
    candidate = fenced.group(1).strip() if fenced else cleaned

    if not candidate.startswith("{"):
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start != -1 and end > start:
            maybe_json = candidate[start : end + 1]
            with contextlib.suppress(json.JSONDecodeError):
                parsed = json.loads(maybe_json)
                if isinstance(parsed, dict) and any(k in parsed for k in ("latex", "content")):
                    candidate = maybe_json

    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError:
        if r"\documentclass" in candidate and r"\end{document}" in candidate:
            title_match = re.search(r"\\title\{([^}]*)\}", candidate)
            title = title_match.group(1).strip() if title_match else fallback_title
            summary = latex_to_terminal_preview(candidate)[:600]
            return GeneratedHomework(title=title, summary=summary, latex=candidate)
        latex = wrap_plain_text_as_latex(fallback_title, cleaned)
        return GeneratedHomework(
            title=fallback_title, summary=cleaned, latex=latex, content=cleaned
        )

    if not isinstance(parsed, dict):
        latex = wrap_plain_text_as_latex(fallback_title, cleaned)
        return GeneratedHomework(
            title=fallback_title, summary=cleaned, latex=latex, content=cleaned
        )

    raw_title = parsed.get("title")
    title = (
        raw_title.strip() if isinstance(raw_title, str) and raw_title.strip() else fallback_title
    )
    raw_summary = parsed.get("summary")
    raw_content = parsed.get("content")
    raw_latex = parsed.get("latex")

    summary = ""
    if isinstance(raw_summary, str) and raw_summary.strip():
        summary = raw_summary.strip()
    elif isinstance(raw_content, str) and raw_content.strip():
        summary = raw_content.strip()

    if isinstance(raw_latex, str) and raw_latex.strip():
        latex = raw_latex.strip()
        if not summary:
            summary = latex_to_terminal_preview(latex)[:600]
        return GeneratedHomework(title=title, summary=summary, latex=latex, content=summary)

    body = summary or cleaned
    latex = wrap_plain_text_as_latex(title, body)
    return GeneratedHomework(title=title, summary=body, latex=latex, content=body)


def _extract_braced(text: str, start: int) -> tuple[str, int] | None:
    if start >= len(text) or text[start] != "{":
        return None
    depth = 0
    for idx in range(start, len(text)):
        if text[idx] == "{" and (idx == 0 or text[idx - 1] != "\\"):
            depth += 1
        elif text[idx] == "}" and (idx == 0 or text[idx - 1] != "\\"):
            depth -= 1
            if depth == 0:
                return text[start + 1 : idx], idx + 1
    return None


def _replace_macro(text: str, macro: str, transform: Callable[[str], str]) -> str:
    token = f"\\{macro}{{"
    out: list[str] = []
    pos = 0
    while True:
        idx = text.find(token, pos)
        if idx == -1:
            out.append(text[pos:])
            break
        out.append(text[pos:idx])
        extracted = _extract_braced(text, idx + len(token) - 1)
        if extracted is None:
            out.append(token)
            pos = idx + len(token)
        else:
            inner, end = extracted
            out.append(transform(inner))
            pos = end
    return "".join(out)


def _extract_latex_body(latex: str) -> tuple[str, str]:
    title_match = re.search(r"\\title\{([^}]*)\}", latex)
    title = title_match.group(1).strip() if title_match else "作業報告"
    doc_match = re.search(r"\\begin\{document\}(.*?)\\end\{document\}", latex, re.DOTALL)
    body = doc_match.group(1) if doc_match else latex
    body = re.sub(r"\\maketitle\b", "", body)
    body = re.sub(r"\\tableofcontents\b", "", body)
    return title, body.strip()


def latex_to_terminal_preview(latex: str) -> str:
    """Convert structured LaTeX into clean, readable terminal text."""
    title, body = _extract_latex_body(latex)
    lines: list[str] = [f"標題：{title}", "=" * min(60, max(20, len(title) * 2 + 6))]

    sec_no = 0
    sub_no = 0
    in_verbatim = False
    for raw_line in body.splitlines():
        line = raw_line.strip()
        if re.match(r"\\begin\{(?:verbatim|lstlisting)\}", line):
            in_verbatim = True
            lines.append("```")
            continue
        if re.match(r"\\end\{(?:verbatim|lstlisting)\}", line):
            in_verbatim = False
            lines.append("```")
            continue
        if in_verbatim:
            lines.append(raw_line.rstrip())
            continue
        if not line or line.startswith("%"):
            lines.append("")
            continue
        if m := re.match(r"\\section\*?\{(.+)\}$", line):
            sec_no += 1
            sub_no = 0
            lines.append(f"\n## {sec_no}. {m.group(1)}")
            continue
        if m := re.match(r"\\subsection\*?\{(.+)\}$", line):
            sub_no += 1
            lines.append(f"\n### {sec_no}.{sub_no} {m.group(1)}")
            continue
        if m := re.match(r"\\subsubsection\*?\{(.+)\}$", line):
            lines.append(f"\n#### {m.group(1)}")
            continue
        if re.match(r"\\(?:begin|end)\{(?:itemize|enumerate)\}", line):
            continue
        if line.startswith(r"\item"):
            item_text = line[len(r"\item") :].strip()
            lines.append(f"  • {_clean_inline_latex_text(item_text)}")
            continue
        lines.append(_clean_inline_latex_text(line))

    text = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _clean_inline_latex_text(text: str) -> str:
    out = text
    for macro in ("textbf", "textit", "emph", "texttt", "underline"):
        out = _replace_macro(out, macro, lambda s: s)
    for esc, plain in ((r"\_", "_"), (r"\%", "%"), (r"\#", "#"), (r"\&", "&"), (r"\$", "$")):
        out = out.replace(esc, plain)
    return out.replace(r"\\", "\n")


def _format_inline_html(text: str) -> str:
    escaped = html_lib.escape(text)
    for macro, tag in (
        ("textbf", "strong"),
        ("textit", "em"),
        ("emph", "em"),
        ("texttt", "code"),
        ("underline", "u"),
    ):
        escaped = _replace_macro(escaped, macro, lambda s, t=tag: f"<{t}>{s}</{t}>")
    for esc, plain in (
        (r"\_", "_"),
        (r"\%", "%"),
        (r"\#", "#"),
        (r"\&amp;", "&amp;"),
        (r"\$", "$"),
    ):
        escaped = escaped.replace(esc, plain)
    return escaped.replace(r"\\", "<br>")


def latex_to_html(latex: str, *, include_katex: bool = True) -> str:
    """Convert structured LaTeX into print-ready A4 academic HTML."""
    title, body = _extract_latex_body(latex)
    html_parts: list[str] = []
    sec_no = 0
    sub_no = 0
    list_stack: list[str] = []
    in_verbatim = False
    verbatim_lines: list[str] = []
    para_lines: list[str] = []

    def flush_para() -> None:
        if para_lines:
            joined = " ".join(para_lines)
            html_parts.append(f"<p>{_format_inline_html(joined)}</p>")
            para_lines.clear()

    def close_lists() -> None:
        while list_stack:
            html_parts.append(f"</{list_stack.pop()}>")

    for raw_line in body.splitlines():
        stripped = raw_line.strip()
        if re.match(r"\\begin\{(?:verbatim|lstlisting)\}", stripped):
            flush_para()
            in_verbatim = True
            verbatim_lines.clear()
            continue
        if re.match(r"\\end\{(?:verbatim|lstlisting)\}", stripped):
            in_verbatim = False
            code_html = html_lib.escape("\n".join(verbatim_lines))
            html_parts.append(f"<pre><code>{code_html}</code></pre>")
            continue
        if in_verbatim:
            verbatim_lines.append(raw_line.rstrip())
            continue

        if not stripped or stripped.startswith("%"):
            flush_para()
            continue

        if m := re.match(r"\\section\*?\{(.+)\}$", stripped):
            flush_para()
            close_lists()
            sec_no += 1
            sub_no = 0
            html_parts.append(f"<h2>{sec_no}. {_format_inline_html(m.group(1))}</h2>")
            continue
        if m := re.match(r"\\subsection\*?\{(.+)\}$", stripped):
            flush_para()
            close_lists()
            sub_no += 1
            html_parts.append(f"<h3>{sec_no}.{sub_no} {_format_inline_html(m.group(1))}</h3>")
            continue
        if m := re.match(r"\\subsubsection\*?\{(.+)\}$", stripped):
            flush_para()
            close_lists()
            html_parts.append(f"<h4>{_format_inline_html(m.group(1))}</h4>")
            continue
        if stripped.startswith(r"\begin{itemize}"):
            flush_para()
            list_stack.append("ul")
            html_parts.append("<ul>")
            continue
        if stripped.startswith(r"\begin{enumerate}"):
            flush_para()
            list_stack.append("ol")
            html_parts.append("<ol>")
            continue
        if stripped.startswith((r"\end{itemize}", r"\end{enumerate}")):
            flush_para()
            if list_stack:
                html_parts.append(f"</{list_stack.pop()}>")
            continue
        if stripped.startswith(r"\item"):
            flush_para()
            if not list_stack:
                list_stack.append("ul")
                html_parts.append("<ul>")
            item_body = stripped[len(r"\item") :].strip()
            html_parts.append(f"<li>{_format_inline_html(item_body)}</li>")
            continue

        para_lines.append(stripped)

    flush_para()
    close_lists()

    katex_head = ""
    if include_katex:
        katex_head = (
            '<link rel="stylesheet" '
            'href="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.css">\n'
            "<script defer "
            'src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.js"></script>\n'
            "<script defer "
            'src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/contrib/auto-render.min.js" '
            'onload="renderMathInElement(document.body, {delimiters: ['
            "{left: '$$', right: '$$', display: true}, "
            "{left: '\\\\[', right: '\\\\]', display: true}, "
            "{left: '$', right: '$', display: false}, "
            "{left: '\\\\(', right: '\\\\)', display: false}"
            ']});"></script>\n'
        )

    safe_title = _format_inline_html(title)
    body_html = "\n".join(html_parts)
    return (
        "<!DOCTYPE html>\n"
        '<html lang="zh-Hant">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        f"<title>{safe_title}</title>\n"
        f"{katex_head}"
        "<style>\n"
        "  @page { size: A4; margin: 22mm 20mm; }\n"
        "  body {\n"
        '    font-family: "PingFang TC", "Noto Serif CJK TC", "Microsoft JhengHei", '
        "Georgia, serif;\n"
        "    font-size: 11.5pt; line-height: 1.72; color: #1a1a1a;\n"
        "  }\n"
        "  h1.doc-title {\n"
        "    text-align: center; font-size: 18pt; margin: 0 0 18pt 0;\n"
        "    padding-bottom: 10pt; border-bottom: 1.5px solid #333;\n"
        "  }\n"
        "  h2 { font-size: 14pt; margin: 18pt 0 8pt; color: #111; }\n"
        "  h3 { font-size: 12.2pt; margin: 13pt 0 6pt; color: #222; }\n"
        "  p { margin: 0 0 9pt; text-align: justify; }\n"
        "  ul, ol { margin: 0 0 10pt; padding-left: 20pt; }\n"
        "  li { margin-bottom: 4pt; }\n"
        "  pre {\n"
        "    background: #f6f8fa; border: 1px solid #d0d7de; border-radius: 4px;\n"
        "    padding: 9pt 11pt; font-size: 9.5pt; line-height: 1.45;\n"
        "    white-space: pre-wrap; word-break: break-word;\n"
        "  }\n"
        "  code {\n"
        '    font-family: "SFMono-Regular", Menlo, Consolas, monospace;\n'
        "    font-size: 9.8pt; background: #f3f4f6; padding: 1pt 3pt; border-radius: 3px;\n"
        "  }\n"
        "  pre code { background: transparent; padding: 0; }\n"
        "</style>\n"
        "</head>\n"
        "<body>\n"
        f'<h1 class="doc-title">{safe_title}</h1>\n'
        f"{body_html}\n"
        "</body>\n"
        "</html>\n"
    )


async def render_html_to_pdf_playwright(
    html: str, pdf_path: Path, *, allow_network: bool = True
) -> None:
    """Render HTML to an A4 PDF file using Playwright Chromium."""
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            wait_until = "networkidle" if allow_network else "domcontentloaded"
            with contextlib.suppress(Exception):
                await page.set_content(html, wait_until=wait_until, timeout=4000)
            await page.pdf(
                path=str(pdf_path),
                format="A4",
                print_background=True,
                margin={"top": "20mm", "right": "18mm", "bottom": "20mm", "left": "18mm"},
            )
        finally:
            await browser.close()


async def compile_latex_to_pdf(
    latex: str,
    tex_path: Path,
    pdf_path: Path,
    *,
    which: Callable[[str], str | None] = shutil.which,
    allow_network: bool = True,
) -> Literal["latex", "playwright"]:
    """Write ``tex_path`` and compile ``pdf_path`` (local LaTeX compiler or Playwright)."""
    tex_path.parent.mkdir(parents=True, exist_ok=True)
    tex_path.write_text(latex, encoding="utf-8")

    for compiler in _LATEX_COMPILERS:
        exe = which(compiler)
        if not exe:
            continue
        if compiler == "tectonic":
            cmd = [exe, "--outdir", str(pdf_path.parent), str(tex_path)]
        else:
            cmd = [
                exe,
                "-interaction=nonstopmode",
                "-halt-on-error",
                "-output-directory",
                str(pdf_path.parent),
                str(tex_path),
            ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(tex_path.parent),
        )
        await proc.communicate()
        expected_pdf = tex_path.with_suffix(".pdf")
        if proc.returncode == 0 and expected_pdf.is_file():
            if expected_pdf != pdf_path:
                expected_pdf.replace(pdf_path)
            return "latex"

    html = latex_to_html(latex, include_katex=allow_network)
    await render_html_to_pdf_playwright(html, pdf_path, allow_network=allow_network)
    return "playwright"


def build_cli_agent_command(
    cfg: LlmConfig, prompt: str, *, platform: str | None = None
) -> list[str]:
    """Build the non-interactive print/exec argv for a local AI Agent CLI."""
    if cfg.provider == "agy":
        cmd = [cfg.cli_path, "--output-format", "text"]
        if cfg.effort:
            cmd.extend(["--effort", cfg.effort])
        cmd.append(f"--print={prompt}")
    elif cfg.provider == "claude":
        cmd = [cfg.cli_path, "-p", prompt]
    elif cfg.provider == "codex":
        cmd = [cfg.cli_path, "exec", prompt]
    elif cfg.provider == "gemini-cli":
        cmd = [cfg.cli_path, "-p", prompt]
    else:
        raise ValueError(f"不支援的 CLI agent：{cfg.provider}")

    plat = platform or sys.platform
    if plat == "win32" and cfg.cli_path.lower().endswith((".cmd", ".bat")):
        return ["cmd.exe", "/c", *cmd]
    return cmd


async def call_cli_agent(cfg: LlmConfig, prompt: str, brief_path: Path, cwd: Path) -> str:
    """Invoke an installed local AI Agent CLI non-interactively and return its output."""
    brief_path.parent.mkdir(parents=True, exist_ok=True)
    brief_path.write_text(prompt, encoding="utf-8")

    is_batch_wrapper = cfg.cli_path.lower().endswith((".cmd", ".bat"))
    effective_prompt = prompt
    if sys.platform == "win32" or is_batch_wrapper or len(prompt) > _MAX_CLI_INLINE_PROMPT_CHARS:
        effective_prompt = (
            f"請讀取檔案 {brief_path} 裡的完整系統提示、作業說明與附件資訊，"
            "嚴格依照規範只輸出單一 JSON 物件。"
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
    """Open ``path`` with the OS default viewer/editor."""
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


def _flush_stdin() -> None:
    """Discard stale buffered keypresses made while waiting for AI generation."""
    if sys.platform == "win32":
        with contextlib.suppress(ImportError, OSError):
            import msvcrt

            while msvcrt.kbhit():
                msvcrt.getch()
        return
    if sys.stdin.isatty():
        with contextlib.suppress(ImportError, OSError):
            import termios

            termios.tcflush(sys.stdin, termios.TCIFLUSH)


async def _await_with_progress[T](coro: Awaitable[T], label: str) -> T:
    task = asyncio.ensure_future(coro)
    start = time.monotonic()
    while not task.done():
        elapsed = int(time.monotonic() - start)
        print(f"\r{label}...（已等待 {elapsed}s）", end="", flush=True)
        await asyncio.wait({task}, timeout=1.0)
    elapsed = int(time.monotonic() - start)
    if not task.cancelled() and task.exception() is None:
        print(f"\r{label}... 完成（耗時 {elapsed}s）      ")
    else:
        print()
    return await task


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=("One-click AI homework pipeline: login -> fetch -> LaTeX -> PDF -> submit.")
    )
    parser.add_argument("--assignment-id", help="Target assignment ID directly.")
    parser.add_argument("--instruction", help="Extra instruction passed to the AI.")
    parser.add_argument(
        "--system-prompt",
        help="Path to a custom system prompt file (defaults to homework_latex_system.txt).",
    )
    parser.add_argument(
        "--backend",
        choices=_ALL_BACKENDS,
        default="auto",
        help="AI backend to use (default: auto-detect API key or local agy/claude/codex/gemini).",
    )
    parser.add_argument(
        "--effort",
        choices=("", "low", "medium", "high"),
        default="",
        help="Optional reasoning effort passed to agy CLI (omitted by default).",
    )
    parser.add_argument(
        "--source",
        choices=("ask", "ai", "local"),
        default="ask",
        help="Content source: 'ai' (generate LaTeX/PDF), 'local' (upload own files), or 'ask'.",
    )
    parser.add_argument(
        "--file",
        action="append",
        dest="files",
        default=[],
        help="Local file path to upload (implies --source local).",
    )
    parser.add_argument("--title", help="Custom submission title (for --source local).")
    parser.add_argument("--content", help="Custom plain-text body (for --source local).")
    parser.add_argument(
        "--policy",
        choices=(
            ExistingAttachmentPolicy.KEEP_AND_ADD.value,
            ExistingAttachmentPolicy.REPLACE_ALL.value,
        ),
        help="Attachment policy when uploading local files to an assignment with existing files.",
    )
    parser.add_argument(
        "--open",
        action="store_true",
        help="Also open the generated PDF in the OS viewer automatically.",
    )
    parser.add_argument(
        "--auto-submit",
        action="store_true",
        help="Submit the compiled PDF immediately without asking for confirmation.",
    )
    parser.add_argument(
        "--draft-only",
        action="store_true",
        help="Save generated PDF as a draft instead of submitting.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Generate LaTeX & PDF and display preview without saving or submitting on ee-class.",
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
) -> tuple[ReportState, str | None, list[str]]:
    page_html = await client.get_html(f"/course/homework/{assignment_id}")
    found = detect_report_state(page_html)
    if not found.report_id:
        return found.state, None, []
    report_html = await client.get_html(report_path(found.report_id))
    report_found = detect_report_state(report_html)
    contents = read_report_contents(report_html)
    attachments = [a.filename for a in contents.attachments]
    return report_found.state, contents.content, attachments


def _resolve_existing_file(raw_path: str) -> Path:
    path = Path(raw_path).expanduser().resolve()
    if not path.is_file():
        raise ValueError(f"找不到檔案或不是一般檔案：{raw_path}")
    return path


def _parse_local_file_paths(raw: str) -> list[Path]:
    if not raw.strip():
        return []
    if os.name == "nt":
        tokens = [token.strip("\"'") for token in shlex.split(raw, posix=False)]
    else:
        tokens = shlex.split(raw)
    return [_resolve_existing_file(token) for token in tokens if token]


def _choose_content_source(args: argparse.Namespace) -> Literal["ai", "local", "cancel"]:
    if args.source in ("ai", "local"):
        return args.source
    if args.files or args.title is not None or args.content is not None:
        return "local"
    if (
        args.auto_submit
        or args.instruction is not None
        or args.system_prompt is not None
        or args.backend != "auto"
    ):
        return "ai"

    print("\n請選擇作業內容來源：")
    print("  [1] 交給 AI 自動生成作業（LaTeX -> 轉 PDF）（預設）")
    print("  [2] 上傳自己本機的檔案／輸入標題與內文")
    print("  [q] 取消並登出")
    while True:
        try:
            ans = input("請選擇 [1/2/q]（直接按 Enter 選 [1]）：").strip().lower()
        except EOFError:
            return "cancel"
        if ans in ("", "1"):
            return "ai"
        if ans == "2":
            return "local"
        if ans in ("q", "n"):
            return "cancel"
        print("請輸入 1、2 或 q。")


def _prompt_local_files() -> list[Path]:
    while True:
        try:
            raw = input("要上傳的本機檔案路徑（可直接拖進視窗，多檔以空白分隔；留空則不選檔）：")
        except EOFError:
            return []
        try:
            return _parse_local_file_paths(raw)
        except ValueError as exc:
            print(f"路徑有誤：{exc}")


def _prompt_local_content() -> str | None:
    while True:
        try:
            raw = input("內文（留空保留目前內文；輸入 @檔案路徑 可從 UTF-8 文字檔讀取）：")
        except EOFError:
            return None
        if raw == "":
            return None
        if raw.startswith("@"):
            try:
                return _resolve_existing_file(raw[1:].strip()).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError, ValueError) as exc:
                print(f"讀取內文檔案失敗：{exc}")
                continue
        return raw


def _prompt_attachment_policy(existing_files: list[str]) -> ExistingAttachmentPolicy:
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


def _has_local_payload(
    file_paths: list[Path],
    content: str | None,
    policy: ExistingAttachmentPolicy | None,
    current_content: str | None,
    existing_files: list[str],
) -> bool:
    keeps_existing = bool(existing_files) and policy is not ExistingAttachmentPolicy.REPLACE_ALL
    final_content = content if content is not None else (current_content or "")
    return bool(file_paths) or keeps_existing or bool(final_content.strip())


def _collect_local_submission(
    args: argparse.Namespace,
    current_content: str | None,
    existing_files: list[str],
) -> tuple[list[Path], str | None, str | None, ExistingAttachmentPolicy | None] | None:
    cli_provided = bool(args.files) or args.title is not None or args.content is not None
    if cli_provided:
        file_paths = [_resolve_existing_file(p) for p in args.files]
        if args.policy:
            policy: ExistingAttachmentPolicy | None = ExistingAttachmentPolicy(args.policy)
        elif file_paths and existing_files:
            policy = ExistingAttachmentPolicy.KEEP_AND_ADD
        else:
            policy = None
        if not _has_local_payload(
            file_paths, args.content, policy, current_content, existing_files
        ):
            raise ValueError("此作業目前沒有已儲存的內文或附件，請至少提供 --file 或 --content。")
        return file_paths, args.title, args.content, policy

    while True:
        file_paths = _prompt_local_files()
        try:
            raw_title = input("標題（留空保留目前／預設標題）：")
        except EOFError:
            raw_title = ""
        title = raw_title if raw_title != "" else None
        content = _prompt_local_content()

        policy = None
        if file_paths and existing_files:
            policy = (
                ExistingAttachmentPolicy(args.policy)
                if args.policy
                else _prompt_attachment_policy(existing_files)
            )

        if _has_local_payload(file_paths, content, policy, current_content, existing_files):
            return file_paths, title, content, policy

        print("此作業目前沒有已儲存的內文或附件，至少需要上傳檔案或輸入內文才能送出。")
        try:
            retry = input("輸入 r 重新輸入，或輸入 q 取消並登出（預設 r）：").strip().lower()
        except EOFError:
            return None
        if retry in ("q", "n"):
            return None


def _choose_submit_mode(
    args: argparse.Namespace, preview_file: Path | None
) -> Literal["submit", "draft", "cancel"]:
    if args.auto_submit:
        return "draft" if args.draft_only else "submit"

    _flush_stdin()
    open_hint = "，開啟檔案請輸入 o" if preview_file is not None else ""
    while True:
        try:
            if args.draft_only:
                ans = input(f"確認存成草稿請輸入 y{open_hint}，取消請輸入 n：").strip().lower()
                if ans == "y":
                    return "draft"
                if ans == "o" and preview_file is not None:
                    open_file_in_os(preview_file)
                    continue
                if ans in ("n", "q"):
                    return "cancel"
                print("請明確輸入 y（存草稿）或 n（取消）。")
                continue

            ans = (
                input(f"確認正式繳交請輸入 y，改存草稿請輸入 d{open_hint}，取消請輸入 n：")
                .strip()
                .lower()
            )
        except EOFError:
            return "cancel"
        if ans == "y":
            return "submit"
        if ans == "d":
            return "draft"
        if ans == "o" and preview_file is not None:
            if open_file_in_os(preview_file):
                print(f"已開啟檔案：{preview_file}")
            else:
                print(f"無法自動開啟，請手動查看：{preview_file}")
            continue
        if ans in ("n", "q"):
            return "cancel"
        print("請明確輸入 y（正式繳交）、d（存草稿）或 n（取消）。")


async def run_pipeline(args: argparse.Namespace) -> int:
    repo_root = Path(__file__).resolve().parent.parent
    try:
        _ensure_eeclass_env(repo_root)
        env_status = check_environment(repo_root)
        if not env_status["python_ok"] or not env_status["eeclass_ready"]:
            return 1
        settings = _load_eeclass_settings(args.show_browser)
    except ValueError as exc:
        print(f"設定不完整：{exc}")
        return 1

    print("[1/6] 正在登入 ee-class...")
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
        state, current_content, existing_files = await _inspect_report(client, target_id)
        if not args.dry_run and state not in _EDITABLE:
            print(f"作業 [{target_id}] 目前狀態為 {state}，無法儲存或繳交，已停止。")
            return 1

        source = _choose_content_source(args)
        if source == "cancel":
            print("已取消，準備登出。")
            return 0

        if source == "local":
            local_picked = _collect_local_submission(args, current_content, existing_files)
            if local_picked is None:
                print("已取消，準備登出。")
                return 0
            local_files, local_title, local_content, local_policy = local_picked
            print("\n=== 本機繳交內容確認 ===")
            print(f"目標作業：[{target_id}] {detail.title}")
            print(f"標題設定：{local_title if local_title is not None else '（保留原標題）'}")
            print(f"內文設定：{local_content if local_content is not None else '（保留原內文）'}")
            print(f"上傳檔案：{[str(p) for p in local_files] or '無'}")
            print(f"原有附件：{existing_files or '無'}")
            print("========================")

            if args.dry_run:
                print("[5/6] --dry-run 模式：未寫入 ee-class。")
                return 0

            mode = _choose_submit_mode(args, local_files[0] if local_files else None)
            if mode == "cancel":
                print("[5/6] 已取消送出。")
                return 0

            file_args: list[Path] | None = local_files or None
            if mode == "draft":
                print("[5/6] 正在儲存作業草稿...")
                result = await client.save_assignment_draft(
                    target_id,
                    title=local_title,
                    content=local_content,
                    file_paths=file_args,
                    existing_attachment_policy=local_policy,
                )
                print(
                    f"已儲存草稿：status={result.status}，"
                    f"附件={[a.filename for a in result.attachments]}"
                )
            else:
                print("[5/6] 正在正式繳交作業...")
                result = await client.submit_assignment(
                    target_id,
                    title=local_title,
                    content=local_content,
                    file_paths=file_args,
                    existing_attachment_policy=local_policy,
                )
                print(
                    f"已正式繳交：status={result.status}，"
                    f"附件={[a.filename for a in result.attachments]}"
                )
            return 0

        system_prompt = load_system_prompt(Path(args.system_prompt) if args.system_prompt else None)
        if args.backend != "auto" or args.auto_submit:
            llm_cfg = resolve_llm_config(
                repo_root / ".env",
                preferred_backend=args.backend,
                effort=args.effort,
            )
        else:
            picked_cfg = _pick_ai_backend(repo_root / ".env", effort=args.effort)
            if picked_cfg is None:
                print("已取消，準備登出。")
                return 0
            llm_cfg = picked_cfg
        backend_desc = llm_cfg.model or llm_cfg.cli_path
        print(f"已選定 AI 後端：{llm_cfg.provider} / {backend_desc}")

        downloaded_paths: list[Path] = []
        for att in detail.attachments:
            downloaded = await client.download_file(str(att.download_url), filename=att.filename)
            downloaded_paths.append(downloaded.saved_path)
            print(f"  已下載附件：{downloaded.saved_path}")

        extracted: list[tuple[str, str]] = []
        binary_for_gemini: list[Path] = []
        binary_for_cli: list[Path] = []
        for path in downloaded_paths:
            text = extract_attachment_text(path)
            if text is not None:
                extracted.append((path.name, text))
            elif llm_cfg.provider == "gemini" and path.suffix.lower() in _GEMINI_INLINE_EXTS:
                binary_for_gemini.append(path)
            elif llm_cfg.provider in _CLI_PROVIDER_NAMES:
                binary_for_cli.append(path)
                print(f"  （將二進位附件路徑交由 {llm_cfg.provider} 直接讀取：{path.name}）")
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
            system_prompt=system_prompt,
            attachment_paths=binary_for_cli or None,
        )
        out_dir = settings.download_dir / f"generated_{target_id}"
        label = f"[4/6] 正在自動執行 AI prompt（{llm_cfg.provider}）生成 LaTeX 作業"
        if llm_cfg.provider == "gemini":
            raw_reply = await _await_with_progress(
                call_gemini(llm_cfg, prompt, binary_for_gemini), label
            )
        elif llm_cfg.provider == "openai":
            raw_reply = await _await_with_progress(call_openai_compatible(llm_cfg, prompt), label)
        else:
            raw_reply = await _await_with_progress(
                call_cli_agent(llm_cfg, prompt, out_dir / "assignment_brief.md", cwd=repo_root),
                label,
            )

        generated = parse_llm_homework_response(raw_reply, fallback_title=detail.title)
        tex_path = out_dir / f"homework_{target_id}.tex"
        pdf_path = out_dir / f"homework_{target_id}.pdf"
        compiler_used = await compile_latex_to_pdf(generated.latex, tex_path, pdf_path)

        print("\n================ AI 生成作業內容 ================")
        print(latex_to_terminal_preview(generated.latex))
        print("================================================")
        print(f"目標作業：[{target_id}] {detail.title}")
        print(f"報告標題：{generated.title}")
        print(f"LaTeX 檔：{tex_path}")
        print(f"PDF 檔案：{pdf_path}（編譯方式：{compiler_used}）")
        print(f"原有附件：{existing_files or '無'}")

        if args.open and not args.auto_submit:
            open_file_in_os(pdf_path)

        if args.dry_run:
            print("[5/6] --dry-run 模式：已完成預覽與 PDF 編譯，未寫入 ee-class。")
            return 0

        mode = _choose_submit_mode(args, pdf_path)
        if mode == "cancel":
            print("[5/6] 已取消送出。")
            return 0

        policy = ExistingAttachmentPolicy.KEEP_AND_ADD if existing_files else None
        if mode == "draft":
            print("[5/6] 正在將 PDF 儲存為作業草稿...")
            result = await client.save_assignment_draft(
                target_id,
                title=generated.title,
                content=generated.summary or None,
                file_paths=[pdf_path],
                existing_attachment_policy=policy,
            )
            print(
                f"已儲存草稿：status={result.status}，"
                f"附件={[a.filename for a in result.attachments]}"
            )
        else:
            print("[5/6] 正在正式繳交 PDF 作業...")
            result = await client.submit_assignment(
                target_id,
                title=generated.title,
                content=generated.summary or None,
                file_paths=[pdf_path],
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


def _configure_console_encoding() -> None:
    """Avoid UnicodeEncodeError on legacy Windows CP950 consoles."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            with contextlib.suppress(AttributeError, OSError, ValueError):
                reconfigure(errors="replace")


def main() -> int:
    _configure_console_encoding()
    args = _parse_args()
    try:
        return asyncio.run(run_pipeline(args))
    except KeyboardInterrupt:
        print("\n使用者中斷執行。")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())

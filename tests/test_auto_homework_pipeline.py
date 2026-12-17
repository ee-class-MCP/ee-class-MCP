"""Offline unit tests for scripts/auto_homework_pipeline.py."""

import argparse
import importlib.util
import json
import webbrowser
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from eeclass_mcp.models.assignment import Assignment, AssignmentStatus

_SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "auto_homework_pipeline.py"
_SPEC = importlib.util.spec_from_file_location("auto_homework_pipeline", _SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
pipeline = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(pipeline)


def test_load_system_prompt_reads_default_latex_prompt() -> None:
    prompt = pipeline.load_system_prompt()
    assert r"\documentclass" in prompt
    assert '"latex"' in prompt

    with pytest.raises(ValueError, match="找不到系統提示詞檔案"):
        pipeline.load_system_prompt(Path("/tmp/nonexistent-system-prompt.txt"))


def test_resolve_llm_config_variants_and_missing_key(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("GEMINI_API_KEY=gem-key-from-dotenv\n", encoding="utf-8")

    gemini = pipeline.resolve_llm_config(env_file, environ={})
    assert gemini.provider == "gemini"
    assert gemini.api_key == "gem-key-from-dotenv"
    assert gemini.model == "gemini-2.5-flash"

    openai = pipeline.resolve_llm_config(
        None,
        environ={
            "OPENAI_API_KEY": "sk-test",
            "LLM_MODEL": "gpt-4.1",
            "LLM_BASE_URL": "https://custom.example/v1",
        },
    )
    assert openai.provider == "openai"
    assert openai.api_key == "sk-test"
    assert openai.model == "gpt-4.1"
    assert openai.base_url == "https://custom.example/v1"

    cli_auto = pipeline.resolve_llm_config(
        None,
        environ={},
        which=lambda name: f"/usr/local/bin/{name}" if name == "agy" else None,
        effort="low",
    )
    assert cli_auto.provider == "agy"
    assert cli_auto.cli_path == "/usr/local/bin/agy"
    assert cli_auto.effort == "low"

    codex_explicit = pipeline.resolve_llm_config(
        None,
        environ={},
        which=lambda name: "/usr/local/bin/codex" if name == "codex" else None,
        preferred_backend="codex",
    )
    assert codex_explicit.provider == "codex"
    assert codex_explicit.cli_path == "/usr/local/bin/codex"

    with pytest.raises(ValueError, match="找不到可用的 AI 後端"):
        pipeline.resolve_llm_config(None, environ={}, which=lambda _name: None)


def test_build_cli_agent_command_supports_all_local_agents() -> None:
    assert pipeline.build_cli_agent_command(
        pipeline.LlmConfig(provider="agy", cli_path="/bin/agy"), "solve"
    ) == ["/bin/agy", "--output-format", "text", "--print=solve"]
    assert pipeline.build_cli_agent_command(
        pipeline.LlmConfig(provider="agy", cli_path="/bin/agy", effort="low"), "solve"
    ) == ["/bin/agy", "--output-format", "text", "--effort", "low", "--print=solve"]
    assert pipeline.build_cli_agent_command(
        pipeline.LlmConfig(provider="claude", cli_path="/bin/claude"), "solve"
    ) == ["/bin/claude", "-p", "solve"]
    assert pipeline.build_cli_agent_command(
        pipeline.LlmConfig(provider="codex", cli_path="/bin/codex"), "solve"
    ) == ["/bin/codex", "exec", "solve"]
    assert pipeline.build_cli_agent_command(
        pipeline.LlmConfig(provider="gemini-cli", cli_path="/bin/gemini"), "solve"
    ) == ["/bin/gemini", "-p", "solve"]
    assert pipeline.build_cli_agent_command(
        pipeline.LlmConfig(provider="claude", cli_path=r"C:\npm\claude.cmd"),
        "solve",
        platform="win32",
    ) == ["cmd.exe", "/c", r"C:\npm\claude.cmd", "-p", "solve"]
    assert pipeline.build_cli_agent_command(
        pipeline.LlmConfig(provider="agy", cli_path=r"C:\bin\agy.exe"),
        "solve",
        platform="win32",
    ) == [r"C:\bin\agy.exe", "--output-format", "text", "--print=solve"]


def test_open_file_in_os_invokes_launcher_and_handles_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "homework.pdf"
    target.write_bytes(b"%PDF-1.4\n")

    opened: list[str] = []

    def fake_open(url: str, *_args: object, **_kwargs: object) -> bool:
        opened.append(url)
        return True

    monkeypatch.setattr(pipeline.sys, "platform", "darwin")
    monkeypatch.setattr(pipeline.webbrowser, "open", fake_open)
    assert pipeline.open_file_in_os(target) is True
    assert opened == [target.resolve().as_uri()]

    def fail_open(_url: str, *_args: object, **_kwargs: object) -> bool:
        raise webbrowser.Error("no browser")

    monkeypatch.setattr(pipeline.webbrowser, "open", fail_open)
    assert pipeline.open_file_in_os(target) is False


def test_extract_attachment_text_for_text_and_docx(tmp_path: Path) -> None:
    py_file = tmp_path / "starter.py"
    py_file.write_text("print('hello')\n", encoding="utf-8")
    assert pipeline.extract_attachment_text(py_file) == "print('hello')"

    docx_file = tmp_path / "prompt.docx"
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>第一題：實作 Parser</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>第二題：寫測試</w:t></w:r></w:p></w:body></w:document>"
    )
    with zipfile.ZipFile(docx_file, "w") as zf:
        zf.writestr("word/document.xml", xml)
    assert pipeline.extract_attachment_text(docx_file) == "第一題：實作 Parser\n第二題：寫測試"

    bin_file = tmp_path / "archive.bin"
    bin_file.write_bytes(b"\x00\x01\x02")
    assert pipeline.extract_attachment_text(bin_file) is None


def test_parse_llm_homework_response_json_raw_latex_and_fallback() -> None:
    latex_doc = (
        "\\documentclass[12pt,a4paper]{article}\n"
        "\\title{編譯器作業一}\n"
        "\\begin{document}\n\\maketitle\n"
        "\\section{詞法分析}\n解答內容\n"
        "\\end{document}"
    )
    fenced_json = (
        "```json\n"
        + json.dumps(
            {
                "title": "編譯器作業一",
                "summary": "重點摘要",
                "latex": latex_doc,
            },
            ensure_ascii=False,
        )
        + "\n```"
    )
    parsed = pipeline.parse_llm_homework_response(fenced_json, fallback_title="預設標題")
    assert parsed.title == "編譯器作業一"
    assert parsed.summary == "重點摘要"
    assert parsed.latex == latex_doc

    raw_latex = pipeline.parse_llm_homework_response(latex_doc, fallback_title="Fallback")
    assert raw_latex.title == "編譯器作業一"
    assert "\\section{詞法分析}" in raw_latex.latex

    plain = pipeline.parse_llm_homework_response("這是一般純文字_底線回答", fallback_title="HW1")
    assert plain.title == "HW1"
    assert r"\documentclass" in plain.latex
    assert r"\_" in plain.latex


def test_latex_to_html_and_terminal_preview() -> None:
    latex = (
        "\\documentclass[12pt,a4paper]{article}\n"
        "\\title{演算法 <作業一>}\n"
        "\\begin{document}\n\\maketitle\n"
        "\\section{時間複雜度}\n"
        "\\subsection{證明}\n"
        "這段有 \\textbf{粗體} 與 \\texttt{O(n\\_log\\_n)}。\n"
        "\\begin{itemize}\n"
        "\\item 第一點\n"
        "\\item 第二點\n"
        "\\end{itemize}\n"
        "\\begin{verbatim}\ndef solve():\n    return 1 < 2\n\\end{verbatim}\n"
        "\\end{document}\n"
    )
    preview = pipeline.latex_to_terminal_preview(latex)
    assert "標題：演算法 <作業一>" in preview
    assert "## 1. 時間複雜度" in preview
    assert "### 1.1 證明" in preview
    assert "• 第一點" in preview
    assert "O(n_log_n)" in preview

    rendered_html = pipeline.latex_to_html(latex, include_katex=False)
    assert "演算法 &lt;作業一&gt;" in rendered_html
    assert "<h2>1. 時間複雜度</h2>" in rendered_html
    assert "<h3>1.1 證明</h3>" in rendered_html
    assert "<strong>粗體</strong>" in rendered_html
    assert "<li>第一點</li>" in rendered_html
    assert "<pre><code>def solve():\n    return 1 &lt; 2</code></pre>" in rendered_html


def test_choose_submit_mode_ignores_blank_and_handles_open_and_confirm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf_path = tmp_path / "homework.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\n")
    opened: list[Path] = []
    monkeypatch.setattr(pipeline, "open_file_in_os", lambda p: opened.append(p) or True)

    answers = iter(["", "o", "y"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))
    args = argparse.Namespace(auto_submit=False, draft_only=False)
    assert pipeline._choose_submit_mode(args, pdf_path) == "submit"
    assert opened == [pdf_path]

    answers_draft = iter(["", "d"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers_draft))
    assert pipeline._choose_submit_mode(args, pdf_path) == "draft"

    answers_cancel = iter(["n"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers_cancel))
    assert pipeline._choose_submit_mode(args, pdf_path) == "cancel"


async def test_compile_latex_to_pdf_via_playwright_fallback(tmp_path: Path) -> None:
    latex = pipeline.wrap_plain_text_as_latex("測試作業", "這是測試段落\n\n第二段")
    tex_path = tmp_path / "hw.tex"
    pdf_path = tmp_path / "hw.pdf"
    engine = await pipeline.compile_latex_to_pdf(
        latex, tex_path, pdf_path, which=lambda _cmd: None, allow_network=False
    )
    assert engine == "playwright"
    assert tex_path.is_file()
    assert pdf_path.is_file()
    assert pdf_path.read_bytes().startswith(b"%PDF-")


def test_build_homework_prompt_includes_system_prompt_and_attachments() -> None:
    assignment = Assignment(
        id="77249",
        course_id="40286",
        title="作業一",
        url="https://ncueeclass.ncu.edu.tw/course/homework/77249",
        due_at=datetime(2026, 12, 31, 23, 59, tzinfo=UTC),
        content="請實作詞法分析器",
        status=AssignmentStatus.NOT_SUBMITTED,
    )
    prompt = pipeline.build_homework_prompt(
        "編譯器",
        assignment,
        [("spec.txt", "Token list")],
        extra_instruction="附註解",
        system_prompt="SYSTEM_RULES",
    )
    assert prompt.startswith("SYSTEM_RULES")
    assert "編譯器" in prompt
    assert "請實作詞法分析器" in prompt
    assert "spec.txt" in prompt
    assert "Token list" in prompt
    assert "附註解" in prompt


async def test_call_gemini_and_openai_with_mock_transport(tmp_path: Path) -> None:
    pdf_file = tmp_path / "hw.pdf"
    pdf_file.write_bytes(b"%PDF-1.4 sample")

    def gemini_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-goog-api-key"] == "gem-secret"
        assert request.url.path.endswith("/models/gemini-2.5-flash:generateContent")
        body = json.loads(request.content)
        parts = body["contents"][0]["parts"]
        assert parts[0]["text"] == "prompt"
        assert parts[1]["inlineData"]["mimeType"] == "application/pdf"
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": '{"latex": "ok"}'}]}}]},
        )

    gem_cfg = pipeline.LlmConfig(
        provider="gemini",
        api_key="gem-secret",
        model="gemini-2.5-flash",
        base_url="https://generativelanguage.googleapis.com/v1beta",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(gemini_handler)) as gem_client:
        gem_out = await pipeline.call_gemini(gem_cfg, "prompt", [pdf_file], http_client=gem_client)
    assert gem_out == '{"latex": "ok"}'

    def openai_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer sk-secret"
        assert str(request.url) == "https://api.openai.com/v1/chat/completions"
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"latex": "openai ok"}'}}]},
        )

    oa_cfg = pipeline.LlmConfig(
        provider="openai",
        api_key="sk-secret",
        model="gpt-4o-mini",
        base_url="https://api.openai.com/v1",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(openai_handler)) as oa_client:
        oa_out = await pipeline.call_openai_compatible(oa_cfg, "prompt", http_client=oa_client)
    assert oa_out == '{"latex": "openai ok"}'


def test_choose_content_source_supports_ai_local_and_cancel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def make_args(**overrides: object) -> argparse.Namespace:
        defaults: dict[str, object] = {
            "source": "ask",
            "files": [],
            "title": None,
            "content": None,
            "auto_submit": False,
            "instruction": None,
            "system_prompt": None,
            "backend": "auto",
        }
        defaults.update(overrides)
        return argparse.Namespace(**defaults)

    assert pipeline._choose_content_source(make_args(source="local")) == "local"
    assert pipeline._choose_content_source(make_args(files=["a.pdf"])) == "local"
    assert pipeline._choose_content_source(make_args(instruction="用中文")) == "ai"

    answers = iter(["", "2", "q"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))
    assert pipeline._choose_content_source(make_args()) == "ai"
    assert pipeline._choose_content_source(make_args()) == "local"
    assert pipeline._choose_content_source(make_args()) == "cancel"


def test_collect_local_submission_handles_files_empty_retry_and_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    report = tmp_path / "my_hw.pdf"
    report.write_bytes(b"%PDF-1.4\n")
    args = argparse.Namespace(files=[], title=None, content=None, policy=None)

    # Empty assignment + empty inputs -> choose 'r' to retry -> enter file + title
    answers = iter(["", "", "", "r", str(report), "我的標題", ""])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))
    picked = pipeline._collect_local_submission(args, None, [])
    assert picked is not None
    files, title, content, policy = picked
    assert files == [report.resolve()]
    assert title == "我的標題"
    assert content is None
    assert policy is None

    # Assignment with existing attachments asks policy when uploading a file
    policy_answers = iter([str(report), "", "", "1"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(policy_answers))
    picked_with_existing = pipeline._collect_local_submission(args, None, ["old.txt"])
    assert picked_with_existing is not None
    assert picked_with_existing[3] is pipeline.ExistingAttachmentPolicy.KEEP_AND_ADD

    # Empty pass -> choose 'q' cancels cleanly
    cancel_answers = iter(["", "", "", "q"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(cancel_answers))
    assert pipeline._collect_local_submission(args, None, []) is None


def test_list_available_backends_and_pick_ai_backend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("GEMINI_API_KEY=gem-1\nOPENAI_API_KEY=oa-1\n", encoding="utf-8")

    backends = pipeline.list_available_backends(
        env_file,
        environ={},
        which=lambda name: f"/usr/bin/{name}" if name in ("agy", "codex") else None,
        effort="low",
    )
    assert [cfg.provider for _, cfg in backends] == ["agy", "codex", "gemini", "openai"]
    assert backends[0][1].effort == "low"

    answers = iter(["", "2", "q"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))
    chosen_default = pipeline._pick_ai_backend(
        env_file, environ={}, which=lambda name: "/usr/bin/agy" if name == "agy" else None
    )
    assert chosen_default is not None and chosen_default.provider == "agy"

    chosen_second = pipeline._pick_ai_backend(
        env_file, environ={}, which=lambda name: "/usr/bin/agy" if name == "agy" else None
    )
    assert chosen_second is not None and chosen_second.provider == "gemini"

    assert (
        pipeline._pick_ai_backend(
            env_file, environ={}, which=lambda name: "/usr/bin/agy" if name == "agy" else None
        )
        is None
    )

    with pytest.raises(ValueError, match="偵測不到任何可用的 AI Agent"):
        pipeline._pick_ai_backend(None, environ={}, which=lambda _name: None)


def test_check_environment_reports_status_fields(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(
        "EECLASS_USERNAME=112502000\nEECLASS_PASSWORD=secret\n", encoding="utf-8"
    )
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / ".playwright_ready").write_text("", encoding="utf-8")

    status = pipeline.check_environment(
        tmp_path,
        environ={"PLAYWRIGHT_BROWSERS_PATH": str(tmp_path / "empty-pw")},
        which=lambda name: "/usr/bin/agy" if name == "agy" else None,
    )
    assert status["python_ok"] is True
    assert status["eeclass_ready"] is True
    assert status["chromium_ready"] is True
    assert status["pdf_engine"] == "playwright"
    assert [cfg.provider for _, cfg in status["backends"]] == ["agy"]

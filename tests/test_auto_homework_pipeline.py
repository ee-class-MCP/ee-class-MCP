"""Offline unit tests for scripts/auto_homework_pipeline.py."""

import importlib.util
import json
import subprocess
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
    )
    assert cli_auto.provider == "agy"
    assert cli_auto.cli_path == "/usr/local/bin/agy"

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
    ) == ["/bin/agy", "--print", "--output-format", "text", "solve"]
    assert pipeline.build_cli_agent_command(
        pipeline.LlmConfig(provider="claude", cli_path="/bin/claude"), "solve"
    ) == ["/bin/claude", "-p", "solve"]
    assert pipeline.build_cli_agent_command(
        pipeline.LlmConfig(provider="codex", cli_path="/bin/codex"), "solve"
    ) == ["/bin/codex", "exec", "solve"]
    assert pipeline.build_cli_agent_command(
        pipeline.LlmConfig(provider="gemini-cli", cli_path="/bin/gemini"), "solve"
    ) == ["/bin/gemini", "-p", "solve"]


def test_open_file_in_os_invokes_launcher_and_handles_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "solution.py"
    target.write_text("print(1)\n", encoding="utf-8")

    opened: list[list[str]] = []

    def fake_popen(cmd: list[str], **_kwargs: object) -> object:
        opened.append(cmd)
        return object()

    monkeypatch.setattr(pipeline.sys, "platform", "darwin")
    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    assert pipeline.open_file_in_os(target) is True
    assert opened == [["open", str(target)]]

    def fail_popen(_cmd: list[str], **_kwargs: object) -> object:
        raise OSError("no gui")

    monkeypatch.setattr(subprocess, "Popen", fail_popen)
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


def test_parse_llm_homework_response_json_sanitization_and_fallback() -> None:
    fenced = (
        "```json\n"
        + json.dumps(
            {
                "title": "編譯器作業一",
                "content": "完整解答內容",
                "attachment_filename": "../../evil/solution.py",
                "attachment_content": "def solve():\n    return 42\n",
            },
            ensure_ascii=False,
        )
        + "\n```"
    )
    parsed = pipeline.parse_llm_homework_response(fenced, fallback_title="預設標題")
    assert parsed.title == "編譯器作業一"
    assert parsed.content == "完整解答內容"
    assert parsed.attachment_filename == "solution.py"
    assert parsed.attachment_content == "def solve():\n    return 42\n"

    plain = pipeline.parse_llm_homework_response("這是一般純文字回答", fallback_title="HW1")
    assert plain.title == "HW1"
    assert plain.content == "這是一般純文字回答"
    assert plain.attachment_filename is None


def test_build_homework_prompt_includes_details_and_attachments() -> None:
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
        "編譯器", assignment, [("spec.txt", "Token list")], extra_instruction="附註解"
    )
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
            json={"candidates": [{"content": {"parts": [{"text": '{"content": "ok"}'}]}}]},
        )

    gem_cfg = pipeline.LlmConfig(
        provider="gemini",
        api_key="gem-secret",
        model="gemini-2.5-flash",
        base_url="https://generativelanguage.googleapis.com/v1beta",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(gemini_handler)) as gem_client:
        gem_out = await pipeline.call_gemini(gem_cfg, "prompt", [pdf_file], http_client=gem_client)
    assert gem_out == '{"content": "ok"}'

    def openai_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer sk-secret"
        assert str(request.url) == "https://api.openai.com/v1/chat/completions"
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"content": "openai ok"}'}}]},
        )

    oa_cfg = pipeline.LlmConfig(
        provider="openai",
        api_key="sk-secret",
        model="gpt-4o-mini",
        base_url="https://api.openai.com/v1",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(openai_handler)) as oa_client:
        oa_out = await pipeline.call_openai_compatible(oa_cfg, "prompt", http_client=oa_client)
    assert oa_out == '{"content": "openai ok"}'

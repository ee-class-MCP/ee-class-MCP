"""Offline unit tests for scripts/setup_mcp.py."""

import importlib.util
import json
import stat
import tomllib
from pathlib import Path

import pytest

_SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "setup_mcp.py"
_SPEC = importlib.util.spec_from_file_location("setup_mcp", _SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
setup_mcp = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(setup_mcp)


def test_detect_client_targets_includes_all_eight_agents(tmp_path: Path) -> None:
    targets = setup_mcp.detect_client_targets(home=tmp_path)
    assert [t.key for t in targets] == [
        "antigravity",
        "gemini",
        "codex",
        "claude",
        "claude-code",
        "cursor",
        "windsurf",
        "vscode",
    ]


def test_env_needs_credentials_detects_missing_and_placeholders(tmp_path: Path) -> None:
    env_path = tmp_path / ".env"
    assert setup_mcp.env_needs_credentials(env_path) is True

    env_path.write_text(
        "EECLASS_USERNAME=your_student_id\nEECLASS_PASSWORD=your_password\n",
        encoding="utf-8",
    )
    assert setup_mcp.env_needs_credentials(env_path) is True

    env_path.write_text(
        'EECLASS_USERNAME="112502000"\nEECLASS_PASSWORD="secret"\n',
        encoding="utf-8",
    )
    assert setup_mcp.env_needs_credentials(env_path) is False


def test_update_env_credentials_from_example_preserves_other_lines(tmp_path: Path) -> None:
    example = tmp_path / ".env.example"
    example.write_text(
        "# comment\n"
        "EECLASS_BASE_URL=https://ncueeclass.ncu.edu.tw\n"
        "EECLASS_USERNAME=your_student_id\n"
        "EECLASS_PASSWORD=your_password\n"
        "EECLASS_HEADLESS=true\n",
        encoding="utf-8",
    )
    env_path = tmp_path / ".env"
    setup_mcp.update_env_credentials(env_path, "112502001", "my-pass", example_path=example)

    values = setup_mcp.read_env_values(env_path)
    assert values["EECLASS_BASE_URL"] == "https://ncueeclass.ncu.edu.tw"
    assert values["EECLASS_USERNAME"] == "112502001"
    assert values["EECLASS_PASSWORD"] == "my-pass"
    assert values["EECLASS_HEADLESS"] == "true"
    assert stat.S_IMODE(env_path.stat().st_mode) == 0o600


def test_merge_mcp_config_creates_and_preserves_existing_servers(tmp_path: Path) -> None:
    config_path = tmp_path / ".gemini" / "config" / "mcp_config.json"
    entry = setup_mcp.build_server_entry(tmp_path, uv_bin="/opt/homebrew/bin/uv")

    # dry-run should not write the file
    preview = setup_mcp.merge_mcp_config(config_path, "eeclass-mcp", entry, dry_run=True)
    assert not config_path.exists()
    assert preview["mcpServers"]["eeclass-mcp"] == entry

    # Seed existing config with unrelated top-level key and another MCP server
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(
        json.dumps(
            {
                "theme": "dark",
                "mcpServers": {"other-tool": {"command": "npx", "args": ["other"]}},
            }
        ),
        encoding="utf-8",
    )

    merged = setup_mcp.merge_mcp_config(config_path, "eeclass-mcp", entry)
    on_disk = json.loads(config_path.read_text(encoding="utf-8"))
    assert merged == on_disk
    assert on_disk["theme"] == "dark"
    assert on_disk["mcpServers"]["other-tool"] == {"command": "npx", "args": ["other"]}
    assert on_disk["mcpServers"]["eeclass-mcp"] == {
        "command": "/opt/homebrew/bin/uv",
        "args": ["--directory", str(tmp_path.resolve()), "run", "eeclass-mcp"],
    }


def test_merge_mcp_config_rejects_invalid_json_or_non_dict_servers(tmp_path: Path) -> None:
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        setup_mcp.merge_mcp_config(bad_json, "eeclass-mcp", {"command": "uv"})

    bad_servers = tmp_path / "bad_servers.json"
    bad_servers.write_text(json.dumps({"mcpServers": ["not-a-dict"]}), encoding="utf-8")
    with pytest.raises(ValueError, match="mcpServers"):
        setup_mcp.merge_mcp_config(bad_servers, "eeclass-mcp", {"command": "uv"})


def test_merge_codex_toml_config_creates_updates_and_preserves_other_tables(
    tmp_path: Path,
) -> None:
    config_path = tmp_path / ".codex" / "config.toml"
    entry = setup_mcp.build_server_entry(tmp_path, uv_bin="/opt/homebrew/bin/uv")

    # dry-run should not write file
    preview = setup_mcp.merge_codex_toml_config(config_path, "eeclass-mcp", entry, dry_run=True)
    assert not config_path.exists()
    assert tomllib.loads(preview)["mcp_servers"]["eeclass-mcp"] == entry

    # Existing config with comments, top-level settings, an old eeclass-mcp section, and another MCP
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(
        "# Codex config\n"
        'model = "gpt-5"\n\n'
        "[mcp_servers.eeclass-mcp]\n"
        'command = "old-cmd"\n'
        'args = ["old"]\n\n'
        "[mcp_servers.other]\n"
        'command = "npx"\n'
        'args = ["-y", "other-mcp"]\n',
        encoding="utf-8",
    )

    setup_mcp.merge_codex_toml_config(config_path, "eeclass-mcp", entry)
    on_disk_text = config_path.read_text(encoding="utf-8")
    parsed = tomllib.loads(on_disk_text)
    assert "# Codex config" in on_disk_text
    assert parsed["model"] == "gpt-5"
    assert parsed["mcp_servers"]["other"] == {"command": "npx", "args": ["-y", "other-mcp"]}
    assert parsed["mcp_servers"]["eeclass-mcp"] == entry


def test_merge_codex_toml_config_rejects_invalid_toml(tmp_path: Path) -> None:
    bad_toml = tmp_path / "config.toml"
    bad_toml.write_text("[mcp_servers.broken\ncommand = ", encoding="utf-8")
    with pytest.raises(tomllib.TOMLDecodeError):
        setup_mcp.merge_codex_toml_config(
            bad_toml, "eeclass-mcp", {"command": "uv", "args": ["run", "eeclass-mcp"]}
        )


def test_install_target_vscode_uses_servers_and_stdio_type(tmp_path: Path) -> None:
    targets = {t.key: t for t in setup_mcp.detect_client_targets(home=tmp_path)}
    vscode = targets["vscode"]

    setup_mcp.install_target(vscode, tmp_path, uv_bin="/opt/homebrew/bin/uv")
    data = json.loads(vscode.config_path.read_text(encoding="utf-8"))
    assert data["servers"]["eeclass-mcp"] == {
        "type": "stdio",
        "command": "/opt/homebrew/bin/uv",
        "args": ["--directory", str(tmp_path.resolve()), "run", "eeclass-mcp"],
    }


def test_select_targets_supports_chatgpt_alias_and_all(tmp_path: Path) -> None:
    all_targets = setup_mcp.detect_client_targets(home=tmp_path)

    chatgpt = setup_mcp._select_targets(all_targets, "chatgpt", assume_yes=True)
    assert [t.key for t in chatgpt] == ["codex"]

    everything = setup_mcp._select_targets(all_targets, "all", assume_yes=True)
    assert len(everything) == 8


def test_detect_client_targets_windows_and_linux_paths(tmp_path: Path) -> None:
    roaming = tmp_path / "AppData" / "Roaming"
    win_targets = {
        t.key: t
        for t in setup_mcp.detect_client_targets(home=tmp_path, platform="win32", appdata=roaming)
    }
    assert win_targets["claude"].config_path == roaming / "Claude" / "claude_desktop_config.json"
    assert win_targets["vscode"].config_path == roaming / "Code" / "User" / "mcp.json"
    assert win_targets["codex"].config_path == tmp_path / ".codex" / "config.toml"
    assert win_targets["codex"].detect_paths == (tmp_path / ".codex",)

    linux_targets = {
        t.key: t for t in setup_mcp.detect_client_targets(home=tmp_path, platform="linux")
    }
    assert (
        linux_targets["claude"].config_path
        == tmp_path / ".config" / "Claude" / "claude_desktop_config.json"
    )
    assert (
        linux_targets["vscode"].config_path == tmp_path / ".config" / "Code" / "User" / "mcp.json"
    )

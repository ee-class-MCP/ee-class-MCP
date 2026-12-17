"""One-click MCP client installer for eeclass-mcp.

Configures ``.env`` credentials (if missing or still placeholder) and safely
registers ``eeclass-mcp`` into local AI agent / IDE MCP config files:
  - Antigravity (~/.gemini/config/mcp_config.json)
  - Gemini CLI (~/.gemini/settings.json)
  - ChatGPT Desktop / OpenAI Codex (~/.codex/config.toml)
  - Claude Desktop (~/Library/Application Support/Claude/claude_desktop_config.json)
  - Claude Code CLI (~/.claude.json)
  - Cursor (~/.cursor/mcp.json)
  - Windsurf (~/.codeium/windsurf/mcp_config.json)
  - VS Code / GitHub Copilot (~/Library/Application Support/Code/User/mcp.json)

Usage:
    uv run python scripts/setup_mcp.py
    uv run python scripts/setup_mcp.py --clients chatgpt,antigravity --yes
    uv run python scripts/setup_mcp.py --clients all --yes
    uv run python scripts/setup_mcp.py --dry-run --skip-env --clients chatgpt,vscode --yes
"""

import argparse
import contextlib
import getpass
import json
import os
import re
import shutil
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

_PLACEHOLDER_USERNAMES = {"", "your_student_id"}
_PLACEHOLDER_PASSWORDS = {"", "your_password"}
_SERVER_NAME = "eeclass-mcp"
_CLIENT_ALIASES = {"chatgpt": "codex"}


@dataclass(frozen=True)
class ClientTarget:
    """Supported MCP client configuration target."""

    key: str
    label: str
    config_path: Path
    detect_paths: tuple[Path, ...]
    config_format: Literal["json", "toml"] = "json"
    servers_key: str = "mcpServers"
    include_type_stdio: bool = False

    def is_detected(self) -> bool:
        return self.config_path.exists() or any(path.exists() for path in self.detect_paths)


def detect_client_targets(
    home: Path | None = None,
    *,
    platform: str | None = None,
    appdata: Path | None = None,
) -> list[ClientTarget]:
    """Return supported MCP client targets rooted under ``home``."""
    base = home or Path.home()
    plat = platform or sys.platform
    if plat == "win32":
        roaming = appdata or (
            Path(os.environ["APPDATA"])
            if os.environ.get("APPDATA")
            else base / "AppData" / "Roaming"
        )
        claude_dir = roaming / "Claude"
        vscode_dir = roaming / "Code" / "User"
    elif plat == "darwin":
        claude_dir = base / "Library" / "Application Support" / "Claude"
        vscode_dir = base / "Library" / "Application Support" / "Code" / "User"
    else:
        claude_dir = base / ".config" / "Claude"
        vscode_dir = base / ".config" / "Code" / "User"

    codex_detect: tuple[Path, ...] = (base / ".codex",)
    if home is None and plat == "darwin":
        codex_detect = (base / ".codex", Path("/Applications/ChatGPT.app"))

    return [
        ClientTarget(
            key="antigravity",
            label="Antigravity",
            config_path=base / ".gemini" / "config" / "mcp_config.json",
            detect_paths=(base / ".gemini" / "config", base / ".gemini" / "antigravity-cli"),
        ),
        ClientTarget(
            key="gemini",
            label="Gemini CLI",
            config_path=base / ".gemini" / "settings.json",
            detect_paths=(base / ".gemini" / "settings.json",),
        ),
        ClientTarget(
            key="codex",
            label="ChatGPT Desktop / OpenAI Codex",
            config_path=base / ".codex" / "config.toml",
            detect_paths=codex_detect,
            config_format="toml",
        ),
        ClientTarget(
            key="claude",
            label="Claude Desktop",
            config_path=claude_dir / "claude_desktop_config.json",
            detect_paths=(claude_dir,),
        ),
        ClientTarget(
            key="claude-code",
            label="Claude Code (CLI)",
            config_path=base / ".claude.json",
            detect_paths=(base / ".claude.json", base / ".claude"),
        ),
        ClientTarget(
            key="cursor",
            label="Cursor",
            config_path=base / ".cursor" / "mcp.json",
            detect_paths=(base / ".cursor",),
        ),
        ClientTarget(
            key="windsurf",
            label="Windsurf",
            config_path=base / ".codeium" / "windsurf" / "mcp_config.json",
            detect_paths=(base / ".codeium" / "windsurf",),
        ),
        ClientTarget(
            key="vscode",
            label="VS Code (GitHub Copilot)",
            config_path=vscode_dir / "mcp.json",
            detect_paths=(vscode_dir,),
            servers_key="servers",
            include_type_stdio=True,
        ),
    ]


def build_server_entry(
    repo_root: Path,
    uv_bin: str | None = None,
    *,
    include_type_stdio: bool = False,
) -> dict[str, object]:
    """Build the stdio MCP server entry for JSON or TOML configs."""
    resolved_uv = uv_bin or shutil.which("uv") or "uv"
    entry: dict[str, object] = {}
    if include_type_stdio:
        entry["type"] = "stdio"
    entry["command"] = resolved_uv
    entry["args"] = ["--directory", str(repo_root.resolve()), "run", "eeclass-mcp"]
    return entry


def read_env_values(env_path: Path) -> dict[str, str]:
    """Parse ``KEY=VALUE`` pairs from a ``.env`` file."""
    if not env_path.is_file():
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


def env_needs_credentials(env_path: Path) -> bool:
    """Return True when ``.env`` is missing or still uses placeholder credentials."""
    values = read_env_values(env_path)
    username = values.get("EECLASS_USERNAME", "").strip()
    password = values.get("EECLASS_PASSWORD", "")
    return username in _PLACEHOLDER_USERNAMES or password in _PLACEHOLDER_PASSWORDS


def update_env_credentials(
    env_path: Path,
    username: str,
    password: str,
    example_path: Path | None = None,
) -> None:
    """Create or update ``.env`` credentials while keeping unrelated entries intact."""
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


def merge_mcp_config(
    config_path: Path,
    server_name: str,
    entry: dict[str, object],
    *,
    servers_key: str = "mcpServers",
    dry_run: bool = False,
) -> dict[str, object]:
    """Insert or update ``server_name`` inside a JSON MCP config, preserving other servers."""
    if config_path.is_file():
        raw = config_path.read_text(encoding="utf-8")
        data = json.loads(raw) if raw.strip() else {}
        if not isinstance(data, dict):
            raise ValueError(f"{config_path} root must be a JSON object")
    else:
        data = {}

    servers = data.get(servers_key)
    if servers is None:
        servers = {}
        data[servers_key] = servers
    elif not isinstance(servers, dict):
        raise ValueError(f"{config_path} '{servers_key}' field must be a JSON object")

    servers[server_name] = entry

    if not dry_run:
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    return data


def _is_toml_server_header(line: str, server_name: str) -> bool:
    escaped = re.escape(server_name)
    pattern = rf'^\[mcp_servers\.(?:{escaped}|"{escaped}")(?:\.[^]]+)?\]\s*(?:#.*)?$'
    return bool(re.match(pattern, line.strip()))


def _is_toml_any_header(line: str) -> bool:
    stripped = line.strip()
    return stripped.startswith("[") and not stripped.startswith("[[")


def merge_codex_toml_config(
    config_path: Path,
    server_name: str,
    entry: dict[str, object],
    *,
    dry_run: bool = False,
) -> str:
    """Insert or update ``[mcp_servers.<server_name>]`` in Codex/ChatGPT ``config.toml``."""
    raw = ""
    if config_path.is_file():
        raw = config_path.read_text(encoding="utf-8")
        if raw.strip():
            tomllib.loads(raw)

    header = f"[mcp_servers.{server_name}]"
    section_lines = [
        header,
        f"command = {json.dumps(entry['command'], ensure_ascii=False)}",
        f"args = {json.dumps(entry['args'], ensure_ascii=False)}",
    ]

    lines = raw.splitlines()
    out_lines: list[str] = []
    replaced = False
    i = 0
    while i < len(lines):
        if _is_toml_server_header(lines[i], server_name):
            if not replaced:
                out_lines.extend(section_lines)
                replaced = True
            i += 1
            while i < len(lines) and (
                _is_toml_server_header(lines[i], server_name) or not _is_toml_any_header(lines[i])
            ):
                i += 1
            if i < len(lines) and out_lines and out_lines[-1] != "":
                out_lines.append("")
            continue
        out_lines.append(lines[i])
        i += 1

    if not replaced:
        if out_lines and out_lines[-1] != "":
            out_lines.append("")
        out_lines.extend(section_lines)

    merged = "\n".join(out_lines).rstrip() + "\n"
    tomllib.loads(merged)

    if not dry_run:
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(merged, encoding="utf-8")
    return merged


def install_target(
    target: ClientTarget,
    repo_root: Path,
    *,
    uv_bin: str | None = None,
    dry_run: bool = False,
) -> str:
    """Write or preview MCP configuration for ``target`` and return formatted preview text."""
    entry = build_server_entry(
        repo_root,
        uv_bin=uv_bin,
        include_type_stdio=target.include_type_stdio,
    )
    if target.config_format == "toml":
        return merge_codex_toml_config(target.config_path, _SERVER_NAME, entry, dry_run=dry_run)
    merged = merge_mcp_config(
        target.config_path,
        _SERVER_NAME,
        entry,
        servers_key=target.servers_key,
        dry_run=dry_run,
    )
    return json.dumps(merged, indent=2, ensure_ascii=False)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Install and register eeclass-mcp into local AI agent MCP config files."
    )
    parser.add_argument(
        "--clients",
        help=(
            "Comma-separated targets (antigravity, gemini, codex/chatgpt, claude, "
            "claude-code, cursor, windsurf, vscode, or 'all')."
        ),
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Accept detected defaults without prompting for client selection.",
    )
    parser.add_argument(
        "--skip-env",
        action="store_true",
        help="Skip checking or prompting for .env credentials.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview changes without writing .env or MCP config files.",
    )
    return parser.parse_args()


def _ensure_env(repo_root: Path, *, skip_env: bool, dry_run: bool) -> None:
    if skip_env:
        return
    env_path = repo_root / ".env"
    example_path = repo_root / ".env.example"
    if not env_needs_credentials(env_path):
        print("1. 登入設定：已偵測到 .env 帳密。")
        return

    print("1. 登入設定：尚未設定 ee-class 帳密（.env 缺失或仍為範例值）。")
    if dry_run:
        print("   [--dry-run] 略過寫入 .env。")
        return

    try:
        username = input("   請輸入學號（EECLASS_USERNAME，留空略過稍後自行編輯 .env）：").strip()
    except EOFError:
        username = ""
    if not username:
        if not env_path.is_file() and example_path.is_file():
            shutil.copyfile(example_path, env_path)
            print("   已先從 .env.example 建立 .env，請記得稍後填入帳密。")
        else:
            print("   已略過，請記得稍後編輯 .env 填入帳密。")
        return

    try:
        password = getpass.getpass("   請輸入 ee-class 密碼（EECLASS_PASSWORD，輸入時不顯示）：")
    except EOFError:
        print("   密碼為空，已略過寫入 .env。")
        return
    if not password:
        print("   密碼為空，已略過寫入 .env。")
        return

    update_env_credentials(env_path, username, password, example_path=example_path)
    print("   已寫入 .env（權限 600）。")


def _select_targets(
    all_targets: list[ClientTarget],
    clients_arg: str | None,
    *,
    assume_yes: bool,
) -> list[ClientTarget]:
    by_key = {t.key: t for t in all_targets}
    if clients_arg:
        selected: list[ClientTarget] = []
        for raw in clients_arg.split(","):
            client_name = raw.strip().lower()
            if not client_name:
                continue
            if client_name == "all":
                return list(all_targets)
            key = _CLIENT_ALIASES.get(client_name, client_name)
            if key not in by_key:
                supported = ", ".join([*by_key, *_CLIENT_ALIASES, "all"])
                raise SystemExit(f"不支援的 client：{client_name}（可選：{supported}）")
            if by_key[key] not in selected:
                selected.append(by_key[key])
        return selected

    detected = [t for t in all_targets if t.is_detected()]
    if assume_yes:
        return detected or [by_key["antigravity"]]

    print("\n2. 選擇要自動寫入 MCP 設定的 AI Agent：")
    for idx, target in enumerate(all_targets, start=1):
        status = "已偵測" if target in detected else "未偵測"
        print(f"   [{idx}] {target.label}（{status}）-> {target.config_path}")

    default_hint = ", ".join(t.label for t in detected) if detected else "Antigravity"
    try:
        raw = input(
            f"   輸入編號（多選用逗號分隔，輸入 all 全選，Enter 套用 [{default_hint}]，q 取消）："
        ).strip()
    except EOFError:
        raw = ""

    if raw.lower() == "q":
        return []
    if raw.lower() == "all":
        return list(all_targets)
    if not raw:
        return detected or [by_key["antigravity"]]

    chosen: list[ClientTarget] = []
    for part in raw.split(","):
        token = part.strip()
        if not token.isdigit() or not (1 <= int(token) <= len(all_targets)):
            raise SystemExit(f"無效編號：{token}")
        target = all_targets[int(token) - 1]
        if target not in chosen:
            chosen.append(target)
    return chosen


def main() -> int:
    args = _parse_args()
    repo_root = Path(__file__).resolve().parent.parent

    _ensure_env(repo_root, skip_env=args.skip_env, dry_run=args.dry_run)

    targets = _select_targets(detect_client_targets(), args.clients, assume_yes=args.yes)
    if not targets:
        print("未選擇任何 AI Agent，已結束。")
        return 0

    print("\n3. 註冊 MCP Server（eeclass-mcp）：")
    for target in targets:
        try:
            preview = install_target(target, repo_root, dry_run=args.dry_run)
        except (OSError, ValueError, json.JSONDecodeError, tomllib.TOMLDecodeError) as exc:
            print(f"   [失敗] {target.label}（{target.config_path}）：{exc}")
            return 1
        prefix = "[--dry-run 預覽]" if args.dry_run else "[完成]"
        print(f"   {prefix} {target.label} -> {target.config_path}")
        if args.dry_run:
            print(preview)

    print("\n設定完成！請重啟對應的 AI Agent，即可直接用自然語言下指令，例如：")
    print("  「幫我用 eeclass-mcp 查這學期還沒交的作業，抓題目與附件下來寫完，先存成草稿給我看。」")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

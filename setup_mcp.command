#!/usr/bin/env bash
set -euo pipefail

# Resolve project root even when double-clicked from Finder
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

# Finder launches .command scripts with a minimal PATH that omits Homebrew and user bins
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"

echo "========================================"
echo "  ee-class MCP 一鍵安裝與 AI Agent 接線"
echo "========================================"
echo

if ! command -v uv >/dev/null 2>&1; then
  echo "找不到 uv，請先安裝 uv：https://docs.astral.sh/uv/"
  if [[ -t 0 ]]; then
    read -r -p "按 Enter 關閉視窗..."
  fi
  exit 1
fi

echo "[步驟 1/3] 同步 Python 套件（uv sync）..."
uv sync

echo
echo "[步驟 2/3] 確認 Playwright Chromium 已安裝..."
uv run playwright install chromium

echo
echo "[步驟 3/3] 設定 .env 與註冊外部 AI Agent MCP..."
EXIT_CODE=0
uv run python scripts/setup_mcp.py "$@" || EXIT_CODE=$?

echo
if [[ -t 0 ]]; then
  read -r -p "安裝流程結束（代碼 ${EXIT_CODE}），按 Enter 關閉視窗..."
fi
exit "$EXIT_CODE"

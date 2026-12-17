#!/usr/bin/env bash
set -euo pipefail

# Resolve project root even when double-clicked from Finder
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

# Finder launches .command scripts with a minimal PATH that omits Homebrew and user bins
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"

echo "========================================"
echo "  ee-class MCP 作業查詢／繳交／收回工具"
echo "========================================"
echo

if ! command -v uv >/dev/null 2>&1; then
  echo "找不到 uv，請先安裝 uv：https://docs.astral.sh/uv/"
  read -r -p "按 Enter 關閉視窗..."
  exit 1
fi

if [[ ! -f ".env" ]]; then
  echo "找不到 .env 設定檔。請先複製 .env.example 為 .env 並填入帳號密碼："
  echo "  cp .env.example .env"
  read -r -p "按 Enter 關閉視窗..."
  exit 1
fi

EXIT_CODE=0
uv run python scripts/run_submission_flow.py "$@" || EXIT_CODE=$?

echo
if [[ -t 0 ]]; then
  read -r -p "執行結束（代碼 ${EXIT_CODE}），按 Enter 關閉視窗..."
fi
exit "$EXIT_CODE"

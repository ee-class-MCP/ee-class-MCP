#!/usr/bin/env bash
set -euo pipefail

# Resolve project root even when double-clicked from Finder
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

# Finder launches .command scripts with a minimal PATH that omits Homebrew and user bins
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"

echo "========================================"
echo "  ee-class MCP AI 一鍵寫作業並繳交 Pipeline"
echo "========================================"
echo

if ! command -v uv >/dev/null 2>&1; then
  echo "找不到 uv，請先安裝 uv：https://docs.astral.sh/uv/"
  if [[ -t 0 ]]; then
    read -r -p "按 Enter 關閉視窗..."
  fi
  exit 1
fi

echo "[環境準備] 同步 Python 套件（uv sync）..."
uv sync --quiet || uv sync

if [[ ! -f ".venv/.playwright_ready" ]]; then
  echo "[環境準備] 首次執行，安裝 Playwright Chromium..."
  uv run playwright install chromium
  mkdir -p .venv
  touch .venv/.playwright_ready
fi

EXIT_CODE=0
uv run python scripts/auto_homework_pipeline.py "$@" || EXIT_CODE=$?

echo
if [[ -t 0 ]]; then
  read -r -p "Pipeline 執行結束（代碼 ${EXIT_CODE}），按 Enter 關閉視窗..."
fi
exit "$EXIT_CODE"

@echo off
setlocal enabledelayedexpansion
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

cd /d "%~dp0"
set "PATH=%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin;%LOCALAPPDATA%\Microsoft\WinGet\Links;%PATH%"

echo ========================================
echo   ee-class MCP 一鍵安裝與 AI Agent 接線
echo ========================================
echo.

where uv >nul 2>&1
if errorlevel 1 goto :missing_uv

echo [步驟 1/3] 同步 Python 套件（uv sync）...
uv sync
if errorlevel 1 goto :sync_fail

echo.
echo [步驟 2/3] 確認 Playwright Chromium 已安裝...
uv run playwright install chromium
if errorlevel 1 goto :playwright_fail

echo.
echo [步驟 3/3] 設定 .env 與註冊外部 AI Agent MCP...
set "EXIT_CODE=0"
uv run python scripts\setup_mcp.py %* || set "EXIT_CODE=!errorlevel!"
echo.
pause
exit /b !EXIT_CODE!

:missing_uv
echo 找不到 uv，請先在 PowerShell 安裝 uv：
echo   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
echo.
pause
exit /b 1

:sync_fail
echo.
echo uv sync 失敗，請確認 Python 3.14+ 與網路連線。
pause
exit /b 1

:playwright_fail
echo.
echo Playwright Chromium 安裝失敗。
pause
exit /b 1

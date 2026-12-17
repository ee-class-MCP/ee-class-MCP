@echo off
setlocal enabledelayedexpansion
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

cd /d "%~dp0"
set "PATH=%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin;%LOCALAPPDATA%\Microsoft\WinGet\Links;%PATH%"

echo ========================================
echo   ee-class MCP AI 一鍵寫作業並繳交 Pipeline
echo ========================================
echo.

where uv >nul 2>&1
if errorlevel 1 (
    echo 找不到 uv，請先在 PowerShell 安裝 uv：
    echo   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 ^| iex"
    echo.
    pause
    exit /b 1
)

if not exist ".env" (
    echo 找不到 .env 設定檔。請先雙擊 setup_mcp.bat（或複製 .env.example 為 .env）。
    echo.
    pause
    exit /b 1
)

set "EXIT_CODE=0"
uv run python scripts\auto_homework_pipeline.py %* || set "EXIT_CODE=!errorlevel!"

echo.
pause
exit /b !EXIT_CODE!

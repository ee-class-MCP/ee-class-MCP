# ee-class MCP 啟動與安裝腳本說明

本資料夾提供兩組雙擊即可執行的工具（**macOS** 與 **Windows** 皆可使用）：

| 用途 | macOS 雙擊執行 | Windows 雙擊執行 | 說明 |
| --- | --- | --- | --- |
| **一鍵接上外部 AI Agent**（免 API Key） | `../setup_mcp.command` | `..\setup_mcp.bat` | 自動安裝套件與 Chromium、設定 `.env` 帳密，並將 `eeclass-mcp` 寫入 AI Agent 的 MCP 設定檔 |
| **AI 一鍵寫作業並繳交 Pipeline** | `../auto_homework.command` | `..\auto_homework.bat` | 雙擊直接跑：登入 → 抓作業與附件 → 呼叫 Gemini/OpenAI 生成答案 → 確認後正式繳交 → 登出 |
| **本機直接操作作業流程** | `../start.command` | `..\start.bat` | 不經 AI，直接登入 → 列出作業 → 選本機檔案／輸入內容 → 存草稿／繳交／收回 → 登出 |

---

## 前置需求（只需安裝一次）

- **[uv](https://docs.astral.sh/uv/)**（會自動管理 Python `>=3.14` 與所有相依套件）
  - **macOS**：`brew install uv`（或 `curl -LsSf https://astral.sh/uv/install.sh | sh`）
  - **Windows（PowerShell）**：
    ```powershell
    powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
    ```

---

## 方式一：一鍵安裝並接線外部 AI Agent（`setup_mcp`）

雙擊專案根目錄的 **`setup_mcp.command`**（macOS）或 **`setup_mcp.bat`**（Windows），腳本會自動完成：

1. 執行 `uv sync` 與 `uv run playwright install chromium`。
2. 若尚未設定 `.env` 帳密，引導輸入學號與密碼（寫入 `.env`，不納入 Git 版控）。
3. 偵測本機已安裝的 AI Agent／IDE，安全合併寫入 `eeclass-mcp` 設定（保留你原本的其他 MCP servers，不會覆蓋）。

### 支援的 AI Agent / IDE 與設定檔路徑

| AI Agent / IDE | macOS 設定檔位置 | Windows 設定檔位置 |
| --- | --- | --- |
| **Antigravity** | `~/.gemini/config/mcp_config.json` | `%USERPROFILE%\.gemini\config\mcp_config.json` |
| **Gemini CLI** | `~/.gemini/settings.json` | `%USERPROFILE%\.gemini\settings.json` |
| **ChatGPT Desktop / OpenAI Codex** | `~/.codex/config.toml` | `%USERPROFILE%\.codex\config.toml` |
| **Claude Desktop** | `~/Library/Application Support/Claude/claude_desktop_config.json` | `%APPDATA%\Claude\claude_desktop_config.json` |
| **Claude Code (CLI)** | `~/.claude.json` | `%USERPROFILE%\.claude.json` |
| **Cursor** | `~/.cursor/mcp.json` | `%USERPROFILE%\.cursor\mcp.json` |
| **Windsurf** | `~/.codeium/windsurf/mcp_config.json` | `%USERPROFILE%\.codeium\windsurf\mcp_config.json` |
| **VS Code (GitHub Copilot)** | `~/Library/Application Support/Code/User/mcp.json` | `%APPDATA%\Code\User\mcp.json` |

### 進階 CLI 參數（`scripts/setup_mcp.py`）

```bash
# 只預覽會寫入哪些設定，不實際改動檔案
uv run python scripts/setup_mcp.py --dry-run --skip-env --clients all --yes

# 直接指定要寫入的客戶端（支援 chatgpt 別名對應到 codex）
uv run python scripts/setup_mcp.py --clients antigravity,chatgpt,claude --yes
```

設定完成後**重啟對應的 AI Agent**，即可直接用自然語言請模型跑一條龍流程，例如：

> 「幫我用 eeclass-mcp 查這學期還沒交的作業，抓題目說明和附件下來讀完，寫好後先存成草稿給我看。」

專案也內建 Agent Pipeline Skill（`.agents/skills/eeclass-homework-pipeline/SKILL.md`），支援的 AI Agent 會依序執行「確認登入 → 查作業 → `get_assignment_detail` → `download_attachment` → 作答驗證 → 預覽確認 → `submit_assignment` / `save_assignment_draft`」標準流程。

---

## 方式二：AI 一鍵寫作業並繳交 Pipeline（`auto_homework` / `auto_homework_pipeline.py`）

雙擊 **`auto_homework.command`**（macOS）或 **`auto_homework.bat`**（Windows）即可一鍵跑完完整流程：

1. **環境檢查與自動準備**：自動執行 `uv sync`、首次自動安裝 Playwright Chromium，並顯示 `[0/6]` 環境檢查（Python、`.env`、Chromium、可用的 AI Agent／API Key、PDF 編譯引擎）。
2. **自動抓題目與附件**：登入 ee-class → 選擇作業 → 讀取作業說明與附件，接著讓你選擇內容來源：
   - **`[1]` 交給 AI 自動生成作業（LaTeX → PDF）**：先列出目前偵測到的 AI Agent（`agy`、`claude`、`codex`、`gemini` 與 Gemini／OpenAI API）讓你挑選要用哪一個，再套用 [prompts/homework_latex_system.txt](prompts/homework_latex_system.txt) 固定格式產出 `.tex` 並自動編譯為 A4 `.pdf`。
   - **`[2]` 上傳自己本機的檔案／自訂標題內文**：直接拖入本機檔案（支援多檔與 Finder／檔案總管拖曳），不需要任何 AI API Key 或 Agent CLI。
3. **終端機直接顯示內容預覽**：不額外彈出視窗打擾，直接把完整易讀內容印在終端機裡。
4. **明確確認才送出（防誤觸登出）**：等待輸入 `y` 正式繳交、`d` 存成草稿、`o` 用系統檢視器打開檔案查看、或 `n` 取消（空白 Enter 不會誤觸取消），最後安全登出。

### 常用參數（`scripts/auto_homework_pipeline.py`）

```bash
# 不經過 AI，直接上傳自己的本機檔案並選擇存草稿或繳交
uv run python scripts/auto_homework_pipeline.py --assignment-id 12345 --source local --file ./report.pdf --title "期末報告"

# 指定本機 Agent CLI（預設不加 --effort）
uv run python scripts/auto_homework_pipeline.py --backend agy --assignment-id 12345

# 套用自訂 LaTeX / 格式系統提示詞
uv run python scripts/auto_homework_pipeline.py --system-prompt ./my_prompt.txt

# 只讓 AI 生成 LaTeX 並編譯 PDF、在終端機顯示預覽，不寫入 ee-class
uv run python scripts/auto_homework_pipeline.py --assignment-id 12345 --dry-run

# 指定額外作答要求，並先存成草稿
uv run python scripts/auto_homework_pipeline.py --assignment-id 12345 --instruction "用英文作答並附詳細推導" --draft-only

# 完全自動化：不詢問確認直接正式繳交 PDF
uv run python scripts/auto_homework_pipeline.py --assignment-id 12345 --auto-submit
```

---

## 方式三：本機直接操作作業流程（`start` / `run_submission_flow.py`）

如果只想不開瀏覽器、不經外部模型，直接在本機完成 **登入 → 查詢作業 → 上傳檔案／寫標題內文 → 存草稿／繳交／收回 → 登出**：

- **macOS**：雙擊 `start.command`（或在終端機 `./start.command`）
- **Windows**：雙擊 `start.bat`（或在終端機 `start.bat`）

### 常用參數（`scripts/run_submission_flow.py`）

```bash
# 只登入並列出本學期全部課程與作業，之後安全登出
uv run python scripts/run_submission_flow.py --list-only

# 直接對指定作業進行「繳交後立即收回」測試，並顯示 Chromium 操作畫面
uv run python scripts/run_submission_flow.py --assignment-id 12345 --action submit_withdraw --test-file --show-browser

# 正式繳交本機檔案與標題／內文
uv run python scripts/run_submission_flow.py --assignment-id 12345 --action submit --file ./report.pdf --title "期末報告" --content "已附上 PDF"

# 印出通用 MCP Client JSON 設定
uv run python scripts/run_submission_flow.py --print-mcp-config
```

互動模式下輸入檔案路徑時，**支援直接把檔案從 Finder（macOS）或檔案總管（Windows）拖進終端機視窗**。

---

## 注意事項

- `.env` 僅存於本機（`.gitignore` 已排除），請勿手動加入 Git。
- 測試流程上傳的暫存測試檔檔名皆以 `eeclass_mcp_test_` 開頭；若使用「繳交後收回」測試，正式交作業前記得把該測試附件移除。
- 在 ee-class 上，一個作業只要曾經「繳交並收回」過一次，頁面上的「刪除草稿」按鈕就會被系統移除（屬於 ee-class 本身行為）。

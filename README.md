# ee-class-MCP

An unofficial [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) server for National Central University's (NCU) **ee-class** Learning Management System (`https://ncueeclass.ncu.edu.tw`).

It enables MCP-compatible AI assistants (such as Claude Desktop, Cursor, or IDE agents) to securely query your enrolled courses, announcements, assignments, teaching materials, and download course attachments on your behalf.

> [!NOTE]
> **Project Status (`v0.1.0` — Active Development)**
> Core architecture, Pydantic v1 models, session management, course/assignment/quiz parsers, and initial MCP tools are implemented. Some components (such as live Playwright login selectors, announcement/material HTML parsers, and additional tools for quizzes, events, and discussions) are still in progress.

---

## Features

- **Server-Side Authentication**: Uses Playwright (headless Chromium) to authenticate and `httpx` (HTTP/2) with `PHPSESSID` session cookies, automatically re-authenticating when a session expires.
- **Credential Safety**: Credentials are stored exclusively in your local `.env` file. MCP tools never accept or ask for your student ID, password, or cookies in chat.
- **Course Queries**: Browse current-semester courses and full course history, with filtering by semester (e.g., `1141` / `114-1`) and course title.
- **Course Content & Attachments**: Query announcements, assignments (with submission statuses and scores), and teaching materials, and stream attachments directly to a local download directory with filename sanitization and deduplication.
- **Clean `stdio` Transport**: Runs over MCP `stdio` with all logs directed to `stderr`.

---

## Available MCP Tools

| Category | Tool | Parameters | Description |
| --- | --- | --- | --- |
| **Auth** | `login` | *(none)* | Log in or re-log in using credentials configured in `.env`. |
| **Auth** | `logout` | *(none)* | Log out and clear the active session. |
| **Auth** | `get_auth_status` | *(none)* | Check whether the server currently holds an authenticated session. |
| **Courses** | `list_current_courses` | `title?: str` | List courses enrolled in the current semester (optional case-insensitive title filter). |
| **Courses** | `list_courses` | `semester?: str`, `title?: str` | List all enrolled/historical courses with optional semester and title filters. |
| **Announcements** | `get_course_announcements` | `course_id: int` | Fetch announcements for a specific course. |
| **Assignments** | `get_course_assignments` | `course_id: int` | Fetch assignments and submission statuses for a specific course. |
| **Assignments** | `get_assignment_detail` | `assignment_id: int` | Fetch assignment description (Markdown), status, and attachment download URLs. |
| **Assignments** | `save_assignment_draft` | `assignment_id: int`, `title?`, `content?`, `file_paths?`, `existing_attachment_policy?` | Save or update an unsubmitted assignment draft. |
| **Assignments** | `submit_assignment` | `assignment_id: int`, `title?`, `content?`, `file_paths?`, `existing_attachment_policy?` | Formally submit an assignment (existing draft or updated fields). |
| **Assignments** | `withdraw_assignment` | `assignment_id: int` | Withdraw a submitted assignment back into editable draft state. |
| **Assignments** | `delete_assignment_draft` | `assignment_id: int` | Delete an unsubmitted assignment draft when deletable. |
| **Materials** | `get_course_materials` | `course_id: int` | List teaching materials and downloadable attachments for a course. |
| **Materials** | `download_attachment` | `download_url: str`, `filename?: str` | Download a course attachment to `EECLASS_DOWNLOAD_DIR`. |

---

## Prerequisites

- **Python** `>= 3.14`
- **[uv](https://docs.astral.sh/uv/)** package and environment manager
- **Chromium** (installed via Playwright)

---

## Installation & Setup

1. **Clone the repository**

   ```bash
   git clone https://github.com/ee-class-MCP/ee-class-MCP.git
   cd ee-class-MCP
   ```

2. **Install dependencies & Playwright Chromium**

   ```bash
   uv sync
   uv run playwright install chromium
   ```

3. **Configure environment variables**

   Copy `.env.example` to `.env` and fill in your NCU ee-class credentials:

   ```bash
   cp .env.example .env
   ```

   > [!CAUTION]
   > Never commit your `.env` file or share your credentials, session cookies, or unredacted ee-class HTML pages.

### Environment Variables

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `EECLASS_BASE_URL` | No | `https://ncueeclass.ncu.edu.tw` | Base URL of the NCU ee-class server. |
| `EECLASS_USERNAME` | Yes | `""` | Your NCU student ID / ee-class username. |
| `EECLASS_PASSWORD` | Yes | `""` | Your ee-class password. |
| `EECLASS_DOWNLOAD_DIR` | No | `./downloads` | Local directory where downloaded attachments are saved. |
| `EECLASS_LOG_LEVEL` | No | `INFO` | Logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`), written to `stderr`. |
| `EECLASS_HEADLESS` | No | `true` | Run Playwright Chromium in headless mode (`false` for login debugging). |
| `EECLASS_REQUEST_TIMEOUT` | No | `30.0` | HTTP request timeout in seconds. |

---

## Usage

### One-Click Setup & Launch (macOS / Windows)

- **Register `eeclass-mcp` with your AI Agent automatically** (supports Antigravity, Gemini CLI, ChatGPT Desktop / Codex, Claude Desktop, Claude Code, Cursor, Windsurf, and VS Code):
  - **macOS**: Double-click `setup_mcp.command` (or run `./setup_mcp.command`)
  - **Windows**: Double-click `setup_mcp.bat` (or run `setup_mcp.bat`)
- **Run an interactive headless assignment flow locally** (login → list assignments → save draft / submit / withdraw → logout):
  - **macOS**: Double-click `start.command` (or run `./start.command`)
  - **Windows**: Double-click `start.bat` (or run `start.bat`)

See [scripts/README.md](scripts/README.md) for all supported clients, config paths, and CLI options.

### Run the MCP Server Directly

```bash
uv run eeclass-mcp
```

### Connect to an MCP Client (e.g., Claude Desktop / Cursor)

Add the following entry to your MCP client configuration file, replacing `/path/to/ee-class-MCP` with the absolute path to your cloned repository:

```json
{
  "mcpServers": {
    "eeclass-mcp": {
      "command": "uv",
      "args": [
        "--directory",
        "/path/to/ee-class-MCP",
        "run",
        "eeclass-mcp"
      ]
    }
  }
}
```

---

## Project Structure

```text
src/eeclass_mcp/
├── client/          # Playwright authentication, httpx session client, and HTML route fetchers
├── models/          # Shared Pydantic data models (Course, Assignment, Quiz, Announcement, etc.)
├── parsers/         # Pure HTML/Markdown parsers (BeautifulSoup, lxml, markdownify)
├── tools/           # MCP tool definitions registered on the server
├── app_context.py   # Shared lifespan context passed to MCP tools
├── config.py        # pydantic-settings configuration loader
├── logging_config.py
└── server.py        # MCP server creation and stdio CLI entry point

tests/
├── fixtures/        # Anonymized HTML fixtures for offline parser & route testing
├── models/          # Unit tests for Pydantic models
└── tools/           # Unit tests for MCP tools
```

---

## Development & Testing

Default unit tests run completely offline using `respx` and anonymized HTML fixtures—no live ee-class credentials are required.

```bash
# Lint
uv run ruff check .

# Format check
uv run ruff format --check .

# Run offline unit tests (excludes @pytest.mark.integration by default)
uv run pytest
```

For branch naming, Conventional Commits, AI disclosure requirements, and PR review guidelines, please read [CONTRIBUTING.md](CONTRIBUTING.md).

---

## Security & Privacy

- Credentials are read strictly from `.env` on the local machine; do not paste passwords or cookies into AI chat prompts.
- To switch accounts, update `.env` and restart the MCP server.
- Please report security vulnerabilities privately to the maintainers rather than opening a public issue.

---

## License

This project is licensed under the [GNU General Public License v3.0](LICENSE).

## Disclaimer

This is an unofficial, community-developed project and is not affiliated with or endorsed by National Central University (NCU). Please use it responsibly and in accordance with university policies.

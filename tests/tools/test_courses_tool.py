"""Offline tests for tools/courses.py, using the dashboard fixtures."""

from pathlib import Path

from mcp import Client

from eeclass_mcp.config import Settings
from eeclass_mcp.server import create_server

FIXTURES = Path(__file__).parent.parent / "fixtures"


class FakeClient:
    """Stands in for the real ee-class client: returns the fixture page for each path."""

    def __init__(self) -> None:
        self.pages = {
            "/dashboard": (FIXTURES / "dashboard.html").read_text(encoding="utf-8"),
            "/dashboard/historyCourse": (FIXTURES / "dashboard_historyCourse.html").read_text(
                encoding="utf-8"
            ),
        }
        self.paths: list[str] = []  # every path the tool asked for

    async def get_html(self, path: str) -> str:
        self.paths.append(path)
        return self.pages[path]

    async def close(self) -> None:
        pass


def make_server():
    fake = FakeClient()
    settings = Settings(_env_file=None)  # do not read your local .env
    return create_server(settings, client_factory=lambda _: fake), fake


async def call(tool: str, args: dict) -> tuple[list[dict], list[str]]:
    """Call a tool once; return its courses and the paths it fetched."""
    server, fake = make_server()
    async with Client(server) as client:
        result = await client.call_tool(tool, args)
    assert not result.is_error, result.content
    return result.structured_content["result"], fake.paths


async def test_registered_course_tools():
    """list_history_courses was renamed to list_current_courses."""
    server, _ = make_server()
    names = {tool.name for tool in await server.list_tools()}
    assert {"list_courses", "list_current_courses"} <= names
    assert "list_history_courses" not in names


# --- list_courses：一律讀歷年課程頁 -------------------------------------------------


async def test_list_courses_returns_all_history():
    courses, paths = await call("list_courses", {})
    assert paths == ["/dashboard/historyCourse"]
    assert len(courses) == 48
    assert all(c["semester"] for c in courses)


# --- list_current_courses：讀 /dashboard（本學期）------------------------------------


async def test_list_current_courses():
    courses, paths = await call("list_current_courses", {})
    assert paths == ["/dashboard"]
    assert len(courses) == 9
    assert all(c["semester"] is None for c in courses)  # dashboard has no semester label


async def test_list_current_courses_title_is_case_insensitive():
    courses, _ = await call("list_current_courses", {"title": "COMPILER"})
    assert [c["name"] for c in courses] == ["編譯器 Compiler"]


async def test_list_current_courses_title_with_no_match_returns_empty():
    courses, _ = await call("list_current_courses", {"title": "不存在的課"})
    assert courses == []


# --- 名稱篩選 ----------------------------------------------------------------


async def test_list_courses_title_filter():
    courses, paths = await call("list_courses", {"title": "編譯器"})
    assert paths == ["/dashboard/historyCourse"]
    assert [(c["name"], c["semester"]) for c in courses] == [("編譯器 Compiler", "1151")]


async def test_list_courses_title_is_case_insensitive():
    courses, _ = await call("list_courses", {"title": "COMPILER"})
    assert [c["name"] for c in courses] == ["編譯器 Compiler"]


async def test_title_with_no_match_returns_empty():
    courses, _ = await call("list_courses", {"title": "不存在的課"})
    assert courses == []


# --- 學期篩選（用「包含」比對）---------------------------------------------------


async def test_list_courses_semester_reads_history():
    courses, paths = await call("list_courses", {"semester": "1151"})
    assert paths == ["/dashboard/historyCourse"]
    assert len(courses) == 9
    assert all(c["semester"] == "1151" for c in courses)


async def test_list_courses_semester_uses_contains():
    courses, _ = await call("list_courses", {"semester": "114"})
    assert len(courses) == 17
    assert {c["semester"] for c in courses} == {"1141", "1142"}


async def test_list_courses_semester_and_title():
    courses, _ = await call("list_courses", {"semester": "1151", "title": "compiler"})
    assert [c["name"] for c in courses] == ["編譯器 Compiler"]


async def test_list_courses_semester_accepts_hyphen():
    courses, _ = await call("list_courses", {"semester": "114-1"})
    assert len(courses) == 8
    assert {c["semester"] for c in courses} == {"1141"}


async def test_list_courses_semester_without_digits_is_error():
    server, _ = make_server()
    async with Client(server) as client:
        result = await client.call_tool("list_courses", {"semester": "上學期"})
    assert result.is_error


async def test_list_courses_semester_with_no_match_returns_empty():
    courses, _ = await call("list_courses", {"semester": "1091"})
    assert courses == []

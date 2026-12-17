"""Offline tests for tools/assignments.py using assignment detail fixtures."""

from pathlib import Path

from mcp import Client

from eeclass_mcp.client.protocol import AuthenticationError, SessionExpiredError
from eeclass_mcp.config import Settings
from eeclass_mcp.server import create_server

FIXTURES = Path(__file__).parent.parent / "fixtures"


class FakeClient:
    """Stand-in client returning fixture HTML for known assignment paths."""

    def __init__(self, error: Exception | None = None) -> None:
        self.pages = {
            "/course/homework/71213": (FIXTURES / "course_homework_71213.html").read_text(
                encoding="utf-8"
            ),
            "/course/homework/73959": (FIXTURES / "course_homework_73959.html").read_text(
                encoding="utf-8"
            ),
            "/course/homework/75167": (FIXTURES / "course_homework_75167.html").read_text(
                encoding="utf-8"
            ),
            "/course/homework/99999": (FIXTURES / "dashboard.html").read_text(encoding="utf-8"),
        }
        self.paths: list[str] = []
        self.error = error

    async def get_html(self, path: str) -> str:
        self.paths.append(path)
        if self.error is not None:
            raise self.error
        return self.pages[path]

    async def close(self) -> None:
        pass


def make_server(error: Exception | None = None):
    fake = FakeClient(error=error)
    settings = Settings(_env_file=None)
    return create_server(settings, client_factory=lambda _: fake), fake


async def call_detail(assignment_id: int, error: Exception | None = None):
    server, fake = make_server(error=error)
    async with Client(server) as client:
        result = await client.call_tool("get_assignment_detail", {"assignment_id": assignment_id})
    return result, fake


async def test_get_assignment_detail_registered_with_description() -> None:
    server, _ = make_server()
    tools = {t.name: t for t in await server.list_tools()}
    assert "get_assignment_detail" in tools
    assert tools["get_assignment_detail"].description


async def test_get_assignment_detail_returns_attachments() -> None:
    result, fake = await call_detail(73959)
    assert not result.is_error, result.content
    assert fake.paths == ["/course/homework/73959"]

    data = result.structured_content
    assert data["id"] == "73959"
    assert data["title"]
    assert data["course_id"]
    assert data["status"] == "submitted"
    assert any(
        att["filename"] == "Week 11 作業說明.docx"
        and att["download_url"].endswith("/filedownload/2719305")
        for att in data["attachments"]
    )


async def test_get_assignment_detail_returns_description_and_drafted_status() -> None:
    desc_result, _ = await call_detail(71213)
    assert not desc_result.is_error, desc_result.content
    desc_data = desc_result.structured_content
    assert desc_data["status"] == "graded"
    assert desc_data["score"] == 10.0
    assert "測試作業說明 1" in desc_data["content"]

    draft_result, _ = await call_detail(75167)
    assert not draft_result.is_error, draft_result.content
    assert draft_result.structured_content["status"] == "drafted"


async def test_get_assignment_detail_rejects_invalid_id_and_non_assignment_page() -> None:
    invalid_result, invalid_fake = await call_detail(-1)
    assert invalid_result.is_error
    assert invalid_fake.paths == []

    bad_page_result, _ = await call_detail(99999)
    assert bad_page_result.is_error


async def test_get_assignment_detail_maps_auth_and_session_errors() -> None:
    auth_res, _ = await call_detail(73959, error=AuthenticationError("not logged in"))
    assert auth_res.is_error
    assert "login" in auth_res.content[0].text.lower()

    sess_res, _ = await call_detail(73959, error=SessionExpiredError("expired"))
    assert sess_res.is_error
    assert "login" in sess_res.content[0].text.lower()

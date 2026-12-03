"""Tests for client.course and the list_courses tool (offline, fake client)."""

from types import SimpleNamespace

import pytest

from eeclass_mcp.app_context import AppContext
from eeclass_mcp.client.course import (
    DASHBOARD_PATH,
    HISTORY_COURSE_PATH,
    fetch_dashboard_html,
    fetch_history_course_html,
)
from eeclass_mcp.client.protocol import EeClassClientError
from eeclass_mcp.config import Settings
from eeclass_mcp.tools.courses import list_courses


class FakeClient:
    """Serves fixture pages by path and records which paths were requested."""

    def __init__(self, pages: dict[str, str]) -> None:
        self.pages = pages
        self.requested: list[str] = []

    async def get_html(self, path: str) -> str:
        self.requested.append(path)
        return self.pages[path]

    async def download_file(self, url_or_path, filename=None):  # pragma: no cover
        raise NotImplementedError

    async def close(self) -> None:  # pragma: no cover
        pass


@pytest.fixture
def client(load_fixture) -> FakeClient:
    return FakeClient(
        {
            DASHBOARD_PATH: load_fixture("dashboard.html"),
            HISTORY_COURSE_PATH: load_fixture("dashboard_historyCourse.html"),
        }
    )


async def test_fetch_dashboard(client: FakeClient) -> None:
    html = await fetch_dashboard_html(client)
    assert "body-layout-dashboard" in html
    assert client.requested == ["/dashboard"]


async def test_fetch_history(client: FakeClient) -> None:
    html = await fetch_history_course_html(client)
    assert "myCourseHistoryTable" in html
    assert client.requested == ["/dashboard/historyCourse"]


@pytest.mark.parametrize(
    ("fetch", "path", "wrong_page"),
    [
        (fetch_dashboard_html, DASHBOARD_PATH, "dashboard_historyCourse.html"),
        (fetch_dashboard_html, DASHBOARD_PATH, "dashboard_latestEvent.html"),
        (fetch_history_course_html, HISTORY_COURSE_PATH, "dashboard.html"),
    ],
)
async def test_fetch_rejects_other_pages(load_fixture, fetch, path, wrong_page) -> None:
    client = FakeClient({path: load_fixture(wrong_page)})
    with pytest.raises(EeClassClientError, match="does not look like"):
        await fetch(client)


async def test_fetch_rejects_login_page() -> None:
    client = FakeClient({DASHBOARD_PATH: '<form id="login_form"></form>'})
    with pytest.raises(EeClassClientError):
        await fetch_dashboard_html(client)


def _ctx(client: FakeClient) -> SimpleNamespace:
    settings = Settings(_env_file=None, base_url="https://ncueeclass.ncu.edu.tw")
    app = AppContext(settings=settings, client=client)
    return SimpleNamespace(request_context=SimpleNamespace(lifespan_context=app))


async def test_list_courses_current_semester_uses_dashboard(client: FakeClient) -> None:
    courses = await list_courses(_ctx(client))
    assert client.requested == ["/dashboard"]
    assert len(courses) == 9
    assert all(c.semester is None for c in courses)


async def test_list_courses_by_semester_uses_history(client: FakeClient) -> None:
    courses = await list_courses(_ctx(client), semester="1142")
    assert client.requested == ["/dashboard/historyCourse"]
    assert len(courses) == 9
    assert {c.semester for c in courses} == {"1142"}


async def test_list_courses_unknown_semester(client: FakeClient) -> None:
    assert await list_courses(_ctx(client), semester="0991") == []

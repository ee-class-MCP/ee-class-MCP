"""Offline tests for the page fetchers in ``client.routes``."""

from pathlib import Path

import httpx
import pytest
import respx

from eeclass_mcp.client import EeClassClient, EeClassClientError, HttpxEeClassClient, routes
from eeclass_mcp.config import Settings
from eeclass_mcp.models.auth import AuthStatus

BASE_URL = "https://ncueeclass.ncu.edu.tw"
FIXTURES = Path(__file__).parent / "fixtures"
ERROR_PAGE = "<html><body>權限不足</body></html>"


def load_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class FakeClient:
    def __init__(self, html: str) -> None:
        self.html = html
        self.requested: list[str] = []

    async def login(self, username: str, password: str) -> None:
        raise NotImplementedError

    async def logout(self) -> None:
        raise NotImplementedError

    def get_auth_status(self) -> AuthStatus:
        raise NotImplementedError

    async def get_html(self, path: str) -> str:
        self.requested.append(path)
        return self.html

    async def download_file(self, url_or_path, filename=None):
        raise NotImplementedError

    async def save_assignment_draft(
        self,
        assignment_id,
        *,
        title=None,
        content=None,
        file_paths=None,
        existing_attachment_policy=None,
    ):
        raise NotImplementedError

    async def submit_assignment(
        self,
        assignment_id,
        *,
        title=None,
        content=None,
        file_paths=None,
        existing_attachment_policy=None,
    ):
        raise NotImplementedError

    async def withdraw_assignment(self, assignment_id):
        raise NotImplementedError

    async def delete_assignment_draft(self, assignment_id):
        raise NotImplementedError

    async def close(self) -> None:
        return None


class FakeAuth:
    def __init__(self) -> None:
        self.calls = 0

    async def login(
        self, username: str | None = None, password: str | None = None
    ) -> dict[str, str]:
        self.calls += 1
        return {"PHPSESSID": "x"}


def test_fake_client_matches_protocol() -> None:
    assert isinstance(FakeClient(""), EeClassClient)


BAD_IDS = ["", "-1", "abc", "1.5", "１２", "../1", "1/2", " 1", "1\n", 1, 1.5, True, None]


@pytest.mark.parametrize("bad", BAD_IDS)
async def test_fetch_rejects_invalid_ids(bad: object) -> None:
    client = FakeClient("")
    with pytest.raises(ValueError, match="course_id"):
        await routes.fetch_assignment_list_html(client, bad)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="assignment_id"):
        await routes.fetch_assignment_html(client, bad)  # type: ignore[arg-type]
    assert client.requested == []


@respx.mock
@pytest.mark.parametrize(
    ("fixture", "path", "call"),
    [
        (
            "course_homeworkList_40286.html",
            "/course/homeworkList/40286",
            lambda c: routes.fetch_assignment_list_html(c, "40286"),
        ),
        (
            "course_homeworkList_42511.html",
            "/course/homeworkList/42511",
            lambda c: routes.fetch_assignment_list_html(c, "42511"),
        ),
        (
            "course_homework_72152.html",
            "/course/homework/72152",
            lambda c: routes.fetch_assignment_html(c, "72152"),
        ),
        (
            "course_homework_75575.html",
            "/course/homework/75575",
            lambda c: routes.fetch_assignment_html(c, "75575"),
        ),
        (
            "dashboard_latestEvent.html",
            "/dashboard/latestEvent",
            lambda c: routes.fetch_latest_event_list_html(c),
        ),
        (
            "dashboard_latestEvent_empty.html",
            "/dashboard/latestEvent",
            lambda c: routes.fetch_latest_event_list_html(c),
        ),
    ],
)
async def test_fetch_requests_expected_path(fixture: str, path: str, call) -> None:
    html = load_fixture(fixture)
    route = respx.get(f"{BASE_URL}{path}").mock(return_value=httpx.Response(200, text=html))
    client, http = make_client(FakeAuth())
    try:
        assert await call(client) == html
    finally:
        await client.close()
        await http.aclose()
    assert route.call_count == 1
    assert route.calls.last.request.url.path == path


async def test_unexpected_page_raises() -> None:
    client = FakeClient(ERROR_PAGE)
    with pytest.raises(EeClassClientError):
        await routes.fetch_assignment_list_html(client, "1")
    with pytest.raises(EeClassClientError):
        await routes.fetch_assignment_html(client, "1")
    with pytest.raises(EeClassClientError):
        await routes.fetch_latest_event_list_html(client)


@pytest.mark.parametrize(
    "fixture",
    [
        "course_homeworkList_40286.html",
        "course_bulletin_40286.html",
        "course_material_40286.html",
        "dashboard_latestBulletin.html",
    ],
)
async def test_latest_event_rejects_other_table_pages(fixture: str) -> None:
    # These pages also contain a <table>, so only the recentEventTable id identifies the page.
    client = FakeClient(load_fixture(fixture))
    with pytest.raises(EeClassClientError):
        await routes.fetch_latest_event_list_html(client)


def make_client(auth: FakeAuth) -> tuple[HttpxEeClassClient, httpx.AsyncClient]:
    settings = Settings(_env_file=None, username="u", password="p", base_url=BASE_URL)
    http = httpx.AsyncClient(base_url=BASE_URL, follow_redirects=True)
    return HttpxEeClassClient(settings, auth, http_client=http), http


@respx.mock
async def test_fetch_with_real_client_sends_session_cookie() -> None:
    html = load_fixture("course_homework_72152.html")
    route = respx.get(f"{BASE_URL}/course/homework/72152").mock(
        return_value=httpx.Response(200, text=html)
    )
    auth = FakeAuth()
    client, http = make_client(auth)
    try:
        assert await routes.fetch_assignment_html(client, "72152") == html
    finally:
        await client.close()
        await http.aclose()

    assert "PHPSESSID=x" in route.calls.last.request.headers["cookie"]
    assert auth.calls == 1


@respx.mock
async def test_fetch_relogins_once_on_session_expiry() -> None:
    html = load_fixture("course_homework_72152.html")
    respx.get(f"{BASE_URL}/course/homework/72152").mock(
        side_effect=[
            httpx.Response(302, headers={"location": "/index/login"}),
            httpx.Response(200, text=html),
        ]
    )
    respx.get(f"{BASE_URL}/index/login").mock(
        return_value=httpx.Response(200, text="<html>login</html>")
    )
    auth = FakeAuth()
    client, http = make_client(auth)
    try:
        assert await routes.fetch_assignment_html(client, "72152") == html
    finally:
        await client.close()
        await http.aclose()

    assert auth.calls == 2

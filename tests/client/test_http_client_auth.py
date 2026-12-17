"""Offline tests for the authentication state held by HttpxEeClassClient."""

import asyncio
import logging

import httpx
import pytest
import respx

from eeclass_mcp.client.http_client import HttpxEeClassClient
from eeclass_mcp.client.protocol import (
    AuthenticationError,
    EeClassClient,
    EeClassClientError,
)
from eeclass_mcp.config import Settings
from eeclass_mcp.models.auth import AuthStatus

BASE_URL = "https://eeclass.example"
ENV = ("env-user", "env-S3cret!")
RUNTIME = ("runtime-user", "runtime-S3cret!")
LOGGED_OUT = AuthStatus(authenticated=False, username=None, credential_source="none")


class FakeAuthProvider:
    """Hands out session-1, session-2, ... and records the credentials it was given."""

    def __init__(self) -> None:
        self.calls: list[tuple[str | None, str | None]] = []
        self.error: Exception | None = None
        # When set, login signals this event and then never finishes.
        self.hang: asyncio.Event | None = None

    async def login(self, username: str | None = None, password: str | None = None):
        self.calls.append((username, password))
        await asyncio.sleep(0)
        if self.hang:
            self.hang.set()
            await asyncio.Future()
        if self.error:
            raise self.error
        return {"PHPSESSID": f"session-{len(self.calls)}"}


@pytest.fixture
def provider() -> FakeAuthProvider:
    return FakeAuthProvider()


@pytest.fixture
async def make_client(provider, tmp_path):
    clients = []

    def _make(username: str = ENV[0], password: str = ENV[1]) -> HttpxEeClassClient:
        settings = Settings(
            _env_file=None,
            base_url=BASE_URL,
            username=username,
            password=password,
            download_dir=tmp_path,
        )
        clients.append(HttpxEeClassClient(settings, provider))
        return clients[-1]

    yield _make
    for client in clients:
        await client.close()


@pytest.fixture
def site():
    """ee-class stand-in: only sessions in ``valid`` see pages, others get the login page."""
    valid: set[str] = set()

    def page(request: httpx.Request) -> httpx.Response:
        cookie = request.headers.get("cookie", "")
        if cookie in {f"PHPSESSID={session}" for session in valid}:
            return httpx.Response(200, text="page")
        return httpx.Response(302, headers={"location": "/index/login"})

    with respx.mock(base_url=BASE_URL, assert_all_called=False) as router:
        router.get("/index/login").respond(200, text="login page")
        router.get("/dashboard").mock(side_effect=page)
        router.valid = valid
        yield router


def test_client_satisfies_protocol(make_client):
    assert isinstance(make_client(), EeClassClient)


# ---------- get_auth_status ----------
def test_status_before_login_reports_available_env_credentials(make_client):
    assert make_client().get_auth_status() == AuthStatus(
        authenticated=False, username=None, credential_source="env"
    )


@pytest.mark.parametrize("creds", [("", ""), ("  ", "pw"), ("user", "")])
def test_status_without_usable_credentials(make_client, creds):
    assert make_client(*creds).get_auth_status() == LOGGED_OUT


# ---------- login ----------
async def test_login_with_runtime_credentials(make_client, provider, site):
    client = make_client()
    await client.login(f"  {RUNTIME[0]} ", RUNTIME[1])

    assert provider.calls == [RUNTIME]
    assert client.get_auth_status() == AuthStatus(
        authenticated=True, username=RUNTIME[0], credential_source="runtime"
    )
    site.valid.add("session-1")
    assert await client.get_html("/dashboard") == "page"


async def test_login_with_env_credentials_reports_env(make_client):
    client = make_client()
    await client.login(*RUNTIME)
    await client.login(*ENV)
    assert client.get_auth_status() == AuthStatus(
        authenticated=True, username=ENV[0], credential_source="env"
    )


@pytest.mark.parametrize("creds", [("", "pw"), ("   ", "pw"), ("user", "")])
async def test_login_rejects_blank_credentials(make_client, provider, creds):
    with pytest.raises(AuthenticationError):
        await make_client().login(*creds)
    assert provider.calls == []


async def test_failed_account_switch_keeps_current_session(make_client, provider, site):
    client = make_client()
    await client.login(*RUNTIME)
    before = client.get_auth_status()

    provider.error = AuthenticationError("rejected")
    with pytest.raises(AuthenticationError):
        await client.login("other", "wrong")

    assert client.get_auth_status() == before
    site.valid.add("session-1")
    assert await client.get_html("/dashboard") == "page"

    # A later expiry must still use the account that worked, not the rejected one.
    provider.error = None
    site.valid.clear()
    site.valid.add("session-3")
    await client.get_html("/dashboard")
    assert provider.calls[-1] == RUNTIME


# ---------- session expiry ----------
@pytest.mark.parametrize("creds", [ENV, RUNTIME])
async def test_expired_session_relogs_in_with_same_account(make_client, provider, site, creds):
    client = make_client()
    await client.login(*creds)
    site.valid.add("session-2")

    assert await client.get_html("/dashboard") == "page"
    assert provider.calls == [creds, creds]


async def test_env_login_happens_on_first_request(make_client, provider, site):
    site.valid.add("session-1")
    client = make_client()
    await client.get_html("/dashboard")
    assert provider.calls == [ENV]
    assert client.get_auth_status() == AuthStatus(
        authenticated=True, username=ENV[0], credential_source="env"
    )


async def test_failed_relogin_marks_session_dead_but_can_recover(make_client, provider, site):
    client = make_client()
    await client.login(*RUNTIME)
    provider.error = EeClassClientError("timeout")
    with pytest.raises(EeClassClientError):
        await client.get_html("/dashboard")
    assert client.get_auth_status() == AuthStatus(
        authenticated=False, username=None, credential_source="runtime"
    )

    provider.error = None
    site.valid.add("session-3")
    assert await client.get_html("/dashboard") == "page"
    assert provider.calls[-1] == RUNTIME


async def test_concurrent_expiry_logs_in_once(make_client, provider, site):
    client = make_client()
    await client.login(*ENV)
    site.valid.add("session-2")

    pages = await asyncio.gather(*(client.get_html("/dashboard") for _ in range(5)))

    assert pages == ["page"] * 5
    assert len(provider.calls) == 2


async def test_late_expired_response_does_not_replace_new_session(make_client, provider, site):
    """An old request's login redirect may set an anonymous PHPSESSID after we re-logged in."""
    client = make_client()
    await client.login(*ENV)
    site.valid.add("session-2")
    slow_started, release = asyncio.Event(), asyncio.Event()

    async def slow(request: httpx.Request) -> httpx.Response:
        if request.headers["cookie"] == "PHPSESSID=session-2":
            return httpx.Response(200, text="slow page")
        slow_started.set()
        await release.wait()
        return httpx.Response(
            302,
            headers={"location": "/index/login", "set-cookie": "PHPSESSID=anonymous; path=/"},
        )

    site.get("/slow").mock(side_effect=slow)
    slow_request = asyncio.create_task(client.get_html("/slow"))
    await slow_started.wait()
    await client.get_html("/dashboard")
    release.set()

    assert await slow_request == "slow page"
    assert len(provider.calls) == 2


async def test_expired_download_relogs_in(make_client, provider, site):
    client = make_client()
    await client.login(*RUNTIME)

    def download(request: httpx.Request) -> httpx.Response:
        if request.headers["cookie"] == "PHPSESSID=session-2":
            return httpx.Response(200, content=b"data")
        return httpx.Response(302, headers={"location": "/index/login"})

    site.get("/file.pdf").mock(side_effect=download)
    result = await client.download_file("/file.pdf")
    assert result.size_bytes == 4
    assert provider.calls == [RUNTIME, RUNTIME]


async def test_expired_download_is_closed_before_relogin(make_client, provider, site):
    class TrackedStream(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            yield b"expired"

        async def aclose(self):
            self.closed = True

    stream = TrackedStream()
    closed_at_login: list[bool] = []
    original_login = provider.login

    async def login(username=None, password=None):
        closed_at_login.append(stream.closed)
        return await original_login(username, password)

    provider.login = login
    site.get("/file.pdf").mock(
        side_effect=[httpx.Response(401, stream=stream), httpx.Response(200, content=b"data")]
    )
    client = make_client()
    await client.download_file("/file.pdf")
    assert closed_at_login == [False, True]


async def test_external_403_does_not_trigger_relogin(make_client, provider):
    client = make_client()
    await client.login(*ENV)
    with respx.mock:
        respx.get("https://other.example/x").respond(403)
        with pytest.raises(EeClassClientError, match="403"):
            await client.get_html("https://other.example/x")
        with pytest.raises(EeClassClientError, match="403"):
            await client.download_file("https://other.example/x")
    assert provider.calls == [ENV]


# ---------- cancellation ----------
async def test_cancelled_relogin_can_recover(make_client, provider, site):
    client = make_client()
    await client.login(*ENV)
    provider.hang = asyncio.Event()
    request = asyncio.create_task(client.get_html("/dashboard"))
    await provider.hang.wait()
    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request
    assert not client.get_auth_status().authenticated

    provider.hang = None
    site.valid.add("session-3")
    assert await client.get_html("/dashboard") == "page"


async def test_cancelled_account_switch_keeps_current_session(make_client, provider, site):
    client = make_client()
    await client.login(*ENV)
    before = client.get_auth_status()
    provider.hang = asyncio.Event()
    switch = asyncio.create_task(client.login(*RUNTIME))
    await provider.hang.wait()
    switch.cancel()
    with pytest.raises(asyncio.CancelledError):
        await switch

    assert client.get_auth_status() == before
    site.valid.add("session-1")
    assert await client.get_html("/dashboard") == "page"


# ---------- rejected credentials ----------
async def test_rejected_credentials_are_not_retried(make_client, provider):
    client = make_client()
    provider.error = AuthenticationError("rejected")
    for _ in range(3):
        with pytest.raises(AuthenticationError):
            await client.get_html("/dashboard")
    with pytest.raises(AuthenticationError):
        await client.login(*ENV)
    assert provider.calls == [ENV]

    provider.error = None
    await client.login(*RUNTIME)
    assert client.get_auth_status().authenticated


async def test_non_auth_failure_can_be_retried(make_client, provider):
    client = make_client()
    provider.error = EeClassClientError("timeout")
    with pytest.raises(EeClassClientError):
        await client.login(*ENV)
    provider.error = None
    await client.login(*ENV)
    assert len(provider.calls) == 2


# ---------- logout ----------
@pytest.mark.parametrize("creds", [ENV, RUNTIME])
async def test_logout_clears_state_and_blocks_silent_login(make_client, provider, site, creds):
    client = make_client()
    await client.login(*creds)
    await client.logout()

    assert client.get_auth_status() == LOGGED_OUT
    assert not client._client.cookies
    assert client._runtime_username is None
    assert client._runtime_password is None
    assert client._session_cookies == {}
    with pytest.raises(AuthenticationError):
        await client.get_html("/dashboard")
    with pytest.raises(AuthenticationError):
        await client.ensure_authenticated(force=True)
    assert provider.calls == [creds]
    assert not site.calls

    await client.login(*ENV)
    assert client.get_auth_status().authenticated


async def test_logout_during_request_prevents_relogin(make_client, provider, site):
    client = make_client()
    await client.login(*ENV)
    started, release = asyncio.Event(), asyncio.Event()

    async def expired(_: httpx.Request) -> httpx.Response:
        started.set()
        await release.wait()
        return httpx.Response(302, headers={"location": "/index/login"})

    site.get("/slow").mock(side_effect=expired)
    request = asyncio.create_task(client.get_html("/slow"))
    await started.wait()
    await client.logout()
    release.set()

    with pytest.raises(AuthenticationError):
        await request
    assert provider.calls == [ENV]


# ---------- secrets ----------
async def test_cookie_is_only_sent_to_ee_class(make_client, site):
    client = make_client()
    await client.login(*ENV)
    with respx.mock:
        external = respx.get("https://other.example/x").respond(200, text="external")
        await client.get_html("https://other.example/x")
    assert "cookie" not in external.calls.last.request.headers


async def test_server_cookie_update_replaces_session_cookie(make_client, site):
    client = make_client()
    await client.login(*ENV)
    route = site.get("/rotate").respond(200, headers={"set-cookie": "PHPSESSID=rotated; path=/"})
    await client.get_html("/rotate")
    await client.get_html("/rotate")
    assert route.calls.last.request.headers["cookie"] == "PHPSESSID=rotated"


async def test_logs_contain_no_secrets(make_client, provider, site, caplog):
    caplog.set_level(logging.DEBUG, logger="eeclass_mcp")
    client = make_client()
    await client.login(*RUNTIME)
    site.valid.add("session-2")
    await client.get_html("/dashboard")
    provider.error = AuthenticationError("rejected")
    with pytest.raises(AuthenticationError) as exc_info:
        await client.login("other", "wrong-S3cret!")
    await client.logout()

    assert caplog.records
    output = caplog.text + str(exc_info.value)
    for secret in (RUNTIME[1], "wrong-S3cret!", "session-1", "session-2"):
        assert secret not in output

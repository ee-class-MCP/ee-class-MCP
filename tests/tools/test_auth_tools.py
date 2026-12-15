"""Unit tests for auth tools (login / logout / get_auth_status) with a mocked EeClassClient."""

import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from eeclass_mcp.app_context import AppContext
from eeclass_mcp.client.protocol import AuthenticationError, EeClassClient
from eeclass_mcp.config import Settings
from eeclass_mcp.models.auth import AuthStatus, LoginResult, LogoutResult
from eeclass_mcp.tools.auth import get_auth_status, login, logout

USERNAME = "112000000"
PASSWORD = "S3cret-P@ssw0rd!"  # 夠特別的字串，方便檢查有沒有外洩
COOKIE = "PHPSESSID=fake0cookie0value0123456789"


def _make_ctx(client, **settings_kwargs):
    # _env_file=None: 不讀本機 .env，帳密由測試自己給
    app = AppContext(settings=Settings(_env_file=None, **settings_kwargs), client=client)
    return SimpleNamespace(request_context=SimpleNamespace(lifespan_context=app))


@pytest.fixture
def mock_client() -> MagicMock:
    return MagicMock(spec=EeClassClient)


@pytest.fixture
def ctx(mock_client):
    return _make_ctx(mock_client, username=USERNAME, password=PASSWORD)


@pytest.fixture
def ctx_no_creds(mock_client):
    return _make_ctx(mock_client)


# ---------- login ----------
async def test_login_success(ctx, mock_client):
    result = await login(ctx)
    mock_client.login.assert_awaited_once_with(USERNAME, PASSWORD)
    assert isinstance(result, LoginResult)
    assert result.success is True
    assert result.username == USERNAME


async def test_login_missing_credentials(ctx_no_creds, mock_client):
    result = await login(ctx_no_creds)
    assert result.success is False
    assert ".env" in result.message
    mock_client.login.assert_not_awaited()


async def test_login_whitespace_username(mock_client):
    # 有密碼但沒帳號
    ctx = _make_ctx(mock_client, username="   ", password=PASSWORD)
    result = await login(ctx)
    assert result.success is False
    assert ".env" in result.message
    mock_client.login.assert_not_awaited()


async def test_login_empty_password(mock_client):
    # 有帳號但密碼是空字串：應視為缺少憑證，不可呼叫底層 login
    ctx = _make_ctx(mock_client, username=USERNAME, password="")
    result = await login(ctx)
    assert result.success is False
    assert ".env" in result.message
    mock_client.login.assert_not_awaited()


async def test_login_failure(ctx, mock_client):
    # 有帳密，但都是錯的
    mock_client.login.side_effect = AuthenticationError("Invalid credentials")

    result = await login(ctx)

    assert isinstance(result, LoginResult)
    assert result.success is False
    assert result.username == USERNAME
    assert "rejected" in result.message.lower()
    assert ".env" in result.message


async def test_login_unexpected_error_raises(ctx, mock_client):
    mock_client.login.side_effect = RuntimeError("network down")
    with pytest.raises(ToolError):
        await login(ctx)


# ---------- logout ----------
async def test_logout_success(ctx, mock_client):
    result = await logout(ctx)

    mock_client.logout.assert_awaited_once()
    assert isinstance(result, LogoutResult)
    assert result.success is True


async def test_logout_unexpected_error_raises(ctx, mock_client):
    mock_client.logout.side_effect = RuntimeError("network down")
    with pytest.raises(ToolError):
        await logout(ctx)


# ---------- get_auth_status ----------
async def test_get_auth_status_logged_in(ctx, mock_client):
    mock_client.get_auth_status.return_value = AuthStatus(
        authenticated=True, username=USERNAME, credential_source="env"
    )

    result = await get_auth_status(ctx)

    mock_client.get_auth_status.assert_called_once()
    assert result.authenticated is True
    assert result.credential_source == "env"
    assert result.username == USERNAME


async def test_get_auth_status_unexpected_error_raises(ctx, mock_client):
    mock_client.get_auth_status.side_effect = RuntimeError("network down")
    with pytest.raises(ToolError):
        await get_auth_status(ctx)


async def test_get_auth_status_logged_out(ctx, mock_client):
    expected = AuthStatus(authenticated=False, username=None, credential_source="none")
    mock_client.get_auth_status.return_value = expected

    result = await get_auth_status(ctx)

    assert result == expected


# ---------- 不洩漏明文密碼 ----------
async def test_login_success_does_not_leak_password(ctx, caplog):
    caplog.set_level(logging.DEBUG)
    result = await login(ctx)
    assert PASSWORD not in result.model_dump_json()
    assert PASSWORD not in caplog.text


async def test_login_failure_does_not_leak_password(ctx, mock_client, caplog):
    caplog.set_level(logging.DEBUG)
    mock_client.login.side_effect = AuthenticationError("Invalid credentials")
    result = await login(ctx)
    assert PASSWORD not in result.model_dump_json()
    assert PASSWORD not in caplog.text


async def test_login_failure_does_not_leak_password_from_exception(ctx, mock_client, caplog):
    # 底層例外訊息本身就夾帶了密碼。
    caplog.set_level(logging.DEBUG)
    mock_client.login.side_effect = AuthenticationError(f"bad password: {PASSWORD}")
    result = await login(ctx)
    assert PASSWORD not in result.model_dump_json()
    assert PASSWORD not in caplog.text


# -------cookie test
@pytest.mark.parametrize(
    ("method", "call_tool"),
    [
        ("login", lambda ctx: login(ctx)),
        ("logout", lambda ctx: logout(ctx)),
        ("get_auth_status", lambda ctx: get_auth_status(ctx)),
    ],
)
async def test_tools_do_not_leak_cookie(ctx, mock_client, caplog, method, call_tool):
    # 底層例外訊息夾帶 cookie 時，回傳值和 log 都不能出現它。
    caplog.set_level(logging.DEBUG)
    getattr(mock_client, method).side_effect = RuntimeError(f"request failed, cookie: {COOKIE}")

    with pytest.raises(ToolError) as exc_info:
        await call_tool(ctx)

    assert COOKIE not in str(exc_info.value)
    assert COOKIE not in caplog.text

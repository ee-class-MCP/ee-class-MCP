"""Tests for server construction: tool registration and server instructions."""

from unittest.mock import MagicMock

import pytest

from eeclass_mcp.client.protocol import EeClassClient
from eeclass_mcp.config import Settings
from eeclass_mcp.server import create_server

AUTH_TOOLS = {"login", "logout", "get_auth_status"}


@pytest.fixture
def server():
    # 不讀本機 .env、不建真的 Playwright/httpx client
    return create_server(
        settings=Settings(_env_file=None),
        client_factory=lambda _: MagicMock(spec=EeClassClient),
    )


# ---------- Registration exposes all three authentication tools ----------
async def test_auth_tools_registered(server):
    tools = await server.list_tools()
    names = {t.name for t in tools}
    assert names >= AUTH_TOOLS


async def test_auth_tools_have_descriptions(server):
    tools = {t.name: t for t in await server.list_tools()}
    for name in AUTH_TOOLS:
        assert tools[name].description, f"{name} has no description"


# ---------- Server instructions describe the auth workflow ----------
def test_instructions_describe_auth_workflow(server):
    text = server.instructions or ""
    for keyword in ["get_auth_status", "login", "logout", ".env"]:
        assert keyword in text, f"instructions missing '{keyword}'"


def test_instructions_forbid_asking_for_credentials(server):
    text = (server.instructions or "").lower()
    assert "never ask the user for" in text
    assert "password" in text

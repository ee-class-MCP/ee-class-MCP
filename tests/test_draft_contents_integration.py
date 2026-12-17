"""Live test for writing title and text into a draft on the real ee-class (spec 010 FR-001).

Deselected by default; the user runs it (Q20):
``uv run --with keyring pytest -s -m integration tests/test_draft_contents_integration.py``
Login is not in the repo: provide ``tests/integration_login.py`` with
``KeyringLoginProvider(base_url)`` implementing ``AuthProvider``; without it the test is skipped.

CON-001: only assignment 75167 (編譯器 Final Project), never submits, withdraws or deletes.
The steps and their guards are in ``tests/live_submission.py``; it ends on a draft with the
original title, blank content and one new test file.
"""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from eeclass_mcp.client.http_client import HttpxEeClassClient
from eeclass_mcp.config import Settings
from live_submission import run_contents_scenario

pytestmark = pytest.mark.integration


@pytest.fixture
async def client(tmp_path: Path) -> AsyncIterator[HttpxEeClassClient]:
    pytest.importorskip("keyring", reason="run with: uv run --with keyring pytest -m integration")
    login = pytest.importorskip(
        "integration_login",
        reason="provide tests/integration_login.py (KeyringLoginProvider), not kept in the repo",
    )
    settings = Settings()
    client = HttpxEeClassClient(settings, login.KeyringLoginProvider(settings.base_url))
    # On failure the error note names the screenshot and trace saved here (no cookies inside).
    client.browser_artifacts_dir = tmp_path / "browser"
    yield client
    await client.close()


async def test_fr001_write_replace_and_clear_draft_of_final_project(
    client: HttpxEeClassClient, tmp_path: Path
) -> None:
    await run_contents_scenario(client, Settings().base_url, tmp_path)

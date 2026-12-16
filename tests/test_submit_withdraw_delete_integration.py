"""Live tests for delete, submit and withdraw on the real ee-class (spec 009 FR-014 / FR-015).

Deselected by default. The user runs them in this order (Q20); FR-014 must come before the
assignment is submitted for the first time, because withdrawing removes the delete button:
``uv run --with keyring pytest -rs -m integration \
tests/test_submit_withdraw_delete_integration.py -k fr014``
``uv run --with keyring pytest -s -m integration \
tests/test_submit_withdraw_delete_integration.py -k fr015``
Login is not in the repo: provide ``tests/integration_login.py`` with
``KeyringLoginProvider(base_url)`` implementing ``AuthProvider``; without it the test is skipped.

CON-008: only assignment 75167 (編譯器 Final Project). The steps and their guards are in
``tests/live_submission.py``; FR-015 leaves a withdrawn draft with one new test file.
"""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from eeclass_mcp.client.http_client import HttpxEeClassClient
from eeclass_mcp.config import Settings
from live_submission import run_delete_scenario, run_submit_scenario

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


async def test_fr014_delete_draft_of_final_project(
    client: HttpxEeClassClient, tmp_path: Path
) -> None:
    await run_delete_scenario(client, Settings().base_url, tmp_path)


async def test_fr015_submit_and_withdraw_final_project_twice(
    client: HttpxEeClassClient, tmp_path: Path
) -> None:
    await run_submit_scenario(client, Settings().base_url, tmp_path)

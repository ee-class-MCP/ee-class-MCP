"""Live tests for delete, submit and withdraw on the real ee-class (spec 009 FR-014 / FR-015).

Deselected by default. Configure ``EECLASS_USERNAME``, ``EECLASS_PASSWORD``, and
``EECLASS_TEST_ASSIGNMENT_ID`` in ``.env`` or the environment, then run in this order (Q20);
FR-014 must come before the assignment is submitted for the first time, because withdrawing
removes the delete button:
``uv run pytest -rs -m integration tests/test_submit_withdraw_delete_integration.py -k fr014``
``uv run pytest -s -m integration tests/test_submit_withdraw_delete_integration.py -k fr015``

CON-008: touches only the configured test assignment. The steps and their guards are in
``tests/live_submission.py``; FR-015 leaves a withdrawn draft with one new test file.
"""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from eeclass_mcp.client.auth import PlaywrightAuthProvider
from eeclass_mcp.client.http_client import HttpxEeClassClient
from eeclass_mcp.config import Settings
from live_submission import (
    require_live_assignment_id,
    run_delete_scenario,
    run_submit_scenario,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def assignment_id() -> str:
    return require_live_assignment_id()


@pytest.fixture
async def client(tmp_path: Path) -> AsyncIterator[HttpxEeClassClient]:
    settings = Settings()
    if not settings.username.strip() or not settings.password.get_secret_value():
        pytest.skip("EECLASS_USERNAME / EECLASS_PASSWORD are not configured")
    client = HttpxEeClassClient(settings, PlaywrightAuthProvider(settings))
    # On failure the error note names the screenshot and trace saved here (no cookies inside).
    client.browser_artifacts_dir = tmp_path / "browser"
    yield client
    await client.close()


async def test_fr014_delete_draft_of_final_project(
    assignment_id: str, client: HttpxEeClassClient, tmp_path: Path
) -> None:
    await run_delete_scenario(client, Settings().base_url, tmp_path, assignment_id)


async def test_fr015_submit_and_withdraw_final_project_twice(
    assignment_id: str, client: HttpxEeClassClient, tmp_path: Path
) -> None:
    await run_submit_scenario(client, Settings().base_url, tmp_path, assignment_id)

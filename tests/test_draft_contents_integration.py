"""Live test for writing title and text into a draft on the real ee-class (spec 010 FR-001).

Deselected by default. Configure ``EECLASS_USERNAME``, ``EECLASS_PASSWORD``, and
``EECLASS_TEST_ASSIGNMENT_ID`` in ``.env`` or the environment, then run:
``uv run pytest -s -m integration tests/test_draft_contents_integration.py``

CON-001: touches only the configured test assignment, never submits, withdraws or deletes.
The steps and their guards are in ``tests/live_submission.py``; it ends on a draft with the
original title, blank content and one new test file.
"""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from eeclass_mcp.client.auth import PlaywrightAuthProvider
from eeclass_mcp.client.http_client import HttpxEeClassClient
from eeclass_mcp.config import Settings
from live_submission import require_live_assignment_id, run_contents_scenario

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


async def test_fr001_write_replace_and_clear_draft_of_final_project(
    assignment_id: str, client: HttpxEeClassClient, tmp_path: Path
) -> None:
    await run_contents_scenario(client, Settings().base_url, tmp_path, assignment_id)

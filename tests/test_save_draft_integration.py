"""Live test for saving a draft on the real ee-class (spec 008 FR-014).

Deselected by default. The user runs it (Q20):
``uv run --with keyring pytest -m integration tests/test_save_draft_integration.py``
Login is not in the repo: provide ``tests/integration_login.py`` with
``KeyringLoginProvider(base_url)`` implementing ``AuthProvider``; without it the test is skipped.

CON-006: touches only assignment 75167 (編譯器 Final Project), uploads one small text file with
keep_and_add, never deletes or replaces existing attachments and never submits. The user deletes
the uploaded test file before handing in the final version.
"""

from datetime import datetime
from pathlib import Path

import pytest

from eeclass_mcp.client.http_client import HttpxEeClassClient
from eeclass_mcp.client.protocol import ExistingAttachmentPolicy, ReportState
from eeclass_mcp.client.report_form import read_report_contents, report_path
from eeclass_mcp.client.report_state import detect_report_state
from eeclass_mcp.config import Settings
from eeclass_mcp.models.assignment import AssignmentStatus

pytestmark = pytest.mark.integration

ASSIGNMENT_ID = "75167"
DRAFT_STATES = (ReportState.DRAFT, ReportState.WITHDRAWN_DRAFT)


async def test_fr014_keep_and_add_uploads_test_file_to_final_project_draft(
    tmp_path: Path,
) -> None:
    pytest.importorskip("keyring", reason="run with: uv run --with keyring pytest -m integration")
    login = pytest.importorskip(
        "integration_login",
        reason="provide tests/integration_login.py (KeyringLoginProvider), not kept in the repo",
    )
    settings = Settings()
    client = HttpxEeClassClient(settings, login.KeyringLoginProvider(settings.base_url))
    # On failure the error note names the screenshot and trace saved here (no cookies inside).
    client.browser_artifacts_dir = tmp_path / "browser"
    try:
        assignment = detect_report_state(await client.get_html(f"/course/homework/{ASSIGNMENT_ID}"))
        before = []
        if assignment.report_id:
            before_page = await client.get_html(report_path(assignment.report_id))
            before = [a.filename for a in read_report_contents(before_page).attachments]

        test_file = tmp_path / f"eeclass_mcp_test_{datetime.now():%Y%m%d_%H%M%S}.txt"
        test_file.write_text("ee-class MCP spec 008 integration test file\n", encoding="utf-8")

        result = await client.save_assignment_draft(
            ASSIGNMENT_ID,
            file_paths=[test_file],
            existing_attachment_policy=ExistingAttachmentPolicy.KEEP_AND_ADD,
        )

        assert result.status is AssignmentStatus.DRAFTED
        assert result.report_id
        page = await client.get_html(report_path(result.report_id))
        assert "作業編輯中，尚未繳交" in page
        assert detect_report_state(page).state in DRAFT_STATES
        after = [a.filename for a in read_report_contents(page).attachments]
        assert after == [*before, test_file.name]
        assert [a.filename for a in result.attachments] == after
        assert result.title == read_report_contents(page).title
    finally:
        await client.close()

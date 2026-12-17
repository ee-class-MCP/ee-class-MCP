"""Offline unit tests for scripts/run_submission_flow.py."""

import argparse
import importlib.util
from pathlib import Path

import pytest

from eeclass_mcp.client.protocol import ExistingAttachmentPolicy

_SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "run_submission_flow.py"
_SPEC = importlib.util.spec_from_file_location("run_submission_flow", _SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
flow = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(flow)


def _cli_args(**overrides: object) -> argparse.Namespace:
    defaults: dict[str, object] = {
        "assignment_id": None,
        "action": None,
        "files": [],
        "title": None,
        "content": None,
        "content_file": None,
        "policy": None,
        "test_file": False,
        "list_only": False,
        "show_browser": False,
        "print_mcp_config": False,
    }
    defaults.update(overrides)
    return argparse.Namespace(**defaults)


def test_has_submission_payload_checks_content_and_attachments() -> None:
    empty = flow.SubmissionInputs(file_paths=[], title=None, content=None, policy=None)
    assert flow._has_submission_payload(empty, None, []) is False

    title_only = flow.SubmissionInputs(file_paths=[], title="只有標題", content=None, policy=None)
    assert flow._has_submission_payload(title_only, "", []) is False

    with_content = flow.SubmissionInputs(file_paths=[], title=None, content="作業內文", policy=None)
    assert flow._has_submission_payload(with_content, None, []) is True

    with_temp = flow.SubmissionInputs(
        file_paths=[], title=None, content=None, policy=None, use_temp_test_file=True
    )
    assert flow._has_submission_payload(with_temp, None, []) is True

    keep_existing = flow.SubmissionInputs(
        file_paths=[],
        title="改標題",
        content=None,
        policy=ExistingAttachmentPolicy.KEEP_AND_ADD,
    )
    assert flow._has_submission_payload(keep_existing, None, ["report.pdf"]) is True

    replace_all_empty = flow.SubmissionInputs(
        file_paths=[],
        title="改標題",
        content=None,
        policy=ExistingAttachmentPolicy.REPLACE_ALL,
    )
    assert flow._has_submission_payload(replace_all_empty, None, ["report.pdf"]) is False


def test_collect_submission_inputs_interactive_empty_submit_offers_test_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answers = iter(["", "", "", "2"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))

    result = flow._collect_submission_inputs(_cli_args(), "submit", None, [])
    assert result is not None
    assert result.use_temp_test_file is True
    assert result.file_paths == []


def test_collect_submission_inputs_interactive_empty_submit_can_cancel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answers = iter(["", "", "", "q"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))

    assert flow._collect_submission_inputs(_cli_args(), "submit", None, []) is None


def test_collect_submission_inputs_interactive_empty_submit_can_retry_with_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answers = iter(["", "", "", "1", "", "", "hello"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))

    result = flow._collect_submission_inputs(_cli_args(), "submit", None, [])
    assert result is not None
    assert result.content == "hello"
    assert result.use_temp_test_file is False


def test_collect_submission_inputs_cli_title_only_on_empty_assignment_raises() -> None:
    with pytest.raises(ValueError, match="--file"):
        flow._collect_submission_inputs(_cli_args(title="只有標題"), "submit", None, [])

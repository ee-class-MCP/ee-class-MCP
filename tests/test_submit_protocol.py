"""Contract tests for assignment submission interfaces in ``eeclass_mcp.client.protocol``."""

import ast
import inspect
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path
from typing import get_type_hints
from unittest.mock import MagicMock

import pytest
from pydantic import BaseModel, ValidationError

import eeclass_mcp.client as client_pkg
import eeclass_mcp.client.protocol as protocol_mod
from eeclass_mcp.client.http_client import HttpxEeClassClient
from eeclass_mcp.client.protocol import (
    MAX_ATTACHMENT_SIZE_BYTES,
    AssignmentAlreadySubmittedError,
    AssignmentNotEditableError,
    AssignmentSubmissionAction,
    AssignmentSubmissionResult,
    AttachmentFileNotFoundError,
    AttachmentPolicyRequiredError,
    AttachmentTooLargeError,
    AuthenticationError,
    AuthProvider,
    DraftNotDeletableError,
    EeClassClient,
    EeClassClientError,
    EmptySubmissionError,
    ExistingAttachmentPolicy,
    NotGroupLeaderError,
    SessionExpiredError,
    SubmissionAttachment,
)
from eeclass_mcp.config import Settings
from eeclass_mcp.models.assignment import AssignmentStatus
from eeclass_mcp.models.auth import AuthStatus
from eeclass_mcp.models.download import DownloadedFile

# --- Story 1: ExistingAttachmentPolicy (FR-004) ---


class TestExistingAttachmentPolicy:
    def test_is_str_enum_with_exact_two_options(self) -> None:
        assert issubclass(ExistingAttachmentPolicy, StrEnum)
        assert {member.name: member.value for member in ExistingAttachmentPolicy} == {
            "KEEP_AND_ADD": "keep_and_add",
            "REPLACE_ALL": "replace_all",
        }

    def test_defined_in_protocol_and_exported_from_client(self) -> None:
        assert ExistingAttachmentPolicy.__module__ == "eeclass_mcp.client.protocol"
        assert "ExistingAttachmentPolicy" in client_pkg.__all__
        assert client_pkg.ExistingAttachmentPolicy is ExistingAttachmentPolicy

    def test_has_readable_docstring(self) -> None:
        assert ExistingAttachmentPolicy.__doc__
        assert "keep" in ExistingAttachmentPolicy.__doc__.lower() or (
            "existing" in ExistingAttachmentPolicy.__doc__.lower()
        )

    @pytest.mark.parametrize("bad_value", ["", "overwrite", "merge", None, 123])
    def test_rejects_invalid_policy_values(self, bad_value: object) -> None:
        with pytest.raises(ValueError):
            ExistingAttachmentPolicy(bad_value)  # type: ignore[arg-type]


# --- Story 2: Structured Result Types (FR-005) ---


class TestSubmissionResultTypes:
    def test_action_enum_values(self) -> None:
        assert issubclass(AssignmentSubmissionAction, StrEnum)
        assert {m.name: m.value for m in AssignmentSubmissionAction} == {
            "SAVE_DRAFT": "save_draft",
            "SUBMIT": "submit",
            "WITHDRAW": "withdraw",
            "DELETE_DRAFT": "delete_draft",
        }

    def test_defined_in_protocol_and_exported(self) -> None:
        for cls in (AssignmentSubmissionAction, SubmissionAttachment, AssignmentSubmissionResult):
            assert cls.__module__ == "eeclass_mcp.client.protocol"
            assert cls.__name__ in client_pkg.__all__
            assert getattr(client_pkg, cls.__name__) is cls
        assert issubclass(SubmissionAttachment, BaseModel)
        assert issubclass(AssignmentSubmissionResult, BaseModel)

    def test_draft_saved_result_round_trip(self) -> None:
        result = AssignmentSubmissionResult(
            assignment_id="12345",
            action=AssignmentSubmissionAction.SAVE_DRAFT,
            status=AssignmentStatus.DRAFTED,
            report_id="999001",
            title="Student_HW1",
            content="Draft notes",
            attachments=[
                SubmissionAttachment(
                    filename="report.pdf",
                    file_size="1.2 MB",
                    download_url="https://ncueeclass.ncu.edu.tw/sys/lib/ajax/download.php?id=1",
                )
            ],
            can_delete_draft=True,
            message="Draft saved.",
        )

        assert result.model_dump(mode="json") == {
            "assignment_id": "12345",
            "action": "save_draft",
            "status": "drafted",
            "report_id": "999001",
            "title": "Student_HW1",
            "content": "Draft notes",
            "attachments": [
                {
                    "filename": "report.pdf",
                    "file_size": "1.2 MB",
                    "download_url": "https://ncueeclass.ncu.edu.tw/sys/lib/ajax/download.php?id=1",
                }
            ],
            "can_delete_draft": True,
            "message": "Draft saved.",
        }

    def test_submit_withdraw_and_delete_outcomes(self) -> None:
        submitted = AssignmentSubmissionResult(
            assignment_id="12345",
            action=AssignmentSubmissionAction.SUBMIT,
            status=AssignmentStatus.SUBMITTED,
            report_id="999001",
            title="Student_HW1",
            attachments=[SubmissionAttachment(filename="report.pdf")],
            can_delete_draft=False,
            message="Assignment submitted.",
        )
        assert submitted.status is AssignmentStatus.SUBMITTED
        assert submitted.attachments[0].file_size is None
        assert submitted.attachments[0].download_url is None

        withdrawn = AssignmentSubmissionResult(
            assignment_id="12345",
            action=AssignmentSubmissionAction.WITHDRAW,
            status=AssignmentStatus.DRAFTED,
            report_id="999001",
            title="Student_HW1",
            attachments=[SubmissionAttachment(filename="report.pdf")],
            can_delete_draft=False,
            message="Submission withdrawn.",
        )
        assert withdrawn.status is AssignmentStatus.DRAFTED
        assert withdrawn.can_delete_draft is False

        deleted = AssignmentSubmissionResult(
            assignment_id="67890",
            action=AssignmentSubmissionAction.DELETE_DRAFT,
            status=AssignmentStatus.NOT_SUBMITTED,
        )
        assert deleted.report_id is None
        assert deleted.title is None
        assert deleted.content is None
        assert deleted.attachments == []
        assert deleted.can_delete_draft is False
        assert deleted.message == ""

    @pytest.mark.parametrize(
        "kwargs",
        [
            {},
            {"assignment_id": None, "action": "save_draft", "status": "drafted"},
            {"assignment_id": "", "action": "save_draft", "status": "drafted"},
            {"assignment_id": 12345, "action": "save_draft", "status": "drafted"},
            {"assignment_id": "12345", "action": "batch_submit", "status": "submitted"},
            {"assignment_id": "12345", "action": "submit", "status": "unknown_status"},
            {
                "assignment_id": "12345",
                "action": "save_draft",
                "status": "drafted",
                "attachments": "report.pdf",
            },
            {
                "assignment_id": "12345",
                "action": "save_draft",
                "status": "drafted",
                "can_delete_draft": "not_a_bool",
            },
        ],
    )
    def test_result_rejects_bad_inputs(self, kwargs: dict[str, object]) -> None:
        with pytest.raises(ValidationError):
            AssignmentSubmissionResult(**kwargs)  # type: ignore[arg-type]

    @pytest.mark.parametrize("bad_filename", [None, "", 123])
    def test_attachment_rejects_bad_filename(self, bad_filename: object) -> None:
        with pytest.raises(ValidationError):
            SubmissionAttachment(filename=bad_filename)  # type: ignore[arg-type]


# --- Story 3: Nine Error Kinds (FR-006) ---


ALL_SUBMISSION_ERRORS: tuple[type[EeClassClientError], ...] = (
    AuthenticationError,
    SessionExpiredError,
    AssignmentNotEditableError,
    NotGroupLeaderError,
    AttachmentFileNotFoundError,
    AttachmentTooLargeError,
    AssignmentAlreadySubmittedError,
    DraftNotDeletableError,
    AttachmentPolicyRequiredError,
    EmptySubmissionError,
)


class TestSubmissionErrors:
    def test_max_attachment_size_constant_is_500_mib(self) -> None:
        assert MAX_ATTACHMENT_SIZE_BYTES == 524_288_000
        assert "MAX_ATTACHMENT_SIZE_BYTES" in client_pkg.__all__
        assert client_pkg.MAX_ATTACHMENT_SIZE_BYTES == 524_288_000

    @pytest.mark.parametrize("exc_cls", ALL_SUBMISSION_ERRORS)
    def test_error_inherits_from_client_error_and_is_exported(
        self, exc_cls: type[EeClassClientError]
    ) -> None:
        assert issubclass(exc_cls, EeClassClientError)
        assert exc_cls.__module__ == "eeclass_mcp.client.protocol"
        assert exc_cls.__name__ in client_pkg.__all__
        assert getattr(client_pkg, exc_cls.__name__) is exc_cls
        assert exc_cls.__doc__ and exc_cls.__doc__.strip()

    def test_error_classes_are_mutually_distinct(self) -> None:
        # Catching one error kind must not accidentally swallow any other error kind.
        for target in ALL_SUBMISSION_ERRORS:
            for other in ALL_SUBMISSION_ERRORS:
                if target is other:
                    continue
                assert not issubclass(other, target), (
                    f"{other.__name__} should not be a subclass of {target.__name__}"
                )

    @pytest.mark.parametrize("exc_cls", ALL_SUBMISSION_ERRORS)
    def test_error_preserves_message_when_raised(self, exc_cls: type[EeClassClientError]) -> None:
        msg = f"failure for {exc_cls.__name__}"
        with pytest.raises(EeClassClientError, match=msg) as exc_info:
            raise exc_cls(msg)
        assert type(exc_info.value) is exc_cls


# --- Story 4: Four Async Assignment Methods on EeClassClient (FR-001, FR-002, FR-003, CON-006) ---


class _ConformingClient:
    """In-memory stub implementing the full ``EeClassClient`` protocol."""

    async def login(self, username: str, password: str) -> None:
        return None

    async def logout(self) -> None:
        return None

    def get_auth_status(self) -> AuthStatus:
        return AuthStatus(authenticated=True, username="112000000", credential_source="env")

    async def get_html(self, path: str) -> str:
        return ""

    async def download_file(
        self,
        url_or_path: str,
        filename: str | None = None,
    ) -> DownloadedFile:
        raise NotImplementedError

    async def save_assignment_draft(
        self,
        assignment_id: str,
        *,
        title: str | None = None,
        content: str | None = None,
        file_paths: Sequence[Path | str] | None = None,
        existing_attachment_policy: ExistingAttachmentPolicy | None = None,
    ) -> AssignmentSubmissionResult:
        return AssignmentSubmissionResult(
            assignment_id=assignment_id,
            action=AssignmentSubmissionAction.SAVE_DRAFT,
            status=AssignmentStatus.DRAFTED,
            report_id="999001",
            title=title or "Student_HW1",
            content=content,
            attachments=[SubmissionAttachment(filename=Path(p).name) for p in (file_paths or [])],
            can_delete_draft=True,
            message="Draft saved.",
        )

    async def submit_assignment(
        self,
        assignment_id: str,
        *,
        title: str | None = None,
        content: str | None = None,
        file_paths: Sequence[Path | str] | None = None,
        existing_attachment_policy: ExistingAttachmentPolicy | None = None,
    ) -> AssignmentSubmissionResult:
        return AssignmentSubmissionResult(
            assignment_id=assignment_id,
            action=AssignmentSubmissionAction.SUBMIT,
            status=AssignmentStatus.SUBMITTED,
            report_id="999001",
            title=title or "Student_HW1",
            content=content,
            attachments=[SubmissionAttachment(filename=Path(p).name) for p in (file_paths or [])],
            can_delete_draft=False,
            message="Assignment submitted.",
        )

    async def withdraw_assignment(
        self,
        assignment_id: str,
    ) -> AssignmentSubmissionResult:
        return AssignmentSubmissionResult(
            assignment_id=assignment_id,
            action=AssignmentSubmissionAction.WITHDRAW,
            status=AssignmentStatus.DRAFTED,
            report_id="999001",
            title="Student_HW1",
            can_delete_draft=False,
            message="Submission withdrawn.",
        )

    async def delete_assignment_draft(
        self,
        assignment_id: str,
    ) -> AssignmentSubmissionResult:
        return AssignmentSubmissionResult(
            assignment_id=assignment_id,
            action=AssignmentSubmissionAction.DELETE_DRAFT,
            status=AssignmentStatus.NOT_SUBMITTED,
            can_delete_draft=False,
            message="Draft deleted.",
        )

    async def close(self) -> None:
        return None


class TestEeClassClientSubmissionProtocol:
    def test_save_assignment_draft_signature_and_hints(self) -> None:
        method = EeClassClient.save_assignment_draft
        assert inspect.iscoroutinefunction(method)

        sig = inspect.signature(method)
        params = list(sig.parameters.values())
        assert [p.name for p in params] == [
            "self",
            "assignment_id",
            "title",
            "content",
            "file_paths",
            "existing_attachment_policy",
        ]
        assert params[1].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
        assert params[1].default is inspect.Parameter.empty
        for opt_param in params[2:]:
            assert opt_param.kind is inspect.Parameter.KEYWORD_ONLY
            assert opt_param.default is None

        hints = get_type_hints(method)
        assert hints == {
            "assignment_id": str,
            "title": str | None,
            "content": str | None,
            "file_paths": Sequence[Path | str] | None,
            "existing_attachment_policy": ExistingAttachmentPolicy | None,
            "return": AssignmentSubmissionResult,
        }
        assert method.__doc__ and "existing" in method.__doc__.lower()

    def test_submit_assignment_signature_and_hints(self) -> None:
        method = EeClassClient.submit_assignment
        assert inspect.iscoroutinefunction(method)

        sig = inspect.signature(method)
        params = list(sig.parameters.values())
        assert [p.name for p in params] == [
            "self",
            "assignment_id",
            "title",
            "content",
            "file_paths",
            "existing_attachment_policy",
        ]
        assert params[1].kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
        assert params[1].default is inspect.Parameter.empty
        for opt_param in params[2:]:
            assert opt_param.kind is inspect.Parameter.KEYWORD_ONLY
            assert opt_param.default is None

        hints = get_type_hints(method)
        assert hints == {
            "assignment_id": str,
            "title": str | None,
            "content": str | None,
            "file_paths": Sequence[Path | str] | None,
            "existing_attachment_policy": ExistingAttachmentPolicy | None,
            "return": AssignmentSubmissionResult,
        }
        assert method.__doc__ and "draft" in method.__doc__.lower()

    def test_withdraw_assignment_signature_and_hints(self) -> None:
        method = EeClassClient.withdraw_assignment
        assert inspect.iscoroutinefunction(method)

        sig = inspect.signature(method)
        params = list(sig.parameters.values())
        assert [p.name for p in params] == ["self", "assignment_id"]
        assert params[1].default is inspect.Parameter.empty

        hints = get_type_hints(method)
        assert hints == {
            "assignment_id": str,
            "return": AssignmentSubmissionResult,
        }
        assert method.__doc__

    def test_delete_assignment_draft_has_no_confirmation_parameter(self) -> None:
        method = EeClassClient.delete_assignment_draft
        assert inspect.iscoroutinefunction(method)

        sig = inspect.signature(method)
        params = list(sig.parameters.values())
        # FR-003 / Q6: delete_assignment_draft accepts ONLY assignment_id, no confirm flag.
        assert [p.name for p in params] == ["self", "assignment_id"]
        assert params[1].default is inspect.Parameter.empty

        hints = get_type_hints(method)
        assert hints == {
            "assignment_id": str,
            "return": AssignmentSubmissionResult,
        }
        assert method.__doc__

    def test_no_batch_assignment_methods_defined(self) -> None:
        public_methods = [name for name in dir(EeClassClient) if not name.startswith("_")]
        for name in public_methods:
            assert "batch" not in name.lower()
            assert "assignments" not in name.lower()

    async def test_conforming_client_passes_runtime_check_and_supports_all_modes(self) -> None:
        client = _ConformingClient()
        assert isinstance(client, EeClassClient)

        draft = await client.save_assignment_draft("12345", file_paths=[Path("hw.pdf")])
        assert draft.action is AssignmentSubmissionAction.SAVE_DRAFT
        assert draft.status is AssignmentStatus.DRAFTED

        # FR-002 Mode 1: submit existing draft directly with no extra inputs.
        direct_submit = await client.submit_assignment("12345")
        assert direct_submit.action is AssignmentSubmissionAction.SUBMIT
        assert direct_submit.status is AssignmentStatus.SUBMITTED

        # FR-002 Mode 2: write inputs / upload files and submit in one step.
        one_step_submit = await client.submit_assignment(
            "12345",
            title="Student_HW1",
            content="Final report",
            file_paths=["final.pdf"],
            existing_attachment_policy=ExistingAttachmentPolicy.REPLACE_ALL,
        )
        assert one_step_submit.status is AssignmentStatus.SUBMITTED
        assert [a.filename for a in one_step_submit.attachments] == ["final.pdf"]

        withdrawn = await client.withdraw_assignment("12345")
        assert withdrawn.action is AssignmentSubmissionAction.WITHDRAW
        assert withdrawn.status is AssignmentStatus.DRAFTED

        deleted = await client.delete_assignment_draft("67890")
        assert deleted.action is AssignmentSubmissionAction.DELETE_DRAFT
        assert deleted.status is AssignmentStatus.NOT_SUBMITTED

    @pytest.mark.parametrize(
        "missing_method",
        [
            "save_assignment_draft",
            "submit_assignment",
            "withdraw_assignment",
            "delete_assignment_draft",
        ],
    )
    def test_runtime_check_rejects_client_missing_any_submission_method(
        self, missing_method: str
    ) -> None:
        attrs = {
            name: getattr(_ConformingClient, name)
            for name in (
                "login",
                "logout",
                "get_auth_status",
                "get_html",
                "download_file",
                "save_assignment_draft",
                "submit_assignment",
                "withdraw_assignment",
                "delete_assignment_draft",
                "close",
            )
            if name != missing_method
        }
        incomplete_cls = type("IncompleteClient", (), attrs)
        assert not isinstance(incomplete_cls(), EeClassClient)

    def test_magic_mock_spec_exposes_new_and_existing_methods(self) -> None:
        mock = MagicMock(spec=EeClassClient)
        for name in (
            "login",
            "logout",
            "get_auth_status",
            "get_html",
            "download_file",
            "save_assignment_draft",
            "submit_assignment",
            "withdraw_assignment",
            "delete_assignment_draft",
            "close",
        ):
            assert hasattr(mock, name)


# --- Story 5: Backward Compatibility & Architectural Constraints (FR-007, CON-002, CON-005) ---


class TestBackwardCompatibilityAndConstraints:
    def test_existing_eeclass_client_signatures_unchanged(self) -> None:
        assert inspect.iscoroutinefunction(EeClassClient.login)
        assert list(inspect.signature(EeClassClient.login).parameters) == [
            "self",
            "username",
            "password",
        ]
        assert get_type_hints(EeClassClient.login) == {
            "username": str,
            "password": str,
            "return": type(None),
        }

        assert inspect.iscoroutinefunction(EeClassClient.logout)
        assert list(inspect.signature(EeClassClient.logout).parameters) == ["self"]

        assert not inspect.iscoroutinefunction(EeClassClient.get_auth_status)
        assert get_type_hints(EeClassClient.get_auth_status) == {"return": AuthStatus}

        assert inspect.iscoroutinefunction(EeClassClient.get_html)
        assert get_type_hints(EeClassClient.get_html) == {"path": str, "return": str}

        assert inspect.iscoroutinefunction(EeClassClient.download_file)
        dl_sig = inspect.signature(EeClassClient.download_file)
        assert list(dl_sig.parameters) == ["self", "url_or_path", "filename"]
        assert dl_sig.parameters["filename"].default is None
        assert get_type_hints(EeClassClient.download_file) == {
            "url_or_path": str,
            "filename": str | None,
            "return": DownloadedFile,
        }

        assert inspect.iscoroutinefunction(EeClassClient.close)
        assert list(inspect.signature(EeClassClient.close).parameters) == ["self"]

    def test_auth_provider_protocol_unchanged(self) -> None:
        class _DummyAuth:
            async def login(
                self, username: str | None = None, password: str | None = None
            ) -> dict[str, str]:
                return {"PHPSESSID": "fake"}

        assert isinstance(_DummyAuth(), AuthProvider)
        assert get_type_hints(AuthProvider.login) == {
            "username": str | None,
            "password": str | None,
            "return": dict[str, str],
        }

    def test_protocol_module_has_no_parser_import_and_no_print_calls(self) -> None:
        source = Path(inspect.getfile(protocol_mod)).read_text(encoding="utf-8")
        tree = ast.parse(source)

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("eeclass_mcp.parsers")
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("eeclass_mcp.parsers")
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id != "print"


# --- spec 010 FR-003: the real client class against the whole interface (Q21, Q27) ---


LOGIN_METHODS_OF_PR44 = {"login", "logout", "get_auth_status"}  # branch feat/32-client-auth


def http_client_matches_protocol(client_class: type) -> bool:
    """True when nothing is missing, False when only the PR #44 methods are; fails otherwise."""
    missing = {
        name
        for name in EeClassClient.__protocol_attrs__
        if not callable(getattr(client_class, name, None))
    }
    if missing == LOGIN_METHODS_OF_PR44:
        return False
    if missing:
        pytest.fail(
            f"{client_class.__name__} lacks {sorted(missing)} of EeClassClient; only "
            f"{sorted(LOGIN_METHODS_OF_PR44)} may be missing, and only until PR #44 is merged"
        )
    client = client_class(Settings(), MagicMock(), http_client=MagicMock())
    if not isinstance(client, EeClassClient):
        pytest.fail(f"{client_class.__name__} has every method but is not an EeClassClient")
    return True


async def _stub_method(self: object, *args: object, **kwargs: object) -> None:
    """Stands in for a method PR #44 adds; only its presence matters here."""


def _client_class_lacking(missing: set[str]) -> type:
    """``HttpxEeClassClient`` with the PR #44 methods added, then ``missing`` taken away."""
    attrs: dict[str, object] = dict.fromkeys(LOGIN_METHODS_OF_PR44, _stub_method)
    attrs.update(dict.fromkeys(missing))  # None is not a method, so the name counts as missing
    return type("HttpxClientVariant", (HttpxEeClassClient,), attrs)


@pytest.mark.parametrize("pr44_merged", [False, True], ids=["before-pr44", "after-pr44"])
def test_fr003_http_client_matches_protocol_judges_both_sides_of_pr44(pr44_merged: bool) -> None:
    client_class = _client_class_lacking(set() if pr44_merged else LOGIN_METHODS_OF_PR44)
    assert http_client_matches_protocol(client_class) == pr44_merged


@pytest.mark.parametrize(
    "missing",
    [
        {"login"},
        {"logout", "get_auth_status"},
        {"login", "logout", "get_auth_status", "get_html"},
        {"submit_assignment"},
        {"close"},
    ],
    ids=["only-login", "two-of-three", "login-and-get-html", "a-009-method", "close"],
)
def test_fr003_http_client_matches_protocol_rejects_any_other_gap(missing: set[str]) -> None:
    with pytest.raises(pytest.fail.Exception, match="EeClassClient"):
        http_client_matches_protocol(_client_class_lacking(missing))


def test_fr003_http_client_matches_protocol_for_the_real_class() -> None:
    # False until PR #44 is in this branch, True after; any other gap fails (FR-004: on main).
    http_client_matches_protocol(HttpxEeClassClient)

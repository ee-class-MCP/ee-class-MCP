"""Interface contract between the Headless Browser team (client) and MCP team (tools).

Both teams develop against these Protocols and exceptions so work can proceed in parallel.
"""

from collections.abc import Sequence
from pathlib import Path
from typing import Protocol, runtime_checkable

from eeclass_mcp.models.assignment_submission import (
    AssignmentSubmissionResult,
    ExistingAttachmentPolicy,
)
from eeclass_mcp.models.auth import AuthStatus
from eeclass_mcp.models.download import DownloadedFile


class EeClassClientError(Exception):
    """Base exception for ee-class client failures."""


class AuthenticationError(EeClassClientError):
    """Raised when login credentials are missing or rejected."""


class SessionExpiredError(EeClassClientError):
    """Raised when session cookies expire and re-authentication fails."""


class AssignmentNotEditableError(EeClassClientError):
    """Raised when an assignment's deadline has passed or it is otherwise locked."""


class NotGroupLeaderError(EeClassClientError):
    """Raised when a non-leader member tries to act on a group assignment."""


class AttachmentFileNotFoundError(EeClassClientError):
    """Raised when a given local file path does not exist."""


class AttachmentTooLargeError(EeClassClientError):
    """Raised when a given file exceeds the 500 MB per-file limit."""


class AssignmentAlreadySubmittedError(EeClassClientError):
    """Raised when saving a draft or submitting while already submitted (must withdraw first)."""


class DraftNotDeletableError(EeClassClientError):
    """Raised when a draft cannot be deleted in its current state."""


class AttachmentPolicyRequiredError(EeClassClientError):
    """Raised when existing attachments and new files are both present without a stated policy."""


class EmptySubmissionError(EeClassClientError):
    """Raised when saving/submitting with no title, content, attachments, or existing draft."""


@runtime_checkable
class AuthProvider(Protocol):
    """Contract for acquiring authenticated session cookies (e.g. PHPSESSID)."""

    async def login(
        self,
        username: str | None = None,
        password: str | None = None,
    ) -> dict[str, str]:
        """Perform login and return session cookies mapped by cookie name.

        Uses the provided credentials when supplied, otherwise falls back to
        configured environment settings.
        """
        ...


@runtime_checkable
class EeClassClient(Protocol):
    """Contract for managing ee-class authentication, fetching pages, and downloading files."""

    async def login(self, username: str, password: str) -> None:
        """Authenticate with the given credentials and update the active session."""
        ...

    async def logout(self) -> None:
        """Clear active session cookies and any in-memory runtime credentials."""
        ...

    def get_auth_status(self) -> AuthStatus:
        """Return the current authentication state without exposing secrets."""
        ...

    async def get_html(self, path: str) -> str:
        """Fetch an authenticated HTML page by relative path or full URL."""
        ...

    async def download_file(
        self,
        url_or_path: str,
        filename: str | None = None,
    ) -> DownloadedFile:
        """Download an attachment to the local download directory."""
        ...

    async def save_assignment_draft(
        self,
        assignment_id: str,
        *,
        title: str | None = None,
        content: str | None = None,
        file_paths: Sequence[Path | str] | None = None,
        existing_attachment_policy: ExistingAttachmentPolicy | None = None,
    ) -> AssignmentSubmissionResult:
        """Save an assignment as a draft without submitting it.

        Omitted fields keep their current saved value. ``existing_attachment_policy``
        is required when the assignment already has attachments and ``file_paths``
        is also given.
        """
        ...

    async def submit_assignment(
        self,
        assignment_id: str,
        *,
        title: str | None = None,
        content: str | None = None,
        file_paths: Sequence[Path | str] | None = None,
        existing_attachment_policy: ExistingAttachmentPolicy | None = None,
    ) -> AssignmentSubmissionResult:
        """Submit an assignment for grading.

        Called with no optional arguments, submits the existing draft as-is;
        otherwise saves the given fields first and then submits. A submitted
        assignment must be withdrawn before it can be edited or re-drafted;
        this does not withdraw automatically.
        """
        ...

    async def withdraw_assignment(self, assignment_id: str) -> AssignmentSubmissionResult:
        """Withdraw an already-submitted assignment back to the drafted state."""
        ...

    async def delete_assignment_draft(self, assignment_id: str) -> AssignmentSubmissionResult:
        """Delete an assignment's unsubmitted draft. Only valid while in the drafted state."""
        ...

    async def close(self) -> None:
        """Release underlying HTTP/browser resources."""
        ...

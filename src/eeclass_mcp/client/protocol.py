"""Interface contract between the Headless Browser team (client) and MCP team (tools).

Both teams develop against these Protocols and exceptions so work can proceed in parallel.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final, Protocol, runtime_checkable

from pydantic import BaseModel, Field

from eeclass_mcp.models.assignment import AssignmentStatus
from eeclass_mcp.models.auth import AuthStatus
from eeclass_mcp.models.download import DownloadedFile

MAX_ATTACHMENT_SIZE_BYTES: Final[int] = 500 * 1024 * 1024
"""Maximum allowed size (500 MiB) for a single uploaded assignment attachment."""


class ExistingAttachmentPolicy(StrEnum):
    """Strategy for handling existing attachments when uploading new files to an assignment.

    Required when uploading new files to a submission that already has attachments;
    may be omitted (``None``) when no existing attachments are present or no new files
    are being uploaded.
    """

    KEEP_AND_ADD = "keep_and_add"
    """Keep all existing attachments on the submission and upload the new files alongside them."""
    REPLACE_ALL = "replace_all"
    """Delete all existing attachments on the submission before uploading the new files."""


class AssignmentSubmissionAction(StrEnum):
    """Assignment submission operation completed by an ``EeClassClient`` call."""

    SAVE_DRAFT = "save_draft"
    """Saved or updated an assignment draft without final submission."""
    SUBMIT = "submit"
    """Submitted the assignment formally."""
    WITHDRAW = "withdraw"
    """Withdrew a previously submitted assignment back into editable draft state."""
    DELETE_DRAFT = "delete_draft"
    """Deleted the current assignment draft, returning the assignment to not submitted."""


class SubmissionAttachment(BaseModel):
    """Summary of an attachment currently present on an assignment submission."""

    filename: str = Field(..., min_length=1, description="Display filename of the attachment.")
    file_size: str | None = Field(
        default=None,
        description="Human-readable file size shown on the submission page, if available.",
    )
    download_url: str | None = Field(
        default=None,
        description="URL to download the attachment from the submission page, if available.",
    )


class AssignmentSubmissionResult(BaseModel):
    """Structured outcome returned by assignment draft/submit/withdraw/delete operations."""

    assignment_id: str = Field(..., min_length=1, description="Target assignment identifier.")
    action: AssignmentSubmissionAction = Field(
        ...,
        description="Operation that was executed.",
    )
    status: AssignmentStatus = Field(
        ...,
        description=(
            "Assignment submission status after the operation: "
            "``drafted`` after save_draft or withdraw, ``submitted`` after submit, "
            "and ``not_submitted`` after delete_draft."
        ),
    )
    report_id: str | None = Field(
        default=None,
        description=(
            "Submission report identifier from ``/homework/report/{report_id}/``; "
            "``None`` when no report exists (e.g. after deleting a draft)."
        ),
    )
    title: str | None = Field(
        default=None,
        description=(
            "Current submission title on the page after the operation, or ``None`` if deleted."
        ),
    )
    content: str | None = Field(
        default=None,
        description="Plain-text submission content summary after the operation, if any.",
    )
    attachments: list[SubmissionAttachment] = Field(
        default_factory=list,
        description="Attachments currently attached to the submission after the operation.",
    )
    can_delete_draft: bool = Field(
        default=False,
        description=(
            "Whether the delete-draft action is currently available on the page "
            "(``True`` for an initial draft; ``False`` after submission, withdrawal, or deletion)."
        ),
    )
    message: str = Field(
        default="",
        description="Concise human-readable summary of the completed operation.",
    )


class EeClassClientError(Exception):
    """Base exception for ee-class client failures."""


class AuthenticationError(EeClassClientError):
    """Raised when login credentials are missing or rejected."""


class SessionExpiredError(EeClassClientError):
    """Raised when session cookies expire and re-authentication fails."""


class AssignmentNotEditableError(EeClassClientError):
    """Raised when an assignment is past deadline, graded, locked, or otherwise not modifiable.

    Trigger conditions:
    - The assignment page shows no editable action (e.g. only "檢視我的作業" after deadline
      or when already locked/submitted by another group member).
    - ``withdraw_assignment`` is called on an assignment that cannot be withdrawn (e.g. not
      currently submitted, past deadline, or already graded).
    """


class NotGroupLeaderError(EeClassClientError):
    """Raised when attempting to submit or modify a group assignment as a non-leader member.

    Trigger condition:
    - The assignment is a group assignment and the submit button is disabled for the current
      student because only the group leader is allowed to submit.
    """


class AttachmentFileNotFoundError(EeClassClientError):
    """Raised when a local attachment path passed for upload does not exist or is not a file.

    Trigger condition:
    - Any path in ``file_paths`` does not exist on the local filesystem or points to a
      directory rather than a regular file (checked locally before interacting with the page).
    """


class AttachmentTooLargeError(EeClassClientError):
    """Raised when a local attachment exceeds 500 MB (``MAX_ATTACHMENT_SIZE_BYTES``).

    Trigger condition:
    - Any file in ``file_paths`` has a byte size strictly greater than
      ``MAX_ATTACHMENT_SIZE_BYTES`` (checked locally before uploading).
    """


class AssignmentAlreadySubmittedError(EeClassClientError):
    """Raised when attempting to save a draft or modify an already submitted assignment.

    Trigger condition:
    - ``save_assignment_draft`` or ``submit_assignment`` is called while the assignment is
      already in ``submitted`` state; the caller must explicitly call ``withdraw_assignment``
      first instead of expecting automatic withdrawal.
    """


class DraftNotDeletableError(EeClassClientError):
    """Raised when ``delete_assignment_draft`` is called in a state that has no delete button.

    Trigger condition:
    - The assignment is not submitted (no draft exists), already submitted, in post-withdrawal
      draft state (ee-class removes the delete button once an assignment has been submitted
      and withdrawn), or closed/not editable.
    """


class AttachmentPolicyRequiredError(EeClassClientError):
    """Raised when uploading new files to an assignment with existing attachments without a policy.

    Trigger condition:
    - ``file_paths`` is non-empty, the submission already has one or more existing attachments,
      and ``existing_attachment_policy`` is ``None``. The caller must explicitly choose
      ``ExistingAttachmentPolicy.KEEP_AND_ADD`` or ``ExistingAttachmentPolicy.REPLACE_ALL``.
    """


class EmptySubmissionError(EeClassClientError):
    """Raised when saving a draft or submitting would leave both content and attachments empty.

    Trigger condition:
    - After merging caller inputs with existing page values, the submission has neither
      non-empty text content nor any attachments (ee-class rejects empty saves and submissions
      with a browser alert), or ``submit_assignment`` is called without arguments when no
      existing draft is present.
    """


class ReportState(StrEnum):
    """Submission state shown by an assignment page or a report page."""

    NOT_SUBMITTED = "not_submitted"
    """No report exists yet and the assignment accepts one."""
    DRAFT = "draft"
    """A draft that was never submitted, so it can still be deleted."""
    WITHDRAWN_DRAFT = "withdrawn_draft"
    """A draft left by withdrawing a submission; ee-class no longer offers deletion."""
    DRAFT_UNCONFIRMED = "draft_unconfirmed"
    """Assignment page only: a draft; only the report page shows whether it can be deleted."""
    SUBMITTED_UNCONFIRMED = "submitted_unconfirmed"
    """Assignment page only: submitted; only the report page shows whether it can be withdrawn."""
    SUBMITTED_WITHDRAWABLE = "submitted_withdrawable"
    """Submitted and can still be withdrawn."""
    SUBMITTED_NOT_WITHDRAWABLE = "submitted_not_withdrawable"
    """Submitted, but the withdraw button is disabled (e.g. already graded)."""
    LOCKED = "locked"
    """A report exists but can only be viewed (past deadline, graded, or handled by a member)."""
    NOT_GROUP_LEADER = "not_group_leader"
    """Group assignment that only the group leader can submit."""
    EXPIRED = "expired"
    """Never submitted, past the deadline, and late submission is not allowed."""
    UNKNOWN = "unknown"
    """Not an assignment or report page, or its notices and buttons do not fit a known state."""


class OperationAvailability(StrEnum):
    """Whether an assignment operation can be performed in the detected state."""

    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    NEEDS_REPORT_PAGE = "needs_report_page"
    """The assignment page cannot tell; detect again from the report page HTML."""


@dataclass(frozen=True)
class OperationCheck:
    """Availability of one assignment operation on the inspected page."""

    availability: OperationAvailability
    error: type[EeClassClientError] | None = None
    """Error to raise when unavailable.

    ``None`` when the operation is not known to be unavailable, and for saving or submitting in
    ``SUBMITTED_UNCONFIRMED``, where the kind of error also depends on the report page.
    """
    button: str | None = None
    """Label of the button to press next on the inspected page.

    ``檢視 / 修改我的作業`` only leads to the report page. On a draft report page, saving (also
    when new content is to be submitted) goes through ``編輯``, while ``繳交`` submits the saved
    draft as it is.
    """


@dataclass(frozen=True)
class ReportStateResult:
    """Submission state of an assignment and what can be done from it."""

    state: ReportState
    operations: Mapping[AssignmentSubmissionAction, OperationCheck]
    """One entry for every ``AssignmentSubmissionAction``."""
    report_id: str | None = None
    """Identifier from ``/homework/report/{report_id}/``; ``None`` when there is none."""
    reason: str | None = None
    """Why the state could not be determined; set only for ``ReportState.UNKNOWN``."""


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
    """Contract for ee-class authentication, page fetching, downloads, and assignment actions."""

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
        """Save or update a single assignment draft without formally submitting it.

        Args:
            assignment_id: Target assignment identifier (ASCII digit string, e.g. ``"12345"``).
            title: Optional submission title. When ``None`` (omitted), keeps the existing
                title on the page (first-time default ``"<name_or_group>_<assignment>"`` or
                the previously saved draft title).
            content: Optional plain-text body written to the editor. When ``None`` (omitted),
                keeps the existing content on the page.
            file_paths: Optional local file paths to upload as attachments. When ``None`` or
                empty, no new files are uploaded and existing attachments remain untouched.
            existing_attachment_policy: How to handle existing attachments when ``file_paths``
                is non-empty. Must be ``ExistingAttachmentPolicy.KEEP_AND_ADD`` or
                ``ExistingAttachmentPolicy.REPLACE_ALL`` if existing attachments are present;
                may be omitted (``None``) when no existing attachments exist or no new files
                are uploaded.

        Returns:
            ``AssignmentSubmissionResult`` with ``action=AssignmentSubmissionAction.SAVE_DRAFT``
            and ``status=AssignmentStatus.DRAFTED``.

        Raises:
            AuthenticationError: Not logged in or credentials invalid.
            SessionExpiredError: Session expired and re-authentication failed.
            AssignmentNotEditableError: Assignment is past deadline, graded, or locked.
            NotGroupLeaderError: Group assignment and the current user is not the leader.
            AttachmentFileNotFoundError: Any path in ``file_paths`` does not exist or is not a file.
            AttachmentTooLargeError: Any file in ``file_paths`` exceeds 500 MB
                (``MAX_ATTACHMENT_SIZE_BYTES``).
            AssignmentAlreadySubmittedError: Assignment is already submitted; caller must call
                ``withdraw_assignment`` first.
            AttachmentPolicyRequiredError: Uploading new files while existing attachments exist
                and ``existing_attachment_policy`` is ``None``.
            EmptySubmissionError: Neither content nor attachments would remain on the submission.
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
        """Formally submit a single assignment.

        Supports two calling modes:
        1. **Direct draft submission**: omit ``title``, ``content``, and ``file_paths``
           (all ``None``) to submit the currently saved draft as-is.
        2. **Write-and-submit in one step**: supply any combination of ``title``, ``content``,
           or ``file_paths`` to update the form (preserving existing page values for omitted
           fields) and submit immediately.

        Args:
            assignment_id: Target assignment identifier (ASCII digit string, e.g. ``"12345"``).
            title: Optional submission title. ``None`` preserves the existing page value.
            content: Optional plain-text body. ``None`` preserves the existing page value.
            file_paths: Optional local file paths to upload. ``None`` or empty uploads nothing.
            existing_attachment_policy: Strategy when uploading new files to a submission that
                already has attachments; may be omitted (``None``) when no existing attachments
                exist or no new files are uploaded.

        Returns:
            ``AssignmentSubmissionResult`` with ``action=AssignmentSubmissionAction.SUBMIT``,
            ``status=AssignmentStatus.SUBMITTED``, and ``can_delete_draft=False``.

        Raises:
            AuthenticationError: Not logged in or credentials invalid.
            SessionExpiredError: Session expired and re-authentication failed.
            AssignmentNotEditableError: Assignment is past deadline, graded, or locked.
            NotGroupLeaderError: Group assignment and the current user is not the leader.
            AttachmentFileNotFoundError: Any path in ``file_paths`` does not exist or is not a file.
            AttachmentTooLargeError: Any file in ``file_paths`` exceeds 500 MB
                (``MAX_ATTACHMENT_SIZE_BYTES``).
            AssignmentAlreadySubmittedError: Assignment is already submitted; caller must call
                ``withdraw_assignment`` first.
            AttachmentPolicyRequiredError: Uploading new files while existing attachments exist
                and ``existing_attachment_policy`` is ``None``.
            EmptySubmissionError: Neither content nor attachments would remain on the submission
                (including direct submission when no draft exists).
        """
        ...

    async def withdraw_assignment(
        self,
        assignment_id: str,
    ) -> AssignmentSubmissionResult:
        """Withdraw an already submitted assignment back into editable draft state.

        Attachments and content from the submission are preserved, and ee-class removes
        the delete-draft button after withdrawal (``can_delete_draft=False``).

        Args:
            assignment_id: Target assignment identifier (ASCII digit string, e.g. ``"12345"``).

        Returns:
            ``AssignmentSubmissionResult`` with ``action=AssignmentSubmissionAction.WITHDRAW``,
            ``status=AssignmentStatus.DRAFTED``, and ``can_delete_draft=False``.

        Raises:
            AuthenticationError: Not logged in or credentials invalid.
            SessionExpiredError: Session expired and re-authentication failed.
            AssignmentNotEditableError: Assignment is not currently withdrawable (e.g. not
                submitted, past deadline, graded, or locked).
            NotGroupLeaderError: Group assignment and the current user is not the leader.
        """
        ...

    async def delete_assignment_draft(
        self,
        assignment_id: str,
    ) -> AssignmentSubmissionResult:
        """Delete the current assignment draft immediately without an extra confirmation parameter.

        Args:
            assignment_id: Target assignment identifier (ASCII digit string, e.g. ``"12345"``).

        Returns:
            ``AssignmentSubmissionResult`` with
            ``action=AssignmentSubmissionAction.DELETE_DRAFT``,
            ``status=AssignmentStatus.NOT_SUBMITTED``, ``report_id=None``, ``title=None``,
            ``content=None``, ``attachments=[]``, and ``can_delete_draft=False``.

        Raises:
            AuthenticationError: Not logged in or credentials invalid.
            SessionExpiredError: Session expired and re-authentication failed.
            NotGroupLeaderError: Group assignment and the current user is not the leader.
            DraftNotDeletableError: Current page has no delete button (not submitted, already
                submitted, post-withdrawal draft, or closed/not editable).
        """
        ...

    async def close(self) -> None:
        """Release underlying HTTP/browser resources."""
        ...

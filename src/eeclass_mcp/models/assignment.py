"""Pydantic data model for course assignments."""

from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, Field, HttpUrl

from .submission import Submission


class AssignmentStatus(StrEnum):
    """Enumeration of possible assignment submission statuses."""

    NOT_SUBMITTED = "not_submitted"
    """The assignment has not been submitted."""
    DRAFTED = "drafted"
    """The assignment is being edited and has not been submitted."""
    SUBMITTED = "submitted"
    """The assignment has been submitted but not graded."""
    GRADED = "graded"
    """The assignment has been graded."""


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


class Assignment(Submission):
    """Represents an assignment or homework item in a course."""

    id: str = Field(..., description="Assignment identifier.")
    course_id: str = Field(..., description="Identifier of the course it belongs to.")
    title: str = Field(..., description="Assignment title.")
    due_at: AwareDatetime | None = Field(default=None, description="Submission deadline.")
    allow_late: bool | None = Field(
        default=None, description="Whether late submissions are allowed, if known."
    )
    status: AssignmentStatus | None = Field(
        default=None,
        description="Submission status (e.g. submitted, not_submitted, graded).",
    )
    score: float | None = Field(default=None, description="Score, if graded.")
    weight: float | None = Field(
        default=None, description="Grade weight as a fraction (5% is 0.05)."
    )
    submitted_count: int | None = Field(default=None, description="Number of submissions.")
    url: HttpUrl = Field(..., description="Direct URL to the assignment page.")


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

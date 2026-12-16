"""Pydantic data models for assignment submission actions (draft, submit, withdraw, delete)."""

from enum import StrEnum

from pydantic import Field

from .assignment import AssignmentStatus
from .submission import Submission


class ExistingAttachmentPolicy(StrEnum):
    """How to handle attachments already on an assignment when new files are uploaded."""

    KEEP_AND_ADD = "keep_and_add"
    """Keep the existing attachments and add the newly uploaded files."""
    REPLACE_ALL = "replace_all"
    """Delete the existing attachments and replace them with the newly uploaded files."""


class AssignmentSubmissionAction(StrEnum):
    """The action performed on an assignment submission."""

    SAVE_DRAFT = "save_draft"
    SUBMIT = "submit"
    WITHDRAW = "withdraw"
    DELETE_DRAFT = "delete_draft"


class AssignmentSubmissionResult(Submission):
    """Result of a save-draft, submit, withdraw, or delete-draft action on an assignment.

    Inherits ``title``, ``content``, and ``attachments`` from ``Submission``.
    """

    assignment_id: str = Field(..., description="Assignment identifier.")
    action: AssignmentSubmissionAction = Field(..., description="The action that was performed.")
    status: AssignmentStatus = Field(..., description="Assignment status after the action.")
    report_id: str | None = Field(
        default=None, description="Submission/report identifier, if any. None after deletion."
    )
    can_delete_draft: bool = Field(
        ..., description="Whether the current draft can still be deleted."
    )
    message: str = Field(..., description="Short human-readable status description.")

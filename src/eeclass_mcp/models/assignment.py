"""Pydantic data model for course assignments."""

from datetime import datetime
from enum import StrEnum

from pydantic import Field, HttpUrl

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


class Assignment(Submission):
    """Represents an assignment or homework item in a course."""

    id: str = Field(..., description="Assignment identifier.")
    course_id: str = Field(..., description="Identifier of the course it belongs to.")
    title: str = Field(..., description="Assignment title.")
    due_at: datetime | None = Field(default=None, description="Submission deadline.")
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

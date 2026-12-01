"""Pydantic data model shared by content written in the ee-class editor."""

from pydantic import BaseModel, Field

from .attachment import Attachment


class Submission(BaseModel):
    """
    A model representing a "submission". Things that can use embedded text editor like
    announcements, assignments, discussions and more should inherit this class.
    """

    title: str | None = Field(default=None, description="The title of the Submission.")
    content: str | None = Field(default=None, description="The content of the Submission.")
    attachments: list[Attachment] = Field(
        default_factory=list, description="List of attached files."
    )

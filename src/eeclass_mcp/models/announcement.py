"""Pydantic data model for course announcements."""

from datetime import datetime

from pydantic import Field, HttpUrl

from .submission import Submission


class Announcement(Submission):
    """Represents an announcement inside a course."""

    id: str = Field(..., description="Announcement identifier.")
    course_id: str = Field(..., description="Identifier of the course it belongs to.")
    title: str = Field(..., description="Announcement title.")
    author: str | None = Field(default=None, description="Author or publisher name.")
    published_at: datetime | None = Field(default=None, description="Publish date and time.")
    url: HttpUrl = Field(..., description="Direct URL to the announcement.")

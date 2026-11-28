"""Pydantic data models for course materials."""

from datetime import datetime
from enum import StrEnum

from pydantic import Field, HttpUrl

from .file import Attachment
from .submission import Submission


class MaterialType(StrEnum):
    """What a material actually contains when opened."""

    FILE = "file"
    """A downloadable main file, including built-in ee-class videos."""
    SLIDES = "slides"
    """Embedded slides."""
    PAGE = "page"
    """A text page with attachments or external links."""
    VIDEO = "video"
    """A YouTube video."""


class MaterialSource(StrEnum):
    """Where a material was found."""

    MATERIAL = "material"
    """The course material section."""
    ACTIVITY = "activity"
    """The course activities on the course homepage."""


class MaterialItem(Submission):
    """Represents a teaching material / lecture entry in a course."""

    id: str | None = Field(default=None, description="Material item identifier if available.")
    title: str = Field(..., description="Material title.")
    type: MaterialType = Field(..., description="Material type.")
    source: MaterialSource = Field(..., description="Where the material was found.")
    published_at: datetime | None = Field(default=None, description="Publish date and time.")
    url: HttpUrl | None = Field(default=None, description="Material page or video URL.")
    main_file: Attachment | None = Field(default=None, description="The directly uploaded file.")
    duration: str | None = Field(default=None, description="Video length (e.g. 23:26).")

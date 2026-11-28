"""Shared Pydantic models used across client, parsers, and MCP tools."""

from .announcement import Announcement
from .assignment import Assignment, AssignmentStatus
from .course import Course
from .download import DownloadedFile
from .material import Attachment, MaterialItem, MaterialSource, MaterialType
from .submission import Submission

__all__ = [
    "Announcement",
    "Assignment",
    "AssignmentStatus",
    "Attachment",
    "Course",
    "DownloadedFile",
    "MaterialItem",
    "MaterialSource",
    "MaterialType",
    "Submission",
]

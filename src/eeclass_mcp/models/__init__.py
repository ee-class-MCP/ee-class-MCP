"""Shared Pydantic models used across client, parsers, and MCP tools."""

from .announcement import Announcement
from .assignment import Assignment, AssignmentStatus
from .course import Course
from .discussion import Discussion, DiscussionBoard, DiscussionType, Post
from .download import DownloadedFile
from .event import Event, EventType
from .material import Attachment, MaterialItem, MaterialSource, MaterialType
from .quiz import Quiz
from .submission import Submission

__all__ = [
    "Announcement",
    "Assignment",
    "AssignmentStatus",
    "Attachment",
    "Course",
    "Discussion",
    "DiscussionBoard",
    "DiscussionType",
    "DownloadedFile",
    "Event",
    "EventType",
    "MaterialItem",
    "MaterialSource",
    "MaterialType",
    "Post",
    "Quiz",
    "Submission",
]

"""Shared Pydantic models used across client, parsers, and MCP tools."""

from .announcement import Announcement
from .assignment import (
    Assignment,
    AssignmentStatus,
    AssignmentSubmissionAction,
    AssignmentSubmissionResult,
    ExistingAttachmentPolicy,
    SubmissionAttachment,
)
from .attachment import Attachment
from .auth import AuthStatus, LoginResult, LogoutResult
from .course import Course
from .discussion import Discussion, DiscussionType, Post
from .download import DownloadedFile
from .event import Event, EventType
from .material import MaterialItem, MaterialSource, MaterialType
from .quiz import Quiz
from .submission import Submission

__all__ = [
    "Announcement",
    "Assignment",
    "AssignmentStatus",
    "AssignmentSubmissionAction",
    "AssignmentSubmissionResult",
    "Attachment",
    "AuthStatus",
    "LoginResult",
    "LogoutResult",
    "Course",
    "Discussion",
    "DiscussionType",
    "DownloadedFile",
    "Event",
    "EventType",
    "ExistingAttachmentPolicy",
    "MaterialItem",
    "MaterialSource",
    "MaterialType",
    "Post",
    "Quiz",
    "Submission",
    "SubmissionAttachment",
]

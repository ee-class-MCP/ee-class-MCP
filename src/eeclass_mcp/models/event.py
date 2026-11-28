"""Pydantic data models for upcoming dashboard events."""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field, HttpUrl


class EventType(StrEnum):
    """Type of an upcoming event on the dashboard."""

    HOMEWORK = "homework"
    """An assignment deadline."""
    EXAM = "exam"
    """A quiz or exam."""
    QUESTIONNAIRE = "questionnaire"
    """A questionnaire."""


class Event(BaseModel):
    """An upcoming deadline listed on the dashboard."""

    id: str = Field(..., description="ID of the item the event points to.")
    course_id: str = Field(..., description="Course ID.")
    title: str = Field(..., description="Event title.")
    type: EventType = Field(..., description="Event type.")
    due_at: datetime = Field(..., description="Deadline, UTC+8.")
    url: HttpUrl = Field(..., description="Full URL of the item.")

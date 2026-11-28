"""Pydantic data models for course discussions."""

from datetime import datetime
from enum import StrEnum
from typing import Self

from pydantic import BaseModel, Field, HttpUrl, model_validator

from .submission import Submission


class DiscussionType(StrEnum):
    """Where a discussion comes from."""

    COURSE = "course"
    """A thread in the course discussion board."""
    MATERIAL = "material"
    """A comment under a course material."""


class DiscussionBoard(StrEnum):
    """Tab of the course discussion board."""

    GENERAL = "general"
    """The general tab."""
    HOMEWORK = "homework"
    """The homework tab (`?type=homework`)."""
    TEAM = "team"
    """The team tab (`?type=team`)."""
    MATERIAL = "material"
    """The course material discussion tab."""


class Post(Submission):
    """One floor of a discussion thread."""

    floor: int = Field(..., description="Floor number, 0 is the original post.")
    title: None = Field(default=None, description="Posts never have a title.")
    author: str = Field(..., description="Author name.")
    posted_at: datetime | None = Field(default=None, description="Post time, UTC+8.")
    likes: int = Field(default=0, description="Number of likes.")


class Discussion(BaseModel):
    """A discussion thread or a comment under a course material."""

    id: str = Field(..., description="Discussion ID.")
    course_id: str = Field(..., description="Course ID.")
    type: DiscussionType = Field(..., description="Discussion type.")
    board: DiscussionBoard = Field(..., description="Discussion board tab.")
    title: str | None = Field(
        default=None, description="Thread title, empty for material comments."
    )
    reply_count: int = Field(..., description="Number of replies.")
    last_post_at: datetime | None = Field(
        default=None, description="Time of the latest post, UTC+8."
    )
    last_poster: str | None = Field(default=None, description="Author of the latest post.")
    url: HttpUrl = Field(..., description="Full URL of the discussion.")
    material_id: str | None = Field(
        default=None, description="Material ID, required for material comments."
    )
    posts: list[Post] = Field(
        default_factory=list,
        description="Posts in the thread, empty when only the list was read.",
    )

    @model_validator(mode="after")
    def check_material_fields(self) -> Self:
        is_material_type = self.type is DiscussionType.MATERIAL
        is_material_board = self.board is DiscussionBoard.MATERIAL
        if is_material_type != is_material_board:
            raise ValueError("board must be material if and only if type is material")
        if is_material_type and self.material_id is None:
            raise ValueError("material_id is required when type is material")
        return self

"""Pydantic data model for courses."""

from pydantic import BaseModel, Field, HttpUrl


class Course(BaseModel):
    """Represents a course on NCU ee-class."""

    id: str = Field(..., description="Course identifier on ee-class.")
    code: str = Field(..., min_length=1, description="Course code (e.g. CE2013*).")
    name: str = Field(..., min_length=1, description="Course title.")
    instructor: list[str] = Field(default_factory=list, description="Course instructor names.")
    semester: str | None = Field(default=None, description="Academic semester (e.g. 1151).")
    url: HttpUrl = Field(..., description="Course homepage URL.")

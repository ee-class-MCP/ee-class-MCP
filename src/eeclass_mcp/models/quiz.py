"""Pydantic data model for course quizzes."""

from pydantic import AwareDatetime, BaseModel, Field, HttpUrl


class Quiz(BaseModel):
    """A quiz in a course."""

    id: str = Field(..., description="Quiz ID.")
    course_id: str = Field(..., description="Course ID.")
    title: str = Field(..., description="Quiz title.")
    due_at: AwareDatetime | None = Field(default=None, description="Deadline, UTC+8.")
    score: float | None = Field(default=None, description="Score received.")
    start_at: AwareDatetime | None = Field(
        default=None, description="Start of the quiz period, UTC+8."
    )
    end_at: AwareDatetime | None = Field(default=None, description="End of the quiz period, UTC+8.")
    weight: float | None = Field(
        default=None, description="Grade weight as a fraction, 5% is 0.05."
    )
    full_score: float | None = Field(default=None, description="Maximum score.")
    pass_score: float | None = Field(default=None, description="Passing score.")
    url: HttpUrl = Field(..., description="Full URL of the quiz.")

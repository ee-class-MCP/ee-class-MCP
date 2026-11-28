"""Tests for the Course model (docs section 3.1)."""

import pytest
from pydantic import ValidationError

from eeclass_mcp.models.course import Course

EXAMPLE = {
    "id": "40286",
    "code": "CE3006*",
    "name": "編譯器 Compiler",
    "instructor": ["王老師", "李老師"],
    "semester": None,
    "url": "https://ncueeclass.ncu.edu.tw/course/40286",
}


def test_example_json_round_trip():
    course = Course(**EXAMPLE)

    assert course.model_dump(mode="json") == EXAMPLE


def test_int_id_rejected():
    with pytest.raises(ValidationError):
        Course(
            id=40286,
            code="CE3006*",
            name="編譯器 Compiler",
            url="https://ncueeclass.ncu.edu.tw/course/40286",
        )


def test_defaults():
    course = Course(
        id="40286",
        code="CE3006*",
        name="編譯器 Compiler",
        url="https://ncueeclass.ncu.edu.tw/course/40286",
    )

    assert course.instructor == []
    assert course.semester is None


def test_url_required_and_absolute():
    with pytest.raises(ValidationError):
        Course(id="40286", code="CE3006*", name="編譯器 Compiler")
    with pytest.raises(ValidationError):
        Course(id="40286", code="CE3006*", name="編譯器 Compiler", url="/course/40286")


def test_field_types():
    course = Course(**{**EXAMPLE, "semester": "1151"})

    assert type(course.semester) is str
    assert course.semester == "1151"

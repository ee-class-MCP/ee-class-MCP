"""Tests for the Quiz model (docs section 3.8)."""

from datetime import datetime, timedelta

import pytest
from pydantic import HttpUrl, ValidationError

import eeclass_mcp.models

EXAMPLE = {
    "id": "13384",
    "course_id": "40286",
    "title": "HW2",
    "due_at": "2026-11-18T23:59:00+08:00",
    "score": 85.0,
    "start_at": "2026-11-18T00:00:00+08:00",
    "end_at": "2026-11-18T23:59:00+08:00",
    "weight": 0.0,
    "full_score": 100.0,
    "pass_score": 60.0,
    "url": "https://ncueeclass.ncu.edu.tw/course/exam/13384",
}

REQUIRED = {
    "id": "13384",
    "course_id": "40286",
    "title": "HW2",
    "url": "https://ncueeclass.ncu.edu.tw/course/exam/13384",
}


def test_example_json_round_trip():
    from eeclass_mcp.models import quiz as quiz_module

    quiz = quiz_module.Quiz(**EXAMPLE)

    assert quiz.model_dump(mode="json") == EXAMPLE


def test_field_types():
    from eeclass_mcp.models import quiz as quiz_module

    quiz = quiz_module.Quiz(**EXAMPLE)

    for value in (quiz.due_at, quiz.start_at, quiz.end_at):
        assert isinstance(value, datetime)
        assert value.utcoffset() == timedelta(hours=8)
    assert type(quiz.score) is float
    assert type(quiz.weight) is float
    assert type(quiz.full_score) is float
    assert type(quiz.pass_score) is float
    assert isinstance(quiz.url, HttpUrl)


def test_defaults():
    from eeclass_mcp.models import quiz as quiz_module

    quiz = quiz_module.Quiz(**REQUIRED)

    assert quiz.due_at is None
    assert quiz.score is None
    assert quiz.start_at is None
    assert quiz.end_at is None
    assert quiz.weight is None
    assert quiz.full_score is None
    assert quiz.pass_score is None


def test_decimal_score():
    from eeclass_mcp.models import quiz as quiz_module

    quiz = quiz_module.Quiz(**REQUIRED, score=92.6)

    assert quiz.score == 92.6


@pytest.mark.parametrize("field", ["id", "course_id", "title", "url"])
def test_required_fields(field):
    from eeclass_mcp.models import quiz as quiz_module

    quiz_class = quiz_module.Quiz
    data = {key: value for key, value in REQUIRED.items() if key != field}

    with pytest.raises(ValidationError) as error:
        quiz_class(**data)

    assert [e["loc"] for e in error.value.errors()] == [(field,)]


def test_rejects_relative_url():
    from eeclass_mcp.models import quiz as quiz_module

    quiz_class = quiz_module.Quiz

    with pytest.raises(ValidationError):
        quiz_class(**{**REQUIRED, "url": "/course/exam/13384"})


def test_exported():
    assert "Quiz" in eeclass_mcp.models.__all__

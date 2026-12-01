"""Every time field must carry a timezone (docs section 2)."""

from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError

import eeclass_mcp.models

CASES = [
    (
        "Announcement",
        "published_at",
        {
            "id": "174798",
            "course_id": "40286",
            "title": "期末考範圍",
            "url": "https://ncueeclass.ncu.edu.tw/bulletin/content/?id=174798&pageId=course.40286",
        },
    ),
    (
        "Assignment",
        "due_at",
        {
            "id": "73772",
            "course_id": "40286",
            "title": "BA1 code上傳區",
            "url": "https://ncueeclass.ncu.edu.tw/course/homework/73772",
        },
    ),
    (
        "MaterialItem",
        "published_at",
        {"title": "chap7-60-end", "type": "file", "source": "material"},
    ),
    (
        "Event",
        "due_at",
        {
            "id": "75167",
            "course_id": "40286",
            "title": "Final Project 繳交區",
            "type": "homework",
            "url": "https://ncueeclass.ncu.edu.tw/course/homework/75167",
        },
    ),
    (
        "Quiz",
        "due_at",
        {
            "id": "13384",
            "course_id": "40286",
            "title": "HW2",
            "url": "https://ncueeclass.ncu.edu.tw/course/exam/13384",
        },
    ),
    (
        "Quiz",
        "start_at",
        {
            "id": "13384",
            "course_id": "40286",
            "title": "HW2",
            "url": "https://ncueeclass.ncu.edu.tw/course/exam/13384",
        },
    ),
    (
        "Quiz",
        "end_at",
        {
            "id": "13384",
            "course_id": "40286",
            "title": "HW2",
            "url": "https://ncueeclass.ncu.edu.tw/course/exam/13384",
        },
    ),
    (
        "Discussion",
        "last_post_at",
        {
            "id": "279644",
            "course_id": "40285",
            "type": "material",
            "reply_count": 0,
            "url": "https://ncueeclass.ncu.edu.tw/media/doc/249841#cmt279644",
            "material_id": "249841",
        },
    ),
    ("Post", "posted_at", {"floor": 0, "author": "同學A"}),
]

CASE_IDS = [f"{model}.{field}" for model, field, _ in CASES]

all_cases = pytest.mark.parametrize(("model_name", "field", "required"), CASES, ids=CASE_IDS)


def build(model_name, field, required, value):
    model = getattr(eeclass_mcp.models, model_name)
    return model(**required, **{field: value})


def assert_rejected_as_naive(model_name, field, required, value):
    with pytest.raises(ValidationError) as error:
        build(model_name, field, required, value)

    assert [item["loc"] for item in error.value.errors()] == [(field,)]
    assert error.value.errors()[0]["type"] == "timezone_aware"


def test_case_count():
    assert len(CASES) == 9


@all_cases
def test_naive_string_rejected(model_name, field, required):
    assert_rejected_as_naive(model_name, field, required, "2026-12-31T23:59:00")


@all_cases
def test_naive_datetime_rejected(model_name, field, required):
    assert_rejected_as_naive(model_name, field, required, datetime(2026, 12, 31, 23, 59))


@all_cases
def test_date_only_rejected(model_name, field, required):
    with pytest.raises(ValidationError) as error:
        build(model_name, field, required, "2026-12-31")

    assert [item["loc"] for item in error.value.errors()] == [(field,)]


@all_cases
def test_aware_string_accepted(model_name, field, required):
    value = getattr(build(model_name, field, required, "2026-12-31T23:59:00+08:00"), field)

    assert isinstance(value, datetime)
    assert value.utcoffset() == timedelta(hours=8)


@all_cases
def test_other_timezone_kept(model_name, field, required):
    value = getattr(build(model_name, field, required, "2026-12-31T15:59:00Z"), field)

    assert value.utcoffset() == timedelta(0)


@pytest.mark.parametrize(
    ("model_name", "field", "required"),
    [case for case in CASES if case[:2] != ("Event", "due_at")],
    ids=[case_id for case_id in CASE_IDS if case_id != "Event.due_at"],
)
def test_optional_none(model_name, field, required):
    model = getattr(eeclass_mcp.models, model_name)

    assert getattr(model(**required), field) is None

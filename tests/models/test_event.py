"""Tests for the Event model (docs section 3.7)."""

from datetime import datetime, timedelta

import pytest
from pydantic import HttpUrl, ValidationError

import eeclass_mcp.models

EXAMPLE = {
    "id": "75167",
    "course_id": "40286",
    "title": "Final Project 繳交區",
    "type": "homework",
    "due_at": "2026-12-31T23:59:59+08:00",
    "url": "https://ncueeclass.ncu.edu.tw/course/homework/75167",
}


def test_example_json_round_trip():
    from eeclass_mcp.models import event as event_module

    event = event_module.Event(**EXAMPLE)

    assert event.model_dump(mode="json") == EXAMPLE


def test_field_types():
    from eeclass_mcp.models import event as event_module

    event = event_module.Event(**EXAMPLE)

    assert isinstance(event.due_at, datetime)
    assert event.due_at.utcoffset() == timedelta(hours=8)
    assert isinstance(event.url, HttpUrl)
    assert isinstance(event.type, event_module.EventType)
    assert type(event.id) is str
    assert type(event.course_id) is str


def test_event_type_values():
    from eeclass_mcp.models import event as event_module

    values = {event_type.value for event_type in event_module.EventType}

    assert values == {"homework", "exam", "questionnaire"}
    with pytest.raises(ValidationError):
        event_module.Event(**{**EXAMPLE, "type": "quiz"})


@pytest.mark.parametrize("field", ["id", "course_id", "title", "type", "due_at", "url"])
def test_required_fields(field):
    from eeclass_mcp.models import event as event_module

    event_class = event_module.Event
    data = {key: value for key, value in EXAMPLE.items() if key != field}

    with pytest.raises(ValidationError) as error:
        event_class(**data)

    assert [e["loc"] for e in error.value.errors()] == [(field,)]


@pytest.mark.parametrize(("field", "value"), [("url", "/course/homework/75167"), ("id", 75167)])
def test_rejects_relative_url_and_int_id(field, value):
    from eeclass_mcp.models import event as event_module

    event_class = event_module.Event

    with pytest.raises(ValidationError):
        event_class(**{**EXAMPLE, field: value})


def test_exported():
    assert {"Event", "EventType"} <= set(eeclass_mcp.models.__all__)

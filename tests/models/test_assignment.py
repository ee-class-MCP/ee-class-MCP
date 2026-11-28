"""Tests for the Assignment model (docs section 3.3)."""

from datetime import datetime, timedelta

import pytest
from pydantic import HttpUrl, ValidationError

import eeclass_mcp.models
from eeclass_mcp.models.assignment import Assignment, AssignmentStatus
from eeclass_mcp.models.submission import Submission

EXAMPLE = {
    "id": "73772",
    "course_id": "40286",
    "title": "BA1 code上傳區",
    "content": "請上傳 .l 檔與執行結果截圖，檔名格式為學號_BA1。",
    "due_at": "2026-10-15T13:00:00+08:00",
    "allow_late": False,
    "status": "graded",
    "score": 90.0,
    "weight": 0.05,
    "submitted_count": 34,
    "url": "https://ncueeclass.ncu.edu.tw/course/homework/73772",
    "attachments": [],
}

REQUIRED = {
    "id": "73772",
    "course_id": "40286",
    "title": "BA1 code上傳區",
    "url": "https://ncueeclass.ncu.edu.tw/course/homework/73772",
}


def test_example_json_round_trip():
    assignment = Assignment(**EXAMPLE)

    assert assignment.model_dump(mode="json") == EXAMPLE


def test_inherits_submission_only():
    assert Assignment.__bases__ == (Submission,)
    assert "download_files" not in Assignment.model_fields
    assert "description" not in Assignment.model_fields


def test_defaults():
    assignment = Assignment(**REQUIRED)

    assert assignment.content is None
    assert assignment.due_at is None
    assert assignment.allow_late is None
    assert assignment.status is None
    assert assignment.score is None
    assert assignment.weight is None
    assert assignment.submitted_count is None


def test_status_four_values():
    assert {status.value for status in AssignmentStatus} == {
        "not_submitted",
        "drafted",
        "submitted",
        "graded",
    }
    with pytest.raises(ValidationError):
        Assignment(**REQUIRED, status="not_started")
    with pytest.raises(ValidationError):
        Assignment(**REQUIRED, status="missed")


def test_exported():
    assert "AssignmentStatus" in eeclass_mcp.models.__all__


def test_field_types():
    assignment = Assignment(**EXAMPLE)

    assert isinstance(assignment.due_at, datetime)
    assert assignment.due_at.utcoffset() == timedelta(hours=8)
    assert isinstance(assignment.url, HttpUrl)
    assert type(assignment.allow_late) is bool
    assert type(assignment.score) is float
    assert type(assignment.submitted_count) is int

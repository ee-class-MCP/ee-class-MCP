"""Tests for the Announcement model (docs section 3.2)."""

from datetime import datetime, timedelta

import pytest
from pydantic import HttpUrl, ValidationError

from eeclass_mcp.models.announcement import Announcement
from eeclass_mcp.models.submission import Submission

EXAMPLE = {
    "id": "174798",
    "course_id": "40286",
    "title": "期末考範圍",
    "author": "王老師",
    "published_at": "2026-11-20T00:00:00+08:00",
    "content": "期末考範圍為 Ch05～Ch07，考古題請見這裡（https://example.com/past-exam）。",
    "url": "https://ncueeclass.ncu.edu.tw/bulletin/content/?id=174798&pageId=course.40286",
    "attachments": [],
}

REQUIRED = {
    "id": "174798",
    "course_id": "40286",
    "title": "期末考範圍",
    "url": "https://ncueeclass.ncu.edu.tw/bulletin/content/?id=174798&pageId=course.40286",
}


def test_example_json_round_trip():
    announcement = Announcement(**EXAMPLE)

    assert announcement.model_dump(mode="json") == EXAMPLE


def test_inherits_submission_only():
    assert Announcement.__bases__ == (Submission,)
    assert "download_files" not in Announcement.model_fields


@pytest.mark.parametrize("missing", ["course_id", "title", "url"])
def test_required_fields(missing):
    data = dict(REQUIRED)
    del data[missing]

    with pytest.raises(ValidationError) as error:
        Announcement(**data)

    assert [item["loc"] for item in error.value.errors()] == [(missing,)]


def test_defaults():
    announcement = Announcement(**REQUIRED)

    assert announcement.author is None
    assert announcement.published_at is None
    assert announcement.content is None
    assert announcement.attachments == []


def test_field_types():
    announcement = Announcement(**EXAMPLE)

    assert isinstance(announcement.published_at, datetime)
    assert announcement.published_at.utcoffset() == timedelta(hours=8)
    assert isinstance(announcement.url, HttpUrl)

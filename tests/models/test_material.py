"""Tests for the MaterialItem model (docs section 3.4)."""

from datetime import datetime, timedelta

import pytest
from pydantic import HttpUrl, ValidationError

import eeclass_mcp.models
from eeclass_mcp.models.attachment import Attachment
from eeclass_mcp.models.material import MaterialItem, MaterialSource, MaterialType
from eeclass_mcp.models.submission import Submission

EXAMPLE = {
    "id": "257177",
    "title": "chap7-60-end",
    "type": "file",
    "source": "material",
    "published_at": "2026-11-20T16:10:06+08:00",
    "url": "https://ncueeclass.ncu.edu.tw/media/doc/257177",
    "content": None,
    "main_file": None,
    "attachments": [],
    "duration": "23:26",
}

ATTACHMENT_EXAMPLE = {
    "id": "2793904",
    "filename": "ch07.pdf",
    "download_url": "https://ncueeclass.ncu.edu.tw/filedownload/2793904",
    "file_size": "1.5 MB",
}

REQUIRED = {"title": "chap7-60-end", "type": "file", "source": "material"}


def test_example_json_round_trip():
    material = MaterialItem(**EXAMPLE)

    assert material.model_dump(mode="json") == EXAMPLE


def test_enum_values():
    from eeclass_mcp.models import material as material_module

    assert {item.value for item in material_module.MaterialType} == {
        "file",
        "slides",
        "page",
        "video",
    }
    assert {item.value for item in material_module.MaterialSource} == {"material", "activity"}


def test_optional_id_and_url():
    material = MaterialItem(id=None, url=None, title="Week 3", type="video", source="activity")

    assert material.id is None
    assert material.url is None


@pytest.mark.parametrize("missing", ["title", "type", "source"])
def test_required_fields(missing):
    data = dict(REQUIRED)
    del data[missing]

    with pytest.raises(ValidationError) as error:
        MaterialItem(**data)

    assert [item["loc"] for item in error.value.errors()] == [(missing,)]


def test_inherits_submission_no_category():
    assert MaterialItem.__bases__ == (Submission,)
    assert "category" not in MaterialItem.model_fields


def test_main_file_dump_matches_example():
    material = MaterialItem(**REQUIRED, main_file=Attachment(**ATTACHMENT_EXAMPLE))

    assert material.model_dump(mode="json")["main_file"] == ATTACHMENT_EXAMPLE


def test_exported():
    assert "MaterialType" in eeclass_mcp.models.__all__
    assert "MaterialSource" in eeclass_mcp.models.__all__


def test_field_types():
    material = MaterialItem(**EXAMPLE)

    assert isinstance(material.published_at, datetime)
    assert material.published_at.utcoffset() == timedelta(hours=8)
    assert isinstance(material.url, HttpUrl)
    assert isinstance(material.type, MaterialType)
    assert isinstance(material.source, MaterialSource)

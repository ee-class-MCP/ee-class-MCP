"""Tests for the DownloadedFile model (docs section 3.6)."""

import pytest
from pydantic import HttpUrl, ValidationError

from eeclass_mcp.models.download import DownloadedFile
from eeclass_mcp.models.file import Attachment

EXAMPLE = {
    "filename": "ch07.pdf",
    "saved_path": "/home/student/eeclass-downloads/ch07.pdf",
    "size_bytes": 1544029,
    "content_type": "application/pdf",
    "source_url": "https://ncueeclass.ncu.edu.tw/filedownload/2793904",
}


def test_example_json_round_trip():
    downloaded = DownloadedFile(**EXAMPLE)

    assert downloaded.model_dump(mode="json") == EXAMPLE


def test_not_attachment():
    assert not issubclass(DownloadedFile, Attachment)
    assert set(DownloadedFile.model_fields) == {
        "filename",
        "saved_path",
        "size_bytes",
        "content_type",
        "source_url",
    }


def test_size_and_content_type():
    with pytest.raises(ValidationError) as error:
        DownloadedFile(**{**EXAMPLE, "size_bytes": -1})
    assert [item["loc"] for item in error.value.errors()] == [("size_bytes",)]

    data = dict(EXAMPLE)
    del data["content_type"]
    assert DownloadedFile(**data).content_type is None


def test_field_types():
    downloaded = DownloadedFile(**EXAMPLE)

    assert isinstance(downloaded.source_url, HttpUrl)
    assert type(downloaded.size_bytes) is int

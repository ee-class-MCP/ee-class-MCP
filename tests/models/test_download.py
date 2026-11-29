"""Tests for the DownloadedFile model (docs section 3.6)."""

from pathlib import Path

import pytest
from pydantic import HttpUrl, ValidationError

from eeclass_mcp.models.attachment import Attachment
from eeclass_mcp.models.download import DownloadedFile

EXAMPLE = {
    "saved_path": "/home/student/eeclass-downloads/ch07.pdf",
    "size_bytes": 1544029,
    "content_type": "application/pdf",
    "source_url": "https://ncueeclass.ncu.edu.tw/filedownload/2793904",
}


def test_example_json_round_trip():
    downloaded = DownloadedFile(**EXAMPLE)

    # The JSON path uses the separator of the current operating system.
    expected = {**EXAMPLE, "saved_path": str(Path("/home/student/eeclass-downloads/ch07.pdf"))}
    assert downloaded.model_dump(mode="json") == expected


def test_not_attachment():
    assert not issubclass(DownloadedFile, Attachment)
    assert set(DownloadedFile.model_fields) == {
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
    assert isinstance(downloaded.saved_path, Path)
    assert downloaded.saved_path.name == "ch07.pdf"


def test_extra_filename_ignored():
    downloaded = DownloadedFile(**EXAMPLE, filename="ch07.pdf")

    assert not hasattr(downloaded, "filename")
    assert "filename" not in downloaded.model_dump(mode="json")


def test_saved_path_required():
    data = dict(EXAMPLE)
    del data["saved_path"]

    with pytest.raises(ValidationError) as error:
        DownloadedFile(**data)

    assert [item["loc"] for item in error.value.errors()] == [("saved_path",)]

"""Tests for the Attachment model (docs section 3.5)."""

import pytest
from pydantic import ValidationError

from eeclass_mcp.models.file import Attachment

EXAMPLE = {
    "id": "2793904",
    "filename": "ch07.pdf",
    "download_url": "https://ncueeclass.ncu.edu.tw/filedownload/2793904",
    "file_size": "1.5 MB",
}


def test_example_json_round_trip():
    attachment = Attachment(**EXAMPLE)

    assert attachment.model_dump(mode="json") == EXAMPLE


def test_optional_fields_default_none():
    attachment = Attachment(
        filename="ch07.pdf",
        download_url="https://ncueeclass.ncu.edu.tw/filedownload/2793904",
    )

    assert attachment.id is None
    assert attachment.file_size is None


def test_download_url_required_and_absolute():
    with pytest.raises(ValidationError):
        Attachment(filename="ch07.pdf")
    with pytest.raises(ValidationError):
        Attachment(filename="ch07.pdf", download_url="/filedownload/2793904")


def test_fields_exact():
    assert set(Attachment.model_fields) == {"id", "filename", "download_url", "file_size"}

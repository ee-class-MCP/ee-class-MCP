"""Tests for the Attachment model (docs section 3.5)."""

import importlib.util
from pathlib import Path

import pytest
from pydantic import ValidationError

import eeclass_mcp.models
from eeclass_mcp.models.attachment import Attachment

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


def test_module_location():
    assert Attachment.__module__ == "eeclass_mcp.models.attachment"


def test_old_module_removed():
    assert importlib.util.find_spec("eeclass_mcp.models.file") is None


def test_models_sources_import_attachment():
    folder = Path(eeclass_mcp.models.__file__).parent
    sources = {path.name: path.read_text(encoding="utf-8") for path in folder.glob("*.py")}

    assert [name for name, text in sources.items() if "from .file" in text] == []
    assert "from .attachment import Attachment" in sources["__init__.py"]


def test_tests_import_attachment():
    # Concatenated so this file does not match itself.
    old_import = "eeclass_mcp.models." + "file import"
    paths = Path(__file__).parent.glob("*.py")

    assert [path.name for path in paths if old_import in path.read_text(encoding="utf-8")] == []


def test_material_module_still_exposes_attachment():
    from eeclass_mcp.models import material as material_module

    assert material_module.Attachment is eeclass_mcp.models.Attachment

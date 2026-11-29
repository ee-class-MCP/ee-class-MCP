"""Tests for the Submission model (docs section 3.0)."""

import eeclass_mcp.models
from eeclass_mcp.models.attachment import Attachment
from eeclass_mcp.models.submission import Submission

ATTACHMENT_EXAMPLE = {
    "id": "2793904",
    "filename": "ch07.pdf",
    "download_url": "https://ncueeclass.ncu.edu.tw/filedownload/2793904",
    "file_size": "1.5 MB",
}


def test_defaults():
    submission = Submission()

    assert submission.title is None
    assert submission.content is None
    assert submission.attachments == []


def test_title_not_excluded():
    submission = Submission(title="期末考範圍")

    assert submission.model_dump(mode="json")["title"] == "期末考範圍"


def test_attachment_dump_matches_example():
    submission = Submission(attachments=[Attachment(**ATTACHMENT_EXAMPLE)])

    assert submission.model_dump(mode="json")["attachments"][0] == ATTACHMENT_EXAMPLE


def test_attachments_not_shared():
    first = Submission()
    second = Submission()

    first.attachments.append(Attachment(**ATTACHMENT_EXAMPLE))

    assert second.attachments == []


def test_exported():
    assert "Submission" in eeclass_mcp.models.__all__

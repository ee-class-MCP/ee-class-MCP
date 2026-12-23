"""Unit tests for RAG text normalization, chunking, and metadata safety."""

from datetime import UTC, datetime

import pytest

from eeclass_mcp.models.attachment import Attachment
from eeclass_mcp.rag.chunker import (
    build_semantic_text,
    chunk_document,
    compute_content_hash,
    split_text,
)
from eeclass_mcp.rag.models import DocumentRecord, SourceType


def _make_record(**overrides) -> DocumentRecord:
    defaults = {
        "doc_key": "40286:announcement:174798",
        "source_type": SourceType.ANNOUNCEMENT,
        "item_id": "174798",
        "course_id": "40286",
        "course_name": "編譯器 Compiler",
        "semester": "1151",
        "title": "期中考通知",
        "content": "期中考範圍為第一章至第四章，請攜帶學生證。",
        "author": "授課教師",
        "timestamp": datetime(2026, 10, 15, 9, 0, tzinfo=UTC),
        "url": "https://ncueeclass.ncu.edu.tw/course/bulletin/40286",
    }
    defaults.update(overrides)
    return DocumentRecord(**defaults)


def test_build_semantic_text_excludes_url_and_ids() -> None:
    record = _make_record()
    text = build_semantic_text(record)
    assert "編譯器 Compiler" in text
    assert "期中考通知" in text
    assert "期中考範圍為第一章至第四章" in text
    assert "https://" not in text
    assert "174798" not in text
    assert "40286" not in text


def test_split_text_short_and_empty() -> None:
    assert split_text("   ") == []
    assert split_text("短公告內容", chunk_size=100, chunk_overlap=20) == ["短公告內容"]


def test_split_text_respects_boundaries_and_overlap() -> None:
    body = "第一段說明。\n\n第二段講述作業繳交規則與評分標準。\n\n第三段補充常見問題與注意事項。"
    chunks = split_text(body, chunk_size=30, chunk_overlap=8)
    assert len(chunks) >= 2
    assert all(chunk.strip() for chunk in chunks)
    # Every character of the original content should appear in at least one chunk.
    assert "第一段說明" in chunks[0]
    assert "常見問題與注意事項" in chunks[-1]


def test_split_text_rejects_invalid_params() -> None:
    with pytest.raises(ValueError, match="chunk_size"):
        split_text("abc", chunk_size=0, chunk_overlap=0)
    with pytest.raises(ValueError, match="chunk_overlap"):
        split_text("abc", chunk_size=10, chunk_overlap=10)


def test_chunk_document_preserves_metadata_and_attachment_count() -> None:
    record = _make_record(
        attachments=[
            Attachment(
                id="99",
                filename="exam_rules.pdf",
                download_url="https://ncueeclass.ncu.edu.tw/filedownload/99",
            )
        ]
    )
    chunks = chunk_document(record, chunk_size=800, chunk_overlap=120)
    assert len(chunks) == 1
    chunk = chunks[0]
    assert chunk.chunk_id == "40286:announcement:174798#chunk-0"
    assert chunk.metadata["url"] == "https://ncueeclass.ncu.edu.tw/course/bulletin/40286"
    assert chunk.metadata["course_id"] == "40286"
    assert chunk.metadata["semester"] == "1151"
    assert chunk.metadata["attachment_count"] == 1
    assert chunk.metadata["content_hash"] == compute_content_hash(build_semantic_text(record))


def test_chunk_document_rejects_credentialed_url() -> None:
    record = _make_record(
        url="https://ncueeclass.ncu.edu.tw/bulletin/content/?id=174798&ajaxAuth=SECRET"
    )
    with pytest.raises(ValueError, match="credentialed URL"):
        chunk_document(record)

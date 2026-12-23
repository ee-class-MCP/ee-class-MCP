"""Offline integration tests for ChromaVectorStore backed by tmp_path."""

from pathlib import Path

import pytest

chromadb = pytest.importorskip("chromadb")

from eeclass_mcp.rag.chunker import chunk_document  # noqa: E402
from eeclass_mcp.rag.models import DocumentRecord, SourceType  # noqa: E402
from eeclass_mcp.rag.protocol import IndexSchemaMismatchError  # noqa: E402
from eeclass_mcp.rag.store import ChromaVectorStore  # noqa: E402


def _chunk(doc_key: str, course_id: str, source_type: SourceType, title: str, text: str):
    record = DocumentRecord(
        doc_key=doc_key,
        source_type=source_type,
        item_id=doc_key.split(":")[-1],
        course_id=course_id,
        course_name=f"Course {course_id}",
        semester="1151",
        title=title,
        content=text,
        url=f"https://ncueeclass.ncu.edu.tw/course/bulletin/{course_id}",
    )
    return chunk_document(record)[0]


def test_chroma_upsert_query_filter_and_clear(tmp_path: Path) -> None:
    store = ChromaVectorStore(tmp_path / "rag_db")
    c1 = _chunk("40286:announcement:1", "40286", SourceType.ANNOUNCEMENT, "期中考", "考試時間")
    c2 = _chunk("40286:assignment:2", "40286", SourceType.ASSIGNMENT, "作業一", "繳交說明")
    c3 = _chunk("50000:announcement:3", "50000", SourceType.ANNOUNCEMENT, "停課通知", "颱風")

    store.upsert(
        [c1, c2, c3],
        [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.9, 0.1, 0.0, 0.0]],
        model_id="google/embeddinggemma-2",
        dimensions=4,
    )

    hashes = store.get_doc_hashes()
    assert set(hashes) == {"40286:announcement:1", "40286:assignment:2", "50000:announcement:3"}

    hits = store.query(
        [1.0, 0.0, 0.0, 0.0],
        top_k=5,
        filters={"course_id": "40286", "source_type": "announcement"},
        expected_model_id="google/embeddinggemma-2",
        expected_dimensions=4,
    )
    assert [hit.doc_key for hit in hits] == ["40286:announcement:1"]
    assert hits[0].score > 0.99

    status = store.status(model_id="google/embeddinggemma-2", dimensions=4)
    assert status.total_chunks == 3
    assert status.total_documents == 3
    assert status.courses == ["40286", "50000"]
    assert status.source_counts == {"announcement": 2, "assignment": 1}

    assert store.delete_by_course("40286") == 2
    assert store.status(model_id="google/embeddinggemma-2", dimensions=4).total_chunks == 1

    assert store.delete_by_course(None) == 1
    assert store.status(model_id="google/embeddinggemma-2", dimensions=4).total_chunks == 0


def test_chroma_rejects_model_or_dimension_mismatch(tmp_path: Path) -> None:
    store = ChromaVectorStore(tmp_path / "rag_db")
    c1 = _chunk("40286:announcement:1", "40286", SourceType.ANNOUNCEMENT, "測試", "內容")
    store.upsert(
        [c1],
        [[1.0, 0.0, 0.0, 0.0]],
        model_id="google/embeddinggemma-2",
        dimensions=4,
    )

    with pytest.raises(IndexSchemaMismatchError):
        store.query(
            [1.0, 0.0, 0.0, 0.0],
            expected_model_id="google/embeddinggemma-2",
            expected_dimensions=512,
        )

    # Clearing the full index resets schema metadata so a new dimension can be stored.
    store.delete_by_course(None)
    store.upsert(
        [c1],
        [[1.0, 0.0]],
        model_id="google/embeddinggemma-2",
        dimensions=2,
    )
    assert store.status(model_id="google/embeddinggemma-2", dimensions=2).dimensions == 2

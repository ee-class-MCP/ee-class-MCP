"""Offline tests for the incremental RAG indexing pipeline."""

import math
from pathlib import Path

import pytest

from eeclass_mcp.config import Settings
from eeclass_mcp.models.attachment import Attachment
from eeclass_mcp.models.download import DownloadedFile
from eeclass_mcp.rag.extractors import AttachmentExtractorRegistry
from eeclass_mcp.rag.models import (
    DocumentChunk,
    DocumentRecord,
    ExtractedContent,
    ExtractedImageItem,
    ExtractedTextSegment,
    IndexStatus,
    SearchResult,
    SourceType,
)
from eeclass_mcp.rag.pipeline import RagIndexingPipeline, RagService
from eeclass_mcp.rag.protocol import RagError

FIXTURES = Path(__file__).parent.parent / "fixtures"
BASE_URL = "https://ncueeclass.ncu.edu.tw"


class FakeEmbedder:
    """Deterministic lightweight embedder for offline unit tests."""

    def __init__(self, model_id: str = "fake/embeddinggemma-2", dimensions: int = 4) -> None:
        self._model_id = model_id
        self._dimensions = dimensions
        self.embedded_calls: list[list[str]] = []
        self.embedded_images_count = 0

    @property
    def model_id(self) -> str:
        return self._model_id

    @property
    def dimensions(self) -> int:
        return self._dimensions

    def _vec(self, text: str) -> list[float]:
        raw = [
            float(sum(ord(ch) for ch in text[i :: self._dimensions]) % 97 + 1)
            for i in range(self._dimensions)
        ]
        norm = math.sqrt(sum(v * v for v in raw)) or 1.0
        return [v / norm for v in raw]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.embedded_calls.append(list(texts))
        return [self._vec(t) for t in texts]

    def embed_query(self, query: str) -> list[float]:
        return self._vec(query)

    def embed_images(self, images) -> list[list[float]]:
        self.embedded_images_count += len(images)
        return [self._vec(f"image-{i}") for i in range(len(images))]


class InMemoryVectorStore:
    """Minimal VectorStore implementation for pipeline testing."""

    def __init__(self) -> None:
        self.chunks: dict[str, DocumentChunk] = {}

    def get_doc_hashes(self, doc_keys=None) -> dict[str, str]:
        hashes: dict[str, str] = {}
        allowed = set(doc_keys) if doc_keys is not None else None
        for chunk in self.chunks.values():
            if allowed is not None and chunk.doc_key not in allowed:
                continue
            hashes[chunk.doc_key] = chunk.content_hash
        return hashes

    def get_doc_chunk_ids(self, doc_key: str) -> list[str]:
        return [cid for cid, chunk in self.chunks.items() if chunk.doc_key == doc_key]

    def upsert(self, chunks, embeddings, *, model_id: str, dimensions: int) -> None:
        for chunk in chunks:
            self.chunks[chunk.chunk_id] = chunk

    def delete_chunks(self, chunk_ids) -> int:
        removed = 0
        for cid in chunk_ids:
            if cid in self.chunks:
                del self.chunks[cid]
                removed += 1
        return removed

    def delete_by_course(self, course_id: str | None = None) -> int:
        to_delete = [
            cid
            for cid, chunk in self.chunks.items()
            if course_id is None or chunk.metadata.get("course_id") == course_id
        ]
        return self.delete_chunks(to_delete)

    def query(self, embedding, *, top_k=5, filters=None, **_) -> list[SearchResult]:
        return []

    def status(self, *, model_id: str, dimensions: int) -> IndexStatus:
        return IndexStatus(
            backend="memory",
            db_path=":memory:",
            model_id=model_id,
            dimensions=dimensions,
            total_chunks=len(self.chunks),
            total_documents=len({c.doc_key for c in self.chunks.values()}),
        )


class FakeRagClient:
    """Returns fixture HTML for dashboard, bulletin, and homework pages."""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.downloaded_files: list[Path] = []
        self.bulletin_detail = (FIXTURES / "bulletin_content.html").read_text(encoding="utf-8")
        self.homework_detail = (FIXTURES / "course_homework_71213.html").read_text(encoding="utf-8")
        self.material_detail = (FIXTURES / "media_doc_257408.html").read_text(encoding="utf-8")
        self.pages = {
            "/dashboard": (FIXTURES / "dashboard.html").read_text(encoding="utf-8"),
            "/course/bulletin/40286": (FIXTURES / "course_bulletin_40286.html").read_text(
                encoding="utf-8"
            ),
            "/course/homeworkList/40286": (FIXTURES / "course_homeworkList_40286.html").read_text(
                encoding="utf-8"
            ),
            "/course/material/40286": (FIXTURES / "course_material_40286.html").read_text(
                encoding="utf-8"
            ),
        }

    async def get_html(self, path: str) -> str:
        if path.startswith("/bulletin/content/"):
            return self.bulletin_detail
        if path.startswith("/course/homework/"):
            return self.homework_detail
        if path.startswith("/media/doc/"):
            return self.material_detail
        return self.pages[path]

    async def download_file(self, url_or_path: str, filename: str | None = None) -> DownloadedFile:
        dest = self.tmp_path / (filename or "file.txt")
        dest.write_text("attachment body content", encoding="utf-8")
        self.downloaded_files.append(dest)
        return DownloadedFile(
            saved_path=dest,
            size_bytes=dest.stat().st_size,
            content_type="text/plain",
            source_url=url_or_path,
        )


class StubTxtExtractor:
    def supports(self, attachment: Attachment) -> bool:
        return attachment.filename.endswith(".txt")

    def extract(self, file_path: Path, attachment: Attachment) -> ExtractedContent:
        return ExtractedContent(
            text_segments=[
                ExtractedTextSegment(
                    text=file_path.read_text(encoding="utf-8"),
                    metadata={"ext": ".txt"},
                )
            ]
        )


class StubImageExtractor:
    def supports(self, attachment: Attachment) -> bool:
        return attachment.filename.endswith(".png")

    def extract(self, file_path: Path, attachment: Attachment) -> ExtractedContent:
        return ExtractedContent(
            images=[
                ExtractedImageItem(
                    image=object(),
                    label=f"[Image] {attachment.filename}",
                    metadata={"ext": ".png"},
                )
            ]
        )


async def test_incremental_sync_skips_unchanged_and_strips_ajax_auth(tmp_path: Path) -> None:
    embedder = FakeEmbedder()
    store = InMemoryVectorStore()
    pipeline = RagIndexingPipeline(embedder=embedder, store=store, base_url=BASE_URL)
    client = FakeRagClient(tmp_path)

    first = await pipeline.sync_courses(client, course_ids=["40286"])
    assert first.courses_scanned == 1
    assert first.documents_added > 0
    assert first.documents_skipped == 0
    assert first.chunks_upserted > 0
    assert embedder.embedded_calls

    for chunk in store.chunks.values():
        assert "ajaxAuth" not in chunk.text
        assert "ajaxAuth" not in str(chunk.metadata.get("url", ""))
        assert "REDACTED" not in str(chunk.metadata.get("url", ""))

    embedder.embedded_calls.clear()
    second = await pipeline.sync_courses(client, course_ids=["40286"])
    assert second.documents_added == 0
    assert second.documents_updated == 0
    assert second.documents_skipped == first.documents_seen
    assert embedder.embedded_calls == []


async def test_updating_shorter_document_removes_stale_chunks() -> None:
    embedder = FakeEmbedder()
    store = InMemoryVectorStore()
    pipeline = RagIndexingPipeline(
        embedder=embedder,
        store=store,
        base_url=BASE_URL,
        chunk_size=30,
        chunk_overlap=5,
    )

    long_doc = DocumentRecord(
        doc_key="40286:assignment:1",
        source_type=SourceType.ASSIGNMENT,
        item_id="1",
        course_id="40286",
        title="HW1",
        content="這是一段很長的作業說明內容。" * 6,
        url=f"{BASE_URL}/course/homework/1",
    )
    first = await pipeline.index_records([long_doc])
    assert first.chunks_upserted >= 2

    short_doc = long_doc.model_copy(update={"content": "簡短修正版。"})
    second = await pipeline.index_records([short_doc])
    assert second.documents_updated == 1
    assert second.chunks_upserted == 1
    assert second.chunks_deleted >= 1
    assert store.get_doc_chunk_ids("40286:assignment:1") == ["40286:assignment:1#chunk-0"]


async def test_attachment_extraction_handles_temp_cleanup_size_limit_and_images(
    tmp_path: Path,
) -> None:
    embedder = FakeEmbedder()
    store = InMemoryVectorStore()
    registry = AttachmentExtractorRegistry([StubTxtExtractor(), StubImageExtractor()])
    pipeline = RagIndexingPipeline(
        embedder=embedder,
        store=store,
        base_url=BASE_URL,
        max_file_size_bytes=25 * 1024 * 1024,
        extractor_registry=registry,
    )
    client = FakeRagClient(tmp_path)

    parent = DocumentRecord(
        doc_key="40286:assignment:77",
        source_type=SourceType.ASSIGNMENT,
        item_id="77",
        course_id="40286",
        course_name="編譯器",
        title="HW2",
        content="請參閱附件說明。",
        url=f"{BASE_URL}/course/homework/77",
        attachments=[
            Attachment(
                id="501",
                filename="spec.txt",
                download_url=f"{BASE_URL}/filedownload/501",
                file_size="12 KB",
            ),
            Attachment(
                id="502",
                filename="diagram.png",
                download_url=f"{BASE_URL}/filedownload/502",
                file_size="200 KB",
            ),
            Attachment(
                id="503",
                filename="huge.txt",
                download_url=f"{BASE_URL}/filedownload/503",
                file_size="30 MB",
            ),
            Attachment(
                id="504",
                filename="archive.zip",
                download_url=f"{BASE_URL}/filedownload/504",
                file_size="1 MB",
            ),
        ],
    )
    stats = await pipeline.index_records([parent])
    extracted = await pipeline._extract_and_index_attachments(
        client, [parent], stats, save_downloads=False, force=False
    )
    assert stats.attachments_seen == 4
    assert stats.attachments_indexed == 2
    assert stats.attachments_skipped == 2  # huge.txt + archive.zip
    assert stats.images_indexed == 1
    assert embedder.embedded_images_count == 1
    assert len(extracted) == 1
    assert extracted[0].source_type is SourceType.ATTACHMENT
    assert extracted[0].extra_metadata["parent_doc_key"] == "40286:assignment:77"
    assert "attachment body content" in extracted[0].content
    # Temp files downloaded with save_downloads=False must be removed immediately.
    assert len(client.downloaded_files) == 2
    assert all(not path.exists() for path in client.downloaded_files)

    # Index the extracted text record, then confirm a second pass skips re-downloading both.
    await pipeline.index_records(extracted, stats=stats)
    second_stats = await pipeline.index_records([parent])
    await pipeline._extract_and_index_attachments(
        client, [parent], second_stats, save_downloads=False, force=False
    )
    assert len(client.downloaded_files) == 2
    assert second_stats.attachments_indexed == 0
    assert second_stats.attachments_skipped == 4


def test_rag_service_requires_save_downloads_choice_when_unset() -> None:
    svc = RagService(Settings(_env_file=None))
    with pytest.raises(RagError, match="save_downloads"):
        svc.resolve_save_downloads(None)
    assert svc.resolve_save_downloads(True) is True
    assert svc.resolve_save_downloads(False) is False

    svc_configured = RagService(Settings(_env_file=None, rag_save_downloads=False))
    assert svc_configured.resolve_save_downloads(None) is False


async def test_material_sync_indexes_content_and_records_attachments(tmp_path: Path) -> None:
    embedder = FakeEmbedder()
    store = InMemoryVectorStore()
    pipeline = RagIndexingPipeline(embedder=embedder, store=store, base_url=BASE_URL)
    client = FakeRagClient(tmp_path)

    stats = await pipeline.sync_courses(client, course_ids=["40286"], sources=[SourceType.MATERIAL])
    assert stats.courses_scanned == 1
    assert stats.documents_added > 0
    assert stats.attachments_seen > 0
    assert stats.errors == []

    material_chunks = [
        chunk
        for chunk in store.chunks.values()
        if chunk.metadata.get("source_type") == SourceType.MATERIAL.value
    ]
    assert material_chunks
    for chunk in material_chunks:
        url = str(chunk.metadata.get("url", ""))
        assert url.startswith(f"{BASE_URL}/media/doc/")
        assert "ajaxAuth" not in url
        assert "material_type" in chunk.metadata

    # Second sync must skip all unchanged materials.
    embedder.embedded_calls.clear()
    second = await pipeline.sync_courses(
        client, course_ids=["40286"], sources=[SourceType.MATERIAL]
    )
    assert second.documents_added == 0
    assert second.documents_skipped == stats.documents_seen
    assert embedder.embedded_calls == []


async def test_material_legacy_ppt_falls_back_to_rendered_slide_images(tmp_path: Path) -> None:
    from PIL import Image

    from eeclass_mcp.rag.extractors import build_default_extractor_registry

    slide_html = """
    <div class='mod_media-docTitle'><h2><div class='title'>CH7-1-2026</div></h2></div>
    <div class='mod_mediaPpt-show'>
      <div id='pptContainer'>
        <section class='slide'><img src='/sysdata/doc/8/hash/images/1.jpg'/></section>
        <section class='slide'><img src='/sysdata/doc/8/hash/images/2.jpg'/></section>
      </div>
    </div>
    <div class='mod_media-detail'><dl><dt>原始容量</dt><dd>7.4 MB</dd></dl></div>
    <ul><li><a href='/media/download/260574/?auth=SECRET'>下載</a></li></ul>
    """
    list_html = """
    <table id='materialListTable'><tbody>
      <tr><td>1</td><td><a href='/media/doc/260574'>
        <span class='fs-iconfont far fa-file-powerpoint'></span>
        <span class='text'>CH7-1-2026</span>
      </a></td></tr>
    </tbody></table>
    """

    class SlideClient:
        def __init__(self) -> None:
            self.downloads: list[Path] = []

        async def get_html(self, path: str) -> str:
            if path == "/dashboard":
                return (FIXTURES / "dashboard.html").read_text(encoding="utf-8")
            if path == "/dashboard/historyCourse":
                return (FIXTURES / "dashboard_historyCourse.html").read_text(encoding="utf-8")
            if path == "/course/material/40276":
                return list_html
            if path == "/media/doc/260574":
                return slide_html
            raise KeyError(path)

        async def download_file(
            self, url_or_path: str, filename: str | None = None
        ) -> DownloadedFile:
            if "/media/download/" in url_or_path:
                dest = tmp_path / (filename or "CH7-1-2026.ppt")
                dest.write_bytes(b"\xd0\xcf\x11\xe0legacy-ppt")
                content_type = "application/octet-stream"
            else:
                dest = tmp_path / (filename or "slide.jpg")
                Image.new("RGB", (128, 96), color=(10, 80, 160)).save(dest, format="JPEG")
                content_type = "image/jpeg"
            self.downloads.append(dest)
            return DownloadedFile(
                saved_path=dest,
                size_bytes=dest.stat().st_size,
                content_type=content_type,
                source_url=url_or_path,
            )

    embedder = FakeEmbedder()
    store = InMemoryVectorStore()
    pipeline = RagIndexingPipeline(
        embedder=embedder,
        store=store,
        base_url=BASE_URL,
        extractor_registry=build_default_extractor_registry(),
    )
    client = SlideClient()

    stats = await pipeline.sync_courses(
        client,
        course_ids=["40276"],
        sources=[SourceType.MATERIAL],
        include_attachments=True,
        save_downloads=False,
    )
    assert stats.attachments_seen == 1
    assert stats.attachments_indexed == 1
    assert stats.images_indexed == 2
    assert embedder.embedded_images_count == 2
    assert all(not p.exists() for p in client.downloads)

    slide_chunks = [c for c in store.chunks.values() if c.metadata.get("modality") == "image"]
    assert len(slide_chunks) == 2
    assert {c.metadata["slide_number"] for c in slide_chunks} == {1, 2}
    for chunk in store.chunks.values():
        assert "SECRET" not in chunk.text
        assert "auth=" not in str(chunk.metadata.get("url", ""))

    # Repeat sync skips re-downloading both the .ppt and slide JPGs.
    prev_count = len(client.downloads)
    second = await pipeline.sync_courses(
        client,
        course_ids=["40276"],
        sources=[SourceType.MATERIAL],
        include_attachments=True,
        save_downloads=False,
    )
    assert len(client.downloads) == prev_count
    assert second.images_indexed == 0
    assert second.attachments_skipped == 1

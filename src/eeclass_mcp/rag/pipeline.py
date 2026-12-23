"""Incremental indexing pipeline and lazy RAG service container."""

import logging
import time
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from eeclass_mcp.client.protocol import EeClassClient
from eeclass_mcp.config import Settings
from eeclass_mcp.models.attachment import Attachment
from eeclass_mcp.models.course import Course
from eeclass_mcp.parsers._html import has_credential
from eeclass_mcp.parsers.announcement import (
    extract_announcement_attachment_urls,
    extract_announcement_fetch_urls,
    parse_announcement_content,
    parse_announcements,
)
from eeclass_mcp.parsers.assignment import parse_assignment_detail, parse_assignments
from eeclass_mcp.parsers.course import parse_courses, parse_history_courses
from eeclass_mcp.parsers.material import (
    extract_material_attachment_urls,
    extract_material_main_file_info,
    extract_material_slide_image_urls,
    parse_material_detail,
    parse_materials,
)

from .chunker import build_semantic_text, chunk_document, compute_content_hash
from .embedder import SentenceTransformerEmbedder
from .extractors import (
    AttachmentExtractorRegistry,
    attachment_ext,
    build_default_extractor_registry,
    is_unexpected_html,
    parse_human_size_bytes,
)
from .models import (
    DocumentChunk,
    DocumentRecord,
    ExtractedImageItem,
    IndexStats,
    IndexStatus,
    SearchResult,
    SourceType,
)
from .protocol import Embedder, RagError, VectorStore
from .store import ChromaVectorStore

logger = logging.getLogger(__name__)

DEFAULT_INDEX_SOURCES: tuple[SourceType, ...] = (
    SourceType.ANNOUNCEMENT,
    SourceType.ASSIGNMENT,
    SourceType.MATERIAL,
)
DEFAULT_MAX_FILE_SIZE_BYTES = 25 * 1024 * 1024
MAX_SLIDE_IMAGES_PER_MATERIAL = 100


class RagIndexingPipeline:
    """Fetches ee-class content and incrementally updates the vector store."""

    def __init__(
        self,
        *,
        embedder: Embedder,
        store: VectorStore,
        base_url: str,
        chunk_size: int = 800,
        chunk_overlap: int = 120,
        max_file_size_bytes: int = DEFAULT_MAX_FILE_SIZE_BYTES,
        extractor_registry: AttachmentExtractorRegistry | None = None,
    ) -> None:
        self._embedder = embedder
        self._store = store
        self._base_url = base_url
        self._chunk_size = chunk_size
        self._chunk_overlap = chunk_overlap
        self._max_file_size_bytes = max_file_size_bytes
        self._extractors = extractor_registry or AttachmentExtractorRegistry()

    async def index_records(
        self,
        records: Sequence[DocumentRecord],
        *,
        stats: IndexStats | None = None,
        force: bool = False,
    ) -> IndexStats:
        """Chunk, diff, embed, and upsert a batch of ``DocumentRecord`` items."""
        result = stats or IndexStats(
            model_id=self._embedder.model_id,
            dimensions=self._embedder.dimensions,
        )
        if not records:
            return result

        existing_hashes = (
            {} if force else self._store.get_doc_hashes([record.doc_key for record in records])
        )

        for record in records:
            result.documents_seen += 1
            if record.source_type is not SourceType.ATTACHMENT:
                result.attachments_seen += len(record.attachments)
            semantic_text = build_semantic_text(record)
            content_hash = compute_content_hash(semantic_text)

            previous_hash = existing_hashes.get(record.doc_key)
            if not force and previous_hash == content_hash:
                result.documents_skipped += 1
                continue

            chunks = chunk_document(
                record,
                chunk_size=self._chunk_size,
                chunk_overlap=self._chunk_overlap,
            )
            if not chunks:
                result.documents_skipped += 1
                continue

            embeddings = self._embedder.embed_documents([chunk.text for chunk in chunks])
            self._store.upsert(
                chunks,
                embeddings,
                model_id=self._embedder.model_id,
                dimensions=self._embedder.dimensions,
            )
            result.chunks_upserted += len(chunks)

            # Remove stale trailing chunks if an updated document shrunk.
            new_ids = {chunk.chunk_id for chunk in chunks}
            old_ids = self._store.get_doc_chunk_ids(record.doc_key)
            stale_ids = [cid for cid in old_ids if cid not in new_ids]
            if stale_ids:
                result.chunks_deleted += self._store.delete_chunks(stale_ids)

            if previous_hash is None:
                result.documents_added += 1
            else:
                result.documents_updated += 1

        return result

    def _index_image_item(
        self,
        parent: DocumentRecord,
        attachment: Attachment,
        att_id: str,
        img_idx: int,
        item: ExtractedImageItem,
        *,
        stats: IndexStats,
        force: bool,
    ) -> None:
        """Embed a single extracted image natively and store it in the vector database."""
        doc_key = f"{parent.course_id}:attachment:{att_id}:img-{img_idx}"
        content_hash = compute_content_hash(f"{doc_key}|{item.label}|{attachment.file_size or ''}")
        if not force:
            existing = self._store.get_doc_hashes([doc_key])
            if existing.get(doc_key) == content_hash:
                stats.documents_skipped += 1
                return

        metadata: dict[str, str | int | float | bool] = {
            "doc_key": doc_key,
            "item_id": att_id,
            "source_type": SourceType.ATTACHMENT.value,
            "course_id": parent.course_id,
            "title": f"{parent.title} - {attachment.filename}",
            "url": parent.url,
            "chunk_index": 0,
            "total_chunks": 1,
            "content_hash": content_hash,
            "attachment_count": 0,
            "parent_doc_key": parent.doc_key,
            "filename": attachment.filename,
            "modality": "image",
        }
        if parent.course_name:
            metadata["course_name"] = parent.course_name
        if parent.semester:
            metadata["semester"] = parent.semester
        if parent.timestamp is not None:
            metadata["timestamp"] = parent.timestamp.isoformat()
            metadata["timestamp_epoch"] = parent.timestamp.timestamp()
        if attachment.file_size:
            metadata["file_size"] = attachment.file_size
        metadata.update(item.metadata)

        if has_credential(parent.url):
            raise ValueError(f"Refusing to store credentialed URL in RAG metadata: {doc_key}")

        chunk = DocumentChunk(
            chunk_id=f"{doc_key}#chunk-0",
            doc_key=doc_key,
            chunk_index=0,
            total_chunks=1,
            content_hash=content_hash,
            text=item.label,
            metadata=metadata,
        )
        embedding = self._embedder.embed_images([item.image])[0]
        self._store.upsert(
            [chunk],
            [embedding],
            model_id=self._embedder.model_id,
            dimensions=self._embedder.dimensions,
        )
        stats.chunks_upserted += 1
        stats.images_indexed += 1
        stats.documents_added += 1

    async def _resolve_courses(
        self,
        client: EeClassClient,
        course_ids: Sequence[str] | None,
    ) -> list[Course]:
        dashboard_html = await client.get_html("/dashboard")
        current = parse_courses(dashboard_html, base_url=self._base_url)

        if not course_ids:
            return current

        target_ids = list(dict.fromkeys(str(cid).strip() for cid in course_ids if str(cid).strip()))
        by_id = {course.id: course for course in current}
        missing = [cid for cid in target_ids if cid not in by_id]

        if missing:
            history_html = await client.get_html("/dashboard/historyCourse")
            for course in parse_history_courses(history_html, base_url=self._base_url):
                by_id.setdefault(course.id, course)

        resolved: list[Course] = []
        for cid in target_ids:
            if cid in by_id:
                resolved.append(by_id[cid])
            else:
                resolved.append(
                    Course(
                        id=cid,
                        code=f"COURSE-{cid}",
                        name=f"Course {cid}",
                        url=f"{self._base_url.rstrip('/')}/course/{cid}",
                    )
                )
        return resolved

    async def _fetch_announcement_records(
        self,
        client: EeClassClient,
        course: Course,
        stats: IndexStats,
        private_attachment_urls: dict[str, str],
    ) -> list[DocumentRecord]:
        list_html = await client.get_html(f"/course/bulletin/{course.id}")
        items = parse_announcements(list_html, course_id=course.id, base_url=self._base_url)
        fetch_urls = extract_announcement_fetch_urls(list_html)

        records: list[DocumentRecord] = []
        for item in items:
            # `fetch_url` carries a session-bound ajaxAuth token: keep strictly in memory.
            fetch_url = fetch_urls.get(item.id)
            content = item.content or ""
            author = item.author
            published_at = item.published_at
            attachments: list[Attachment] = list(item.attachments)
            public_url = str(item.url)

            if fetch_url:
                try:
                    detail_html = await client.get_html(fetch_url)
                    detail = parse_announcement_content(
                        detail_html,
                        item.id,
                        course.id,
                        title=item.title,
                        base_url=self._base_url,
                    )
                    content = detail.content or ""
                    author = detail.author or author
                    published_at = detail.published_at or published_at
                    attachments = list(detail.attachments)
                    public_url = str(detail.url)
                    private_attachment_urls.update(
                        extract_announcement_attachment_urls(detail_html, base_url=self._base_url)
                    )
                except Exception as exc:
                    msg = f"announcement {course.id}/{item.id}: {exc}"
                    logger.warning("Failed to fetch/parse %s", msg)
                    stats.errors.append(msg)

            if has_credential(public_url):
                public_url = f"{self._base_url.rstrip('/')}/course/bulletin/{course.id}"

            records.append(
                DocumentRecord(
                    doc_key=f"{course.id}:announcement:{item.id}",
                    source_type=SourceType.ANNOUNCEMENT,
                    item_id=item.id,
                    course_id=course.id,
                    course_name=course.name,
                    semester=course.semester,
                    title=item.title,
                    content=content,
                    author=author,
                    timestamp=published_at,
                    url=public_url,
                    attachments=attachments,
                )
            )
        return records

    async def _fetch_assignment_records(
        self,
        client: EeClassClient,
        course: Course,
        stats: IndexStats,
    ) -> list[DocumentRecord]:
        list_html = await client.get_html(f"/course/homeworkList/{course.id}")
        items = parse_assignments(list_html, course_id=course.id, base_url=self._base_url)

        records: list[DocumentRecord] = []
        for item in items:
            content = item.content or ""
            due_at = item.due_at
            status = item.status
            score = item.score
            weight = item.weight
            attachments: list[Attachment] = list(item.attachments)
            public_url = str(item.url)

            try:
                detail_html = await client.get_html(f"/course/homework/{item.id}")
                detail = parse_assignment_detail(detail_html, item.id, base_url=self._base_url)
                content = detail.content or ""
                due_at = detail.due_at or due_at
                status = detail.status or status
                score = detail.score if detail.score is not None else score
                weight = detail.weight if detail.weight is not None else weight
                attachments = list(detail.attachments)
                public_url = str(detail.url)
            except Exception as exc:
                msg = f"assignment {course.id}/{item.id}: {exc}"
                logger.warning("Failed to fetch/parse %s", msg)
                stats.errors.append(msg)

            extra: dict[str, str | int | float | bool] = {}
            if status is not None:
                extra["status"] = status.value
            if weight is not None:
                extra["weight"] = float(weight)
            if score is not None:
                extra["score"] = float(score)

            records.append(
                DocumentRecord(
                    doc_key=f"{course.id}:assignment:{item.id}",
                    source_type=SourceType.ASSIGNMENT,
                    item_id=item.id,
                    course_id=course.id,
                    course_name=course.name,
                    semester=course.semester,
                    title=item.title,
                    content=content,
                    timestamp=due_at,
                    url=public_url,
                    attachments=attachments,
                    extra_metadata=extra,
                )
            )
        return records

    async def _fetch_material_records(
        self,
        client: EeClassClient,
        course: Course,
        stats: IndexStats,
        private_attachment_urls: dict[str, str],
        material_main_files: dict[str, tuple[str, str | None]],
        material_slide_urls: dict[str, list[str]],
    ) -> list[DocumentRecord]:
        list_html = await client.get_html(f"/course/material/{course.id}")
        items = parse_materials(list_html, base_url=self._base_url)

        records: list[DocumentRecord] = []
        for item in items:
            material_id = item.id
            if not material_id:
                continue

            content = item.content or ""
            published_at = item.published_at
            material_type = item.type
            duration = item.duration
            attachments: list[Attachment] = list(item.attachments)
            public_url = str(item.url or f"{self._base_url.rstrip('/')}/media/doc/{material_id}")
            doc_key = f"{course.id}:material:{material_id}"

            try:
                detail_html = await client.get_html(f"/media/doc/{material_id}")
                detail = parse_material_detail(detail_html, material_id, base_url=self._base_url)
                content = detail.content or ""
                published_at = detail.published_at or published_at
                material_type = detail.type
                duration = detail.duration or duration
                public_url = str(detail.url or public_url)

                combined_attachments: list[Attachment] = []
                seen_ids: set[str] = set()
                for att in ([detail.main_file] if detail.main_file else []) + list(
                    detail.attachments
                ):
                    key = att.id or att.filename
                    if key not in seen_ids:
                        seen_ids.add(key)
                        combined_attachments.append(att)
                attachments = combined_attachments

                private_attachment_urls.update(
                    extract_material_attachment_urls(detail_html, base_url=self._base_url)
                )
                main_info = extract_material_main_file_info(detail_html, base_url=self._base_url)
                if main_info is not None:
                    material_main_files[doc_key] = main_info
                slide_urls = extract_material_slide_image_urls(detail_html, base_url=self._base_url)
                if slide_urls:
                    material_slide_urls[doc_key] = slide_urls
            except Exception as exc:
                msg = f"material {course.id}/{material_id}: {exc}"
                logger.warning("Failed to fetch/parse %s", msg)
                stats.errors.append(msg)

            if has_credential(public_url):
                public_url = f"{self._base_url.rstrip('/')}/media/doc/{material_id}"

            extra: dict[str, str | int | float | bool] = {
                "material_type": material_type.value,
            }
            if duration:
                extra["duration"] = duration

            records.append(
                DocumentRecord(
                    doc_key=doc_key,
                    source_type=SourceType.MATERIAL,
                    item_id=material_id,
                    course_id=course.id,
                    course_name=course.name,
                    semester=course.semester,
                    title=item.title,
                    content=content,
                    timestamp=published_at,
                    url=public_url,
                    attachments=attachments,
                    extra_metadata=extra,
                )
            )
        return records

    async def _index_material_slide_images(
        self,
        client: EeClassClient,
        parent: DocumentRecord,
        slide_urls: Sequence[str],
        *,
        stats: IndexStats,
        save_downloads: bool,
        force: bool,
        existing_doc_keys: set[str],
    ) -> int:
        """Download and natively embed ee-class rendered slide images in batches."""
        if not slide_urls:
            return 0
        from PIL import Image

        base_prefix = f"{parent.course_id}:material:{parent.item_id}:slide-"
        if not force and any(key.startswith(base_prefix) for key in existing_doc_keys):
            stats.attachments_skipped += 1
            return 0

        if len(slide_urls) > MAX_SLIDE_IMAGES_PER_MATERIAL:
            logger.warning(
                "Material %s has %d slides; capping to first %d slides.",
                parent.doc_key,
                len(slide_urls),
                MAX_SLIDE_IMAGES_PER_MATERIAL,
            )

        selected = list(slide_urls[:MAX_SLIDE_IMAGES_PER_MATERIAL])
        chunks: list[DocumentChunk] = []
        pil_images: list[Any] = []
        temp_paths: list[Path] = []

        try:
            for slide_num, img_url in enumerate(selected, start=1):
                target_name = (
                    f"{parent.item_id}_slide_{slide_num:03d}.jpg"
                    if save_downloads
                    else f".rag_tmp_{uuid.uuid4().hex[:8]}_s{slide_num:03d}.jpg"
                )
                try:
                    downloaded = await client.download_file(img_url, filename=target_name)
                    saved_path = Path(downloaded.saved_path)
                    if not save_downloads:
                        temp_paths.append(saved_path)
                    if is_unexpected_html(saved_path, downloaded.content_type, ".jpg"):
                        logger.warning(
                            "Skipping HTML response for %s slide %d", parent.doc_key, slide_num
                        )
                        continue
                    with Image.open(saved_path) as img:
                        rgb = img.convert("RGB")
                except Exception as exc:
                    msg = f"material slide {parent.doc_key}#{slide_num}: {exc}"
                    logger.warning("Failed to fetch %s", msg)
                    stats.errors.append(msg)
                    continue

                doc_key = f"{base_prefix}{slide_num}"
                label = f"[Slide] {parent.title} (slide {slide_num}/{len(selected)})"
                content_hash = compute_content_hash(f"{doc_key}|{label}")
                metadata: dict[str, str | int | float | bool] = {
                    "doc_key": doc_key,
                    "item_id": parent.item_id,
                    "source_type": SourceType.MATERIAL.value,
                    "course_id": parent.course_id,
                    "title": parent.title,
                    "url": parent.url,
                    "chunk_index": 0,
                    "total_chunks": 1,
                    "content_hash": content_hash,
                    "attachment_count": 0,
                    "parent_doc_key": parent.doc_key,
                    "slide_number": slide_num,
                    "modality": "image",
                    "ext": ".jpg",
                }
                if parent.course_name:
                    metadata["course_name"] = parent.course_name
                if parent.semester:
                    metadata["semester"] = parent.semester
                if parent.timestamp is not None:
                    metadata["timestamp"] = parent.timestamp.isoformat()
                    metadata["timestamp_epoch"] = parent.timestamp.timestamp()

                chunks.append(
                    DocumentChunk(
                        chunk_id=f"{doc_key}#chunk-0",
                        doc_key=doc_key,
                        chunk_index=0,
                        total_chunks=1,
                        content_hash=content_hash,
                        text=label,
                        metadata=metadata,
                    )
                )
                pil_images.append(rgb)

            if not chunks:
                return 0

            # Encode in small slices to stay comfortably within laptop GPU VRAM.
            batch_size = 8
            for start in range(0, len(chunks), batch_size):
                batch_chunks = chunks[start : start + batch_size]
                batch_images = pil_images[start : start + batch_size]
                embeddings = self._embedder.embed_images(batch_images)
                self._store.upsert(
                    batch_chunks,
                    embeddings,
                    model_id=self._embedder.model_id,
                    dimensions=self._embedder.dimensions,
                )
                stats.chunks_upserted += len(batch_chunks)
                stats.images_indexed += len(batch_chunks)
                stats.documents_added += len(batch_chunks)
            return len(chunks)
        finally:
            for tmp_path in temp_paths:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    logger.debug("Could not delete temp slide image %s", tmp_path)

    async def _index_material_main_files(
        self,
        client: EeClassClient,
        material_records: Sequence[DocumentRecord],
        material_main_files: dict[str, tuple[str, str | None]],
        material_slide_urls: dict[str, list[str]],
        stats: IndexStats,
        *,
        save_downloads: bool,
        force: bool,
    ) -> list[DocumentRecord]:
        """Index material main uploaded files, falling back to rendered slide images."""
        text_records: list[DocumentRecord] = []
        existing_doc_keys = set() if force else set(self._store.get_doc_hashes())

        for parent in material_records:
            main_info = material_main_files.get(parent.doc_key)
            slide_urls = material_slide_urls.get(parent.doc_key) or []
            if not main_info and not slide_urls:
                continue

            stats.attachments_seen += 1
            base_doc_key = f"{parent.course_id}:material:{parent.item_id}:main"
            slide_prefix = f"{parent.course_id}:material:{parent.item_id}:slide-"

            if not force and any(
                key == base_doc_key
                or key.startswith(f"{base_doc_key}:")
                or key.startswith(slide_prefix)
                for key in existing_doc_keys
            ):
                stats.attachments_skipped += 1
                continue

            indexed = False
            if main_info is not None:
                download_url, size_hint = main_info
                hint_bytes = parse_human_size_bytes(size_hint)
                if hint_bytes is not None and hint_bytes > self._max_file_size_bytes:
                    logger.info(
                        "Material %s main file (%s) exceeds %d bytes limit; "
                        "checking slide fallback.",
                        parent.doc_key,
                        size_hint,
                        self._max_file_size_bytes,
                    )
                else:
                    saved_path: Path | None = None
                    try:
                        # Pass filename=None so http_client resolves the real name/extension
                        # from Content-Disposition (e.g. CH7-1-2026.ppt or lecture.pdf).
                        downloaded = await client.download_file(download_url, filename=None)
                        saved_path = Path(downloaded.saved_path)
                        real_name = saved_path.name
                        ext = saved_path.suffix.lower()
                        att = Attachment(
                            id=f"main-{parent.item_id}",
                            filename=real_name,
                            download_url=parent.url,
                            file_size=size_hint,
                        )
                        if (
                            downloaded.size_bytes <= self._max_file_size_bytes
                            and not is_unexpected_html(saved_path, downloaded.content_type, ext)
                            and self._extractors.find_extractor(att) is not None
                        ):
                            extracted = self._extractors.extract(saved_path, att)
                            for seg_idx, segment in enumerate(extracted.text_segments):
                                seg_key = (
                                    base_doc_key
                                    if len(extracted.text_segments) == 1
                                    else f"{base_doc_key}:p{seg_idx}"
                                )
                                extra: dict[str, str | int | float | bool] = {
                                    "parent_doc_key": parent.doc_key,
                                    "filename": real_name,
                                    "modality": "text",
                                    "material_type": str(
                                        parent.extra_metadata.get("material_type", "file")
                                    ),
                                }
                                if size_hint:
                                    extra["file_size"] = size_hint
                                extra.update(segment.metadata)
                                text_records.append(
                                    DocumentRecord(
                                        doc_key=seg_key,
                                        source_type=SourceType.MATERIAL,
                                        item_id=parent.item_id,
                                        course_id=parent.course_id,
                                        course_name=parent.course_name,
                                        semester=parent.semester,
                                        title=f"{parent.title} - {real_name}",
                                        content=segment.text,
                                        timestamp=parent.timestamp,
                                        url=parent.url,
                                        extra_metadata=extra,
                                    )
                                )
                                indexed = True
                            for img_idx, image_item in enumerate(extracted.images):
                                self._index_image_item(
                                    parent,
                                    att,
                                    f"main-{parent.item_id}",
                                    img_idx,
                                    image_item,
                                    stats=stats,
                                    force=force,
                                )
                                indexed = True
                        elif slide_urls:
                            logger.info(
                                "Material %s main file '%s' unsupported or skipped; "
                                "falling back to %d rendered slide images.",
                                parent.doc_key,
                                real_name,
                                len(slide_urls),
                            )
                    except Exception as exc:
                        msg = f"material main_file {parent.doc_key}: {exc}"
                        logger.warning("Failed to index %s", msg)
                        stats.errors.append(msg)
                    finally:
                        if not save_downloads and saved_path is not None:
                            try:
                                saved_path.unlink(missing_ok=True)
                            except OSError:
                                logger.debug("Could not delete temp main file %s", saved_path)

            if not indexed and slide_urls:
                count = await self._index_material_slide_images(
                    client,
                    parent,
                    slide_urls,
                    stats=stats,
                    save_downloads=save_downloads,
                    force=force,
                    existing_doc_keys=existing_doc_keys,
                )
                indexed = count > 0

            if indexed:
                stats.attachments_indexed += 1
            else:
                stats.attachments_skipped += 1

        return text_records

    async def _extract_and_index_attachments(
        self,
        client: EeClassClient,
        parent_records: Sequence[DocumentRecord],
        stats: IndexStats,
        *,
        save_downloads: bool,
        force: bool,
        private_attachment_urls: dict[str, str] | None = None,
    ) -> list[DocumentRecord]:
        """Download supported attachments (<= max size), extract text, and embed images."""
        if not self._extractors.has_extractors:
            return []

        token_urls = private_attachment_urls or {}
        text_records: list[DocumentRecord] = []
        existing_doc_keys = set() if force else set(self._store.get_doc_hashes())

        for parent in parent_records:
            for idx, attachment in enumerate(parent.attachments):
                ext = attachment_ext(attachment)
                if not self._extractors.find_extractor(attachment):
                    stats.attachments_skipped += 1
                    continue

                hint_bytes = parse_human_size_bytes(attachment.file_size)
                if hint_bytes is not None and hint_bytes > self._max_file_size_bytes:
                    logger.info(
                        "Skipping attachment %s (%s > %d bytes limit).",
                        attachment.filename,
                        attachment.file_size,
                        self._max_file_size_bytes,
                    )
                    stats.attachments_skipped += 1
                    continue

                att_id = attachment.id or f"{parent.item_id}-att-{idx}"
                base_doc_key = f"{parent.course_id}:attachment:{att_id}"

                # Fast path: skip re-downloading multi-page/image attachments already indexed.
                if not force and any(
                    key == base_doc_key or key.startswith(f"{base_doc_key}:")
                    for key in existing_doc_keys
                ):
                    stats.attachments_skipped += 1
                    continue

                download_url = token_urls.get(att_id) or str(attachment.download_url)
                if download_url == parent.url:
                    logger.warning(
                        "Skipping attachment %s: no direct download URL available.",
                        attachment.filename,
                    )
                    stats.attachments_skipped += 1
                    continue

                target_name = (
                    attachment.filename
                    if save_downloads
                    else f".rag_tmp_{uuid.uuid4().hex[:8]}_{attachment.filename}"
                )
                saved_path: Path | None = None
                try:
                    downloaded = await client.download_file(download_url, filename=target_name)
                    saved_path = Path(downloaded.saved_path)

                    if downloaded.size_bytes > self._max_file_size_bytes:
                        logger.info(
                            "Skipping oversized attachment %s (%d > %d bytes).",
                            attachment.filename,
                            downloaded.size_bytes,
                            self._max_file_size_bytes,
                        )
                        stats.attachments_skipped += 1
                        continue

                    if is_unexpected_html(saved_path, downloaded.content_type, ext):
                        msg = f"attachment {parent.doc_key}/{attachment.filename}: got HTML page"
                        logger.warning("Skipping %s", msg)
                        stats.errors.append(msg)
                        stats.attachments_skipped += 1
                        continue

                    extracted = self._extractors.extract(saved_path, attachment)
                    if extracted.is_empty:
                        stats.attachments_skipped += 1
                        continue

                    indexed_any = False
                    for seg_idx, segment in enumerate(extracted.text_segments):
                        seg_key = (
                            base_doc_key
                            if len(extracted.text_segments) == 1
                            else f"{base_doc_key}:p{seg_idx}"
                        )
                        extra: dict[str, str | int | float | bool] = {
                            "parent_doc_key": parent.doc_key,
                            "filename": attachment.filename,
                            "modality": "text",
                        }
                        if attachment.file_size:
                            extra["file_size"] = attachment.file_size
                        extra.update(segment.metadata)
                        text_records.append(
                            DocumentRecord(
                                doc_key=seg_key,
                                source_type=SourceType.ATTACHMENT,
                                item_id=att_id,
                                course_id=parent.course_id,
                                course_name=parent.course_name,
                                semester=parent.semester,
                                title=f"{parent.title} - {attachment.filename}",
                                content=segment.text,
                                timestamp=parent.timestamp,
                                url=parent.url,
                                extra_metadata=extra,
                            )
                        )
                        indexed_any = True

                    for img_idx, image_item in enumerate(extracted.images):
                        try:
                            self._index_image_item(
                                parent,
                                attachment,
                                att_id,
                                img_idx,
                                image_item,
                                stats=stats,
                                force=force,
                            )
                            indexed_any = True
                        except Exception as exc:
                            msg = (
                                f"attachment image {parent.doc_key}/"
                                f"{attachment.filename}#{img_idx}: {exc}"
                            )
                            logger.warning("Failed to embed %s", msg)
                            stats.errors.append(msg)

                    if indexed_any:
                        stats.attachments_indexed += 1
                    else:
                        stats.attachments_skipped += 1
                except Exception as exc:
                    msg = f"attachment {parent.doc_key}/{attachment.filename}: {exc}"
                    logger.warning("Failed to index %s", msg)
                    stats.errors.append(msg)
                    stats.attachments_skipped += 1
                finally:
                    if not save_downloads and saved_path is not None:
                        try:
                            saved_path.unlink(missing_ok=True)
                        except OSError:
                            logger.debug("Could not delete temp attachment file %s", saved_path)

        return text_records

    async def sync_courses(
        self,
        client: EeClassClient,
        *,
        course_ids: Sequence[str] | None = None,
        sources: Sequence[SourceType] | None = None,
        include_attachments: bool = False,
        save_downloads: bool = False,
        rebuild: bool = False,
    ) -> IndexStats:
        """Synchronize selected courses and sources into the local vector store."""
        started = time.perf_counter()
        active_sources = tuple(sources) if sources else DEFAULT_INDEX_SOURCES
        stats = IndexStats(
            model_id=self._embedder.model_id,
            dimensions=self._embedder.dimensions,
        )

        if rebuild:
            if course_ids:
                for cid in course_ids:
                    stats.chunks_deleted += self._store.delete_by_course(str(cid))
            else:
                stats.chunks_deleted += self._store.delete_by_course(None)

        courses = await self._resolve_courses(client, course_ids)
        for course in courses:
            stats.courses_scanned += 1
            course_records: list[DocumentRecord] = []
            private_attachment_urls: dict[str, str] = {}
            material_main_files: dict[str, tuple[str, str | None]] = {}
            material_slide_urls: dict[str, list[str]] = {}

            if SourceType.ANNOUNCEMENT in active_sources:
                try:
                    course_records.extend(
                        await self._fetch_announcement_records(
                            client, course, stats, private_attachment_urls
                        )
                    )
                except Exception as exc:
                    msg = f"announcements course {course.id}: {exc}"
                    logger.warning("Failed to fetch %s", msg)
                    stats.errors.append(msg)

            if SourceType.ASSIGNMENT in active_sources:
                try:
                    course_records.extend(
                        await self._fetch_assignment_records(client, course, stats)
                    )
                except Exception as exc:
                    msg = f"assignments course {course.id}: {exc}"
                    logger.warning("Failed to fetch %s", msg)
                    stats.errors.append(msg)

            material_records: list[DocumentRecord] = []
            if SourceType.MATERIAL in active_sources:
                try:
                    material_records = await self._fetch_material_records(
                        client,
                        course,
                        stats,
                        private_attachment_urls,
                        material_main_files,
                        material_slide_urls,
                    )
                    course_records.extend(material_records)
                except Exception as exc:
                    msg = f"materials course {course.id}: {exc}"
                    logger.warning("Failed to fetch %s", msg)
                    stats.errors.append(msg)

            if include_attachments:
                att_text_records = await self._extract_and_index_attachments(
                    client,
                    course_records,
                    stats,
                    save_downloads=save_downloads,
                    force=rebuild,
                    private_attachment_urls=private_attachment_urls,
                )
                main_text_records = await self._index_material_main_files(
                    client,
                    material_records,
                    material_main_files,
                    material_slide_urls,
                    stats,
                    save_downloads=save_downloads,
                    force=rebuild,
                )
                course_records.extend(att_text_records)
                course_records.extend(main_text_records)

            await self.index_records(course_records, stats=stats, force=rebuild)

        stats.elapsed_seconds = round(time.perf_counter() - started, 3)
        return stats


class RagService:
    """Lazy wrapper owning the embedder, vector store, and indexing pipeline."""

    def __init__(
        self,
        settings: Settings,
        *,
        embedder: Embedder | None = None,
        store: VectorStore | None = None,
        extractor_registry: AttachmentExtractorRegistry | None = None,
    ) -> None:
        self._settings = settings
        self._embedder = embedder
        self._store = store
        self._extractors = extractor_registry or build_default_extractor_registry()

    def _ensure_enabled(self) -> None:
        if not self._settings.rag_enabled:
            raise RagError("RAG is disabled (EECLASS_RAG_ENABLED=false).")

    def _get_embedder(self) -> Embedder:
        if self._embedder is None:
            self._embedder = SentenceTransformerEmbedder(
                model_id=self._settings.embed_model,
                dimensions=self._settings.embed_dimensions,
                text_only=self._settings.embed_text_only,
                device=self._settings.embed_device,
            )
        return self._embedder

    def _get_store(self) -> VectorStore:
        if self._store is None:
            self._store = ChromaVectorStore(
                db_path=self._settings.rag_db_path,
                attachments_enabled=self._extractors.has_extractors,
            )
        return self._store

    def _build_pipeline(self) -> RagIndexingPipeline:
        return RagIndexingPipeline(
            embedder=self._get_embedder(),
            store=self._get_store(),
            base_url=self._settings.base_url,
            chunk_size=self._settings.rag_chunk_size,
            chunk_overlap=self._settings.rag_chunk_overlap,
            max_file_size_bytes=int(self._settings.rag_max_file_size_mb * 1024 * 1024),
            extractor_registry=self._extractors,
        )

    def resolve_save_downloads(self, save_downloads: bool | None) -> bool:
        """Resolve per-call vs configured attachment retention policy."""
        if save_downloads is not None:
            return save_downloads
        if self._settings.rag_save_downloads is not None:
            return self._settings.rag_save_downloads
        raise RagError(
            "Attachment retention policy is not set. Please ask the user whether to keep "
            "downloaded attachments in EECLASS_DOWNLOAD_DIR (save_downloads=True) or "
            "delete them after indexing (save_downloads=False), or set "
            "EECLASS_RAG_SAVE_DOWNLOADS=true|false in .env."
        )

    async def sync_courses(
        self,
        client: EeClassClient,
        *,
        course_ids: Sequence[str] | None = None,
        sources: Sequence[SourceType] | None = None,
        include_attachments: bool = False,
        save_downloads: bool | None = None,
        rebuild: bool = False,
    ) -> IndexStats:
        self._ensure_enabled()
        resolved_save = (
            self.resolve_save_downloads(save_downloads) if include_attachments else False
        )
        pipeline = self._build_pipeline()
        return await pipeline.sync_courses(
            client,
            course_ids=course_ids,
            sources=sources,
            include_attachments=include_attachments,
            save_downloads=resolved_save,
            rebuild=rebuild,
        )

    def search(
        self,
        query: str,
        *,
        top_k: int = 5,
        course_id: str | None = None,
        semester: str | None = None,
        source_type: SourceType | None = None,
    ) -> list[SearchResult]:
        self._ensure_enabled()
        cleaned = query.strip()
        if not cleaned:
            raise ValueError("query must not be empty.")
        embedder = self._get_embedder()
        store = self._get_store()
        filters: dict[str, Any] = {}
        if course_id is not None:
            filters["course_id"] = str(course_id).strip()
        if semester is not None:
            filters["semester"] = semester.strip()
        if source_type is not None:
            filters["source_type"] = source_type.value

        query_vec = embedder.embed_query(cleaned)
        return store.query(
            query_vec,
            top_k=top_k,
            filters=filters or None,
            expected_model_id=embedder.model_id,
            expected_dimensions=embedder.dimensions,
        )

    def status(self) -> IndexStatus:
        self._ensure_enabled()
        embedder = self._get_embedder()
        store = self._get_store()
        return store.status(model_id=embedder.model_id, dimensions=embedder.dimensions)

    def clear(self, *, course_id: str | None = None) -> int:
        self._ensure_enabled()
        store = self._get_store()
        return store.delete_by_course(str(course_id).strip() if course_id is not None else None)

"""Text normalization, chunking, and content hashing for RAG documents."""

import hashlib
import re

from eeclass_mcp.parsers._html import has_credential

from .models import DocumentChunk, DocumentRecord

_WHITESPACE_LINES = re.compile(r"\n{3,}")
_SPLIT_PRIORITY = ("\n\n", "\n", "。", "！", "？", ". ", "! ", "? ", "；", "; ", " ")


def build_semantic_text(record: DocumentRecord) -> str:
    """Build the semantic input text for embedding without URLs or internal IDs."""
    header_parts: list[str] = []
    if record.course_name:
        header_parts.append(record.course_name.strip())
    header_parts.append(record.source_type.value)
    header_parts.append(record.title.strip())
    header = " | ".join(part for part in header_parts if part)

    body = _WHITESPACE_LINES.sub("\n\n", record.content.replace("\r\n", "\n")).strip()
    if not body:
        return header
    return f"{header}\n\n{body}"


def compute_content_hash(text: str) -> str:
    """Return a stable SHA-256 hex digest for change detection."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def split_text(text: str, chunk_size: int = 800, chunk_overlap: int = 120) -> list[str]:
    """Split ``text`` into overlapping chunks, preferring paragraph/sentence boundaries."""
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive.")
    if chunk_overlap < 0 or chunk_overlap >= chunk_size:
        raise ValueError("chunk_overlap must satisfy 0 <= chunk_overlap < chunk_size.")

    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= chunk_size:
        return [cleaned]

    chunks: list[str] = []
    start = 0
    length = len(cleaned)

    while start < length:
        end = min(start + chunk_size, length)
        if end < length:
            end = _find_split_boundary(cleaned, start, end, chunk_size)

        piece = cleaned[start:end].strip()
        if piece:
            chunks.append(piece)

        if end >= length:
            break
        next_start = max(end - chunk_overlap, start + 1)
        start = next_start

    return chunks


def _find_split_boundary(text: str, start: int, end: int, chunk_size: int) -> int:
    """Look backward in the second half of the window for a clean separator."""
    min_cut = start + max(chunk_size // 2, 1)
    window = text[min_cut:end]
    for sep in _SPLIT_PRIORITY:
        pos = window.rfind(sep)
        if pos != -1:
            return min_cut + pos + len(sep)
    return end


def _build_metadata(
    record: DocumentRecord,
    *,
    chunk_index: int,
    total_chunks: int,
    content_hash: str,
) -> dict[str, str | int | float | bool]:
    """Construct ChromaDB-compatible scalar metadata without leaking credentialed URLs."""
    if has_credential(record.url):
        raise ValueError(f"Refusing to store credentialed URL in RAG metadata: {record.doc_key}")

    metadata: dict[str, str | int | float | bool] = {
        "doc_key": record.doc_key,
        "item_id": record.item_id,
        "source_type": record.source_type.value,
        "course_id": record.course_id,
        "title": record.title.strip(),
        "url": record.url,
        "chunk_index": chunk_index,
        "total_chunks": total_chunks,
        "content_hash": content_hash,
        "attachment_count": len(record.attachments),
    }
    if record.course_name:
        metadata["course_name"] = record.course_name.strip()
    if record.semester:
        metadata["semester"] = record.semester.strip()
    if record.author:
        metadata["author"] = record.author.strip()
    if record.timestamp is not None:
        metadata["timestamp"] = record.timestamp.isoformat()
        metadata["timestamp_epoch"] = record.timestamp.timestamp()

    for key, value in record.extra_metadata.items():
        if key not in metadata:
            metadata[key] = value
    return metadata


def chunk_document(
    record: DocumentRecord,
    *,
    chunk_size: int = 800,
    chunk_overlap: int = 120,
) -> list[DocumentChunk]:
    """Convert a ``DocumentRecord`` into deterministic ``DocumentChunk`` items."""
    semantic_text = build_semantic_text(record)
    content_hash = compute_content_hash(semantic_text)
    raw_chunks = split_text(semantic_text, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
    total = len(raw_chunks)

    return [
        DocumentChunk(
            chunk_id=f"{record.doc_key}#chunk-{idx}",
            doc_key=record.doc_key,
            chunk_index=idx,
            total_chunks=total,
            content_hash=content_hash,
            text=text,
            metadata=_build_metadata(
                record,
                chunk_index=idx,
                total_chunks=total,
                content_hash=content_hash,
            ),
        )
        for idx, text in enumerate(raw_chunks)
    ]

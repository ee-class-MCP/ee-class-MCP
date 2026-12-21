"""Pydantic models for local RAG indexing and semantic search."""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from pydantic import AwareDatetime, BaseModel, Field

from eeclass_mcp.models.attachment import Attachment


@dataclass(slots=True)
class ExtractedTextSegment:
    """A logical text section extracted from a file (e.g. one PDF page or PPTX slide)."""

    text: str
    metadata: dict[str, str | int | float | bool] = field(default_factory=dict)


@dataclass(slots=True)
class ExtractedImageItem:
    """An image extracted from a file or slide for direct multimodal embedding."""

    image: Any
    label: str
    metadata: dict[str, str | int | float | bool] = field(default_factory=dict)


@dataclass(slots=True)
class ExtractedContent:
    """Result returned by an ``AttachmentExtractor``."""

    text_segments: list[ExtractedTextSegment] = field(default_factory=list)
    images: list[ExtractedImageItem] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not self.text_segments and not self.images


class SourceType(StrEnum):
    """Kind of ee-class content indexed into the vector store."""

    ANNOUNCEMENT = "announcement"
    ASSIGNMENT = "assignment"
    MATERIAL = "material"
    DISCUSSION = "discussion"
    QUIZ = "quiz"
    ATTACHMENT = "attachment"


class DocumentRecord(BaseModel):
    """Logical document before chunking.

    URLs and identifiers stay in metadata fields and are intentionally excluded
    from the text passed to the embedding model.
    """

    doc_key: str = Field(..., min_length=1, description="Stable logical key for upsert/diff.")
    source_type: SourceType = Field(..., description="Origin content category.")
    item_id: str = Field(..., min_length=1, description="ee-class item identifier.")
    course_id: str = Field(..., min_length=1, description="ee-class course identifier.")
    course_name: str | None = Field(default=None, description="Human-readable course title.")
    semester: str | None = Field(default=None, description="Academic semester code, e.g. 1151.")
    title: str = Field(..., min_length=1, description="Document title.")
    content: str = Field(default="", description="Semantic plain-text or Markdown body.")
    author: str | None = Field(default=None, description="Author or publisher, if known.")
    timestamp: AwareDatetime | None = Field(
        default=None,
        description="Primary timestamp (published_at, due_at, or last_post_at).",
    )
    url: str = Field(..., min_length=1, description="Credential-free public URL for citations.")
    attachments: list[Attachment] = Field(
        default_factory=list,
        description="Attachments linked to this document for future extraction/indexing.",
    )
    extra_metadata: dict[str, str | int | float | bool] = Field(
        default_factory=dict,
        description="Additional scalar metadata stored alongside the chunks.",
    )


class DocumentChunk(BaseModel):
    """A single chunk ready to be embedded and stored in the vector database."""

    chunk_id: str = Field(..., min_length=1, description="Deterministic primary key.")
    doc_key: str = Field(..., min_length=1, description="Parent DocumentRecord key.")
    chunk_index: int = Field(..., ge=0, description="Zero-based index within the document.")
    total_chunks: int = Field(..., ge=1, description="Total chunks produced for this document.")
    content_hash: str = Field(
        ...,
        min_length=1,
        description="SHA-256 hash of the parent document's normalized embedding input.",
    )
    text: str = Field(..., min_length=1, description="Semantic text sent to the embedding model.")
    metadata: dict[str, str | int | float | bool] = Field(
        default_factory=dict,
        description="Scalar metadata stored in the vector database payload.",
    )


class SearchResult(BaseModel):
    """A single semantic search hit returned by RAG query tools."""

    chunk_id: str = Field(..., description="Matched chunk identifier.")
    doc_key: str = Field(..., description="Parent document identifier.")
    source_type: SourceType = Field(..., description="Content category.")
    course_id: str = Field(..., description="Course identifier.")
    course_name: str | None = Field(default=None, description="Course title, if indexed.")
    semester: str | None = Field(default=None, description="Academic semester, if indexed.")
    title: str = Field(..., description="Source item title.")
    snippet: str = Field(..., description="Matched semantic text chunk.")
    url: str = Field(..., description="Credential-free source URL for citation.")
    score: float = Field(..., description="Cosine similarity score (higher is more similar).")
    timestamp: str | None = Field(default=None, description="ISO 8601 timestamp, if available.")
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Additional stored metadata for this chunk.",
    )


class IndexStats(BaseModel):
    """Summary returned by ``sync_course_index``."""

    courses_scanned: int = 0
    documents_seen: int = 0
    documents_added: int = 0
    documents_updated: int = 0
    documents_skipped: int = 0
    chunks_upserted: int = 0
    chunks_deleted: int = 0
    attachments_seen: int = 0
    attachments_indexed: int = 0
    attachments_skipped: int = 0
    images_indexed: int = 0
    errors: list[str] = Field(default_factory=list)
    elapsed_seconds: float = 0.0
    model_id: str = ""
    dimensions: int = 0


class IndexStatus(BaseModel):
    """Current state summary returned by ``get_index_status``."""

    backend: str
    db_path: str
    model_id: str
    dimensions: int
    total_chunks: int
    total_documents: int
    courses: list[str] = Field(default_factory=list)
    source_counts: dict[str, int] = Field(default_factory=dict)
    attachments_enabled: bool = False

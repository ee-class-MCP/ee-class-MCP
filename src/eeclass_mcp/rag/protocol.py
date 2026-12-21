"""Protocol contracts for pluggable embedders, vector stores, and attachment extractors."""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from eeclass_mcp.models.attachment import Attachment

from .models import DocumentChunk, ExtractedContent, IndexStatus, SearchResult


class RagError(Exception):
    """Base exception for local RAG errors."""


class RagDependencyError(RagError):
    """Raised when optional RAG packages (e.g. sentence-transformers, chromadb) are missing."""


class IndexSchemaMismatchError(RagError):
    """Raised when the configured model/dimension differs from the persisted vector store."""


@runtime_checkable
class Embedder(Protocol):
    """Contract for generating normalized query and document embeddings."""

    @property
    def model_id(self) -> str:
        """Identifier of the embedding model used to produce vectors."""
        ...

    @property
    def dimensions(self) -> int:
        """Output vector dimensionality (after any MRL truncation)."""
        ...

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """Encode one or more document chunks using the document prompt."""
        ...

    def embed_query(self, query: str) -> list[float]:
        """Encode a single search query using the search-query prompt."""
        ...

    def embed_images(self, images: Sequence[Any]) -> list[list[float]]:
        """Encode one or more PIL images into the shared vector space."""
        ...


@runtime_checkable
class VectorStore(Protocol):
    """Contract for persisting and searching document chunk embeddings."""

    def get_doc_hashes(self, doc_keys: Sequence[str] | None = None) -> dict[str, str]:
        """Return ``{doc_key: content_hash}`` for currently indexed documents."""
        ...

    def get_doc_chunk_ids(self, doc_key: str) -> list[str]:
        """Return all stored chunk IDs belonging to ``doc_key``."""
        ...

    def upsert(
        self,
        chunks: Sequence[DocumentChunk],
        embeddings: Sequence[Sequence[float]],
        *,
        model_id: str,
        dimensions: int,
    ) -> None:
        """Insert or update chunk texts, metadata, and vectors atomically per document."""
        ...

    def delete_chunks(self, chunk_ids: Sequence[str]) -> int:
        """Delete chunks by primary key; return the number removed."""
        ...

    def delete_by_course(self, course_id: str | None = None) -> int:
        """Delete chunks for a single course, or all chunks when ``course_id`` is ``None``."""
        ...

    def query(
        self,
        embedding: Sequence[float],
        *,
        top_k: int = 5,
        filters: Mapping[str, Any] | None = None,
        expected_model_id: str | None = None,
        expected_dimensions: int | None = None,
    ) -> list[SearchResult]:
        """Run cosine-similarity search with optional scalar metadata filters."""
        ...

    def status(self, *, model_id: str, dimensions: int) -> IndexStatus:
        """Return aggregate statistics about the persisted vector store."""
        ...


@runtime_checkable
class AttachmentExtractor(Protocol):
    """Extension hook for extracting indexable text from downloaded attachments."""

    def supports(self, attachment: Attachment) -> bool:
        """Return True when this extractor can handle ``attachment``."""
        ...

    def extract(self, file_path: Path, attachment: Attachment) -> ExtractedContent:
        """Extract text segments and/or images from ``file_path``."""
        ...

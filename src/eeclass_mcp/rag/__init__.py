"""Local RAG indexing and semantic search package for ee-class-MCP."""

from .models import (
    DocumentChunk,
    DocumentRecord,
    IndexStats,
    IndexStatus,
    SearchResult,
    SourceType,
)
from .protocol import AttachmentExtractor, Embedder, VectorStore

__all__ = [
    "AttachmentExtractor",
    "DocumentChunk",
    "DocumentRecord",
    "Embedder",
    "IndexStats",
    "IndexStatus",
    "SearchResult",
    "SourceType",
    "VectorStore",
]

"""Persistent ChromaDB vector store implementation."""

import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from chromadb import ClientAPI, Collection

from .models import DocumentChunk, IndexStatus, SearchResult, SourceType
from .protocol import IndexSchemaMismatchError, RagDependencyError

logger = logging.getLogger(__name__)

DEFAULT_COLLECTION_NAME = "eeclass_knowledge"
_META_MODEL_ID = "eeclass_embed_model"
_META_DIMENSIONS = "eeclass_embed_dimensions"


def _build_where_clause(filters: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Convert scalar filters into ChromaDB's ``where`` syntax."""
    if not filters:
        return None
    items = [(k, v) for k, v in filters.items() if v is not None]
    if not items:
        return None
    if len(items) == 1:
        key, value = items[0]
        return {key: value}
    return {"$and": [{key: value} for key, value in items]}


def _validate_schema(collection: Any, model_id: str, dimensions: int) -> None:
    meta = collection.metadata or {}
    stored_model = meta.get(_META_MODEL_ID)
    stored_dims = meta.get(_META_DIMENSIONS)
    if stored_model is None and stored_dims is None:
        return
    if stored_model != model_id or int(stored_dims) != dimensions:
        raise IndexSchemaMismatchError(
            f"Vector store was built with model={stored_model!r}, dimensions={stored_dims}, "
            f"but current configuration uses model={model_id!r}, dimensions={dimensions}. "
            "Run sync_course_index(rebuild=True) or clear_course_index() first."
        )


class ChromaVectorStore:
    """Local persistent ChromaDB store with model/dimension schema protection."""

    def __init__(
        self,
        db_path: Path | str,
        *,
        collection_name: str = DEFAULT_COLLECTION_NAME,
        attachments_enabled: bool = False,
    ) -> None:
        self._db_path = Path(db_path)
        self._collection_name = collection_name
        self._attachments_enabled = attachments_enabled
        self._client: ClientAPI | None = None
        self._collection: Collection | None = None

    def _ensure_collection(self) -> Any:
        if self._collection is not None:
            return self._collection

        try:
            import chromadb
            from chromadb.config import Settings as ChromaSettings
        except ImportError as exc:
            raise RagDependencyError(
                "Optional RAG dependencies are not installed. "
                "Install CPU with `uv sync --extra rag` "
                "or NVIDIA CUDA with `uv sync --extra rag-cuda`."
            ) from exc

        self._db_path.mkdir(parents=True, exist_ok=True)
        logger.info("Opening ChromaDB persistent store at %s.", self._db_path)
        self._client = chromadb.PersistentClient(
            path=str(self._db_path),
            settings=ChromaSettings(anonymized_telemetry=False),
        )
        self._collection = self._client.get_or_create_collection(
            name=self._collection_name,
            metadata={"hnsw:space": "cosine"},
        )
        return self._collection

    @staticmethod
    def _record_schema(collection: Any, model_id: str, dimensions: int) -> None:
        meta = dict(collection.metadata or {})
        if meta.get(_META_MODEL_ID) == model_id and meta.get(_META_DIMENSIONS) == dimensions:
            return
        # ChromaDB rejects collection.modify() if immutable hnsw:* keys are included.
        updated = {k: v for k, v in meta.items() if not k.startswith("hnsw:")}
        updated[_META_MODEL_ID] = model_id
        updated[_META_DIMENSIONS] = dimensions
        collection.modify(metadata=updated)

    def get_doc_hashes(self, doc_keys: Sequence[str] | None = None) -> dict[str, str]:
        collection = self._ensure_collection()
        where: dict[str, Any] | None = None
        if doc_keys is not None:
            if not doc_keys:
                return {}
            unique_keys = list(dict.fromkeys(doc_keys))
            where = (
                {"doc_key": unique_keys[0]}
                if len(unique_keys) == 1
                else {"doc_key": {"$in": unique_keys}}
            )

        data = collection.get(where=where, include=["metadatas"])
        hashes: dict[str, str] = {}
        for meta in data.get("metadatas") or []:
            if not meta:
                continue
            doc_key = meta.get("doc_key")
            content_hash = meta.get("content_hash")
            if isinstance(doc_key, str) and isinstance(content_hash, str):
                hashes[doc_key] = content_hash
        return hashes

    def get_doc_chunk_ids(self, doc_key: str) -> list[str]:
        collection = self._ensure_collection()
        data = collection.get(where={"doc_key": doc_key}, include=[])
        return list(data.get("ids") or [])

    def upsert(
        self,
        chunks: Sequence[DocumentChunk],
        embeddings: Sequence[Sequence[float]],
        *,
        model_id: str,
        dimensions: int,
    ) -> None:
        if not chunks:
            return
        if len(chunks) != len(embeddings):
            raise ValueError("chunks and embeddings must have the same length.")

        collection = self._ensure_collection()
        _validate_schema(collection, model_id, dimensions)
        self._record_schema(collection, model_id, dimensions)

        collection.upsert(
            ids=[chunk.chunk_id for chunk in chunks],
            documents=[chunk.text for chunk in chunks],
            metadatas=[chunk.metadata for chunk in chunks],
            embeddings=[list(vec) for vec in embeddings],
        )

    def delete_chunks(self, chunk_ids: Sequence[str]) -> int:
        if not chunk_ids:
            return 0
        collection = self._ensure_collection()
        unique_ids = list(dict.fromkeys(chunk_ids))
        collection.delete(ids=unique_ids)
        return len(unique_ids)

    def delete_by_course(self, course_id: str | None = None) -> int:
        collection = self._ensure_collection()
        where = {"course_id": course_id} if course_id is not None else None
        existing = collection.get(where=where, include=[])
        ids = list(existing.get("ids") or [])
        if ids:
            collection.delete(ids=ids)
        if course_id is None and self._client is not None:
            # Reset collection schema metadata when clearing the entire index.
            self._client.delete_collection(name=self._collection_name)
            self._collection = self._client.get_or_create_collection(
                name=self._collection_name,
                metadata={"hnsw:space": "cosine"},
            )
        return len(ids)

    def query(
        self,
        embedding: Sequence[float],
        *,
        top_k: int = 5,
        filters: Mapping[str, Any] | None = None,
        expected_model_id: str | None = None,
        expected_dimensions: int | None = None,
    ) -> list[SearchResult]:
        if top_k <= 0:
            raise ValueError("top_k must be positive.")

        collection = self._ensure_collection()
        if expected_model_id is not None and expected_dimensions is not None:
            _validate_schema(collection, expected_model_id, expected_dimensions)

        total = collection.count()
        if total == 0:
            return []

        where = _build_where_clause(filters)
        result = collection.query(
            query_embeddings=[list(embedding)],
            n_results=min(top_k, total),
            where=where,
            include=["documents", "metadatas", "distances"],
        )

        ids = (result.get("ids") or [[]])[0]
        documents = (result.get("documents") or [[]])[0]
        metadatas = (result.get("metadatas") or [[]])[0]
        distances = (result.get("distances") or [[]])[0]

        hits: list[SearchResult] = []
        for chunk_id, snippet, meta, distance in zip(
            ids, documents, metadatas, distances, strict=True
        ):
            payload = dict(meta or {})
            similarity = round(1.0 - float(distance), 6)
            raw_source = str(payload.get("source_type", SourceType.ANNOUNCEMENT.value))
            source_type = (
                SourceType(raw_source)
                if raw_source in SourceType._value2member_map_
                else SourceType.ANNOUNCEMENT
            )
            hits.append(
                SearchResult(
                    chunk_id=chunk_id,
                    doc_key=str(payload.get("doc_key", "")),
                    source_type=source_type,
                    course_id=str(payload.get("course_id", "")),
                    course_name=(str(payload["course_name"]) if "course_name" in payload else None),
                    semester=str(payload["semester"]) if "semester" in payload else None,
                    title=str(payload.get("title", "")),
                    snippet=snippet or "",
                    url=str(payload.get("url", "")),
                    score=similarity,
                    timestamp=str(payload["timestamp"]) if "timestamp" in payload else None,
                    metadata=payload,
                )
            )
        return hits

    def status(self, *, model_id: str, dimensions: int) -> IndexStatus:
        collection = self._ensure_collection()
        meta = collection.metadata or {}
        stored_model = str(meta.get(_META_MODEL_ID) or model_id)
        stored_dims = int(meta.get(_META_DIMENSIONS) or dimensions)

        data = collection.get(include=["metadatas"])
        metadatas = data.get("metadatas") or []
        doc_sources: dict[str, str] = {}
        courses: set[str] = set()
        for item in metadatas:
            if not item:
                continue
            doc_key = item.get("doc_key")
            source_type = item.get("source_type")
            course_id = item.get("course_id")
            if isinstance(doc_key, str) and isinstance(source_type, str):
                doc_sources.setdefault(doc_key, source_type)
            if isinstance(course_id, str):
                courses.add(course_id)

        source_counts: dict[str, int] = {}
        for source in doc_sources.values():
            source_counts[source] = source_counts.get(source, 0) + 1

        return IndexStatus(
            backend="chroma",
            db_path=str(self._db_path),
            model_id=stored_model,
            dimensions=stored_dims,
            total_chunks=len(metadatas),
            total_documents=len(doc_sources),
            courses=sorted(courses),
            source_counts=dict(sorted(source_counts.items())),
            attachments_enabled=self._attachments_enabled,
        )

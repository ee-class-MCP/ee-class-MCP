"""MCP tools for local RAG indexing and semantic search."""

import logging

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from eeclass_mcp.app_context import get_app_context
from eeclass_mcp.rag.models import IndexStats, IndexStatus, SearchResult, SourceType
from eeclass_mcp.rag.pipeline import RagService
from eeclass_mcp.rag.protocol import RagError

logger = logging.getLogger(__name__)


def _get_rag_service(ctx: Context) -> RagService:
    app = get_app_context(ctx)
    if app.rag_service is None:
        raise ToolError("RAG service is not initialized on this server.")
    return app.rag_service


def _parse_sources(sources: list[str] | None) -> list[SourceType] | None:
    if not sources:
        return None
    parsed: list[SourceType] = []
    allowed = {SourceType.ANNOUNCEMENT, SourceType.ASSIGNMENT, SourceType.MATERIAL}
    for raw in sources:
        try:
            item = SourceType(raw.strip().lower())
        except ValueError as exc:
            valid = ", ".join(sorted(s.value for s in allowed))
            raise ToolError(f"Unsupported source type {raw!r}. Valid values: {valid}.") from exc
        if item not in allowed:
            valid = ", ".join(sorted(s.value for s in allowed))
            raise ToolError(
                f"Source type {item.value!r} is not yet enabled for indexing. "
                f"Currently supported: {valid}."
            )
        parsed.append(item)
    return parsed


async def sync_course_index(
    ctx: Context,
    course_ids: list[int] | None = None,
    sources: list[str] | None = None,
    include_attachments: bool = False,
    save_downloads: bool | None = None,
    rebuild: bool = False,
) -> IndexStats:
    """Incrementally fetch and index ee-class course content into the local vector store.

    Indexes announcements, assignments, and course materials, and when
    ``include_attachments=True`` also indexes supported common attachment types (PDF, DOCX,
    PPTX, plain text/code, and images via the multimodal vision encoder) up to the configured
    size limit (default 25 MB).

    When ``include_attachments=True`` and ``EECLASS_RAG_SAVE_DOWNLOADS`` is not configured,
    ask the user whether to save downloaded files permanently before passing ``save_downloads``.

    Args:
        course_ids: Optional list of ee-class course IDs. Defaults to current-semester courses.
        sources: Optional list of source types ('announcement', 'assignment', 'material').
        include_attachments: Download and index supported attachments on fetched items.
        save_downloads: True to keep downloaded attachments in EECLASS_DOWNLOAD_DIR,
            False to delete temporary files after indexing, None to use .env policy or prompt.
        rebuild: If True, delete targeted existing vectors and recompute embeddings.
    """
    app = get_app_context(ctx)
    rag = _get_rag_service(ctx)
    parsed_sources = _parse_sources(sources)
    try:
        return await rag.sync_courses(
            app.client,
            course_ids=[str(cid) for cid in course_ids] if course_ids else None,
            sources=parsed_sources,
            include_attachments=include_attachments,
            save_downloads=save_downloads,
            rebuild=rebuild,
        )
    except RagError as exc:
        raise ToolError(str(exc)) from exc


async def search_course_knowledge(
    ctx: Context,
    query: str,
    top_k: int = 5,
    course_id: int | None = None,
    semester: str | None = None,
    source_type: str | None = None,
) -> list[SearchResult]:
    """Semantically search indexed ee-class announcements, assignments, and materials.

    Returns matching text snippets with cosine similarity scores and credential-free source URLs.

    Args:
        query: Natural-language search query.
        top_k: Maximum number of matching chunks to return (must be > 0).
        course_id: Optional filter limiting results to one course ID.
        semester: Optional filter limiting results to one academic semester (e.g. '1151').
        source_type: Optional filter ('announcement', 'assignment', 'attachment', etc.).
    """
    rag = _get_rag_service(ctx)
    parsed_source: SourceType | None = None
    if source_type is not None:
        try:
            parsed_source = SourceType(source_type.strip().lower())
        except ValueError as exc:
            valid = ", ".join(s.value for s in SourceType)
            raise ToolError(f"Invalid source_type {source_type!r}. Valid values: {valid}.") from exc

    try:
        return rag.search(
            query,
            top_k=top_k,
            course_id=str(course_id) if course_id is not None else None,
            semester=semester,
            source_type=parsed_source,
        )
    except (RagError, ValueError) as exc:
        raise ToolError(str(exc)) from exc


async def get_index_status(ctx: Context) -> IndexStatus:
    """Return statistics about the local RAG vector store (model, dimensions, counts)."""
    rag = _get_rag_service(ctx)
    try:
        return rag.status()
    except RagError as exc:
        raise ToolError(str(exc)) from exc


async def clear_course_index(ctx: Context, course_id: int | None = None) -> dict[str, int | str]:
    """Delete indexed chunks for a specific course, or clear the entire local vector store.

    Args:
        course_id: Course ID to delete. Omit to clear all indexed courses and reset schema info.
    """
    rag = _get_rag_service(ctx)
    try:
        deleted = rag.clear(course_id=str(course_id) if course_id is not None else None)
    except RagError as exc:
        raise ToolError(str(exc)) from exc
    return {
        "scope": str(course_id) if course_id is not None else "all",
        "deleted_chunks": deleted,
    }


def register(mcp: MCPServer) -> None:
    """Register local RAG tools on the MCPServer."""
    mcp.tool()(sync_course_index)
    mcp.tool()(search_course_knowledge)
    mcp.tool()(get_index_status)
    mcp.tool()(clear_course_index)

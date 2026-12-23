"""Offline MCP tool tests for src/eeclass_mcp/tools/rag.py."""

from unittest.mock import MagicMock

from mcp import Client

from eeclass_mcp.client.protocol import EeClassClient
from eeclass_mcp.config import Settings
from eeclass_mcp.rag.models import IndexStats, IndexStatus, SearchResult, SourceType
from eeclass_mcp.rag.pipeline import RagService
from eeclass_mcp.server import create_server

RAG_TOOLS = {
    "sync_course_index",
    "search_course_knowledge",
    "get_index_status",
    "clear_course_index",
}


class FakeRagService(RagService):
    """In-memory stub for verifying MCP tool registration and argument handling."""

    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self.last_sync_kwargs: dict | None = None
        self.last_search_kwargs: dict | None = None
        self.last_clear_course_id: str | None = "unset"

    async def sync_courses(self, client, **kwargs) -> IndexStats:
        self.last_sync_kwargs = kwargs
        return IndexStats(
            courses_scanned=1,
            documents_seen=2,
            documents_added=2,
            chunks_upserted=3,
            model_id="google/embeddinggemma-2",
            dimensions=512,
        )

    def search(self, query: str, **kwargs) -> list[SearchResult]:
        self.last_search_kwargs = {"query": query, **kwargs}
        return [
            SearchResult(
                chunk_id="40286:announcement:1#chunk-0",
                doc_key="40286:announcement:1",
                source_type=SourceType.ANNOUNCEMENT,
                course_id="40286",
                title="期中考通知",
                snippet="範圍第一章到第四章",
                url="https://ncueeclass.ncu.edu.tw/course/bulletin/40286",
                score=0.92,
            )
        ]

    def status(self) -> IndexStatus:
        return IndexStatus(
            backend="chroma",
            db_path="data/rag_db",
            model_id="google/embeddinggemma-2",
            dimensions=512,
            total_chunks=3,
            total_documents=2,
            courses=["40286"],
            source_counts={"announcement": 2},
        )

    def clear(self, *, course_id: str | None = None) -> int:
        self.last_clear_course_id = course_id
        return 3


def _make_server() -> tuple:
    settings = Settings(_env_file=None)
    holder: dict[str, FakeRagService] = {}

    def _rag_factory(cfg: Settings) -> FakeRagService:
        svc = FakeRagService(cfg)
        holder["svc"] = svc
        return svc

    server = create_server(
        settings=settings,
        client_factory=lambda _: MagicMock(spec=EeClassClient),
        rag_service_factory=_rag_factory,
    )
    return server, holder


async def test_rag_tools_registered() -> None:
    server, _ = _make_server()
    names = {tool.name for tool in await server.list_tools()}
    assert names >= RAG_TOOLS


async def test_rag_tools_roundtrip() -> None:
    server, holder = _make_server()
    async with Client(server) as client:
        sync_res = await client.call_tool(
            "sync_course_index",
            {"course_ids": [40286], "sources": ["announcement"]},
        )
        assert not sync_res.is_error, sync_res.content
        assert sync_res.structured_content["documents_added"] == 2
        assert holder["svc"].last_sync_kwargs["sources"] == [SourceType.ANNOUNCEMENT]

        search_res = await client.call_tool(
            "search_course_knowledge",
            {"query": "期中考範圍", "top_k": 3, "course_id": 40286, "source_type": "announcement"},
        )
        assert not search_res.is_error, search_res.content
        hits = search_res.structured_content["result"]
        assert len(hits) == 1
        assert hits[0]["url"] == "https://ncueeclass.ncu.edu.tw/course/bulletin/40286"
        assert holder["svc"].last_search_kwargs["course_id"] == "40286"

        status_res = await client.call_tool("get_index_status", {})
        assert not status_res.is_error, status_res.content
        assert status_res.structured_content["dimensions"] == 512

        clear_res = await client.call_tool("clear_course_index", {"course_id": 40286})
        assert not clear_res.is_error, clear_res.content
        assert clear_res.structured_content == {"scope": "40286", "deleted_chunks": 3}


async def test_rag_tools_reject_invalid_source_type() -> None:
    server, holder = _make_server()
    async with Client(server) as client:
        mat_res = await client.call_tool("sync_course_index", {"sources": ["material"]})
        assert not mat_res.is_error, mat_res.content
        assert holder["svc"].last_sync_kwargs["sources"] == [SourceType.MATERIAL]

        sync_res = await client.call_tool("sync_course_index", {"sources": ["quiz"]})
        assert sync_res.is_error

        search_res = await client.call_tool(
            "search_course_knowledge",
            {"query": "test", "source_type": "invalid_type"},
        )
        assert search_res.is_error

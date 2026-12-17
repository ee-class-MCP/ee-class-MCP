"""Offline unit tests for tools/assignments.py, using existing HTML fixtures."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from eeclass_mcp.app_context import AppContext
from eeclass_mcp.config import Settings
from eeclass_mcp.models.assignment import AssignmentStatus
from eeclass_mcp.tools.assignments import get_assignment_detail

FIXTURES = Path(__file__).parent.parent / "fixtures"


class FakeClient:
    """Stands in for the real ee-class client: returns a fixture page for each path."""

    def __init__(self, pages: dict[str, str]) -> None:
        self.pages = pages
        self.paths: list[str] = []

    async def get_html(self, path: str) -> str:
        self.paths.append(path)
        return self.pages[path]


def _make_ctx(client: FakeClient) -> SimpleNamespace:
    app = AppContext(settings=Settings(_env_file=None), client=client)
    return SimpleNamespace(request_context=SimpleNamespace(lifespan_context=app))


def _load(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


async def test_get_assignment_detail_int_id():
    client = FakeClient({"/course/homework/72152": _load("course_homework_72152.html")})
    ctx = _make_ctx(client)

    assignment = await get_assignment_detail(ctx, 72152)

    assert client.paths == ["/course/homework/72152"]
    assert assignment.id == "72152"
    assert assignment.course_id == "40285"
    assert assignment.title == "Exercise 1"
    assert assignment.allow_late is True
    assert assignment.weight == pytest.approx(0.05)
    assert assignment.submitted_count == 34
    assert assignment.status == AssignmentStatus.SUBMITTED
    assert assignment.content is not None


async def test_get_assignment_detail_str_id():
    client = FakeClient({"/course/homework/75575": _load("course_homework_75575.html")})
    ctx = _make_ctx(client)

    assignment = await get_assignment_detail(ctx, "75575")

    assert client.paths == ["/course/homework/75575"]
    assert assignment.id == "75575"
    assert assignment.course_id == "40304"
    assert assignment.title == "First Presentation – Slide Upload"
    assert assignment.allow_late is False
    assert assignment.weight == pytest.approx(0.2)
    assert assignment.submitted_count == 16
    assert assignment.status == AssignmentStatus.SUBMITTED


async def test_get_assignment_detail_invalid_page_raises():
    client = FakeClient({"/course/homework/99999": _load("dashboard.html")})
    ctx = _make_ctx(client)

    with pytest.raises(ValueError, match="Not an assignment page"):
        await get_assignment_detail(ctx, 99999)

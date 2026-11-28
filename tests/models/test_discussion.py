"""Tests for the Discussion and Post models (docs section 3.9)."""

from datetime import datetime, timedelta

import pytest
from pydantic import HttpUrl, ValidationError

import eeclass_mcp.models
from eeclass_mcp.models.file import Attachment
from eeclass_mcp.models.submission import Submission

MATERIAL_EXAMPLE = {
    "id": "279644",
    "course_id": "40285",
    "type": "material",
    "board": "material",
    "title": None,
    "reply_count": 0,
    "last_post_at": "2026-10-05T16:01:35+08:00",
    "last_poster": "同學C",
    "url": "https://ncueeclass.ncu.edu.tw/media/doc/249841#cmt279644",
    "material_id": "249841",
    "posts": [],
}

THREAD_EXAMPLE = {
    "id": "286539",
    "course_id": "40286",
    "type": "course",
    "board": "general",
    "title": "Lex 編譯器設定",
    "reply_count": 2,
    "last_post_at": "2026-11-11T00:00:00+08:00",
    "last_poster": "同學A",
    "url": "https://ncueeclass.ncu.edu.tw/course/courseDiscuss/286539",
    "material_id": None,
    "posts": [
        {
            "floor": 0,
            "title": None,
            "author": "同學A",
            "posted_at": "2026-11-09T00:00:00+08:00",
            "content": "助教您好，請問評測系統會先用 Flex 轉譯嗎？",
            "attachments": [],
            "likes": 0,
        },
        {
            "floor": 1,
            "title": None,
            "author": "助教B",
            "posted_at": "2026-11-09T00:00:00+08:00",
            "content": "同學你好：會先轉譯再用 g++ 編譯。",
            "attachments": [
                {
                    "id": "2801234",
                    "filename": "評測流程.pdf",
                    "download_url": "https://ncueeclass.ncu.edu.tw/filedownload/2801234",
                    "file_size": "210 KB",
                }
            ],
            "likes": 1,
        },
        {
            "floor": 2,
            "title": None,
            "author": "同學A",
            "posted_at": "2026-11-11T00:00:00+08:00",
            "content": "好的，謝謝助教。",
            "attachments": [],
            "likes": 0,
        },
    ],
}

REQUIRED = {
    "id": "286539",
    "course_id": "40286",
    "type": "course",
    "board": "general",
    "reply_count": 2,
    "url": "https://ncueeclass.ncu.edu.tw/course/courseDiscuss/286539",
}

POST_REQUIRED = {"floor": 0, "author": "同學A"}


def test_material_example_round_trip():
    from eeclass_mcp.models import discussion as discussion_module

    discussion = discussion_module.Discussion(**MATERIAL_EXAMPLE)

    assert discussion.model_dump(mode="json") == MATERIAL_EXAMPLE


def test_thread_example_round_trip():
    from eeclass_mcp.models import discussion as discussion_module

    discussion = discussion_module.Discussion(**THREAD_EXAMPLE)

    assert discussion.model_dump(mode="json") == THREAD_EXAMPLE


def test_field_types():
    from eeclass_mcp.models import discussion as discussion_module

    discussion = discussion_module.Discussion(**THREAD_EXAMPLE)

    assert isinstance(discussion.last_post_at, datetime)
    assert discussion.last_post_at.utcoffset() == timedelta(hours=8)
    assert type(discussion.reply_count) is int
    assert isinstance(discussion.type, discussion_module.DiscussionType)
    assert isinstance(discussion.board, discussion_module.DiscussionBoard)
    assert isinstance(discussion.url, HttpUrl)
    assert isinstance(discussion.posts[0], discussion_module.Post)
    assert isinstance(discussion.posts[1].attachments[0], Attachment)
    for post in discussion.posts:
        assert isinstance(post.posted_at, datetime)
        assert post.posted_at.utcoffset() == timedelta(hours=8)
        assert type(post.floor) is int
        assert type(post.likes) is int


def test_enum_values():
    from eeclass_mcp.models import discussion as discussion_module

    discussion_class = discussion_module.Discussion
    types = {item.value for item in discussion_module.DiscussionType}
    boards = {item.value for item in discussion_module.DiscussionBoard}

    assert types == {"course", "material"}
    assert boards == {"general", "homework", "team", "material"}
    with pytest.raises(ValidationError):
        discussion_class(**{**REQUIRED, "type": "forum"})
    with pytest.raises(ValidationError):
        discussion_class(**{**REQUIRED, "board": "news"})


def test_discussion_defaults():
    from eeclass_mcp.models import discussion as discussion_module

    first = discussion_module.Discussion(**REQUIRED)
    second = discussion_module.Discussion(**REQUIRED)

    assert first.title is None
    assert first.last_post_at is None
    assert first.last_poster is None
    assert first.material_id is None
    assert first.posts == []
    first.posts.append(discussion_module.Post(**POST_REQUIRED))
    assert second.posts == []


@pytest.mark.parametrize("field", ["id", "course_id", "type", "board", "reply_count", "url"])
def test_discussion_required_fields(field):
    from eeclass_mcp.models import discussion as discussion_module

    discussion_class = discussion_module.Discussion
    data = {key: value for key, value in REQUIRED.items() if key != field}

    with pytest.raises(ValidationError) as error:
        discussion_class(**data)

    assert [e["loc"] for e in error.value.errors()] == [(field,)]


def test_post_inherits_submission():
    from eeclass_mcp.models import discussion as discussion_module

    post_class = discussion_module.Post

    assert post_class.__bases__ == (Submission,)
    with pytest.raises(ValidationError):
        post_class(**POST_REQUIRED, title="Re: QA4")
    post = post_class(**POST_REQUIRED)
    assert post.title is None
    assert post.posted_at is None
    assert post.content is None
    assert post.attachments == []
    assert post.likes == 0


@pytest.mark.parametrize("field", ["floor", "author"])
def test_post_required_fields(field):
    from eeclass_mcp.models import discussion as discussion_module

    post_class = discussion_module.Post
    data = {key: value for key, value in POST_REQUIRED.items() if key != field}

    with pytest.raises(ValidationError) as error:
        post_class(**data)

    assert [e["loc"] for e in error.value.errors()] == [(field,)]


def test_material_id_rule():
    from eeclass_mcp.models import discussion as discussion_module

    discussion_class = discussion_module.Discussion

    comment = {**REQUIRED, "type": "material", "board": "material"}

    material = discussion_class(**comment, material_id="249841")
    assert material.material_id == "249841"

    with pytest.raises(ValidationError, match="material_id is required"):
        discussion_class(**comment)
    with pytest.raises(ValidationError, match="material_id is required"):
        discussion_class(**comment, material_id=None)

    course = discussion_class(**REQUIRED)
    assert course.material_id is None


@pytest.mark.parametrize(
    ("discussion_type", "board"),
    [
        ("material", "material"),
        ("course", "general"),
        ("course", "homework"),
        ("course", "team"),
    ],
)
def test_type_board_match(discussion_type, board):
    from eeclass_mcp.models import discussion as discussion_module

    data = {**REQUIRED, "type": discussion_type, "board": board, "material_id": "249841"}
    discussion = discussion_module.Discussion(**data)

    assert (discussion.type, discussion.board) == (discussion_type, board)


@pytest.mark.parametrize(
    ("discussion_type", "board"),
    [
        ("material", "general"),
        ("material", "homework"),
        ("material", "team"),
        ("course", "material"),
    ],
)
def test_type_board_mismatch(discussion_type, board):
    from eeclass_mcp.models import discussion as discussion_module

    data = {**REQUIRED, "type": discussion_type, "board": board, "material_id": "249841"}

    with pytest.raises(ValidationError, match="board must be material"):
        discussion_module.Discussion(**data)


def test_exported():
    names = {"Discussion", "DiscussionType", "DiscussionBoard", "Post"}

    assert names <= set(eeclass_mcp.models.__all__)

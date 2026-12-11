"""Pure HTML/JSON parsers with no network dependencies."""

from .announcement import parse_announcements
from .assignment import parse_assignment_detail, parse_assignments
from .course import parse_courses
from .discussion import parse_discussion_thread, parse_discussions
from .material import parse_materials

__all__ = [
    "parse_announcements",
    "parse_assignment_detail",
    "parse_assignments",
    "parse_courses",
    "parse_discussion_thread",
    "parse_discussions",
    "parse_materials",
]

"""Pure HTML/JSON parsers with no network dependencies."""

from .announcement import parse_announcement_content, parse_announcements
from .assignment import parse_assignment_detail, parse_assignments
from .course import parse_courses
from .discussion import parse_discussion_thread, parse_discussions
from .event import parse_events
from .material import parse_material_detail, parse_materials
from .quiz import parse_quiz_detail, parse_quizzes

__all__ = [
    "parse_announcement_content",
    "parse_announcements",
    "parse_assignment_detail",
    "parse_assignments",
    "parse_courses",
    "parse_discussion_thread",
    "parse_discussions",
    "parse_events",
    "parse_material_detail",
    "parse_materials",
    "parse_quiz_detail",
    "parse_quizzes",
]

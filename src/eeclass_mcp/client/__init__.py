"""Client layer (Playwright auth + httpx session & downloads)."""

from eeclass_mcp.models.assignment import SubmissionAttachment

from . import routes
from .auth import PlaywrightAuthProvider
from .http_client import HttpxEeClassClient
from .protocol import (
    MAX_ATTACHMENT_SIZE_BYTES,
    AssignmentAlreadySubmittedError,
    AssignmentNotEditableError,
    AssignmentSubmissionAction,
    AssignmentSubmissionResult,
    AttachmentFileNotFoundError,
    AttachmentPolicyRequiredError,
    AttachmentTooLargeError,
    AuthenticationError,
    AuthProvider,
    DraftNotDeletableError,
    EeClassClient,
    EeClassClientError,
    EmptySubmissionError,
    ExistingAttachmentPolicy,
    NotGroupLeaderError,
    OperationAvailability,
    OperationCheck,
    ReportState,
    ReportStateResult,
    SessionExpiredError,
)
from .report_state import detect_report_state

__all__ = [
    "AssignmentAlreadySubmittedError",
    "AssignmentNotEditableError",
    "AssignmentSubmissionAction",
    "AssignmentSubmissionResult",
    "AttachmentFileNotFoundError",
    "AttachmentPolicyRequiredError",
    "AttachmentTooLargeError",
    "AuthProvider",
    "AuthenticationError",
    "DraftNotDeletableError",
    "EeClassClient",
    "EeClassClientError",
    "EmptySubmissionError",
    "ExistingAttachmentPolicy",
    "HttpxEeClassClient",
    "MAX_ATTACHMENT_SIZE_BYTES",
    "NotGroupLeaderError",
    "OperationAvailability",
    "OperationCheck",
    "PlaywrightAuthProvider",
    "ReportState",
    "ReportStateResult",
    "SessionExpiredError",
    "SubmissionAttachment",
    "detect_report_state",
    "routes",
]

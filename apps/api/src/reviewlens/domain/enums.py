from __future__ import annotations

from enum import StrEnum


class Role(StrEnum):
    OWNER = "owner"
    MAINTAINER = "maintainer"
    VIEWER = "viewer"


class RunStatus(StrEnum):
    QUEUED = "queued"
    FETCHING = "fetching"
    SCANNING = "scanning"
    AI_REVIEW = "ai_review"
    VALIDATING = "validating"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"
    SUPERSEDED = "superseded"


ACTIVE_RUN_STATUSES = {
    RunStatus.QUEUED,
    RunStatus.FETCHING,
    RunStatus.SCANNING,
    RunStatus.AI_REVIEW,
    RunStatus.VALIDATING,
}

TERMINAL_RUN_STATUSES = {
    RunStatus.COMPLETED,
    RunStatus.PARTIAL,
    RunStatus.FAILED,
    RunStatus.CANCELLED,
    RunStatus.SUPERSEDED,
}


class FindingStatus(StrEnum):
    DRAFT = "draft"
    ACCEPTED = "accepted"
    DISMISSED = "dismissed"
    FALSE_POSITIVE = "false_positive"


class FindingDecision(StrEnum):
    ACCEPT = "accept"
    DISMISS = "dismiss"
    FALSE_POSITIVE = "false_positive"


class Severity(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"


SEVERITY_ORDER: dict[Severity, int] = {
    Severity.CRITICAL: 5,
    Severity.HIGH: 4,
    Severity.MEDIUM: 3,
    Severity.LOW: 2,
    Severity.INFO: 1,
}


class Category(StrEnum):
    SECURITY = "security"
    RELIABILITY = "reliability"
    PERFORMANCE = "performance"
    QUALITY = "quality"
    TESTING = "testing"
    SECRETS = "secrets"
    STYLE = "style"


class Confidence(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class GateState(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    INCONCLUSIVE = "inconclusive"


class PublicationState(StrEnum):
    PENDING = "pending"
    PUBLISHING = "publishing"
    PUBLISHED = "published"
    UNKNOWN = "unknown"
    FAILED = "failed"
    REFUSED = "refused"


class JobState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ScannerStatus(StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"
    TIMEOUT = "timeout"
    SKIPPED = "skipped"
    UNSUPPORTED = "unsupported"
    UNAVAILABLE = "unavailable"


class AgentStatus(StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
    TIMEOUT = "timeout"

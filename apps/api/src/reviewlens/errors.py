from __future__ import annotations

from typing import Any


class ReviewLensError(Exception):
    """Base error with a safe machine-readable code."""

    code = "internal_error"
    retryable = False

    def __init__(self, message: str = "", *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message or self.code)
        self.message = message or self.code
        self.details = details or {}
        generic_codes = {
            "internal_error",
            "transient_error",
            "terminal_error",
            "publishing_error",
            "validation_error",
            "github_error",
        }
        if message and self.code in generic_codes:
            self.code = message[:80]


class TransientError(ReviewLensError):
    code = "transient_error"
    retryable = True


class TerminalError(ReviewLensError):
    code = "terminal_error"
    retryable = False


class RunCancelled(ReviewLensError):
    code = "run_cancelled"
    retryable = False


class RunSuperseded(ReviewLensError):
    code = "run_superseded"
    retryable = False


class NotFoundError(ReviewLensError):
    code = "not_found"


class PermissionDeniedError(ReviewLensError):
    code = "forbidden"


class ValidationError(ReviewLensError):
    code = "validation_error"


class PublishingError(ReviewLensError):
    code = "publishing_error"


class RateLimitExceeded(ReviewLensError):
    code = "rate_limited"
    retryable = False

    def __init__(
        self,
        message: str = "Too many requests",
        *,
        retry_after: int = 60,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, details=details)
        self.retry_after = max(1, retry_after)

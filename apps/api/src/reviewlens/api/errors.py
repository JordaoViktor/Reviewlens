from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from reviewlens.api.middleware import error_response
from reviewlens.errors import RateLimitExceeded, ReviewLensError

logger = logging.getLogger(__name__)


class APIError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}
        self.headers = headers or {}


_STATUS_BY_CODE = {
    "not_found": 404,
    "forbidden": 403,
    "validation_error": 400,
    "run_cancelled": 409,
    "run_superseded": 409,
    "transient_error": 503,
    "terminal_error": 409,
    "publishing_error": 409,
}


def install_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(APIError)
    async def api_error_handler(request: Request, exc: APIError) -> JSONResponse:
        del request
        return error_response(
            exc.status_code,
            exc.code,
            exc.message,
            details=exc.details,
            headers=exc.headers,
        )

    @app.exception_handler(RateLimitExceeded)
    async def rate_limit_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
        del request
        return error_response(
            429,
            "rate_limited",
            exc.message[:200],
            headers={"Retry-After": str(exc.retry_after)},
        )

    @app.exception_handler(ReviewLensError)
    async def reviewlens_error_handler(request: Request, exc: ReviewLensError) -> JSONResponse:
        del request
        if exc.code in _STATUS_BY_CODE:
            status = _STATUS_BY_CODE[exc.code]
        elif exc.code.endswith("_limit"):
            status = 429
        elif "validation" in exc.code or "invalid" in exc.code:
            status = 400
        elif exc.code == "internal_error":
            status = 500
        else:
            status = 409
        return error_response(status, exc.code, exc.message[:300])

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        del request
        fields = []
        for error in exc.errors()[:20]:
            loc = [str(part) for part in error.get("loc", [])][:6]
            fields.append({"loc": loc, "type": str(error.get("type", ""))[:80], "msg": str(error.get("msg", ""))[:200]})
        return error_response(
            422,
            "validation_error",
            "Request validation failed.",
            details={"fields": fields},
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        del request
        code = {
            400: "bad_request",
            401: "unauthorized",
            403: "forbidden",
            404: "not_found",
            405: "method_not_allowed",
            409: "conflict",
            413: "payload_too_large",
            415: "unsupported_media_type",
            429: "rate_limited",
        }.get(exc.status_code, "http_error")
        return error_response(exc.status_code, code, str(exc.detail)[:200])

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.error(
            "unhandled_api_error",
            extra={
                "stage": request.url.path[:80],
                "status": "error",
                "error_code": type(exc).__name__,
            },
        )
        return error_response(500, "internal_error", "An unexpected error occurred.")

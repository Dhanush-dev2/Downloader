"""Consistent, non-leaking API errors.

Every failure surfaced to a client uses the same envelope::

    {"success": false, "error_code": "MEDIA_UNAVAILABLE", "message": "..."}

Technical detail never reaches the browser: it is attached to the exception,
logged server-side, and replaced with a generic message when the failure was
not anticipated.
"""

from __future__ import annotations

import logging
from enum import Enum
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.logging_config import get_request_id

logger = logging.getLogger("mediafetch.errors")


class ErrorCode(str, Enum):
    """Machine readable error identifiers returned by the API."""

    INVALID_URL = "INVALID_URL"
    UNSUPPORTED_SOURCE = "UNSUPPORTED_SOURCE"
    MEDIA_UNAVAILABLE = "MEDIA_UNAVAILABLE"
    PRIVATE_CONTENT = "PRIVATE_CONTENT"
    DRM_PROTECTED = "DRM_PROTECTED"
    FORMAT_UNAVAILABLE = "FORMAT_UNAVAILABLE"
    DOWNLOAD_FAILED = "DOWNLOAD_FAILED"
    PROCESSING_FAILED = "PROCESSING_FAILED"
    FILE_EXPIRED = "FILE_EXPIRED"
    RATE_LIMITED = "RATE_LIMITED"
    SERVER_ERROR = "SERVER_ERROR"

    # Additional, more precise codes used by this implementation.
    BLOCKED_TARGET = "BLOCKED_TARGET"
    NOT_FOUND = "NOT_FOUND"
    JOB_NOT_FOUND = "JOB_NOT_FOUND"
    FILE_NOT_READY = "FILE_NOT_READY"
    CANCELLED = "CANCELLED"
    FFMPEG_UNAVAILABLE = "FFMPEG_UNAVAILABLE"
    TOO_LARGE = "TOO_LARGE"
    BUSY = "BUSY"
    PLATFORM_RESTRICTED = "PLATFORM_RESTRICTED"


_HTTP_STATUS: dict[ErrorCode, int] = {
    ErrorCode.INVALID_URL: status.HTTP_400_BAD_REQUEST,
    ErrorCode.BLOCKED_TARGET: status.HTTP_400_BAD_REQUEST,
    ErrorCode.UNSUPPORTED_SOURCE: 422,  # Unprocessable Content
    ErrorCode.MEDIA_UNAVAILABLE: status.HTTP_502_BAD_GATEWAY,
    ErrorCode.PRIVATE_CONTENT: status.HTTP_403_FORBIDDEN,
    ErrorCode.DRM_PROTECTED: status.HTTP_403_FORBIDDEN,
    ErrorCode.FORMAT_UNAVAILABLE: status.HTTP_400_BAD_REQUEST,
    ErrorCode.DOWNLOAD_FAILED: status.HTTP_502_BAD_GATEWAY,
    ErrorCode.PROCESSING_FAILED: status.HTTP_500_INTERNAL_SERVER_ERROR,
    ErrorCode.FILE_EXPIRED: status.HTTP_410_GONE,
    ErrorCode.RATE_LIMITED: status.HTTP_429_TOO_MANY_REQUESTS,
    ErrorCode.SERVER_ERROR: status.HTTP_500_INTERNAL_SERVER_ERROR,
    ErrorCode.JOB_NOT_FOUND: status.HTTP_404_NOT_FOUND,
    ErrorCode.NOT_FOUND: status.HTTP_404_NOT_FOUND,
    ErrorCode.FILE_NOT_READY: status.HTTP_409_CONFLICT,
    ErrorCode.CANCELLED: status.HTTP_409_CONFLICT,
    ErrorCode.FFMPEG_UNAVAILABLE: status.HTTP_503_SERVICE_UNAVAILABLE,
    ErrorCode.TOO_LARGE: 413,  # Content Too Large
    ErrorCode.BUSY: status.HTTP_429_TOO_MANY_REQUESTS,
    ErrorCode.PLATFORM_RESTRICTED: status.HTTP_503_SERVICE_UNAVAILABLE,
}

DEFAULT_MESSAGES: dict[ErrorCode, str] = {
    ErrorCode.INVALID_URL: "The provided URL is not valid.",
    ErrorCode.BLOCKED_TARGET: "This URL points to a blocked or internal address.",
    ErrorCode.UNSUPPORTED_SOURCE: "This source is not supported.",
    ErrorCode.MEDIA_UNAVAILABLE: "The media is currently unavailable.",
    ErrorCode.PRIVATE_CONTENT: "This content is private and cannot be downloaded.",
    ErrorCode.DRM_PROTECTED: "DRM-protected content cannot be downloaded.",
    ErrorCode.FORMAT_UNAVAILABLE: "The requested format is not available.",
    ErrorCode.DOWNLOAD_FAILED: "The download failed.",
    ErrorCode.PROCESSING_FAILED: "Processing the media failed.",
    ErrorCode.FILE_EXPIRED: "This file is no longer available. Please download it again.",
    ErrorCode.RATE_LIMITED: "Too many requests. Please slow down and try again shortly.",
    ErrorCode.SERVER_ERROR: "Something went wrong on the server.",
    ErrorCode.JOB_NOT_FOUND: "The requested download job does not exist.",
    ErrorCode.NOT_FOUND: "The requested resource was not found.",
    ErrorCode.FILE_NOT_READY: "The file is not ready yet.",
    ErrorCode.CANCELLED: "The download was cancelled.",
    ErrorCode.FFMPEG_UNAVAILABLE: (
        "FFmpeg is required for this operation but was not found on the server."
    ),
    ErrorCode.TOO_LARGE: "The requested file exceeds the configured size limit.",
    ErrorCode.BUSY: "The server is busy. Please try again in a moment.",
    ErrorCode.PLATFORM_RESTRICTED: (
        "The source is temporarily restricting automated requests from this server. "
        "Please try again later."
    ),
}


def error_body(
    code: ErrorCode,
    message: str | None = None,
    *,
    request_id: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the standard error envelope."""
    body: dict[str, Any] = {
        "success": False,
        "error_code": code.value,
        "message": message or DEFAULT_MESSAGES.get(code, "Request failed."),
    }
    if request_id:
        body["request_id"] = request_id
    if extra:
        body.update(extra)
    return body


class MediaFetchError(Exception):
    """Domain error that maps onto a documented API error code."""

    def __init__(
        self,
        code: ErrorCode,
        message: str | None = None,
        *,
        detail: str | None = None,
        status_code: int | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        self.code = code
        self.message = message or DEFAULT_MESSAGES.get(code, "Request failed.")
        self.detail = detail or self.message
        self.status_code = status_code or _HTTP_STATUS.get(
            code, status.HTTP_500_INTERNAL_SERVER_ERROR
        )
        self.extra = extra or {}
        super().__init__(f"{code.value}: {self.detail}")

    def to_body(self) -> dict[str, Any]:
        return error_body(self.code, self.message, request_id=get_request_id(), extra=self.extra)


class DownloadCancelledError(Exception):
    """Raised inside worker threads when a user cancels a download.

    Not an API error: the job manager converts it into a ``cancelled`` job.
    """

    def __init__(self, message: str = "Download cancelled") -> None:
        self.message = message
        super().__init__(message)


def register_exception_handlers(app: FastAPI) -> None:
    """Attach handlers so no traceback ever reaches a client."""

    @app.exception_handler(MediaFetchError)
    async def _handle_domain_error(_: Request, exc: MediaFetchError) -> JSONResponse:
        logger.warning(
            "domain error",
            extra={
                "error_code": exc.code.value,
                "status": exc.status_code,
                "detail": exc.detail,
            },
        )
        return JSONResponse(status_code=exc.status_code, content=exc.to_body())

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {}
        field = ".".join(str(part) for part in first.get("loc", ())[1:]) or "request"
        message = f"Invalid request: {field} {first.get('msg', 'is not valid')}".strip()
        logger.info("validation error", extra={"detail": str(exc.errors())[:500]})
        return JSONResponse(
            status_code=422,
            content=error_body(ErrorCode.INVALID_URL, message),
        )

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = ErrorCode.SERVER_ERROR
        if exc.status_code == status.HTTP_404_NOT_FOUND:
            code = ErrorCode.NOT_FOUND
        elif 400 <= exc.status_code < 500:
            code = ErrorCode.INVALID_URL
        body = error_body(
            code,
            exc.detail if isinstance(exc.detail, str) else None,
            request_id=get_request_id(),
        )
        return JSONResponse(status_code=exc.status_code, content=body)

    @app.exception_handler(Exception)
    async def _handle_unexpected(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled server error", exc_info=exc)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content=error_body(ErrorCode.SERVER_ERROR, request_id=get_request_id()),
        )

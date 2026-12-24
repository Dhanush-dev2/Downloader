"""HTTP middleware: request correlation ids and access logging.

The access log records the request id, operation, status and duration - and
never headers, cookies or query strings, which can carry tokens.
"""

from __future__ import annotations

import ipaddress
import logging
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.logging_config import bind_request_id

logger = logging.getLogger("mediafetch.access")

REQUEST_ID_HEADER = "X-Request-ID"


def _is_internal_address(value: str | None) -> bool:
    if not value:
        return False
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    return not address.is_global


def client_ip(request: Request) -> str:
    """Best-effort client identifier.

    ``X-Forwarded-For`` is only honoured when the immediate peer is itself a
    private/loopback address (i.e. a reverse proxy on the same host). Trusting
    it unconditionally would let any caller fabricate an identity and sidestep
    rate limiting.
    """
    peer = request.client.host if request.client else None
    if _is_internal_address(peer):
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            candidate = forwarded.split(",")[0].strip()
            if candidate:
                return candidate
    return peer or "unknown"


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Assign a request id and emit one structured access log line."""

    async def dispatch(self, request: Request, call_next) -> Response:
        request_id = request.headers.get(REQUEST_ID_HEADER) or uuid.uuid4().hex[:16]
        bind_request_id(request_id)
        request.state.request_id = request_id
        started = time.monotonic()

        try:
            response = await call_next(request)
        except Exception:
            duration = time.monotonic() - started
            logger.exception(
                "request failed",
                extra={
                    "request_id": request_id,
                    "operation": f"{request.method} {request.url.path}",
                    "status": 500,
                    "duration": round(duration, 4),
                },
            )
            raise

        duration = time.monotonic() - started
        status = response.status_code
        log = logger.warning if status >= 500 else logger.info
        log(
            "request",
            extra={
                "request_id": request_id,
                "operation": f"{request.method} {request.url.path}",
                "status": status,
                "duration": round(duration, 4),
                "client": client_ip(request),
            },
        )

        response.headers[REQUEST_ID_HEADER] = request_id
        return response

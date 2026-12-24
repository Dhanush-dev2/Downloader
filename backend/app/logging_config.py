"""Structured logging setup.

Logs are emitted as single-line records that include a request id, the
operation, the target domain and (when relevant) the job id. Secrets such as
cookies, tokens or authorization headers are never logged - see
``SENSITIVE_KEYS`` below and ``redact``.
"""

from __future__ import annotations

import json
import logging
import sys
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any, MutableMapping

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")
job_id_var: ContextVar[str] = ContextVar("job_id", default="-")

SENSITIVE_KEYS = frozenset(
    {
        "password",
        "passwd",
        "secret",
        "token",
        "access_token",
        "refresh_token",
        "api_key",
        "apikey",
        "authorization",
        "auth",
        "cookie",
        "cookies",
        "set-cookie",
        "proxy-authorization",
        "session",
        "sessionid",
        "csrftoken",
    }
)

# Standard LogRecord attributes; anything else is treated as "extra" context.
_RESERVED = {
    "name",
    "msg",
    "args",
    "levelname",
    "levelno",
    "pathname",
    "filename",
    "module",
    "exc_info",
    "exc_text",
    "stack_info",
    "lineno",
    "funcName",
    "created",
    "msecs",
    "relativeCreated",
    "thread",
    "threadName",
    "processName",
    "process",
    "taskName",
    "message",
    "asctime",
}


def redact(value: Any, _depth: int = 0) -> Any:
    """Recursively mask sensitive values in a log payload."""
    if _depth > 4:
        return "..."
    if isinstance(value, dict):
        return {
            key: ("***redacted***" if str(key).lower() in SENSITIVE_KEYS else redact(val, _depth + 1))
            for key, val in value.items()
        }
    if isinstance(value, (list, tuple, set)):
        return [redact(item, _depth + 1) for item in value]
    if isinstance(value, str) and len(value) > 2000:
        return value[:2000] + "...[truncated]"
    return value


class JsonFormatter(logging.Formatter):
    """Render log records as compact JSON objects."""

    def format(self, record: logging.LogRecord) -> str:  # noqa: A003
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", request_id_var.get()),
            "job_id": getattr(record, "job_id", None) or job_id_var.get(),
        }

        for key, value in record.__dict__.items():
            if key in _RESERVED or key in payload:
                continue
            payload[key] = redact(value)

        if record.exc_info:
            payload["error_type"] = getattr(record.exc_info[0], "__name__", "Exception")
            payload["traceback"] = self.formatException(record.exc_info)

        return json.dumps(payload, default=str, ensure_ascii=False)


class ConsoleFormatter(logging.Formatter):
    """Human readable formatter used when ``DEBUG=true``."""

    def format(self, record: logging.LogRecord) -> str:  # noqa: A003
        rid = getattr(record, "request_id", request_id_var.get())
        prefix = f"{self.formatTime(record, '%H:%M:%S')} {record.levelname:<8} [{rid}] {record.name}"
        line = f"{prefix}: {record.getMessage()}"
        extra = {
            key: redact(value)
            for key, value in record.__dict__.items()
            if key not in _RESERVED
            and key not in {"request_id", "job_id"}
            and not key.startswith("_")
        }
        if extra:
            line += " | " + " ".join(f"{key}={value}" for key, value in extra.items())
        if record.exc_info:
            line += "\n" + self.formatException(record.exc_info)
        return line


def make_streams_unicode_safe() -> None:
    """Make stdout/stderr tolerant of non-ASCII output.

    Windows consoles still default to a legacy code page. Media titles are
    routinely UTF-8, and a single unencodable character would otherwise turn
    every log line into a UnicodeEncodeError.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if not callable(reconfigure):
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):  # pragma: no cover - exotic stream types
            pass


def configure_logging(level: str = "INFO", *, json_output: bool = True) -> None:
    """Install the MediaFetch logging handlers on the root logger."""
    make_streams_unicode_safe()

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter() if json_output else ConsoleFormatter())

    root = logging.getLogger()
    for existing in list(root.handlers):
        root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(level.upper())

    # Access logs duplicate our request middleware; keep warnings only.
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    # yt-dlp is noisy at debug level; keep it at WARNING unless explicitly asked.
    if level.upper() not in {"DEBUG", "TRACE"}:
        logging.getLogger("yt_dlp").setLevel(logging.WARNING)


def bind_request_id(request_id: str) -> None:
    request_id_var.set(request_id)


def bind_job_id(job_id: str) -> None:
    job_id_var.set(job_id)


def get_request_id() -> str:
    return request_id_var.get()


def log_context(**fields: Any) -> MutableMapping[str, Any]:
    """Build an ``extra=`` mapping for a log call."""
    return fields

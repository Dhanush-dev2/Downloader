"""Filename handling.

Titles coming from remote metadata are untrusted. Everything that ends up on
disk or in a ``Content-Disposition`` header goes through :func:`sanitize_filename`
and :func:`safe_join` first so that ``../../evil.exe`` can never escape the
download directory.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from urllib.parse import quote

from app.utils.errors import ErrorCode, MediaFetchError

# Characters that are illegal on Windows and/or dangerous everywhere else.
_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_WHITESPACE = re.compile(r"\s+")
_SAFE_EXTENSION = re.compile(r"^[A-Za-z0-9]{1,8}$")

WINDOWS_RESERVED_NAMES = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)

MAX_FILENAME_LENGTH = 180


def _strip_path_components(name: str) -> str:
    """Drop every directory component, handling both separators."""
    unified = name.replace("\\", "/")
    return unified.split("/")[-1]


def sanitize_stem(stem: str, *, fallback: str = "media", max_length: int = MAX_FILENAME_LENGTH) -> str:
    """Return a safe filename stem (no extension, no separators)."""
    if not stem:
        return fallback

    cleaned = _strip_path_components(str(stem))
    cleaned = _CONTROL_CHARS.sub("", cleaned)
    cleaned = _INVALID_CHARS.sub("", cleaned)
    cleaned = _WHITESPACE.sub(" ", cleaned)
    cleaned = cleaned.replace("\u2028", " ").replace("\u2029", " ")
    # Leading dots hide files on POSIX; trailing dots/spaces break on Windows.
    cleaned = cleaned.strip().strip(".").strip()
    # Collapse repeated dots used to fake extensions.
    cleaned = re.sub(r"\.{2,}", ".", cleaned)
    cleaned = cleaned.strip()

    if not cleaned:
        return fallback

    if cleaned.lower() in WINDOWS_RESERVED_NAMES:
        cleaned = f"file_{cleaned}"

    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip().strip(".")

    return cleaned or fallback


def sanitize_extension(extension: str, *, fallback: str = "") -> str:
    """Return a safe, dot-less extension such as ``mp4``."""
    candidate = str(extension or "").strip().lstrip(".").lower()
    if not candidate:
        return fallback
    if not _SAFE_EXTENSION.match(candidate):
        return fallback
    return candidate


def sanitize_filename(
    name: str,
    *,
    fallback: str = "media",
    max_length: int = MAX_FILENAME_LENGTH,
) -> str:
    """Return a filename that is safe for disk and HTTP headers."""
    raw = _strip_path_components(str(name or "").strip())
    raw = _CONTROL_CHARS.sub("", raw)

    stem, dot, extension = raw.rpartition(".")
    if not dot or not stem:
        # No extension (or a hidden file such as ".env") - treat it all as stem.
        stem = raw
        extension = ""

    safe_extension = sanitize_extension(extension)
    # Reserve room for the extension so the total stays within filesystem limits.
    budget = max(16, max_length - (len(safe_extension) + 1))
    safe_stem = sanitize_stem(stem, fallback=fallback, max_length=budget)

    return f"{safe_stem}.{safe_extension}" if safe_extension else safe_stem


def build_output_filename(
    title: str,
    extension: str,
    *,
    quality_label: str | None = None,
    fallback: str = "mediafetch-download",
) -> str:
    """Compose ``"My Video - 1080p.mp4"`` from remote metadata."""
    safe_title = sanitize_stem(title or "", fallback=fallback)
    suffix = ""
    if quality_label:
        safe_quality = sanitize_stem(quality_label, fallback="", max_length=24)
        if safe_quality:
            suffix = f" - {safe_quality}"
    safe_extension = sanitize_extension(extension, fallback="")
    name = f"{safe_title}{suffix}"
    if safe_extension:
        name = f"{name}.{safe_extension}"
    return sanitize_filename(name, fallback=fallback)


def safe_join(base: Path, filename: str) -> Path:
    """Join ``filename`` onto ``base``, refusing to escape ``base``."""
    base_resolved = Path(base).resolve()
    candidate = (base_resolved / sanitize_filename(filename)).resolve()
    if candidate != base_resolved and base_resolved not in candidate.parents:
        raise MediaFetchError(
            ErrorCode.INVALID_URL,
            "The filename is not allowed.",
            detail=f"path traversal blocked for {filename!r}",
        )
    return candidate


def unique_path(directory: Path, filename: str) -> Path:
    """Return a path inside ``directory`` that does not exist yet."""
    directory = Path(directory).resolve()
    target = safe_join(directory, filename)
    if not target.exists():
        return target
    stem, suffix = target.stem, target.suffix
    for index in range(1, 1000):
        candidate = safe_join(directory, f"{stem} ({index}){suffix}")
        if not candidate.exists():
            return candidate
    raise MediaFetchError(ErrorCode.SERVER_ERROR, detail="unable to allocate a unique filename")


def ascii_filename(filename: str) -> str:
    """Best-effort ASCII fallback for older browsers."""
    decomposed = unicodedata.normalize("NFKD", filename)
    ascii_only = decomposed.encode("ascii", "ignore").decode("ascii")
    ascii_only = _INVALID_CHARS.sub("", ascii_only).replace('"', "")
    ascii_only = _WHITESPACE.sub(" ", ascii_only).strip() or "download"
    return ascii_only[:150]


def content_disposition(filename: str, disposition: str = "attachment") -> str:
    """Build an RFC 6266 / RFC 5987 compliant ``Content-Disposition`` value."""
    safe = sanitize_filename(filename)
    fallback = ascii_filename(safe)
    encoded = quote(safe, safe="")
    return f"{disposition}; filename=\"{fallback}\"; filename*=UTF-8''{encoded}"

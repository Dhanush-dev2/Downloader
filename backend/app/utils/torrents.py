"""Safe handling of torrent file paths.

The file names inside a torrent come from whoever created it, so they are
untrusted input. A malicious torrent can advertise entries such as
``../../etc/cron.d/x``, ``C:\\Windows\\System32\\evil.dll``, a UNC path or a
reserved Windows device name; a naive implementation would let MediaFetch write
outside the torrent's working directory.

Everything here therefore reduces a torrent's relative path to safe components
and then proves the final destination stays inside a chosen base directory.
``sanitize_stem`` / ``safe_join`` from :mod:`app.utils.filenames` provide the
low-level character and containment guarantees; this module adds the
torrent-specific rules (separator handling, absolute paths, drive letters, UNC
prefixes).
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from pathlib import Path

from app.utils.errors import ErrorCode, MediaFetchError
from app.utils.filenames import WINDOWS_RESERVED_NAMES, safe_join, sanitize_stem

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
# A leading drive designator, e.g. ``C:`` in ``C:/Windows/...``.
_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")
# A component that is nothing but a drive designator, e.g. ``C:``.
_DRIVE_ONLY = re.compile(r"^[A-Za-z]:$")

# A single torrent rarely nests deeper than this; the cap stops a malicious
# torrent from creating an absurd directory tree.
MAX_TORRENT_PATH_DEPTH = 16
# Keeps the joined path comfortably below filesystem limits on every platform.
MAX_TORRENT_PATH_LENGTH = 240
MAX_COMPONENT_LENGTH = 180

DEFAULT_TORRENT_FILE_NAME = "download"


def _invalid(detail: str) -> MediaFetchError:
    return MediaFetchError(
        ErrorCode.INVALID_URL,
        "The torrent contains an unsafe file path.",
        detail=detail,
    )


def sanitize_torrent_component(
    component: str,
    *,
    fallback: str = DEFAULT_TORRENT_FILE_NAME,
    max_length: int = MAX_COMPONENT_LENGTH,
) -> str:
    """Return one safe path component.

    Reuses :func:`sanitize_stem` (which strips path separators, control
    characters, Windows-invalid characters and leading/trailing dots) and then
    neutralises reserved device names *including* ones that carry an extension,
    such as ``CON.txt`` or ``LPT1.mp4``.
    """
    cleaned = sanitize_stem(component, fallback=fallback, max_length=max_length)
    base = cleaned.split(".", 1)[0].strip().lower()
    if base in WINDOWS_RESERVED_NAMES:
        cleaned = f"file_{cleaned}"
    return cleaned


def _shrink_to_length(parts: list[str], max_length: int) -> list[str]:
    """Shorten the path to ``max_length`` while keeping the file name.

    The final component is the file itself, so it is never dropped in favour of
    its parent directories: leading directories are removed instead.
    """
    if len("/".join(parts)) <= max_length:
        return parts

    last = parts[-1]
    if len(last) > max_length:
        trimmed = last[:max_length].rstrip(" .")
        return [trimmed or DEFAULT_TORRENT_FILE_NAME]

    while len(parts) > 1 and len("/".join(parts)) > max_length:
        parts = parts[1:]
    return parts


def sanitize_torrent_path(
    relative_path: str,
    *,
    max_depth: int = MAX_TORRENT_PATH_DEPTH,
    max_length: int = MAX_TORRENT_PATH_LENGTH,
) -> PurePosixPath:
    """Normalise a torrent entry into a safe, relative POSIX path.

    Handles every escape attempt:

    * ``..`` / ``.`` components are dropped (``../../evil.sh`` -> ``evil.sh``),
    * ``\\`` and ``/`` are treated as separators,
    * a leading drive designator and drive-only components are removed
      (``C:\\Windows\\x`` -> ``Windows/x``),
    * leading separators (absolute paths and UNC prefixes) are stripped by
      discarding empty components (``//host/share/x`` -> ``host/share/x``),
    * control characters and Windows-invalid characters are removed,
    * reserved device names are prefixed with ``file_``.

    Raises ``MediaFetchError`` (``INVALID_URL``) when nothing usable remains, so
    the caller can reject the offending torrent entry rather than guess.
    """
    if not isinstance(relative_path, str):
        raise _invalid("torrent file path must be a string")

    unified = relative_path.replace("\\", "/")
    unified = _CONTROL_CHARS.sub("", unified)
    unified = _DRIVE_PREFIX.sub("", unified, count=1)

    parts: list[str] = []
    for raw in unified.split("/"):
        piece = raw.strip()
        # Empty segments cover leading separators, UNC prefixes and "//".
        if not piece or piece in {".", ".."}:
            continue
        if _DRIVE_ONLY.match(piece):
            continue
        piece = sanitize_torrent_component(piece)
        if piece:
            parts.append(piece)

    if not parts:
        raise _invalid(f"torrent file path has no usable component: {relative_path!r}")

    if len(parts) > max_depth:
        # Keep the file name even when the tree is absurdly deep.
        parts = parts[: max_depth - 1] + [parts[-1]]

    parts = _shrink_to_length(parts, max_length)
    return PurePosixPath(*parts)


def safe_torrent_destination(
    base: Path,
    relative_path: str,
    *,
    create_parents: bool = False,
    max_depth: int = MAX_TORRENT_PATH_DEPTH,
    max_length: int = MAX_TORRENT_PATH_LENGTH,
) -> Path:
    """Return the on-disk path for one torrent entry, inside ``base``.

    The relative path is sanitised first, then the final component goes through
    :func:`safe_join`, and the resolved result is re-checked so it can never
    escape ``base`` even if the platform behaves unexpectedly.
    """
    relative = sanitize_torrent_path(
        relative_path, max_depth=max_depth, max_length=max_length
    )
    base_path = Path(base)

    parent = base_path.joinpath(*relative.parts[:-1])
    if create_parents:
        parent.mkdir(parents=True, exist_ok=True)

    destination = safe_join(parent, relative.parts[-1])

    base_resolved = base_path.resolve()
    resolved = destination.resolve()
    if base_resolved != resolved and base_resolved not in resolved.parents:
        raise _invalid(f"path traversal blocked for torrent entry: {relative_path!r}")

    return destination


def is_safe_torrent_path(base: Path, relative_path: str) -> bool:
    """Return ``True`` when ``relative_path`` resolves inside ``base``."""
    try:
        safe_torrent_destination(base, relative_path)
    except MediaFetchError:
        return False
    return True

"""Isolated BitTorrent engine layer.

This is the only production module that talks to ``libtorrent``. Everything
above it (job manager, API) is expected to depend on this small interface, and
the test suite swaps in a fake module via ``TorrentEngine(libtorrent=...)`` so
it never needs a real session, peers or network access.

Design notes
------------
* ``libtorrent`` is imported once, here, behind a ``try/except``. If the import
  fails the engine simply reports itself unavailable instead of breaking the
  whole application.
* The engine only accepts *already validated* input: a
  :class:`~app.utils.security.ValidatedMagnet` or raw ``.torrent`` bytes. It
  never parses a magnet URI itself and never calls ``validate_public_url``.
* Torrent-provided file paths are never trusted. They are sanitised with the
  Phase 1 helpers and refused outright when sanitising would change them, so a
  malicious torrent cannot write outside its job directory.
* Blocking metadata waiting is asynchronous and bounded by
  ``torrent_metadata_timeout``; the libtorrent status calls run in a worker
  thread so the FastAPI event loop is never blocked.
* Seeding is not left running by default. Note that libtorrent's
  ``upload_mode`` flag is *not* used for this: it means "do not download, only
  upload" (the opposite of what is wanted). Instead the engine exposes
  :meth:`TorrentEngine.enforce_seeding_policy`, which stops a finished torrent
  unless ``TORRENT_SEEDING_ENABLED`` is true.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from app.config import Settings
from app.utils.errors import ErrorCode, MediaFetchError
from app.utils.security import ValidatedMagnet
from app.utils.torrents import safe_torrent_destination, sanitize_torrent_path

logger = logging.getLogger("mediafetch.torrent_engine")

# libtorrent is imported here and nowhere else in MediaFetch. A failure to
# import disables the feature rather than breaking application startup.
try:  # pragma: no cover - depends on the deployed environment
    import libtorrent as _libtorrent
except Exception:  # noqa: BLE001 - any import error means "not available"
    _libtorrent = None

# libtorrent file priorities: 0 skips a file, 4 is the normal default.
FILE_PRIORITY_SKIP = 0
FILE_PRIORITY_DEFAULT = 4

DEFAULT_POLL_INTERVAL = 0.25
USER_AGENT = "MediaFetch/1.0 (torrent; +https://github.com/)"


@dataclass(frozen=True, slots=True)
class TorrentFileInfo:
    """One file inside a torrent, with a sanitised relative path."""

    index: int
    path: str  # sanitised, relative POSIX path (safe to join onto a job dir)
    original_path: str  # the raw path as advertised by the torrent
    size: int


@dataclass(frozen=True, slots=True)
class TorrentMetadata:
    """What a torrent advertises once its metadata is known."""

    info_hash: str
    name: str
    total_size: int
    files: tuple[TorrentFileInfo, ...]
    is_private: bool = False

    @property
    def file_count(self) -> int:
        return len(self.files)

    def file(self, index: int) -> TorrentFileInfo | None:
        for entry in self.files:
            if entry.index == index:
                return entry
        return None

    def size_of(self, indexes: Iterable[int]) -> int:
        wanted = {int(index) for index in indexes}
        return sum(entry.size for entry in self.files if entry.index in wanted)


@dataclass(frozen=True, slots=True)
class TorrentProgress:
    """A point-in-time transfer snapshot.

    ``total_done``/``total_wanted`` come straight from libtorrent and are
    *piece-aligned*: selecting one small file makes libtorrent want every piece
    that overlaps it, so these can exceed the selected files' logical size.
    ``file_progress`` is the logical, per-file byte count indexed by torrent
    file index (libtorrent caps each value at that file's size) and is what
    MediaFetch uses for its selected-file accounting.
    """

    total_done: int
    total_wanted: int
    download_rate: int
    upload_rate: int
    num_peers: int
    num_seeds: int
    progress: float  # 0-100
    is_finished: bool
    is_paused: bool
    state: str
    file_progress: tuple[int, ...] = ()


@dataclass
class TorrentHandle:
    """MediaFetch's view of one added torrent."""

    raw: Any
    info_hash: str
    destination: Path
    metadata: TorrentMetadata | None = None
    selected: tuple[int, ...] = ()

    @property
    def file_count(self) -> int:
        return self.metadata.file_count if self.metadata is not None else 0


@dataclass
class TorrentEngine:
    """Owns the libtorrent session and every torrent added through it."""

    settings: Settings
    libtorrent: Any | None = None
    session_settings: dict[str, Any] = field(default_factory=dict)
    poll_interval: float = DEFAULT_POLL_INTERVAL

    def __post_init__(self) -> None:
        if self.libtorrent is None:
            self.libtorrent = _libtorrent
        self._session: Any | None = None
        self._handles: dict[str, TorrentHandle] = {}

    # ------------------------------------------------------------- capability
    @property
    def available(self) -> bool:
        """True when a libtorrent module is usable."""
        return self.libtorrent is not None

    @property
    def enabled(self) -> bool:
        """True when the operator has switched torrents on."""
        return bool(self.settings.torrent_enabled)

    @property
    def seeding_enabled(self) -> bool:
        return bool(self.settings.torrent_seeding_enabled)

    @property
    def session(self) -> Any | None:
        return self._session

    @property
    def handles(self) -> tuple[TorrentHandle, ...]:
        return tuple(self._handles.values())

    def get_handle(self, info_hash: str) -> TorrentHandle | None:
        return self._handles.get(info_hash.lower())

    # --------------------------------------------------------------- session
    def open(self) -> Any:
        """Create the libtorrent session (idempotent)."""
        self._require_library()
        if self._session is not None:
            return self._session

        session = self.libtorrent.session()
        settings = {"user_agent": USER_AGENT, **self.session_settings}
        session.apply_settings(settings)
        try:
            session.start_dht()
            session.start_lsd()
        except Exception:  # pragma: no cover - optional peer discovery
            logger.debug("could not start DHT/LSD discovery", exc_info=False)

        self._session = session
        logger.info("torrent session opened")
        return session

    def close(self) -> None:
        """Remove every handle and release the session."""
        session, self._session = self._session, None
        if session is None:
            return

        for handle in list(self._handles.values()):
            self._remove_from_session(session, handle.raw)
        self._handles.clear()

        for name in ("pause", "stop_dht", "stop_lsd"):
            action = getattr(session, name, None)
            if action is None:
                continue
            try:
                action()
            except Exception:  # pragma: no cover - shutdown is best effort
                logger.debug("torrent session shutdown step %s failed", name)

        logger.info("torrent session closed")

    # ------------------------------------------------------------------ add
    def add_magnet(self, magnet: ValidatedMagnet, *, destination: Path) -> TorrentHandle:
        """Add a *validated* magnet URI, saving into ``destination``."""
        self._require_enabled()
        if not isinstance(magnet, ValidatedMagnet):
            raise TypeError("add_magnet requires a ValidatedMagnet from validate_magnet_uri()")

        session = self.open()
        save_path = self._prepare_destination_dir(destination)
        raw = session.add_torrent({"url": magnet.uri, "save_path": str(save_path)})

        logger.info("magnet added: %s", magnet.info_hash)
        return self._register(
            TorrentHandle(raw=raw, info_hash=magnet.info_hash, destination=save_path)
        )

    def add_torrent_file(self, data: bytes, *, destination: Path) -> TorrentHandle:
        """Add a ``.torrent`` payload, saving into ``destination``."""
        self._require_enabled()
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("add_torrent_file requires bytes")

        size_limit = self.settings.torrent_max_torrent_file_size
        if size_limit and len(data) > size_limit:
            raise MediaFetchError(
                ErrorCode.TOO_LARGE,
                f"A .torrent file may be at most {size_limit} bytes.",
                detail=f"received {len(data)} bytes",
            )

        info = self._parse_torrent_info(bytes(data))
        session = self.open()
        save_path = self._prepare_destination_dir(destination)
        raw = session.add_torrent({"ti": info, "save_path": str(save_path)})

        # A .torrent carries its metadata inline, so the handle must report it
        # immediately. If it does not, the session already held a metadata-less
        # torrent for this info-hash (for example a leaked or never-resolved
        # magnet) and libtorrent returned that existing handle instead of
        # attaching this .torrent's metadata. Evict the stale handle and add the
        # .torrent again so its own metadata is used, instead of waiting out the
        # peer metadata timeout for metadata that is already available locally.
        if not self._has_metadata(raw):
            logger.warning(
                "torrent file add returned a metadata-less handle for %s; replacing it",
                info.info_hash(),
            )
            self._remove_from_session(session, raw)
            raw = session.add_torrent({"ti": info, "save_path": str(save_path)})

        handle = TorrentHandle(
            raw=raw, info_hash=str(info.info_hash()), destination=save_path
        )
        handle.metadata = self.metadata(handle)
        if handle.metadata is None:
            raise MediaFetchError(
                ErrorCode.MEDIA_UNAVAILABLE,
                "The metadata in this .torrent file could not be loaded.",
                detail=f"inline metadata missing for {handle.info_hash}",
            )
        logger.info("torrent file added: %s", handle.info_hash)
        return self._register(handle)

    # -------------------------------------------------------------- metadata
    def metadata(self, handle: TorrentHandle) -> TorrentMetadata | None:
        """Return metadata, or ``None`` while a magnet is still resolving it.

        Raises when a torrent advertises a file path that cannot be made safe.
        """
        raw = handle.raw
        if not self._has_metadata(raw):
            return None
        info = raw.torrent_file()
        if info is None:
            return None

        storage = info.files()
        files: list[TorrentFileInfo] = []
        for index in range(int(info.num_files())):
            original = str(storage.file_path(index))
            safe_path = self._validated_relative_path(original)
            files.append(
                TorrentFileInfo(
                    index=index,
                    path=safe_path,
                    original_path=original,
                    size=int(storage.file_size(index)),
                )
            )

        metadata = TorrentMetadata(
            info_hash=handle.info_hash or str(info.info_hash()),
            name=str(info.name()),
            total_size=int(info.total_size()),
            files=tuple(files),
            is_private=bool(info.priv()),
        )
        handle.metadata = metadata
        return metadata

    async def resolve_metadata(
        self, handle: TorrentHandle, *, timeout: float | None = None
    ) -> TorrentMetadata:
        """Wait for magnet metadata, bounded by ``torrent_metadata_timeout``.

        The wait is polled in a worker thread, so it never blocks the event
        loop; ``asyncio.sleep`` yields between polls.
        """
        self._require_enabled()
        if handle.metadata is not None:
            return handle.metadata

        limit = self.settings.torrent_metadata_timeout if timeout is None else timeout
        deadline = time.monotonic() + max(0.0, float(limit))

        while True:
            metadata = await asyncio.to_thread(self.metadata, handle)
            if metadata is not None:
                logger.info("torrent metadata resolved: %s", handle.info_hash)
                return metadata
            if time.monotonic() >= deadline:
                raise MediaFetchError(
                    ErrorCode.MEDIA_UNAVAILABLE,
                    "Timed out waiting for torrent metadata from peers.",
                    detail=f"no metadata within {limit:g}s for {handle.info_hash}",
                )
            await asyncio.sleep(self.poll_interval)

    # ------------------------------------------------------------- selection
    def validate_metadata(self, metadata: TorrentMetadata) -> None:
        """Enforce the file-count ceiling for a whole torrent."""
        if metadata.file_count > self.settings.torrent_max_selected_files:
            raise MediaFetchError(
                ErrorCode.TOO_LARGE,
                f"This torrent has more than {self.settings.torrent_max_selected_files} files.",
                detail=f"{metadata.file_count} files",
            )
        if not metadata.files:
            raise MediaFetchError(
                ErrorCode.MEDIA_UNAVAILABLE,
                "This torrent does not contain any files.",
                detail=f"empty file list for {metadata.info_hash}",
            )

    def validate_selection(
        self, metadata: TorrentMetadata, indexes: Iterable[int]
    ) -> tuple[int, ...]:
        """Return the validated, ordered selection."""
        chosen = sorted({int(index) for index in indexes})
        if not chosen:
            raise MediaFetchError(
                ErrorCode.INVALID_URL,
                "Select at least one file to download.",
                detail="empty torrent file selection",
            )
        for index in chosen:
            if index < 0 or index >= metadata.file_count:
                raise MediaFetchError(
                    ErrorCode.INVALID_URL,
                    f"This torrent has no file number {index}.",
                    detail=f"unknown torrent file index {index}",
                )
        if len(chosen) > self.settings.torrent_max_selected_files:
            raise MediaFetchError(
                ErrorCode.TOO_LARGE,
                f"At most {self.settings.torrent_max_selected_files} files may be selected.",
                detail=f"selected {len(chosen)} files",
            )
        size_limit = self.settings.torrent_max_selected_size
        if size_limit and metadata.size_of(chosen) > size_limit:
            raise MediaFetchError(
                ErrorCode.TOO_LARGE,
                "The selected files exceed the configured torrent size limit.",
                detail=f"selected {metadata.size_of(chosen)} bytes, limit {size_limit}",
            )
        return tuple(chosen)

    def select_files(self, handle: TorrentHandle, indexes: Iterable[int]) -> tuple[int, ...]:
        """Apply a selection to the libtorrent file priorities."""
        metadata = self._require_metadata(handle)
        selected = self.validate_selection(metadata, indexes)

        priorities = [FILE_PRIORITY_SKIP] * metadata.file_count
        for index in selected:
            priorities[index] = FILE_PRIORITY_DEFAULT
        handle.raw.prioritize_files(priorities)
        handle.selected = selected
        return selected

    def start(self, handle: TorrentHandle, indexes: Iterable[int]) -> TorrentMetadata:
        """Select files, validate safe paths and start the download."""
        self._require_enabled()
        metadata = self._require_metadata(handle)
        self.validate_metadata(metadata)
        self._prove_paths(handle, metadata)

        selected = self.select_files(handle, indexes)
        handle.raw.resume()
        logger.info("torrent download started: %s", handle.info_hash)
        logger.debug(
            "torrent selection: %s files of %s", len(selected), metadata.file_count
        )
        return metadata

    # -------------------------------------------------------------- progress
    def progress(self, handle: TorrentHandle) -> TorrentProgress:
        """Map a libtorrent status into :class:`TorrentProgress`."""
        status = handle.raw.status()
        total_done = int(getattr(status, "total_done", 0) or 0)
        total_wanted = int(getattr(status, "total_wanted", 0) or 0)

        raw_progress = getattr(status, "progress", None)
        if raw_progress is not None:
            percent = float(raw_progress) * 100.0
        elif total_wanted > 0:
            percent = total_done / total_wanted * 100.0
        else:
            percent = 0.0

        try:
            per_file = tuple(int(value) for value in handle.raw.file_progress())
        except Exception:  # pragma: no cover - not all handles report this
            per_file = ()

        return TorrentProgress(
            total_done=total_done,
            total_wanted=total_wanted,
            download_rate=int(getattr(status, "download_rate", 0) or 0),
            upload_rate=int(getattr(status, "upload_rate", 0) or 0),
            num_peers=int(getattr(status, "num_peers", 0) or 0),
            num_seeds=int(getattr(status, "num_seeds", 0) or 0),
            progress=max(0.0, min(100.0, percent)),
            # ``is_finished`` is the boolean field on ``torrent_status``. libtorrent
            # also exposes a truthy ``finished`` *state constant*, so it must not be
            # read as a boolean here (doing so reports every torrent as finished).
            is_finished=bool(getattr(status, "is_finished", False)),
            is_paused=bool(getattr(status, "paused", False)),
            state=str(getattr(status, "state", "")),
            file_progress=per_file,
        )

    # ---------------------------------------------------------- pause/resume
    def pause(self, handle: TorrentHandle) -> None:
        handle.raw.pause()

    def resume(self, handle: TorrentHandle) -> None:
        handle.raw.resume()

    def enforce_seeding_policy(self, handle: TorrentHandle) -> bool:
        """Stop a finished torrent unless seeding is explicitly enabled.

        Returns ``True`` when the torrent was paused to prevent seeding.
        """
        if self.seeding_enabled:
            return False
        status = handle.raw.status()
        finished = bool(
            getattr(status, "is_seeding", False) or getattr(status, "is_finished", False)
        )
        if finished:
            handle.raw.pause()
            return True
        return False

    # ------------------------------------------------------- stop / cleanup
    def stop(self, handle: TorrentHandle, *, delete_files: bool = False) -> None:
        """Cancel a torrent: pause it and drop it from the session."""
        try:
            handle.raw.pause()
        except Exception:  # pragma: no cover - handle may already be gone
            logger.debug("could not pause torrent %s", handle.info_hash)
        self.remove(handle, delete_files=delete_files)

    def remove(self, handle: TorrentHandle, *, delete_files: bool = False) -> None:
        """Remove the handle from the session and stop tracking it."""
        session = self._session
        if session is not None:
            self._remove_from_session(session, handle.raw, delete_files=delete_files)
        self._handles.pop(handle.info_hash.lower(), None)

    def _remove_from_session(self, session: Any, raw: Any, *, delete_files: bool = False) -> None:
        """Remove ``raw`` from ``session``, optionally deleting its data.

        ``session.delete_files`` is libtorrent's supported remove flag for
        deleting a torrent's downloaded data; ``torrent_flags`` has no such
        member. Removal is best effort: a handle that is already gone is not an
        error.
        """
        try:
            if delete_files:
                session.remove_torrent(raw, self.libtorrent.session.delete_files)
            else:
                session.remove_torrent(raw)
        except Exception:  # pragma: no cover - removal is best effort
            logger.debug("could not remove torrent handle", exc_info=False)

    # ------------------------------------------------------------- internals
    def _register(self, handle: TorrentHandle) -> TorrentHandle:
        raw = handle.raw
        if hasattr(raw, "is_valid") and not raw.is_valid():
            raise MediaFetchError(
                ErrorCode.MEDIA_UNAVAILABLE,
                "The torrent could not be added.",
                detail=f"invalid handle for {handle.info_hash}",
            )
        self._handles[handle.info_hash.lower()] = handle
        return handle

    def _require_library(self) -> None:
        if self.libtorrent is None:
            raise MediaFetchError(
                ErrorCode.UNSUPPORTED_SOURCE,
                "Torrent support is not available on this server.",
                detail="libtorrent is not installed",
            )

    def _require_enabled(self) -> None:
        self._require_library()
        if not self.enabled:
            raise MediaFetchError(
                ErrorCode.UNSUPPORTED_SOURCE,
                "Torrent downloads are disabled on this server.",
                detail="TORRENT_ENABLED is false",
            )

    def _require_metadata(self, handle: TorrentHandle) -> TorrentMetadata:
        metadata = handle.metadata or self.metadata(handle)
        if metadata is None:
            raise MediaFetchError(
                ErrorCode.MEDIA_UNAVAILABLE,
                "Torrent metadata is not available yet.",
                detail=f"no metadata for {handle.info_hash}",
            )
        return metadata

    def _prepare_destination_dir(self, destination: Path) -> Path:
        path = Path(destination)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _parse_torrent_info(self, data: bytes) -> Any:
        try:
            decoded = self.libtorrent.bdecode(data)
            info = self.libtorrent.torrent_info(decoded)
        except Exception as exc:
            raise MediaFetchError(
                ErrorCode.INVALID_URL,
                "This .torrent file is not valid.",
                detail=f"{type(exc).__name__}: {exc}",
            ) from exc
        if hasattr(info, "is_valid") and not info.is_valid():
            raise MediaFetchError(
                ErrorCode.INVALID_URL,
                "This .torrent file is not valid.",
                detail="libtorrent rejected the torrent metadata",
            )
        return info

    def _has_metadata(self, raw: Any) -> bool:
        check = getattr(raw, "has_metadata", None)
        if check is None:
            return False
        return bool(check())

    def _validated_relative_path(self, original: str) -> str:
        """Sanitise one torrent path, refusing anything that would change.

        Because libtorrent writes to the path the torrent advertises, a path
        that is not already safe is rejected rather than silently rewritten.
        """
        try:
            sanitized = sanitize_torrent_path(original)
        except MediaFetchError as exc:
            raise MediaFetchError(
                ErrorCode.INVALID_URL,
                "The torrent contains an unsafe file path.",
                detail=f"refused torrent entry {original!r}: {exc.detail}",
            ) from exc

        normalized = PurePosixPath(original.replace("\\", "/"))
        if sanitized != normalized:
            raise MediaFetchError(
                ErrorCode.INVALID_URL,
                "The torrent contains an unsafe file path.",
                detail=f"refused torrent entry {original!r}",
            )
        return sanitized.as_posix()

    def _prove_paths(self, handle: TorrentHandle, metadata: TorrentMetadata) -> None:
        """Prove every output path stays inside the job directory."""
        base = handle.destination
        base.mkdir(parents=True, exist_ok=True)
        base_resolved = base.resolve()
        for entry in metadata.files:
            destination = safe_torrent_destination(base, entry.path)
            resolved = destination.resolve()
            if base_resolved != resolved and base_resolved not in resolved.parents:
                raise MediaFetchError(
                    ErrorCode.INVALID_URL,
                    "The torrent contains an unsafe file path.",
                    detail=f"refused torrent entry {entry.original_path!r}",
                )

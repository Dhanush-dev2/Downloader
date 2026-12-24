"""The download job domain model.

A job is intentionally a plain dataclass: the job manager owns its lifecycle
and the HTTP layer converts it into a Pydantic response. Nothing here touches
asyncio, which keeps the model trivially testable.
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import Any

from app.config import Settings

from app.models.schemas import (
    DownloadCreateResponse,
    HistoryItem,
    JobStatusResponse,
    TorrentFileStatus,
    TorrentStatusResponse,
)
from app.utils.media import human_speed
from app.utils.errors import ErrorCode, MediaFetchError


class DownloadType(str, Enum):
    """Discriminator so torrent jobs never collide with media or playlist jobs."""

    MEDIA = "media"
    PLAYLIST = "playlist"
    TORRENT = "torrent"


class JobStatus(str, Enum):
    """Lifecycle states of a download job.

    ``PARTIAL`` only ever describes a playlist: some tracks finished, some did
    not. A single download is never ``PARTIAL``.
    """

    QUEUED = "queued"
    ANALYZING = "analyzing"
    DOWNLOADING = "downloading"
    PROCESSING = "processing"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"

    @property
    def is_terminal(self) -> bool:
        return self in {
            JobStatus.COMPLETED,
            JobStatus.PARTIAL,
            JobStatus.FAILED,
            JobStatus.CANCELLED,
            JobStatus.EXPIRED,
        }

    @property
    def is_active(self) -> bool:
        return self in {
            JobStatus.QUEUED,
            JobStatus.ANALYZING,
            JobStatus.DOWNLOADING,
            JobStatus.PROCESSING,
        }


def _utcnow() -> datetime:
    return datetime.now(tz=UTC)


@dataclass
class DownloadJob:
    """State of a single download request."""

    url: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    title: str = "Untitled media"
    source: str | None = None
    thumbnail: str | None = None
    duration: int | None = None
    media_type: str = "video"
    output_format: str = "mp4"
    format_id: str = ""
    audio_bitrate: int | None = None
    quality_label: str | None = None

    status: JobStatus = JobStatus.QUEUED
    progress: float = 0.0
    speed: float | None = None  # bytes per second
    eta: int | None = None
    filename: str | None = None
    total_bytes: int | None = None
    downloaded_bytes: int = 0

    created_at: datetime = field(default_factory=_utcnow)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    expires_at: datetime | None = None

    error: str | None = None
    error_code: str | None = None

    file_path: Path | None = None
    temp_dir: Path | None = None

    # Playlist children: set only when this job is one track of a playlist.
    parent_id: str | None = None
    entry_index: int | None = None
    output_stem: str | None = None
    playlist_title: str | None = None

    @property
    def is_playlist_child(self) -> bool:
        return self.parent_id is not None

    # Not part of the public payload.
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)
    last_update: float = field(default_factory=time.monotonic, repr=False)

    # ------------------------------------------------------------------ api
    def request_cancel(self) -> None:
        """Signal the worker thread to abort at the next safe point."""
        self.cancel_event.set()

    @property
    def is_cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def mark_started(self) -> None:
        # Never resurrect a job that was cancelled while it waited.
        if self.status.is_terminal:
            return
        self.status = JobStatus.DOWNLOADING
        self.started_at = self.started_at or _utcnow()
        self.last_update = time.monotonic()

    def mark_completed(self, *, ttl_seconds: int, filename: str | None = None) -> None:
        self.status = JobStatus.COMPLETED
        self.progress = 100.0
        self.speed = None
        self.eta = 0
        self.completed_at = _utcnow()
        self.expires_at = datetime.fromtimestamp(
            self.completed_at.timestamp() + ttl_seconds, tz=UTC
        )
        if filename:
            self.filename = filename
        if self.file_path and self.file_path.exists():
            self.total_bytes = self.file_path.stat().st_size
            self.downloaded_bytes = self.total_bytes

    def mark_failed(self, *, error: str, error_code: str, ttl_seconds: int) -> None:
        self.status = JobStatus.FAILED
        self.speed = None
        self.eta = None
        self.error = error
        self.error_code = error_code
        self.completed_at = _utcnow()
        self.expires_at = datetime.fromtimestamp(
            self.completed_at.timestamp() + ttl_seconds, tz=UTC
        )

    def mark_cancelled(self, *, ttl_seconds: int) -> None:
        self.status = JobStatus.CANCELLED
        self.speed = None
        self.eta = None
        self.completed_at = _utcnow()
        self.expires_at = datetime.fromtimestamp(
            self.completed_at.timestamp() + ttl_seconds, tz=UTC
        )

    def mark_expired(self) -> None:
        self.status = JobStatus.EXPIRED
        self.file_path = None

    def update_progress(
        self,
        *,
        downloaded: int | None = None,
        total: int | None = None,
        speed: float | None = None,
        eta: int | None = None,
        progress: float | None = None,
    ) -> None:
        """Record real progress reported by yt-dlp / the HTTP downloader."""
        if downloaded is not None:
            self.downloaded_bytes = max(0, downloaded)
        if total is not None and total > 0:
            self.total_bytes = total
        if speed is not None:
            self.speed = speed

        if progress is not None:
            self.progress = min(99.9, max(0.0, progress))
        elif self.total_bytes:
            self.progress = min(99.9, self.downloaded_bytes / self.total_bytes * 100)

        self.eta = eta if eta is not None else self._estimate_eta()
        self.last_update = time.monotonic()

    def _estimate_eta(self) -> int | None:
        if not self.total_bytes or not self.speed or self.speed <= 0:
            return None
        remaining = max(0, self.total_bytes - self.downloaded_bytes)
        return int(remaining / self.speed)

    @property
    def is_downloadable(self) -> bool:
        return (
            self.status is JobStatus.COMPLETED
            and self.file_path is not None
            and self.file_path.exists()
        )

    def to_public(self) -> JobStatusResponse:
        """Serialise into the documented status payload."""
        return JobStatusResponse(
            download_id=self.id,
            status=self.status.value,
            progress=round(self.progress, 1),
            speed=human_speed(self.speed) if self.speed else None,
            speed_bytes=self.speed,
            eta=self.eta,
            downloaded_bytes=self.downloaded_bytes,
            total_bytes=self.total_bytes,
            filename=self.filename,
            title=self.title,
            source=self.source,
            media_type=self.media_type,
            output_format=self.output_format,
            quality_label=self.quality_label,
            thumbnail=self.thumbnail,
            duration=self.duration,
            error=self.error,
            error_code=self.error_code,
            created_at=self.created_at,
            completed_at=self.completed_at,
            expires_at=self.expires_at,
        )

    def as_dict(self) -> dict[str, Any]:
        """Compact representation used by the in-memory history."""
        return self.to_public().model_dump()


@dataclass
class TorrentFile:
    """Metadata for one file inside a torrent, as advertised by the swarm."""

    index: int
    path: str
    size: int
    downloaded: int = 0
    selected: bool = False


@dataclass
class TorrentJob:
    """A BitTorrent job, fully independent of the media and playlist job models.

    ``download_type`` is ``torrent`` so this job can never be confused with a
    media or playlist job, even though it shares the same lifecycle machinery.
    A torrent writes many files into one directory, so it tracks a
    ``destination`` rather than a single ``file_path``.
    """

    url: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    title: str = "Untitled torrent"
    source: str | None = None
    thumbnail: str | None = None
    duration: int | None = None

    download_type: DownloadType = DownloadType.TORRENT
    info_hash: str = ""
    total_size: int = 0
    # Explicit, 1-based-by-index selection. An empty tuple is never treated as
    # "download everything": the manager and the engine both reject it.
    file_indexes: tuple[int, ...] = ()
    files: list[TorrentFile] = field(default_factory=list)

    status: JobStatus = JobStatus.QUEUED
    progress: float = 0.0
    speed: float | None = None
    eta: int | None = None
    downloaded_bytes: int = 0
    completed_bytes: int = 0
    peers: int = 0
    seeds: int = 0
    upload_rate: int = 0
    download_rate: int = 0
    file_progress: tuple[int, ...] = ()
    is_paused: bool = False

    destination: Path | None = None
    # Raw .torrent payload for uploads. Never serialised and cleared once the
    # engine has parsed it.
    torrent_data: bytes | None = field(default=None, repr=False)
    error: str | None = None
    error_code: str | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)
    last_update: float = field(default_factory=time.monotonic, repr=False)

    created_at: datetime = field(default_factory=_utcnow)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    expires_at: datetime | None = None

    @property
    def is_downloadable(self) -> bool:
        return (
            self.status is JobStatus.COMPLETED
            and self.destination is not None
            and self.destination.exists()
        )

    @property
    def selected_files(self) -> list[TorrentFile]:
        return [entry for entry in self.files if entry.selected]

    @property
    def is_cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def request_cancel(self) -> None:
        self.cancel_event.set()

    # -------------------------------------------------------------- metadata
    def apply_metadata(
        self,
        *,
        info_hash: str,
        name: str,
        total_size: int,
        files: list[TorrentFile],
    ) -> None:
        """Fold resolved torrent metadata into the job.

        ``title`` is only replaced when the client has not already named the
        job (for example from the magnet's ``dn`` parameter).
        """
        if name and (not self.title or self.title == "Untitled torrent"):
            self.title = name
        if info_hash:
            self.info_hash = info_hash
        if total_size > 0:
            self.total_size = total_size
        self.files = files
        self.last_update = time.monotonic()

    # ------------------------------------------------------------- lifecycle
    def mark_started(self) -> None:
        if self.status.is_terminal:
            return
        self.status = JobStatus.DOWNLOADING
        self.started_at = self.started_at or _utcnow()
        self.last_update = time.monotonic()

    def mark_progress(
        self,
        *,
        downloaded: int | None = None,
        total: int | None = None,
        speed: float | None = None,
        eta: int | None = None,
        peers: int | None = None,
        seeds: int | None = None,
        upload_rate: int | None = None,
        download_rate: int | None = None,
        file_progress: tuple[int, ...] | None = None,
        progress: float | None = None,
    ) -> None:
        """Record real progress reported by the torrent engine."""
        if downloaded is not None:
            self.downloaded_bytes = max(0, downloaded)
        if total is not None and total > 0:
            self.total_size = total
        if speed is not None:
            self.speed = max(0.0, speed)
        if peers is not None:
            self.peers = max(0, peers)
        if seeds is not None:
            self.seeds = max(0, seeds)
        if upload_rate is not None:
            self.upload_rate = max(0, upload_rate)
        if download_rate is not None:
            self.download_rate = max(0, download_rate)
        if file_progress is not None:
            self.file_progress = tuple(file_progress)

        if progress is not None:
            self.progress = min(99.9, max(0.0, progress))
        elif (downloaded is not None or total is not None) and self.total_size:
            self.progress = min(99.9, self.downloaded_bytes / self.total_size * 100)

        self.completed_bytes = self.downloaded_bytes
        self.eta = eta
        self.last_update = time.monotonic()

    def apply_file_progress(self, file_progress: tuple[int, ...]) -> None:
        """Translate libtorrent per-file byte counts into logical accounting.

        ``file_progress`` is indexed by torrent file index and each value is the
        *logical* number of bytes present for that file (libtorrent caps every
        value at that file's own size). A small file that shares a large piece is
        therefore never credited with the whole piece.

        MediaFetch's selected-file accounting is derived only from the selected
        files, and every value is clamped to its logical size, so a total can
        never exceed ``total_size``.
        """
        if file_progress is not None:
            self.file_progress = tuple(int(value) for value in file_progress)
            for entry in self.files:
                if 0 <= entry.index < len(self.file_progress):
                    entry.downloaded = min(
                        max(self.file_progress[entry.index], 0), max(0, entry.size)
                    )

        if not self.files:
            return

        selected = self.selected_files
        total = sum(max(0, entry.size) for entry in selected)
        done = min(max(0, sum(entry.downloaded for entry in selected)), total)

        self.total_size = total
        self.downloaded_bytes = done
        self.completed_bytes = done
        if total == 0 or done >= total:
            # Either nothing selected can be transferred, or every selected byte
            # is present: the selected work is finished.
            self.progress = 100.0
        else:
            self.progress = min(99.9, done / total * 100.0)
        self.last_update = time.monotonic()

    def mark_completed(self, *, ttl_seconds: int) -> None:
        self.status = JobStatus.COMPLETED
        self.progress = 100.0
        self.speed = None
        self.eta = 0
        self.is_paused = False
        if self.total_size:
            self.downloaded_bytes = self.total_size
        self.completed_bytes = self.downloaded_bytes
        self.completed_at = _utcnow()
        self.expires_at = datetime.fromtimestamp(
            self.completed_at.timestamp() + ttl_seconds, tz=UTC
        )

    def mark_failed(self, *, error: str, error_code: str, ttl_seconds: int) -> None:
        self.status = JobStatus.FAILED
        self.speed = None
        self.eta = None
        self.is_paused = False
        self.error = error
        self.error_code = error_code
        self.completed_at = _utcnow()
        self.expires_at = datetime.fromtimestamp(
            self.completed_at.timestamp() + ttl_seconds, tz=UTC
        )

    def mark_cancelled(self, *, ttl_seconds: int) -> None:
        self.status = JobStatus.CANCELLED
        self.speed = None
        self.eta = None
        self.is_paused = False
        self.completed_at = _utcnow()
        self.expires_at = datetime.fromtimestamp(
            self.completed_at.timestamp() + ttl_seconds, tz=UTC
        )

    def mark_expired(self) -> None:
        self.status = JobStatus.EXPIRED
        self.is_paused = False
        self.destination = None

    def mark_queued(self) -> None:
        self.status = JobStatus.QUEUED
        self.progress = 0.0
        self.downloaded_bytes = 0
        self.last_update = time.monotonic()

    # ------------------------------------------------------------------ api
    def to_public(self) -> TorrentStatusResponse:
        """Serialise into the documented torrent status payload."""
        return TorrentStatusResponse(
            download_id=self.id,
            status=self.status.value,
            download_type=self.download_type.value,
            info_hash=self.info_hash,
            title=self.title,
            source=self.source,
            total_size=self.total_size,
            downloaded_bytes=self.downloaded_bytes,
            progress=round(self.progress, 1),
            speed=self.speed,
            eta=self.eta,
            peers=self.peers,
            seeds=self.seeds,
            upload_rate=self.upload_rate,
            download_rate=self.download_rate,
            file_count=len(self.files),
            selected_count=len(self.selected_files),
            files=[
                TorrentFileStatus(
                    index=entry.index,
                    path=entry.path,
                    size=entry.size,
                    downloaded=entry.downloaded,
                    selected=entry.selected,
                )
                for entry in self.files
            ],
            paused=self.is_paused,
            downloadable=self.is_downloadable,
            error=self.error,
            error_code=self.error_code,
            created_at=self.created_at,
            started_at=self.started_at,
            completed_at=self.completed_at,
            expires_at=self.expires_at,
        )

    def as_dict(self) -> dict[str, Any]:
        """Compact representation used by the in-memory history."""
        return self.to_public().model_dump()


@dataclass
class PlaylistJob:
    """Parent job for a playlist download.

    The parent owns no file of its own: it tracks the ordered child jobs that
    each download one selected entry, and aggregates their state. A playlist is
    therefore never silently downloaded as a single track, nor silently
    expanded to the whole list.
    """

    url: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    title: str = "Untitled playlist"
    source: str | None = None
    thumbnail: str | None = None
    media_type: str = "audio"
    output_format: str = "mp3"
    audio_bitrate: int | None = None
    quality_label: str | None = None

    status: JobStatus = JobStatus.QUEUED
    entry_indexes: list[int] = field(default_factory=list)
    child_ids: list[str] = field(default_factory=list)

    created_at: datetime = field(default_factory=_utcnow)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    expires_at: datetime | None = None
    error: str | None = None
    error_code: str | None = None

    @property
    def total(self) -> int:
        return len(self.child_ids)

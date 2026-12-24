"""Download job manager.

Owns the lifecycle of every download: queueing, concurrency limiting, real
progress reporting, cancellation and expiry.

Storage is an in-memory ``dict``. The seams that matter for a future
Redis/Celery migration are isolated here:

* :meth:`DownloadJobManager.create_job` - the single place a job is persisted,
* :meth:`DownloadJobManager.update_progress` - the single place progress lands,
* :meth:`DownloadJobManager._execute` - the only blocking worker body.

Replacing the dict and swapping ``asyncio.to_thread`` for a Celery task is
therefore a local change.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Callable

from app.config import Settings
from app.models.job import (
    DownloadJob,
    DownloadType,
    JobStatus,
    PlaylistJob,
    TorrentFile,
    TorrentJob,
)
from app.models.media import MediaInfo
from app.models.schemas import (
    DownloadRequest,
    HistoryItem,
    HistoryResponse,
    PlaylistDownloadRequest,
    PlaylistStatusResponse,
    PlaylistTrackStatus,
    TorrentStatusResponse,
)
from app.services.analyzer import MediaAnalyzer
from app.services.cache import AnalysisCache
from app.services.downloader import MediaDownloader, TransferProgress
from app.services.torrent_engine import (
    TorrentEngine,
    TorrentHandle,
    TorrentMetadata,
    TorrentProgress,
)
from app.services.ytdlp_service import looks_like_selector
from app.utils.errors import DownloadCancelledError, ErrorCode, MediaFetchError
from app.utils.filenames import sanitize_stem
from app.utils.security import (
    ValidatedMagnet,
    safe_url_for_logging,
    validate_magnet_uri,
    validate_public_url,
)
from app.utils.torrents import safe_torrent_destination

logger = logging.getLogger("mediafetch.jobs")

# Downloads fill 0-92% of the bar so post-processing has room to be visible.
DOWNLOAD_PROGRESS_CEILING = 92.0

# How long a finished job stays in the in-memory history after its file is gone.
HISTORY_RETENTION_SECONDS = 1800

# Selectors used for playlist entries. Playlist analysis only retrieves
# metadata, so each track is resolved with a best-quality selector when the
# client has not named an explicit format.
_PLAYLIST_AUDIO_SELECTOR = "bestaudio/best"
_PLAYLIST_VIDEO_SELECTOR = "best"


@dataclass(frozen=True, slots=True)
class JobManagerStats:
    """Snapshot of manager load, surfaced by ``/api/health``."""

    total: int
    active: int
    queued: int


class DownloadJobManager:
    """Manage download jobs in memory."""

    def __init__(
        self,
        *,
        settings: Settings,
        analyzer: MediaAnalyzer,
        downloader: MediaDownloader,
        cache: AnalysisCache,
        torrent_engine: TorrentEngine | None = None,
    ) -> None:
        self.settings = settings
        self.analyzer = analyzer
        self.downloader = downloader
        self.cache = cache
        # The engine is injected so tests can swap in a fake; a real one is
        # built lazily-by-default for production wiring.
        self.torrent_engine = torrent_engine or TorrentEngine(settings=settings)

        self._jobs: dict[str, DownloadJob] = {}
        self._order: list[str] = []
        self._playlists: dict[str, PlaylistJob] = {}
        self._playlist_order: list[str] = []
        self._lock = threading.RLock()
        self._semaphore: asyncio.Semaphore | None = None
        self._tasks: set[asyncio.Task] = set()
        self._shutting_down = False

        # Torrent jobs live here; media and playlist jobs are kept completely
        # separate so neither can corrupt the other.
        self._torrents: dict[str, TorrentJob] = {}
        self._torrent_order: list[str] = []
        self._torrent_lock = threading.RLock()
        self._torrent_semaphore: asyncio.Semaphore | None = None
        # Live engine handles, keyed by job id, so cancellation and pause/resume
        # can reach the running torrent.
        self._torrent_handles: dict[str, TorrentHandle] = {}

    # ------------------------------------------------------------ lifecycle
    @property
    def max_concurrent(self) -> int:
        return self.settings.max_concurrent_downloads

    def _get_semaphore(self) -> asyncio.Semaphore:
        if self._semaphore is None:
            self._semaphore = asyncio.Semaphore(self.max_concurrent)
        return self._semaphore

    def _get_torrent_semaphore(self) -> asyncio.Semaphore:
        """Separate concurrency budget for torrents.

        Normal downloads keep drawing from ``max_concurrent_downloads`` while a
        torrent takes a slot from this semaphore, so a long-lived torrent can
        never starve media downloads.
        """
        if self._torrent_semaphore is None:
            self._torrent_semaphore = asyncio.Semaphore(
                self.settings.torrent_max_concurrent
            )
        return self._torrent_semaphore

    # ------------------------------------------------------------- shutdown
    async def shutdown(self) -> None:
        """Cancel in-flight work and release resources.

        Idempotent: the application lifespan and the test suite both call it.
        Media, playlist and torrent jobs are all stopped through their own
        cancel flag, then the torrent session is closed.
        """
        self._shutting_down = True
        for job in self._all_jobs():
            if job.status.is_active:
                job.request_cancel()
        for torrent in self._all_torrents():
            if torrent.status.is_active:
                torrent.request_cancel()
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        try:
            self.torrent_engine.close()
        except Exception:  # pragma: no cover - shutdown is best effort
            logger.debug("torrent engine close failed", exc_info=False)

    # ------------------------------------------------------------ job store
    def create_job(self, request: DownloadRequest) -> DownloadJob:
        """Validate a request and register a queued job."""
        validated = validate_public_url(request.url, max_length=self.settings.max_url_length)

        job = DownloadJob(
            url=validated.url,
            format_id=request.format_id.strip(),
            media_type=request.media_type,
            output_format=(request.output_format or "mp4").strip().lower(),
            audio_bitrate=request.audio_bitrate,
            quality_label=sanitize_stem(request.quality_label or "", fallback="") or None,
        )

        cached = self.cache.get(validated.url)
        if cached is not None:
            job.title = cached.title
            job.source = cached.source
            job.thumbnail = cached.thumbnail
            job.duration = cached.duration

        with self._lock:
            self._jobs[job.id] = job
            self._order.append(job.id)
            self._purge_locked()

        logger.info(
            "job created",
            extra={
                "operation": "download",
                "job_id": job.id,
                "domain": safe_url_for_logging(validated.url),
                "status": job.status.value,
            },
        )
        return job

    # ------------------------------------------------------------- torrents
    def create_torrent_job(self, job: TorrentJob) -> TorrentJob:
        """Validate and register a queued torrent job.

        The magnet URI (``job.url``) is validated here, so no untrusted torrent
        input is ever stored or handed to the engine. The file selection must
        be explicit: an empty selection is rejected rather than silently
        expanded to "everything".
        """
        if job.torrent_data is not None:
            if not isinstance(job.torrent_data, (bytes, bytearray)) or not job.torrent_data:
                raise MediaFetchError(
                    ErrorCode.INVALID_URL,
                    "This .torrent file is not valid.",
                    detail="empty torrent payload",
                )
            # The info hash and name come from the metadata once it is resolved.
            job.url = job.url or "torrent:upload"
        else:
            magnet = validate_magnet_uri(job.url)
            job.url = magnet.uri
            job.info_hash = job.info_hash or magnet.info_hash
            if magnet.display_name and (not job.title or job.title == "Untitled torrent"):
                job.title = magnet.display_name

        job.file_indexes = tuple(sorted({int(index) for index in job.file_indexes}))
        if not job.file_indexes:
            raise MediaFetchError(
                ErrorCode.INVALID_URL,
                "Select at least one file to download.",
                detail="empty torrent file selection",
            )
        if len(job.file_indexes) > self.settings.torrent_max_selected_files:
            raise MediaFetchError(
                ErrorCode.TOO_LARGE,
                f"Select at most {self.settings.torrent_max_selected_files} files.",
                detail=f"selected {len(job.file_indexes)} files",
            )
        if job.total_size < 0:
            raise MediaFetchError(
                ErrorCode.TOO_LARGE,
                "The torrent total size is negative.",
                detail="invalid total size",
            )

        with self._torrent_lock:
            self._torrents[job.id] = job
            self._torrent_order.append(job.id)
            self._purge_torrents_locked()

        logger.info(
            "torrent job created",
            extra={
                "operation": "download",
                "job_id": job.id,
                "info_hash": job.info_hash,
                "torrent_name": job.title,
                "status": job.status.value,
            },
        )
        return job

    def submit(self, job: DownloadJob) -> None:
        """Schedule the job; it starts as soon as a slot is free."""
        loop = asyncio.get_running_loop()
        task = loop.create_task(self._run(job), name=f"mediafetch-job-{job.id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def submit_torrent(self, job: TorrentJob) -> None:
        """Queue a torrent job on its own concurrency slot."""
        loop = asyncio.get_running_loop()
        task = loop.create_task(self._torrent_run(job), name=f"mediafetch-torrent-{job.id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def get_torrent(self, job_id: str) -> TorrentJob:
        with self._torrent_lock:
            job = self._torrents.get(job_id)
        if job is None:
            raise MediaFetchError(
                ErrorCode.JOB_NOT_FOUND,
                "That torrent download no longer exists. Please start it again.",
                detail=f"unknown torrent id: {job_id}",
            )
        return job

    def list_torrents(self) -> list[TorrentJob]:
        """Torrent jobs, newest first."""
        with self._torrent_lock:
            return [
                self._torrents[job_id]
                for job_id in reversed(self._torrent_order)
                if job_id in self._torrents
            ]

    def _all_torrents(self) -> list[TorrentJob]:
        with self._torrent_lock:
            return [
                self._torrents[job_id]
                for job_id in self._torrent_order
                if job_id in self._torrents
            ]

    def all_torrents(self) -> list[TorrentJob]:
        """Every torrent job, oldest first. Used by cleanup/health."""
        return self._all_torrents()

    def torrent_status(self, job_id: str) -> TorrentStatusResponse:
        return self.get_torrent(job_id).to_public()

    def cancel_torrent(self, job_id: str) -> TorrentJob:
        """Request cancellation and clean up as soon as it is safe."""
        job = self.get_torrent(job_id)
        if job.status.is_terminal:
            if job.status is JobStatus.CANCELLED:
                return job
            raise MediaFetchError(
                ErrorCode.CANCELLED,
                "This torrent has already finished.",
                detail=f"torrent {job_id} is {job.status.value}",
            )

        job.request_cancel()
        job.mark_cancelled(ttl_seconds=self.settings.temp_file_ttl)
        logger.info(
            "torrent cancelled",
            extra={"operation": "cancel", "job_id": job.id, "status": job.status.value},
        )
        # A job that never reached the engine has no worker to clean it up.
        if job.id not in self._torrent_handles:
            self._remove_torrent_files(job)
        return job

    def remove_torrent(self, job_id: str) -> None:
        """Forget a torrent job and delete whatever it produced."""
        job = self.get_torrent(job_id)
        if job.status.is_active and not job.is_cancelled:
            job.request_cancel()
        self._cleanup_torrent(job, delete_files=True)
        with self._torrent_lock:
            self._torrents.pop(job_id, None)
            if job_id in self._torrent_order:
                self._torrent_order.remove(job_id)

    def pause_torrent(self, job_id: str) -> TorrentJob:
        """Pause an active torrent without giving up its files."""
        job = self.get_torrent(job_id)
        if job.status.is_terminal:
            raise MediaFetchError(
                ErrorCode.CANCELLED,
                "This torrent has already finished.",
                detail=f"torrent {job_id} is {job.status.value}",
            )
        handle = self._torrent_handles.get(job.id)
        if handle is not None:
            self.torrent_engine.pause(handle)
        job.is_paused = True
        job.speed = None
        job.eta = None
        job.last_update = time.monotonic()
        return job

    def resume_torrent(self, job_id: str) -> TorrentJob:
        """Resume a torrent previously paused with :meth:`pause_torrent`."""
        job = self.get_torrent(job_id)
        if job.status.is_terminal:
            raise MediaFetchError(
                ErrorCode.CANCELLED,
                "This torrent has already finished.",
                detail=f"torrent {job_id} is {job.status.value}",
            )
        handle = self._torrent_handles.get(job.id)
        if handle is not None:
            self.torrent_engine.resume(handle)
        job.is_paused = False
        job.last_update = time.monotonic()
        return job

    def expire_torrent(self, job: TorrentJob) -> None:
        """Delete an expired torrent job's files and mark it expired."""
        if job.status is JobStatus.COMPLETED:
            self._remove_torrent_files(job)
            job.mark_expired()
        elif job.status in {
            JobStatus.FAILED,
            JobStatus.CANCELLED,
            JobStatus.PARTIAL,
        }:
            self._remove_torrent_files(job)

    async def probe_torrent(
        self,
        *,
        magnet: ValidatedMagnet | None = None,
        torrent_data: bytes | None = None,
    ) -> TorrentMetadata:
        """Resolve a torrent's metadata without creating a job.

        The torrent is added to the engine only long enough to learn its name,
        size and files, then detached and its probe directory removed. Blocking
        engine calls run in a worker thread so the event loop is never blocked.
        """
        if magnet is None and torrent_data is None:
            raise MediaFetchError(
                ErrorCode.INVALID_URL,
                "Provide a magnet link or a .torrent file.",
                detail="no torrent source supplied",
            )

        engine = self.torrent_engine
        work_dir = self.settings.download_dir / f".probe-{uuid.uuid4().hex}"
        handle: TorrentHandle | None = None
        try:
            if torrent_data is not None:
                handle = await asyncio.to_thread(
                    engine.add_torrent_file, bytes(torrent_data), destination=work_dir
                )
            else:
                handle = await asyncio.to_thread(
                    engine.add_magnet, magnet, destination=work_dir
                )
            return await engine.resolve_metadata(handle)
        finally:
            if handle is not None:
                try:
                    engine.remove(handle, delete_files=True)
                except Exception:  # pragma: no cover - removal is best effort
                    logger.debug("torrent probe cleanup failed", exc_info=False)
            shutil.rmtree(work_dir, ignore_errors=True)

    def torrent_file(self, job_id: str, file_index: int) -> tuple[Path, str]:
        """Resolve one selected torrent file to a safe on-disk path.

        The path is rebuilt through :func:`safe_torrent_destination` from the
        sanitised relative path stored on the job, never from a raw HTTP value,
        so a request can never reach outside the job directory.
        """
        job = self.get_torrent(job_id)
        entry = next((item for item in job.files if item.index == file_index), None)
        if entry is None or not entry.selected:
            raise MediaFetchError(
                ErrorCode.NOT_FOUND,
                "That file is not part of this torrent download.",
                detail=f"torrent {job.id} has no selected file {file_index}",
            )
        if job.destination is None:
            raise MediaFetchError(
                ErrorCode.FILE_NOT_READY,
                "The torrent is not ready for download yet.",
                detail=f"torrent {job.id} has no destination directory",
            )
        destination = safe_torrent_destination(job.destination, entry.path)
        return destination, PurePosixPath(entry.path).name

    # ------------------------------------------------- torrent orchestration
    async def _torrent_run(self, job: TorrentJob) -> None:
        """One torrent job: acquire its own slot, then drive the engine."""
        try:
            async with self._get_torrent_semaphore():
                if self._shutting_down:
                    job.mark_cancelled(ttl_seconds=self.settings.temp_file_ttl)
                    return
                if job.is_cancelled:
                    job.mark_cancelled(ttl_seconds=self.settings.temp_file_ttl)
                    return
                await self._torrent_worker(job)
        except asyncio.CancelledError:
            if not job.status.is_terminal:
                job.mark_cancelled(ttl_seconds=self.settings.temp_file_ttl)
            self._cleanup_torrent(job, delete_files=True)
            raise
        except DownloadCancelledError:
            if not job.status.is_terminal:
                job.mark_cancelled(ttl_seconds=self.settings.temp_file_ttl)
            self._cleanup_torrent(job, delete_files=True)
        except MediaFetchError as exc:
            if job.is_cancelled:
                if not job.status.is_terminal:
                    job.mark_cancelled(ttl_seconds=self.settings.temp_file_ttl)
            else:
                job.mark_failed(
                    error=exc.message,
                    error_code=exc.code.value,
                    ttl_seconds=self.settings.temp_file_ttl,
                )
                logger.warning(
                    "torrent job failed",
                    extra={
                        "operation": "download",
                        "job_id": job.id,
                        "error_code": exc.code.value,
                        "detail": exc.detail[:500],
                    },
                )
            self._cleanup_torrent(job, delete_files=job.status is not JobStatus.COMPLETED)
        except Exception as exc:  # pragma: no cover - safety net
            job.mark_failed(
                error="MediaFetch could not complete this torrent.",
                error_code=ErrorCode.SERVER_ERROR.value,
                ttl_seconds=self.settings.temp_file_ttl,
            )
            logger.exception("torrent job crashed", exc_info=exc, extra={"job_id": job.id})
            self._cleanup_torrent(job, delete_files=True)
        else:
            # Finished successfully: keep the files, detach the handle.
            self._cleanup_torrent(job, delete_files=False)

    async def _torrent_worker(self, job: TorrentJob) -> None:
        """Resolve metadata, apply the explicit selection and track progress.

        Every blocking engine call runs in a worker thread, so magnet metadata
        resolution and status polling never block the event loop.
        """
        engine = self.torrent_engine
        destination = self.settings.download_dir / job.id
        job.status = JobStatus.ANALYZING

        if job.torrent_data is not None:
            # A .torrent carries its metadata inline, so it is available at once.
            data = bytes(job.torrent_data)
            job.torrent_data = None
            handle = await asyncio.to_thread(
                engine.add_torrent_file, data, destination=destination
            )
        else:
            magnet = validate_magnet_uri(job.url)
            if magnet.display_name and (not job.title or job.title == "Untitled torrent"):
                job.title = magnet.display_name
            handle = await asyncio.to_thread(
                engine.add_magnet, magnet, destination=destination
            )

        self._torrent_handles[job.id] = handle
        job.destination = destination

        if job.is_cancelled:
            raise DownloadCancelledError()

        metadata = await self._resolve_torrent_metadata(job, engine, handle)
        self._apply_metadata(job, metadata)

        if job.is_cancelled:
            raise DownloadCancelledError()

        indexes = tuple(job.file_indexes)
        if not indexes:
            raise MediaFetchError(
                ErrorCode.INVALID_URL,
                "Select at least one file to download.",
                detail="empty torrent file selection",
            )
        # The engine validates the selection (range, count and size limits) and
        # refuses unsafe torrent paths before anything is written.
        await asyncio.to_thread(engine.start, handle, indexes)
        job.mark_started()
        job.is_paused = False

        await self._poll_torrent_progress(job, engine, handle)
        job.mark_completed(ttl_seconds=self.settings.temp_file_ttl)
        logger.info(
            "torrent job completed",
            extra={
                "operation": "download",
                "job_id": job.id,
                "status": job.status.value,
                "bytes": job.total_size,
            },
        )

    async def _resolve_torrent_metadata(
        self, job: TorrentJob, engine: TorrentEngine, handle: TorrentHandle
    ) -> TorrentMetadata:
        """Await engine metadata, aborting promptly when the job is cancelled."""
        resolver = asyncio.ensure_future(engine.resolve_metadata(handle))
        try:
            while not resolver.done():
                if job.is_cancelled:
                    resolver.cancel()
                    raise DownloadCancelledError()
                await asyncio.sleep(self._torrent_poll_interval())
            return resolver.result()
        except asyncio.CancelledError:
            if not resolver.done():
                resolver.cancel()
            raise
        finally:
            if not resolver.done():
                resolver.cancel()

    def _apply_metadata(self, job: TorrentJob, metadata: TorrentMetadata) -> None:
        selected = set(job.file_indexes)
        files = [
            TorrentFile(
                index=entry.index,
                path=entry.path,
                size=entry.size,
                selected=entry.index in selected,
            )
            for entry in metadata.files
        ]
        job.apply_metadata(
            info_hash=metadata.info_hash,
            name=metadata.name,
            total_size=metadata.total_size,
            files=files,
        )

    def _apply_torrent_progress(self, job: TorrentJob, progress: TorrentProgress) -> None:
        """Fold an engine snapshot into the job's *selected-file* accounting.

        libtorrent reports ``total_done``/``total_wanted`` at piece granularity,
        so they are deliberately not used as MediaFetch's logical byte counts.
        The logical per-file progress is translated by the job itself.
        """
        job.apply_file_progress(progress.file_progress)

        speed = float(progress.download_rate)
        eta: int | None = None
        if job.total_size and speed > 0 and job.downloaded_bytes < job.total_size:
            eta = int(max(0, job.total_size - job.downloaded_bytes) / speed)
        job.mark_progress(
            speed=speed,
            eta=eta,
            peers=progress.num_peers,
            seeds=progress.num_seeds,
            upload_rate=progress.upload_rate,
            download_rate=progress.download_rate,
        )

    async def _poll_torrent_progress(
        self, job: TorrentJob, engine: TorrentEngine, handle: TorrentHandle
    ) -> None:
        """Poll the engine until the torrent finishes or is cancelled.

        With seeding disabled, ``enforce_seeding_policy`` is applied on every
        tick so a finished torrent is paused instead of seeding to strangers.
        """
        while True:
            if job.is_cancelled:
                raise DownloadCancelledError()
            progress = await asyncio.to_thread(engine.progress, handle)
            self._apply_torrent_progress(job, progress)
            if not self.settings.torrent_seeding_enabled:
                await asyncio.to_thread(engine.enforce_seeding_policy, handle)
            if progress.is_finished:
                return
            await asyncio.sleep(self._torrent_poll_interval())

    def _torrent_poll_interval(self) -> float:
        return max(0.001, float(getattr(self.torrent_engine, "poll_interval", 0.25)))

    def _cleanup_torrent(self, job: TorrentJob, *, delete_files: bool) -> None:
        """Detach the engine handle and, when asked, delete partial files."""
        handle = self._torrent_handles.pop(job.id, None)
        if handle is not None:
            try:
                if delete_files:
                    self.torrent_engine.stop(handle, delete_files=True)
                else:
                    self.torrent_engine.remove(handle)
            except Exception:  # pragma: no cover - cleanup is best effort
                logger.debug("torrent handle cleanup failed", exc_info=False)
        if delete_files:
            self._remove_torrent_files(job)

    def _remove_torrent_files(self, job: TorrentJob) -> None:
        """Delete a torrent job's working directory, tolerating locked files."""
        directories = set()
        if job.destination is not None:
            directories.add(job.destination)
        directories.add(self.settings.download_dir / job.id)
        for directory in directories:
            try:
                if directory.exists():
                    shutil.rmtree(directory, ignore_errors=True)
            except OSError as exc:  # pragma: no cover - Windows file locks
                logger.debug("could not remove %s: %s", directory, exc)
        job.destination = None

    def _purge_torrents_locked(self) -> None:
        if len(self._torrent_order) <= 500:
            return
        for job_id in list(self._torrent_order[: len(self._torrent_order) - 500]):
            job = self._torrents.get(job_id)
            if job is not None and job.status.is_terminal:
                self._torrents.pop(job_id, None)
                self._torrent_order.remove(job_id)

    # ----------------------------------------------------------- playlists
    def create_playlist_job(self, request: PlaylistDownloadRequest) -> PlaylistJob:
        """Analyse a playlist and register one child job per selected track."""
        validated = validate_public_url(request.url, max_length=self.settings.max_url_length)
        info = self.analyzer.analyze_sync(validated.url)

        if not info.is_playlist:
            raise MediaFetchError(
                ErrorCode.INVALID_URL,
                "This URL is not a playlist.",
                detail=f"single media submitted to the playlist endpoint: {info.source}",
            )

        by_index = {entry.index: entry for entry in info.entries}
        if request.all_entries:
            selected = [entry.index for entry in info.entries]
        else:
            chosen: list[int] = []
            for value in request.entry_indexes:
                if value not in by_index:
                    raise MediaFetchError(
                        ErrorCode.INVALID_URL,
                        f"This playlist has no track number {value}.",
                        detail=f"unknown playlist index {value}",
                    )
                if value not in chosen:
                    chosen.append(value)
            selected = sorted(chosen)

        if not selected:
            raise MediaFetchError(
                ErrorCode.INVALID_URL,
                "Select at least one track, or choose to download the entire playlist.",
                detail="empty playlist selection",
            )

        if len(selected) > self.settings.playlist_max_entries:
            raise MediaFetchError(
                ErrorCode.TOO_LARGE,
                f"A playlist download is limited to {self.settings.playlist_max_entries} tracks.",
                detail=f"selected {len(selected)} tracks",
            )

        selector = (request.format_id or "").strip()
        if not selector:
            selector = (
                _PLAYLIST_AUDIO_SELECTOR
                if request.media_type == "audio"
                else _PLAYLIST_VIDEO_SELECTOR
            )

        playlist = PlaylistJob(
            url=validated.url,
            title=info.title,
            source=info.source,
            thumbnail=info.thumbnail,
            media_type=request.media_type,
            output_format=request.output_format,
            audio_bitrate=request.audio_bitrate,
            quality_label=sanitize_stem(request.quality_label or "", fallback="") or None,
            entry_indexes=selected,
        )

        width = max(2, len(str(max(selected))))
        with self._lock:
            for index in selected:
                entry = by_index[index]
                stem = sanitize_stem(entry.title, fallback=f"Track {index}")
                child = DownloadJob(
                    url=entry.url,
                    format_id=selector,
                    media_type=request.media_type,
                    output_format=request.output_format,
                    audio_bitrate=request.audio_bitrate,
                    quality_label=playlist.quality_label,
                    title=entry.title,
                    source=info.source,
                    thumbnail=entry.thumbnail,
                    duration=entry.duration,
                    parent_id=playlist.id,
                    entry_index=index,
                    output_stem=f"{index:0{width}d} - {stem}",
                    playlist_title=info.title,
                )
                playlist.child_ids.append(child.id)
                self._jobs[child.id] = child
                self._order.append(child.id)

            self._playlists[playlist.id] = playlist
            self._playlist_order.append(playlist.id)
            self._purge_locked()

        logger.info(
            "playlist job created",
            extra={
                "operation": "download",
                "job_id": playlist.id,
                "domain": safe_url_for_logging(validated.url),
                "status": "queued",
                "detail": f"{len(selected)} of {info.entry_count} tracks selected",
            },
        )
        return playlist

    def submit_playlist(self, playlist: PlaylistJob) -> None:
        """Queue every child track. They share the normal concurrency limit."""
        for child in self.children_of(playlist.id):
            self.submit(child)

    def get_playlist(self, playlist_id: str) -> PlaylistJob:
        with self._lock:
            playlist = self._playlists.get(playlist_id)
        if playlist is None:
            raise MediaFetchError(
                ErrorCode.JOB_NOT_FOUND,
                "That playlist download no longer exists. Please start it again.",
                detail=f"unknown playlist id: {playlist_id}",
            )
        return playlist

    def list_playlists(self) -> list[PlaylistJob]:
        with self._lock:
            return [
                self._playlists[pid]
                for pid in reversed(self._playlist_order)
                if pid in self._playlists
            ]

    def playlist_status(self, playlist_id: str) -> PlaylistStatusResponse:
        playlist = self.get_playlist(playlist_id)
        children = self.children_of(playlist_id)
        track_statuses = [self._track_status(child) for child in children]

        total = max(len(playlist.child_ids), len(children))
        completed = sum(1 for child in children if child.status is JobStatus.COMPLETED)
        failed = sum(1 for child in children if child.status in {JobStatus.FAILED, JobStatus.EXPIRED})
        cancelled = sum(1 for child in children if child.status is JobStatus.CANCELLED)
        active = [child for child in children if child.status.is_active]

        status = self._aggregate_status(children, total)
        self._sync_playlist_state(playlist, status)

        current = None
        if active:
            current = max(active, key=lambda child: child.progress)

        return PlaylistStatusResponse(
            playlist_id=playlist.id,
            status=status.value,
            title=playlist.title,
            source=playlist.source,
            thumbnail=playlist.thumbnail,
            media_type=playlist.media_type,
            output_format=playlist.output_format,
            quality_label=playlist.quality_label,
            progress=round(self._playlist_progress(children, total), 1),
            total_count=total,
            completed_count=completed,
            failed_count=failed,
            cancelled_count=cancelled,
            active_count=len(active),
            current_index=current.entry_index if current else None,
            current_title=current.title if current else None,
            current_progress=round(current.progress, 1) if current else 0.0,
            tracks=track_statuses,
            error=playlist.error,
            error_code=playlist.error_code,
            created_at=playlist.created_at,
            completed_at=playlist.completed_at,
            expires_at=playlist.expires_at,
        )

    def cancel_playlist(self, playlist_id: str) -> PlaylistStatusResponse:
        playlist = self.get_playlist(playlist_id)
        for child in self.children_of(playlist_id):
            if not child.status.is_terminal:
                child.request_cancel()
                child.mark_cancelled(ttl_seconds=self.settings.temp_file_ttl)
                self._remove_job_files(child)
        self._sync_playlist_state(playlist, self._aggregate_status(self.children_of(playlist_id), len(playlist.child_ids)))
        return self.playlist_status(playlist_id)

    def remove_playlist(self, playlist_id: str) -> None:
        playlist = self.get_playlist(playlist_id)
        for child in self.children_of(playlist_id):
            if child.status.is_active:
                child.request_cancel()
            self._remove_job_files(child)
            with self._lock:
                self._jobs.pop(child.id, None)
                if child.id in self._order:
                    self._order.remove(child.id)
        with self._lock:
            self._playlists.pop(playlist_id, None)
            if playlist_id in self._playlist_order:
                self._playlist_order.remove(playlist_id)

    def _track_status(self, child: DownloadJob) -> PlaylistTrackStatus:
        return PlaylistTrackStatus(
            index=child.entry_index or 0,
            download_id=child.id,
            title=child.title,
            status=child.status.value,
            progress=round(child.progress, 1),
            downloaded_bytes=child.downloaded_bytes,
            total_bytes=child.total_bytes,
            filename=child.filename,
            duration=child.duration,
            downloadable=child.is_downloadable,
            error=child.error,
            error_code=child.error_code,
        )

    @staticmethod
    def _playlist_progress(children: list[DownloadJob], total: int) -> float:
        """Overall progress from finished tracks plus the running track.

        Deliberately not the current track's percentage: ten finished tracks
        must not read as 0% just because the eleventh has not started.
        """
        if total <= 0:
            return 0.0
        finished = sum(1 for child in children if child.status is JobStatus.COMPLETED)
        running = sum(
            child.progress / 100.0 for child in children if child.status.is_active
        )
        return min(100.0, (finished + running) / total * 100)

    @staticmethod
    def _aggregate_status(children: list[DownloadJob], total: int) -> JobStatus:
        if not children:
            return JobStatus.FAILED
        if any(child.status.is_active for child in children):
            if any(child.status is JobStatus.PROCESSING for child in children):
                return JobStatus.PROCESSING
            return JobStatus.DOWNLOADING

        completed = sum(1 for child in children if child.status is JobStatus.COMPLETED)
        cancelled = sum(1 for child in children if child.status is JobStatus.CANCELLED)
        if completed >= total:
            return JobStatus.COMPLETED
        if cancelled >= total:
            return JobStatus.CANCELLED
        if completed > 0:
            return JobStatus.PARTIAL
        return JobStatus.FAILED

    def _sync_playlist_state(self, playlist: PlaylistJob, status: JobStatus) -> None:
        playlist.status = status
        if status is not JobStatus.QUEUED and playlist.started_at is None:
            playlist.started_at = datetime.now(tz=UTC)
        if status.is_terminal and playlist.completed_at is None:
            playlist.completed_at = datetime.now(tz=UTC)
            playlist.expires_at = datetime.fromtimestamp(
                playlist.completed_at.timestamp() + self.settings.temp_file_ttl, tz=UTC
            )
            if status is JobStatus.PARTIAL:
                playlist.error = "Some tracks could not be downloaded."
                playlist.error_code = ErrorCode.DOWNLOAD_FAILED.value

    def _recompute_playlist(self, playlist_id: str) -> None:
        """Refresh a parent after one of its tracks changed state."""
        with self._lock:
            playlist = self._playlists.get(playlist_id)
        if playlist is None:
            return
        children = self.children_of(playlist_id)
        status = self._aggregate_status(children, max(len(playlist.child_ids), len(children)))
        self._sync_playlist_state(playlist, status)

    def get(self, job_id: str) -> DownloadJob:
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            raise MediaFetchError(
                ErrorCode.JOB_NOT_FOUND,
                "That download no longer exists. Please start it again.",
                detail=f"unknown job id: {job_id}",
            )
        return job

    def list_jobs(self) -> list[DownloadJob]:
        """Top-level jobs only. Playlist tracks are exposed through their parent."""
        with self._lock:
            jobs = [
                self._jobs[job_id]
                for job_id in reversed(self._order)
                if job_id in self._jobs and not self._jobs[job_id].is_playlist_child
            ]
        return jobs

    def _all_jobs(self) -> list[DownloadJob]:
        with self._lock:
            return [self._jobs[job_id] for job_id in self._order if job_id in self._jobs]

    def children_of(self, playlist_id: str) -> list[DownloadJob]:
        """Child jobs of ``playlist_id`` in playlist order."""
        playlist = self._playlists.get(playlist_id)
        if playlist is None:
            return []
        with self._lock:
            return [self._jobs[cid] for cid in playlist.child_ids if cid in self._jobs]

    def history(self) -> HistoryResponse:
        items = [
            HistoryItem(
                download_id=job.id,
                title=job.title,
                source=job.source,
                media_type=job.media_type,
                output_format=job.output_format,
                quality_label=job.quality_label,
                status=job.status.value,
                progress=round(job.progress, 1),
                filesize=job.total_bytes if job.is_downloadable else None,
                created_at=job.created_at,
                completed_at=job.completed_at,
                expires_at=job.expires_at,
                downloadable=job.is_downloadable,
                error=job.error,
            )
            for job in self.list_jobs()
        ]
        items.extend(self._playlist_history_items())
        items.extend(self._torrent_history_items())
        items.sort(key=lambda item: item.created_at, reverse=True)
        return HistoryResponse(items=items, total=len(items))

    def _playlist_history_items(self) -> list[HistoryItem]:
        items: list[HistoryItem] = []
        for playlist in self.list_playlists():
            children = self.children_of(playlist.id)
            downloadable = any(child.is_downloadable for child in children)
            filesize = sum(child.total_bytes or 0 for child in children) or None
            items.append(
                HistoryItem(
                    download_id=playlist.id,
                    title=playlist.title,
                    source=playlist.source,
                    media_type=playlist.media_type,
                    output_format=playlist.output_format,
                    quality_label=f"{len(playlist.child_ids)} track playlist",
                    status=playlist.status.value,
                    progress=round(self._playlist_progress(children, len(playlist.child_ids)), 1),
                    filesize=filesize if downloadable else None,
                    created_at=playlist.created_at,
                    completed_at=playlist.completed_at,
                    expires_at=playlist.expires_at,
                    downloadable=downloadable,
                    error=playlist.error,
                )
            )
        return items

    def _torrent_history_items(self) -> list[HistoryItem]:
        items: list[HistoryItem] = []
        for job in self.list_torrents():
            items.append(
                HistoryItem(
                    download_id=job.id,
                    title=job.title,
                    source=job.source,
                    media_type=job.download_type.value,
                    output_format=None,
                    quality_label=f"{len(job.file_indexes)} file torrent",
                    status=job.status.value,
                    progress=round(job.progress, 1),
                    filesize=job.total_size if job.is_downloadable else None,
                    created_at=job.created_at,
                    completed_at=job.completed_at,
                    expires_at=job.expires_at,
                    downloadable=job.is_downloadable,
                    error=job.error,
                )
            )
        return items

    def stats(self) -> JobManagerStats:
        jobs = self._all_jobs()
        torrents = self._all_torrents()
        active_media = sum(
            1 for job in jobs if job.status.is_active and job.status is not JobStatus.QUEUED
        )
        active_torrents = sum(
            1
            for job in torrents
            if job.status.is_active and job.status is not JobStatus.QUEUED
        )
        return JobManagerStats(
            total=len(jobs) + len(self._playlists) + len(torrents),
            active=active_media + active_torrents,
            queued=sum(1 for job in jobs if job.status is JobStatus.QUEUED)
            + sum(1 for job in torrents if job.status is JobStatus.QUEUED),
        )

    # ---------------------------------------------------------------- stop
    def cancel(self, job_id: str) -> DownloadJob:
        """Request cancellation and clean up as soon as it is safe."""
        job = self.get(job_id)
        if job.status.is_terminal:
            if job.status is JobStatus.CANCELLED:
                return job
            raise MediaFetchError(
                ErrorCode.CANCELLED,
                "This download has already finished.",
                detail=f"job {job_id} is {job.status.value}",
            )

        job.request_cancel()
        job.mark_cancelled(ttl_seconds=self.settings.temp_file_ttl)
        logger.info(
            "job cancelled",
            extra={"operation": "cancel", "job_id": job.id, "status": job.status.value},
        )
        # A queued job has no worker yet, so clean up here as well (idempotent).
        if not job.file_path or not job.file_path.exists():
            self._remove_job_files(job)
        return job

    def remove(self, job_id: str) -> None:
        """Forget a job and delete whatever it produced."""
        job = self.get(job_id)
        if job.status.is_active and not job.is_cancelled:
            job.request_cancel()
        self._remove_job_files(job)
        with self._lock:
            self._jobs.pop(job_id, None)
            if job_id in self._order:
                self._order.remove(job_id)

    # ------------------------------------------------------------- internals
    def _transfer_progress(self, job: DownloadJob) -> TransferProgress:
        def on_download(
            downloaded: int,
            total: int | None,
            speed: float | None,
            eta: int | None,
        ) -> None:
            if job.status in {JobStatus.QUEUED, JobStatus.ANALYZING}:
                job.status = JobStatus.DOWNLOADING

            progress = None
            if total and total > 0:
                progress = min(DOWNLOAD_PROGRESS_CEILING, downloaded / total * 100)

            job.update_progress(
                downloaded=downloaded, total=total, speed=speed, eta=eta, progress=progress
            )

        def on_process(label: str) -> None:
            phase = label.strip().lower()
            if phase in {"downloading", ""}:
                if job.status in {JobStatus.QUEUED, JobStatus.ANALYZING}:
                    job.status = JobStatus.DOWNLOADING
                return
            job.status = JobStatus.PROCESSING
            job.progress = max(job.progress, DOWNLOAD_PROGRESS_CEILING)
            job.speed = None
            job.eta = None

        def on_retry(attempt: int, max_retries: int) -> None:
            # A retry stays on the same job and is never treated as a new one.
            if job.status in {JobStatus.QUEUED, JobStatus.ANALYZING, JobStatus.PROCESSING}:
                job.status = JobStatus.DOWNLOADING
            job.progress = 0.0
            job.downloaded_bytes = 0
            job.speed = None
            job.eta = None
            job.last_update = time.monotonic()
            logger.info(
                "transfer retry",
                extra={
                    "operation": "download",
                    "job_id": job.id,
                    "status": JobStatus.DOWNLOADING.value,
                    "detail": f"attempt {attempt}/{max_retries}",
                },
            )

        return TransferProgress(
            on_download=on_download, on_process=on_process, on_retry=on_retry
        )

    async def _run(self, job: DownloadJob) -> None:
        try:
            async with self._get_semaphore():
                if self._shutting_down:
                    job.mark_cancelled(ttl_seconds=self.settings.temp_file_ttl)
                    return
                if job.is_cancelled:
                    job.mark_cancelled(ttl_seconds=self.settings.temp_file_ttl)
                    return
                job.status = JobStatus.ANALYZING
                await asyncio.to_thread(self._execute, job)
        except asyncio.CancelledError:
            if not job.status.is_terminal:
                job.mark_cancelled(ttl_seconds=self.settings.temp_file_ttl)
            raise
        except DownloadCancelledError:
            if not job.status.is_terminal:
                job.mark_cancelled(ttl_seconds=self.settings.temp_file_ttl)
        except MediaFetchError as exc:
            if job.is_cancelled:
                if not job.status.is_terminal:
                    job.mark_cancelled(ttl_seconds=self.settings.temp_file_ttl)
            else:
                job.mark_failed(
                    error=exc.message,
                    error_code=exc.code.value,
                    ttl_seconds=self.settings.temp_file_ttl,
                )
                logger.warning(
                    "job failed",
                    extra={
                        "operation": "download",
                        "job_id": job.id,
                        "error_code": exc.code.value,
                        "detail": exc.detail[:500],
                    },
                )
        except Exception as exc:  # pragma: no cover - safety net
            job.mark_failed(
                error="MediaFetch could not complete this download.",
                error_code=ErrorCode.SERVER_ERROR.value,
                ttl_seconds=self.settings.temp_file_ttl,
            )
            logger.exception("job crashed", exc_info=exc, extra={"job_id": job.id})
        finally:
            if job.status is not JobStatus.COMPLETED:
                self._remove_job_files(job)
            if job.parent_id is not None:
                # A playlist track finishing never stops the other tracks.
                self._recompute_playlist(job.parent_id)

    def _execute(self, job: DownloadJob) -> None:
        """Blocking worker body. Runs in a thread, never on the event loop."""
        if job.is_cancelled:
            raise DownloadCancelledError()

        info = self.analyzer.analyze_sync(job.url, cancel_event=job.cancel_event)

        if job.is_cancelled:
            raise DownloadCancelledError()

        if info.is_playlist:
            # A playlist is a parent job with one child per selected track.
            raise MediaFetchError(
                ErrorCode.FORMAT_UNAVAILABLE,
                "This URL is a playlist. Analyse it and choose the tracks to download.",
                detail=f"playlist url submitted as a single download: {info.entry_count} entries",
            )

        if not job.is_playlist_child:
            job.title = info.title or job.title
        job.source = info.source
        job.thumbnail = info.thumbnail
        job.duration = info.duration

        if info.is_live:
            raise MediaFetchError(
                ErrorCode.UNSUPPORTED_SOURCE,
                "This source cannot be downloaded by MediaFetch: live streams "
                "cannot be recorded.",
                detail="live stream",
            )

        if not info.direct:
            known = info.get_format(job.format_id)
            if known is None and not looks_like_selector(job.format_id) and job.format_id not in {
                "",
                "best",
                "bestaudio",
                "bestvideo",
            }:
                raise MediaFetchError(
                    ErrorCode.FORMAT_UNAVAILABLE,
                    "That format is no longer offered by the source. Please analyse the "
                    "URL again and pick another quality.",
                    detail=f"unknown format id: {job.format_id}",
                )
            if known is not None and known.kind == "audio":
                job.media_type = "audio"

        if job.is_cancelled:
            raise DownloadCancelledError()

        work_dir = self.settings.download_dir / job.id
        work_dir.mkdir(parents=True, exist_ok=True)
        job.temp_dir = work_dir
        job.mark_started()
        if job.parent_id is not None:
            self._recompute_playlist(job.parent_id)

        produced = self.downloader.produce(
            url=job.url,
            info=info,
            work_dir=work_dir,
            format_id=job.format_id,
            media_type=job.media_type,
            output_format=job.output_format,
            audio_bitrate=job.audio_bitrate,
            progress=self._transfer_progress(job),
            cancel_event=job.cancel_event,
            refresh_info=self._info_refresher(job),
            output_stem=job.output_stem,
        )

        if job.is_cancelled:
            raise DownloadCancelledError()

        # Set every field before the job becomes terminal: a client polling
        # must never observe 'completed' with a half-written payload.
        if produced.display_label:
            job.quality_label = produced.display_label
        job.file_path = produced.path
        job.mark_completed(ttl_seconds=self.settings.temp_file_ttl, filename=produced.filename)

        logger.info(
            "job completed",
            extra={
                "operation": "download",
                "job_id": job.id,
                "status": job.status.value,
                "bytes": job.total_bytes,
            },
        )

    def _info_refresher(self, job: DownloadJob) -> Callable[[], MediaInfo | None]:
        """Re-analyse ``job.url`` with a cold cache for a retry attempt.

        Temporary media URLs must never be replayed, so every retry drops the
        cached analysis and lets yt-dlp resolve fresh links.
        """

        def refresh() -> MediaInfo | None:
            self.cache.invalidate(job.url)
            fresh = self.analyzer.analyze_sync(job.url, cancel_event=job.cancel_event)
            logger.info(
                "fresh extraction for retry",
                extra={
                    "operation": "download",
                    "job_id": job.id,
                    "status": "retrying",
                    "domain": fresh.source,
                },
            )
            return fresh

        return refresh

    def _remove_job_files(self, job: DownloadJob) -> None:
        """Delete a job's working directory, tolerating locked files."""
        directories = set()
        if job.temp_dir is not None:
            directories.add(job.temp_dir)
        directories.add(self.settings.download_dir / job.id)

        for directory in directories:
            try:
                if directory.exists():
                    shutil.rmtree(directory, ignore_errors=True)
            except OSError as exc:  # pragma: no cover - Windows file locks
                logger.debug("could not remove %s: %s", directory, exc)
        job.temp_dir = None

    def all_jobs(self) -> list[DownloadJob]:
        """Every job, including playlist children. Used by cleanup/health."""
        return self._all_jobs()

    def expire(self, job: DownloadJob) -> None:
        """Delete an expired job's file and mark it expired."""
        if job.status is JobStatus.COMPLETED:
            self._remove_job_files(job)
            job.file_path = None
            job.mark_expired()
        elif job.status in {JobStatus.FAILED, JobStatus.CANCELLED, JobStatus.PARTIAL}:
            self._remove_job_files(job)

    def expire_playlist(self, playlist: PlaylistJob) -> None:
        """Delete the files of every track in a finished playlist."""
        for child in self.children_of(playlist.id):
            if child.status in {
                JobStatus.COMPLETED,
                JobStatus.FAILED,
                JobStatus.CANCELLED,
                JobStatus.PARTIAL,
            }:
                self.expire(child)

    def purge_finished(self, *, now: datetime | None = None) -> int:
        """Drop terminal jobs (and playlists) that outlived history retention."""
        moment = now or datetime.now(tz=UTC)
        removed = 0
        with self._lock:
            for job_id in list(self._order):
                job = self._jobs.get(job_id)
                if job is None:
                    self._order.remove(job_id)
                    continue
                # Playlist children live and die with their parent.
                if job.is_playlist_child or not job.status.is_terminal:
                    continue
                reference = job.expires_at or job.completed_at or job.created_at
                if (moment - reference).total_seconds() > HISTORY_RETENTION_SECONDS:
                    self._jobs.pop(job_id, None)
                    self._order.remove(job_id)
                    removed += 1

            for playlist_id in list(self._playlist_order):
                playlist = self._playlists.get(playlist_id)
                if playlist is None:
                    self._playlist_order.remove(playlist_id)
                    continue
                if not playlist.status.is_terminal:
                    continue
                reference = playlist.expires_at or playlist.completed_at or playlist.created_at
                if (moment - reference).total_seconds() > HISTORY_RETENTION_SECONDS:
                    for child_id in playlist.child_ids:
                        self._jobs.pop(child_id, None)
                        if child_id in self._order:
                            self._order.remove(child_id)
                    self._playlists.pop(playlist_id, None)
                    self._playlist_order.remove(playlist_id)
                    removed += 1

        with self._torrent_lock:
            for job_id in list(self._torrent_order):
                job = self._torrents.get(job_id)
                if job is None:
                    self._torrent_order.remove(job_id)
                    continue
                if not job.status.is_terminal:
                    continue
                reference = job.expires_at or job.completed_at or job.created_at
                if (moment - reference).total_seconds() > HISTORY_RETENTION_SECONDS:
                    self._torrents.pop(job_id, None)
                    self._torrent_order.remove(job_id)
                    removed += 1
        return removed

    def _purge_locked(self) -> None:
        if len(self._order) <= 500:
            return
        for job_id in list(self._order[: len(self._order) - 500]):
            job = self._jobs.get(job_id)
            if job is not None and job.status.is_terminal and not job.is_playlist_child:
                self._jobs.pop(job_id, None)
                self._order.remove(job_id)

    def job_directory(self, job: DownloadJob) -> Path:
        return self.settings.download_dir / job.id

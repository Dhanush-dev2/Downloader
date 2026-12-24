"""Automatic cleanup of temporary media.

Two things need collecting:

* finished (or failed) jobs whose ``TEMP_FILE_TTL`` has elapsed,
* orphan directories left behind by a previous crash or hard restart.

The periodic task starts with the application and stops cleanly on shutdown.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path

from app.config import Settings
from app.models.job import JobStatus
from app.services.job_manager import DownloadJobManager

logger = logging.getLogger("mediafetch.cleanup")

# A working directory that has not been touched for this long is considered
# abandoned, even if no job references it.
ORPHAN_GRACE_SECONDS = 300


class CleanupService:
    """Periodically remove expired and abandoned files."""

    def __init__(
        self,
        *,
        settings: Settings,
        jobs: DownloadJobManager,
        interval_seconds: int | None = None,
    ) -> None:
        self.settings = settings
        self.jobs = jobs
        self.interval = interval_seconds or settings.cleanup_interval_seconds
        self._task: asyncio.Task | None = None
        self._stopping = asyncio.Event()
        self._runs = 0

    # ------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        if self._task is not None:
            return
        self._stopping.clear()
        self._task = asyncio.create_task(self._loop(), name="mediafetch-cleanup")
        logger.info(
            "cleanup task started",
            extra={"operation": "cleanup", "interval": self.interval},
        )

    async def stop(self) -> None:
        self._stopping.set()
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):  # noqa: B014 - shutdown best effort
            pass

    async def _loop(self) -> None:
        # Give the application a moment to finish starting up.
        try:
            await asyncio.wait_for(self._stopping.wait(), timeout=5)
            return
        except TimeoutError:
            pass

        while not self._stopping.is_set():
            try:
                await asyncio.to_thread(self.run_once)
            except Exception as exc:  # pragma: no cover - never kill the loop
                logger.exception("cleanup run failed", exc_info=exc)
            try:
                await asyncio.wait_for(self._stopping.wait(), timeout=self.interval)
                return
            except TimeoutError:
                continue

    # ----------------------------------------------------------------- work
    def run_once(self, *, now: datetime | None = None) -> int:
        """Expire jobs and delete their files. Returns the number handled."""
        moment = now or datetime.now(tz=UTC)
        handled = 0

        # ``all_jobs`` includes playlist tracks, whose files must expire too.
        for job in self.jobs.all_jobs():
            if job.status.is_terminal and job.expires_at is not None:
                if moment >= job.expires_at:
                    self.jobs.expire(job)
                    handled += 1
                    logger.info(
                        "expired job cleaned up",
                        extra={
                            "operation": "cleanup",
                            "job_id": job.id,
                            "status": job.status.value,
                        },
                    )
            elif job.status.is_terminal and job.status is not JobStatus.EXPIRED:
                # Terminal jobs always get a deadline eventually.
                self.jobs.expire(job)
                handled += 1

        for playlist in self.jobs.list_playlists():
            if not playlist.status.is_terminal:
                continue
            if playlist.expires_at is None or moment >= playlist.expires_at:
                self.jobs.expire_playlist(playlist)
                handled += 1

        # Torrent jobs keep their (possibly large) directory until it expires.
        for torrent in self.jobs.list_torrents():
            if not torrent.status.is_terminal:
                continue
            if torrent.expires_at is None or moment >= torrent.expires_at:
                self.jobs.expire_torrent(torrent)
                handled += 1

        removed_history = self.jobs.purge_finished(now=moment)
        if removed_history:
            logger.info(
                "history pruned",
                extra={"operation": "cleanup", "count": removed_history},
            )

        handled += self.sweep_orphans()
        self._runs += 1
        return handled

    def sweep_orphans(self, *, now: float | None = None) -> int:
        """Delete working directories that no live job owns."""
        download_dir = Path(self.settings.download_dir)
        if not download_dir.exists():
            return 0

        moment = now or time.time()
        # Playlist tracks and torrents own their own working directories: they
        # must count as live, or a long playlist/torrent download would have its
        # files swept away.
        active_ids = {job.id for job in self.jobs.all_jobs()}
        active_ids.update(job.id for job in self.jobs.all_torrents())
        removed = 0

        try:
            children = list(download_dir.iterdir())
        except OSError as exc:  # pragma: no cover
            logger.warning("could not scan download directory", extra={"error_type": type(exc).__name__})
            return 0

        for child in children:
            if child.name.startswith("."):
                continue
            if child.name in active_ids:
                continue
            try:
                age = moment - child.stat().st_mtime
            except OSError:
                continue
            if age < ORPHAN_GRACE_SECONDS:
                continue

            try:
                if child.is_dir():
                    shutil.rmtree(child, ignore_errors=True)
                else:
                    child.unlink(missing_ok=True)
                removed += 1
            except OSError as exc:  # pragma: no cover - locked files
                logger.debug("could not remove orphan %s: %s", child, exc)

        if removed:
            logger.info(
                "orphan files removed",
                extra={"operation": "cleanup", "count": removed},
            )
        return removed

    # ------------------------------------------------------------- reporting
    @property
    def runs(self) -> int:
        return self._runs

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

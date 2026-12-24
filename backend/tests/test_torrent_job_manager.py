"""Phase 3 tests: torrent orchestration inside :class:`DownloadJobManager`.

No real torrent peers and no ``libtorrent`` session are used. A fake engine is
injected through ``DownloadJobManager(torrent_engine=...)`` so the manager's own
logic - separate concurrency, metadata polling, explicit file selection,
progress tracking, cancellation, pause/resume, seeding policy, history, stats
and cleanup - is what gets exercised.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from app.config import Settings
from app.models.job import DownloadType, JobStatus, TorrentFile, TorrentJob
from app.models.schemas import DownloadRequest
from app.services.cleanup import CleanupService
from app.services.job_manager import DownloadJobManager
from app.services.torrent_engine import (
    TorrentFileInfo,
    TorrentMetadata,
    TorrentProgress,
)
from app.utils.errors import ErrorCode, MediaFetchError

MAGNET_HASH = "a" * 40
PUBLIC_URL = "https://93.184.216.34/video.mp4"


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def magnet(name: str | None = None) -> str:
    uri = f"magnet:?xt=urn:btih:{MAGNET_HASH}"
    if name:
        uri += f"&dn={name}"
    return uri


def make_settings(tmp_path: Path, **overrides) -> Settings:
    values: dict = {
        "download_dir": tmp_path / "downloads",
        "max_concurrent_downloads": 2,
        "temp_file_ttl": 3600,
        "torrent_enabled": True,
        "torrent_seeding_enabled": False,
        "torrent_metadata_timeout": 5,
        "torrent_max_torrent_file_size": 2 * 1024 * 1024,
        "torrent_max_selected_size": 20 * 1024**3,
        "torrent_max_selected_files": 200,
        "torrent_max_concurrent": 1,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def make_job(*, url: str | None = None, indexes=(0,), title: str = "Untitled torrent") -> TorrentJob:
    return TorrentJob(url=url or magnet(), file_indexes=tuple(indexes), title=title)


def make_request(**overrides) -> DownloadRequest:
    payload = {
        "url": PUBLIC_URL,
        "format_id": "137",
        "media_type": "video",
        "output_format": "mp4",
    }
    payload.update(overrides)
    return DownloadRequest(**payload)


async def wait_for(predicate, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.002)
    return False


# --------------------------------------------------------------------------- #
# Fake engine boundary
# --------------------------------------------------------------------------- #
class FakeHandle:
    """The manager only relies on a handful of handle attributes."""

    def __init__(self, *, info_hash: str, destination: Path) -> None:
        self.raw = None
        self.info_hash = info_hash
        self.destination = destination
        self.metadata: TorrentMetadata | None = None
        self.selected: tuple[int, ...] = ()
        self.paused = False


class FakeTorrentEngine:
    """Duck-typed stand-in for :class:`~app.services.torrent_engine.TorrentEngine`."""

    def __init__(
        self,
        *,
        settings: Settings,
        metadata_files: list[tuple[str, int]] | None = None,
        metadata_delay: int = 0,
        finish_after: int = 1,
        seeding_enabled: bool = False,
        poll_interval: float = 0.001,
        available: bool = True,
    ) -> None:
        self.settings = settings
        self.poll_interval = poll_interval
        self.metadata_files = metadata_files or [("video.mkv", 1000)]
        self.metadata_delay = metadata_delay
        self.finish_after = finish_after
        self._seeding_enabled = seeding_enabled
        self._available = available

        self.added: list[FakeHandle] = []
        self.paused: list[FakeHandle] = []
        self.resumed: list[FakeHandle] = []
        self.removed: list[FakeHandle] = []
        self.stopped: list[FakeHandle] = []
        self.enforce_calls = 0
        self.closed = False
        self.metadata_error: Exception | None = None
        self.start_error: Exception | None = None
        self._progress_calls: dict[str, int] = {}

    # capability -----------------------------------------------------------
    @property
    def available(self) -> bool:
        return self._available

    @property
    def enabled(self) -> bool:
        return True

    @property
    def seeding_enabled(self) -> bool:
        return self._seeding_enabled

    # surface used by the manager -----------------------------------------
    def _build_metadata(self, info_hash: str) -> TorrentMetadata:
        files = tuple(
            TorrentFileInfo(index=index, path=path, original_path=path, size=size)
            for index, (path, size) in enumerate(self.metadata_files)
        )
        return TorrentMetadata(
            info_hash=info_hash,
            name="Fake Torrent",
            total_size=sum(entry.size for entry in files),
            files=files,
        )

    def add_magnet(self, magnet, *, destination: Path) -> FakeHandle:
        path = Path(destination)
        path.mkdir(parents=True, exist_ok=True)
        handle = FakeHandle(info_hash=magnet.info_hash, destination=path)
        self.added.append(handle)
        return handle

    async def resolve_metadata(self, handle: FakeHandle, *, timeout=None) -> TorrentMetadata:
        if self.metadata_error is not None:
            raise self.metadata_error
        for _ in range(self.metadata_delay):
            await asyncio.sleep(self.poll_interval)
        handle.metadata = self._build_metadata(handle.info_hash)
        return handle.metadata

    def start(self, handle: FakeHandle, indexes) -> TorrentMetadata:
        if self.start_error is not None:
            raise self.start_error
        chosen = sorted({int(index) for index in indexes})
        if not chosen:
            raise MediaFetchError(
                ErrorCode.INVALID_URL,
                "Select at least one file to download.",
                detail="empty torrent file selection",
            )
        metadata = handle.metadata
        for index in chosen:
            if index < 0 or index >= metadata.file_count:
                raise MediaFetchError(
                    ErrorCode.INVALID_URL,
                    f"This torrent has no file number {index}.",
                    detail="out of range",
                )
        if len(chosen) > self.settings.torrent_max_selected_files:
            raise MediaFetchError(ErrorCode.TOO_LARGE, "Too many files.", detail="count")
        selected_size = metadata.size_of(chosen)
        limit = self.settings.torrent_max_selected_size
        if limit and selected_size > limit:
            raise MediaFetchError(ErrorCode.TOO_LARGE, "Selection too large.", detail="size")
        handle.selected = tuple(chosen)
        return metadata

    def progress(self, handle: FakeHandle) -> TorrentProgress:
        calls = self._progress_calls.get(handle.info_hash, 0) + 1
        self._progress_calls[handle.info_hash] = calls
        finished = calls >= self.finish_after
        files = handle.metadata.files if handle.metadata else ()
        total = sum(entry.size for entry in files)
        # Logical per-file bytes, indexed by torrent file index, exactly like
        # libtorrent's torrent_handle.file_progress() (never piece-aligned).
        file_progress = tuple(
            entry.size if finished else entry.size // 2 for entry in files
        )
        done = sum(file_progress)
        return TorrentProgress(
            total_done=done,
            total_wanted=total,
            download_rate=0 if finished else 1024,
            upload_rate=64,
            num_peers=2,
            num_seeds=1,
            progress=100.0 if finished else 50.0,
            is_finished=finished,
            is_paused=handle.paused,
            state="seeding" if finished else "downloading",
            file_progress=file_progress,
        )

    def pause(self, handle: FakeHandle) -> None:
        handle.paused = True
        self.paused.append(handle)

    def resume(self, handle: FakeHandle) -> None:
        handle.paused = False
        self.resumed.append(handle)

    def enforce_seeding_policy(self, handle: FakeHandle) -> bool:
        self.enforce_calls += 1
        if self.seeding_enabled:
            return False
        if self._progress_calls.get(handle.info_hash, 0) >= self.finish_after:
            handle.paused = True
            return True
        return False

    def stop(self, handle: FakeHandle, *, delete_files: bool = False) -> None:
        handle.paused = True
        self.stopped.append(handle)

    def remove(self, handle: FakeHandle, *, delete_files: bool = False) -> None:
        self.removed.append(handle)

    def close(self) -> None:
        self.closed = True


# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture()
def settings(tmp_path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture()
def engine(settings) -> FakeTorrentEngine:
    return FakeTorrentEngine(settings=settings)


@pytest.fixture()
def manager(settings, engine) -> DownloadJobManager:
    cache = Mock()
    cache.get.return_value = None
    return DownloadJobManager(
        settings=settings,
        analyzer=Mock(),
        downloader=Mock(),
        cache=cache,
        torrent_engine=engine,
    )


# --------------------------------------------------------------------------- #
# 1. Torrent job creation
# --------------------------------------------------------------------------- #
def test_create_torrent_job_registers_queued(manager) -> None:
    job = manager.create_torrent_job(make_job(indexes=(0,)))

    assert job.status is JobStatus.QUEUED
    assert job.download_type is DownloadType.TORRENT
    assert job.info_hash == MAGNET_HASH
    assert job.file_indexes == (0,)
    assert manager.get_torrent(job.id) is job
    assert manager.list_torrents() == [job]


def test_create_torrent_job_captures_magnet_display_name(manager) -> None:
    job = manager.create_torrent_job(make_job(url=magnet("PublicDomainFilm")))
    assert job.title == "PublicDomainFilm"


def test_create_torrent_job_rejects_empty_selection(manager) -> None:
    """An empty selection must never be read as 'download everything'."""
    with pytest.raises(MediaFetchError) as excinfo:
        manager.create_torrent_job(make_job(indexes=()))
    assert excinfo.value.code is ErrorCode.INVALID_URL


def test_create_torrent_job_rejects_non_magnet(manager) -> None:
    with pytest.raises(MediaFetchError) as excinfo:
        manager.create_torrent_job(make_job(url="https://example.com/video.mp4"))
    assert excinfo.value.code is ErrorCode.INVALID_URL


def test_create_torrent_job_rejects_too_many_selected(manager) -> None:
    manager.settings.torrent_max_selected_files = 2
    with pytest.raises(MediaFetchError) as excinfo:
        manager.create_torrent_job(make_job(indexes=(0, 1, 2)))
    assert excinfo.value.code is ErrorCode.TOO_LARGE


# --------------------------------------------------------------------------- #
# 2/3. Metadata resolution and explicit selection
# --------------------------------------------------------------------------- #
async def test_metadata_resolution_populates_job(manager, engine) -> None:
    engine.metadata_files = [("video.mkv", 1000), ("extras/notes.txt", 500)]
    job = manager.create_torrent_job(make_job(indexes=(0,)))

    manager.submit_torrent(job)
    assert await wait_for(lambda: job.status.is_terminal)

    assert job.status is JobStatus.COMPLETED
    # Only the selected file contributes to MediaFetch's logical accounting.
    assert job.total_size == 1000
    assert job.downloaded_bytes == 1000
    assert [entry.path for entry in job.files] == ["video.mkv", "extras/notes.txt"]
    assert [entry.selected for entry in job.files] == [True, False]


async def test_explicit_file_selection_is_honoured(manager, engine) -> None:
    engine.metadata_files = [("a.bin", 10), ("b.bin", 20)]
    job = manager.create_torrent_job(make_job(indexes=(1,)))

    manager.submit_torrent(job)
    assert await wait_for(lambda: job.status.is_terminal)

    assert engine.added[0].selected == (1,)
    assert [entry.index for entry in job.selected_files] == [1]
    assert engine.added[0].selected != (0, 1)


async def test_metadata_failure_marks_job_failed(manager, engine) -> None:
    engine.metadata_error = MediaFetchError(
        ErrorCode.MEDIA_UNAVAILABLE, "Timed out waiting for torrent metadata from peers."
    )
    job = manager.create_torrent_job(make_job(indexes=(0,)))

    manager.submit_torrent(job)
    assert await wait_for(lambda: job.status.is_terminal)

    assert job.status is JobStatus.FAILED
    assert job.error_code == ErrorCode.MEDIA_UNAVAILABLE.value


# --------------------------------------------------------------------------- #
# 4. Progress tracking
# --------------------------------------------------------------------------- #
async def test_progress_updates_peers_seeds_and_rates(manager, engine) -> None:
    engine.metadata_files = [("a.bin", 1000)]
    engine.finish_after = 1
    job = manager.create_torrent_job(make_job(indexes=(0,)))

    manager.submit_torrent(job)
    assert await wait_for(lambda: job.status.is_terminal)

    assert job.progress == 100.0
    assert job.downloaded_bytes == 1000
    assert job.total_size == 1000
    assert job.peers == 2
    assert job.seeds == 1
    assert job.upload_rate == 64
    assert job.file_progress == (1000,)
    assert job.completed_at is not None
    assert job.expires_at is not None


def test_apply_progress_derives_logical_selected_accounting(manager) -> None:
    job = TorrentJob(url=magnet(), file_indexes=(0,))
    job.files = [TorrentFile(index=0, path="a.bin", size=1000, selected=True)]
    manager._apply_torrent_progress(
        job,
        TorrentProgress(
            total_done=2000,  # piece-aligned, deliberately ignored
            total_wanted=2000,  # piece-aligned, deliberately ignored
            download_rate=100,
            upload_rate=10,
            num_peers=4,
            num_seeds=2,
            progress=50.0,
            is_finished=False,
            is_paused=False,
            state="downloading",
            file_progress=(500,),
        ),
    )

    assert job.total_size == 1000  # the selected file's logical size
    assert job.downloaded_bytes == 500  # logical progress, not total_done
    assert job.files[0].downloaded == 500
    assert job.speed == 100
    assert job.eta == 5
    assert job.peers == 4
    assert job.seeds == 2
    assert job.progress == 50.0


# --------------------------------------------------------------------------- #
# 4b. Logical (selected-file) accounting - regression for Phase 6D
# --------------------------------------------------------------------------- #
# The exact shape libtorrent 2.1.1 produces for the Sintel torrent, whose piece
# length is 131072 bytes. Selecting only Sintel.en.srt (index 1, 1514 bytes)
# downloads the whole first piece, so total_done == total_wanted == 131072,
# while file_progress reports each file's logical bytes (capped at its size).
SINTEL_FILES: tuple[tuple[int, str, int], ...] = (
    (0, "Sintel/Sintel.de.srt", 1652),
    (1, "Sintel/Sintel.en.srt", 1514),
    (2, "Sintel/Sintel.es.srt", 1554),
    (3, "Sintel/Sintel.fr.srt", 1618),
    (4, "Sintel/Sintel.it.srt", 1546),
    (5, "Sintel/Sintel.mp4", 129241752),
    (6, "Sintel/Sintel.nl.srt", 1537),
    (7, "Sintel/Sintel.pl.srt", 1536),
    (8, "Sintel/Sintel.pt.srt", 1551),
    (9, "Sintel/Sintel.ru.srt", 2016),
    (10, "Sintel/poster.jpg", 46115),
)
SINTEL_PIECE_FILE_PROGRESS = (1652, 1514, 1554, 1618, 1546, 123188, 0, 0, 0, 0, 0)


def sintel_job(selected: tuple[int, ...]) -> TorrentJob:
    chosen = set(selected)
    job = TorrentJob(url=magnet(), file_indexes=tuple(selected))
    job.files = [
        TorrentFile(index=index, path=path, size=size, selected=index in chosen)
        for index, path, size in SINTEL_FILES
    ]
    return job


def sintel_progress(*, file_progress, finished: bool = True) -> TorrentProgress:
    return TorrentProgress(
        total_done=131072,
        total_wanted=131072,
        download_rate=0,
        upload_rate=0,
        num_peers=2,
        num_seeds=1,
        progress=100.0 if finished else 0.0,
        is_finished=finished,
        is_paused=False,
        state="finished" if finished else "downloading",
        file_progress=tuple(file_progress),
    )


def test_small_file_inside_a_large_piece_reports_logical_size(manager) -> None:
    """A: piece-aligned totals must not leak into selected-file accounting."""
    job = sintel_job(selected=(1,))
    manager._apply_torrent_progress(
        job, sintel_progress(file_progress=SINTEL_PIECE_FILE_PROGRESS)
    )

    assert job.total_size == 1514
    assert job.downloaded_bytes == 1514
    assert job.files[1].downloaded == 1514
    assert job.progress == 100.0


def test_partial_file_progress_stays_below_the_file_size(manager) -> None:
    """B: an incomplete file reports partial logical progress."""
    job = sintel_job(selected=(1,))
    partial = (0, 757, 0, 0, 0, 0, 0, 0, 0, 0, 0)
    manager._apply_torrent_progress(
        job, sintel_progress(file_progress=partial, finished=False)
    )

    assert job.total_size == 1514
    assert job.downloaded_bytes == 757
    assert job.files[1].downloaded == 757
    assert 0 < job.progress < 100
    assert job.downloaded_bytes <= job.total_size


def test_multiple_selected_files_sum_their_logical_progress(manager) -> None:
    """C: totals are the sum over the selected files."""
    job = sintel_job(selected=(1, 9))  # 1514 + 2016
    progress = list(SINTEL_PIECE_FILE_PROGRESS)
    progress[1] = 1514
    progress[9] = 1000
    manager._apply_torrent_progress(job, sintel_progress(file_progress=progress))

    assert job.total_size == 1514 + 2016
    assert job.downloaded_bytes == 1514 + 1000


def test_unselected_files_do_not_contribute_to_totals(manager) -> None:
    """D: the 129 MB unselected file sharing piece 0 is never counted."""
    job = sintel_job(selected=(1,))
    manager._apply_torrent_progress(
        job, sintel_progress(file_progress=SINTEL_PIECE_FILE_PROGRESS)
    )

    assert job.files[5].downloaded == 123188  # reported for that file ...
    assert job.total_size == 1514  # ... but never counted
    assert job.downloaded_bytes == 1514


def test_zero_byte_selected_file_behaves(manager) -> None:
    """E: a zero-byte selection has nothing to transfer."""
    job = TorrentJob(url=magnet(), file_indexes=(0,))
    job.files = [TorrentFile(index=0, path="empty.txt", size=0, selected=True)]
    manager._apply_torrent_progress(job, sintel_progress(file_progress=(0,)))

    assert job.total_size == 0
    assert job.downloaded_bytes == 0
    assert job.files[0].downloaded == 0
    assert job.progress == 100.0


def test_completed_selected_file_reports_its_full_size(manager) -> None:
    """F: a completed file reports exactly its logical size."""
    job = sintel_job(selected=(10,))  # poster.jpg, 46115 bytes
    progress = [0] * len(SINTEL_FILES)
    progress[10] = 46115
    manager._apply_torrent_progress(job, sintel_progress(file_progress=progress))

    assert job.files[10].downloaded == job.files[10].size == 46115
    assert job.total_size == job.downloaded_bytes == 46115


def test_totals_never_exceed_the_selected_size(manager) -> None:
    """G: over-reported per-file bytes are clamped to the logical size."""
    job = TorrentJob(url=magnet(), file_indexes=(0,))
    job.files = [TorrentFile(index=0, path="a.bin", size=1000, selected=True)]
    manager._apply_torrent_progress(
        job, sintel_progress(file_progress=(99999,))
    )

    assert job.files[0].downloaded == 1000
    assert job.downloaded_bytes == 1000
    assert job.downloaded_bytes <= job.total_size
    assert job.progress == 100.0


async def test_torrent_status_payload(manager, engine) -> None:
    job = manager.create_torrent_job(make_job(indexes=(0,)))
    manager.submit_torrent(job)
    assert await wait_for(lambda: job.status.is_terminal)

    payload = manager.torrent_status(job.id)
    assert payload.download_type == "torrent"
    assert payload.download_id == job.id
    assert payload.status == "completed"
    assert payload.selected_count == 1
    assert payload.file_count == 1
    assert payload.downloadable is True


# --------------------------------------------------------------------------- #
# 5. Completion, failure, cancellation
# --------------------------------------------------------------------------- #
async def test_completion_keeps_files_and_detaches_handle(manager, engine) -> None:
    job = manager.create_torrent_job(make_job(indexes=(0,)))
    manager.submit_torrent(job)
    assert await wait_for(lambda: job.status.is_terminal)

    assert job.status is JobStatus.COMPLETED
    assert job.is_downloadable is True
    assert engine.added[0] in engine.removed
    assert engine.added[0] not in engine.stopped


async def test_start_failure_marks_failed_and_removes_files(manager, engine) -> None:
    engine.start_error = MediaFetchError(ErrorCode.FORMAT_UNAVAILABLE, "no file")
    job = manager.create_torrent_job(make_job(indexes=(0,)))

    manager.submit_torrent(job)
    assert await wait_for(lambda: job.status.is_terminal)

    assert job.status is JobStatus.FAILED
    assert job.error_code == ErrorCode.FORMAT_UNAVAILABLE.value
    assert job.destination is None
    assert engine.stopped and engine.stopped[0].paused is True


async def test_cancellation_during_metadata_resolution(manager, engine) -> None:
    engine.metadata_delay = 100000
    job = manager.create_torrent_job(make_job(indexes=(0,)))
    manager.submit_torrent(job)

    # Wait until the handle exists: metadata is now pending.
    assert await wait_for(lambda: job.id in manager._torrent_handles)
    manager.cancel_torrent(job.id)

    assert await wait_for(lambda: job.status is JobStatus.CANCELLED)
    assert await wait_for(lambda: bool(engine.stopped))
    assert engine.stopped[0] is engine.added[0]
    assert job.destination is None


async def test_cancellation_during_download(manager, engine) -> None:
    engine.finish_after = 100000
    job = manager.create_torrent_job(make_job(indexes=(0,)))
    manager.submit_torrent(job)

    assert await wait_for(lambda: job.status is JobStatus.DOWNLOADING)
    manager.cancel_torrent(job.id)

    assert await wait_for(lambda: job.status is JobStatus.CANCELLED)
    assert await wait_for(lambda: bool(engine.stopped))


def test_cancel_unknown_torrent_raises(manager) -> None:
    with pytest.raises(MediaFetchError) as excinfo:
        manager.cancel_torrent("missing")
    assert excinfo.value.code is ErrorCode.JOB_NOT_FOUND


# --------------------------------------------------------------------------- #
# 6. Pause / resume
# --------------------------------------------------------------------------- #
async def test_pause_and_resume(manager, engine) -> None:
    engine.finish_after = 100000
    job = manager.create_torrent_job(make_job(indexes=(0,)))
    manager.submit_torrent(job)
    assert await wait_for(lambda: job.status is JobStatus.DOWNLOADING)

    manager.pause_torrent(job.id)
    assert job.is_paused is True
    assert engine.added[0] in engine.paused

    manager.resume_torrent(job.id)
    assert job.is_paused is False
    assert engine.added[0] in engine.resumed

    manager.cancel_torrent(job.id)
    assert await wait_for(lambda: job.status is JobStatus.CANCELLED)


# --------------------------------------------------------------------------- #
# 7. Seeding policy
# --------------------------------------------------------------------------- #
async def test_seeding_disabled_pauses_finished_handle(manager, engine) -> None:
    assert manager.settings.torrent_seeding_enabled is False
    job = manager.create_torrent_job(make_job(indexes=(0,)))
    manager.submit_torrent(job)
    assert await wait_for(lambda: job.status.is_terminal)

    assert job.status is JobStatus.COMPLETED
    assert engine.enforce_calls >= 1
    assert engine.added[0].paused is True


async def test_seeding_enabled_leaves_handle_alone(manager, engine) -> None:
    manager.settings.torrent_seeding_enabled = True
    engine._seeding_enabled = True
    job = manager.create_torrent_job(make_job(indexes=(0,)))
    manager.submit_torrent(job)
    assert await wait_for(lambda: job.status.is_terminal)

    assert engine.enforce_calls == 0
    assert engine.added[0].paused is False


# --------------------------------------------------------------------------- #
# 8. Selection limits
# --------------------------------------------------------------------------- #
async def test_selected_size_limit_marks_job_failed(manager, engine) -> None:
    manager.settings.torrent_max_selected_size = 100
    engine.metadata_files = [("big.bin", 1000)]
    job = manager.create_torrent_job(make_job(indexes=(0,)))

    manager.submit_torrent(job)
    assert await wait_for(lambda: job.status.is_terminal)

    assert job.status is JobStatus.FAILED
    assert job.error_code == ErrorCode.TOO_LARGE.value


async def test_multiple_torrent_jobs_complete(manager, engine) -> None:
    jobs = [manager.create_torrent_job(make_job(indexes=(0,))) for _ in range(3)]
    for job in jobs:
        manager.submit_torrent(job)

    assert await wait_for(lambda: all(job.status.is_terminal for job in jobs))
    assert all(job.status is JobStatus.COMPLETED for job in jobs)
    assert len(engine.added) == 3


# --------------------------------------------------------------------------- #
# 9. History, stats and cleanup
# --------------------------------------------------------------------------- #
async def test_history_includes_torrent(manager, engine) -> None:
    job = manager.create_torrent_job(make_job(indexes=(0,)))
    manager.submit_torrent(job)
    assert await wait_for(lambda: job.status.is_terminal)

    history = manager.history()
    entry = next(item for item in history.items if item.download_id == job.id)
    assert entry.media_type == "torrent"
    assert entry.status == "completed"
    assert entry.downloadable is True


def test_stats_include_torrents_without_corrupting_media(
    manager, offline_url_validation
) -> None:
    manager.create_job(make_request())
    manager.create_job(make_request())
    torrent = manager.create_torrent_job(make_job(indexes=(0,)))

    stats = manager.stats()
    assert stats.total == 3
    assert stats.queued == 3
    assert stats.active == 0

    # Removing the torrent leaves the media counts untouched.
    manager.remove_torrent(torrent.id)
    media_only = manager.stats()
    assert media_only.total == 2
    assert media_only.queued == 2


async def test_cleanup_expires_completed_torrent(manager, engine, settings) -> None:
    job = manager.create_torrent_job(make_job(indexes=(0,)))
    manager.submit_torrent(job)
    assert await wait_for(lambda: job.status.is_terminal)

    destination = job.destination
    assert destination is not None and destination.exists()

    job.expires_at = datetime.now(tz=UTC) - timedelta(seconds=1)
    service = CleanupService(settings=settings, jobs=manager, interval_seconds=30)
    service.run_once()

    assert job.status is JobStatus.EXPIRED
    assert not destination.exists()
    assert job.destination is None


async def test_remove_torrent_forgets_and_deletes(manager, engine) -> None:
    job = manager.create_torrent_job(make_job(indexes=(0,)))
    manager.submit_torrent(job)
    assert await wait_for(lambda: job.status.is_terminal)

    destination = job.destination
    manager.remove_torrent(job.id)

    with pytest.raises(MediaFetchError):
        manager.get_torrent(job.id)
    assert destination is not None and not destination.exists()


def test_orphan_sweep_keeps_live_torrent_directory(manager, settings) -> None:
    """A running torrent's directory must not be swept as an orphan."""
    job = manager.create_torrent_job(make_job(indexes=(0,)))
    directory = settings.download_dir / job.id
    directory.mkdir(parents=True, exist_ok=True)

    service = CleanupService(settings=settings, jobs=manager, interval_seconds=30)
    # Pretend the directory is old enough to look abandoned.
    old = time.time() - 10_000
    import os

    os.utime(directory, (old, old))

    service.sweep_orphans()
    assert directory.exists()


# --------------------------------------------------------------------------- #
# 10. Concurrency separation
# --------------------------------------------------------------------------- #
async def test_torrents_use_their_own_concurrency_budget(
    manager, settings, monkeypatch, offline_url_validation
) -> None:
    settings.torrent_max_concurrent = 1
    settings.max_concurrent_downloads = 2

    torrent_state = {"current": 0, "peak": 0}
    media_state = {"current": 0, "peak": 0}

    async def fake_torrent_worker(job) -> None:
        torrent_state["current"] += 1
        torrent_state["peak"] = max(torrent_state["peak"], torrent_state["current"])
        await asyncio.sleep(0.1)
        job.status = JobStatus.COMPLETED
        torrent_state["current"] -= 1

    def fake_execute(job) -> None:
        media_state["current"] += 1
        media_state["peak"] = max(media_state["peak"], media_state["current"])
        time.sleep(0.1)
        job.status = JobStatus.COMPLETED
        media_state["current"] -= 1

    monkeypatch.setattr(manager, "_torrent_worker", fake_torrent_worker)
    monkeypatch.setattr(manager, "_execute", fake_execute)

    torrents = [manager.create_torrent_job(make_job(indexes=(0,))) for _ in range(3)]
    for job in torrents:
        manager.submit_torrent(job)

    media = [manager.create_job(make_request()) for _ in range(5)]
    for job in media:
        manager.submit(job)

    everything = torrents + media
    assert await wait_for(
        lambda: all(job.status.is_terminal for job in everything), timeout=15
    )

    assert all(job.status is JobStatus.COMPLETED for job in everything)
    assert torrent_state["peak"] <= settings.torrent_max_concurrent
    assert media_state["peak"] <= settings.max_concurrent_downloads


async def test_media_jobs_use_max_concurrent_downloads(
    manager, settings, monkeypatch, offline_url_validation
) -> None:
    settings.max_concurrent_downloads = 2
    state = {"current": 0, "peak": 0}

    def fake_execute(job) -> None:
        state["current"] += 1
        state["peak"] = max(state["peak"], state["current"])
        time.sleep(0.1)
        job.status = JobStatus.COMPLETED
        state["current"] -= 1

    monkeypatch.setattr(manager, "_execute", fake_execute)

    jobs = [manager.create_job(make_request()) for _ in range(5)]
    for job in jobs:
        manager.submit(job)

    assert await wait_for(lambda: all(job.status.is_terminal for job in jobs), timeout=15)

    assert all(job.status is JobStatus.COMPLETED for job in jobs)
    assert state["peak"] <= settings.max_concurrent_downloads
    # Media work never touched the torrent budget.
    assert manager._torrent_semaphore is None

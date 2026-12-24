"""Download job manager tests: creation, status, cancellation, concurrency."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime, timedelta

import pytest

from app.models.job import JobStatus
from app.models.schemas import DownloadRequest
from app.utils.errors import ErrorCode, MediaFetchError

PUBLIC_URL = "https://93.184.216.34/video.mp4"


def make_request(**overrides) -> DownloadRequest:
    payload = {
        "url": PUBLIC_URL,
        "format_id": "137",
        "media_type": "video",
        "output_format": "mp4",
    }
    payload.update(overrides)
    return DownloadRequest(**payload)


# --------------------------------------------------------------------------- #
# creation
# --------------------------------------------------------------------------- #
def test_create_job_starts_queued(job_manager, offline_url_validation) -> None:
    job = job_manager.create_job(make_request())

    assert job.status is JobStatus.QUEUED
    assert job.progress == 0.0
    assert job.downloaded_bytes == 0
    assert job.error is None
    assert job.id
    assert job_manager.get(job.id) is job


def test_job_ids_are_unique(job_manager, offline_url_validation) -> None:
    first = job_manager.create_job(make_request())
    second = job_manager.create_job(make_request())
    assert first.id != second.id


def test_create_job_rejects_private_target(job_manager) -> None:
    with pytest.raises(MediaFetchError) as excinfo:
        job_manager.create_job(make_request(url="http://127.0.0.1/video.mp4"))
    assert excinfo.value.code is ErrorCode.BLOCKED_TARGET


def test_create_job_rejects_unsupported_scheme(job_manager) -> None:
    with pytest.raises(MediaFetchError) as excinfo:
        job_manager.create_job(make_request(url="file:///etc/passwd"))
    assert excinfo.value.code is ErrorCode.INVALID_URL


def test_create_job_uses_cached_metadata(job_manager, offline_url_validation, sample_media_info) -> None:
    job_manager.cache.put(PUBLIC_URL, sample_media_info)
    job = job_manager.create_job(make_request())

    assert job.title == "Example Video"
    assert job.source == "YouTube"
    assert job.duration == 312


def test_quality_label_is_sanitised(job_manager, offline_url_validation) -> None:
    job = job_manager.create_job(make_request(quality_label="../../evil"))
    assert job.quality_label == "evil"


# --------------------------------------------------------------------------- #
# lookup
# --------------------------------------------------------------------------- #
def test_unknown_job_raises(job_manager) -> None:
    with pytest.raises(MediaFetchError) as excinfo:
        job_manager.get("does-not-exist")
    assert excinfo.value.code is ErrorCode.JOB_NOT_FOUND


def test_unknown_job_maps_to_404(job_manager) -> None:
    with pytest.raises(MediaFetchError) as excinfo:
        job_manager.get("nope")
    assert excinfo.value.status_code == 404


# --------------------------------------------------------------------------- #
# status payload
# --------------------------------------------------------------------------- #
def test_status_payload_shape(job_manager, offline_url_validation) -> None:
    job = job_manager.create_job(make_request())
    payload = job.to_public()

    for field in (
        "download_id",
        "status",
        "progress",
        "speed",
        "eta",
        "downloaded_bytes",
        "total_bytes",
        "filename",
        "title",
        "created_at",
        "completed_at",
        "expires_at",
        "error",
    ):
        assert hasattr(payload, field)


def test_progress_reports_real_numbers(job_manager, offline_url_validation) -> None:
    job = job_manager.create_job(make_request())
    job.update_progress(downloaded=50_000_000, total=80_000_000, speed=5_033_164, eta=6)

    payload = job.to_public()
    assert payload.progress == pytest.approx(62.5, abs=0.1)
    assert payload.downloaded_bytes == 50_000_000
    assert payload.total_bytes == 80_000_000
    assert payload.speed == "4.8 MB/s"
    assert payload.speed_bytes == 5_033_164
    assert payload.eta == 6


def test_progress_is_clamped_and_completed_sets_100(job_manager, offline_url_validation) -> None:
    job = job_manager.create_job(make_request())
    job.update_progress(downloaded=100, total=100)
    assert job.to_public().progress <= 99.9

    job.mark_completed(ttl_seconds=60, filename="video.mp4")
    assert job.to_public().progress == 100.0
    assert job.to_public().status == "completed"


def test_unknown_total_does_not_invent_progress(job_manager, offline_url_validation) -> None:
    job = job_manager.create_job(make_request())
    job.update_progress(downloaded=1_000_000, total=None, speed=1000, eta=None)

    payload = job.to_public()
    assert payload.progress == 0.0
    assert payload.downloaded_bytes == 1_000_000
    assert payload.total_bytes is None


def test_failed_job_records_error(job_manager, offline_url_validation) -> None:
    job = job_manager.create_job(make_request())
    job.mark_failed(error="The media is unavailable.", error_code="MEDIA_UNAVAILABLE", ttl_seconds=60)

    payload = job.to_public()
    assert payload.status == "failed"
    assert payload.error == "The media is unavailable."
    assert payload.error_code == "MEDIA_UNAVAILABLE"
    assert payload.expires_at is not None


# --------------------------------------------------------------------------- #
# cancellation
# --------------------------------------------------------------------------- #
def test_cancel_marks_job_cancelled(job_manager, offline_url_validation) -> None:
    job = job_manager.create_job(make_request())
    cancelled = job_manager.cancel(job.id)

    assert cancelled.status is JobStatus.CANCELLED
    assert cancelled.is_cancelled is True
    assert cancelled.to_public().status == "cancelled"


def test_cancel_is_idempotent(job_manager, offline_url_validation) -> None:
    job = job_manager.create_job(make_request())
    job_manager.cancel(job.id)
    again = job_manager.cancel(job.id)
    assert again.status is JobStatus.CANCELLED


def test_cancel_finished_job_raises(job_manager, offline_url_validation) -> None:
    job = job_manager.create_job(make_request())
    job.mark_completed(ttl_seconds=60, filename="video.mp4")

    with pytest.raises(MediaFetchError) as excinfo:
        job_manager.cancel(job.id)
    assert excinfo.value.code is ErrorCode.CANCELLED


def test_cancelled_job_does_not_restart(job_manager, offline_url_validation) -> None:
    job = job_manager.create_job(make_request())
    job_manager.cancel(job.id)
    job.mark_started()  # must not resurrect the job
    assert job.status is JobStatus.CANCELLED


# --------------------------------------------------------------------------- #
# history
# --------------------------------------------------------------------------- #
def test_history_lists_jobs_newest_first(job_manager, offline_url_validation) -> None:
    first = job_manager.create_job(make_request())
    second = job_manager.create_job(make_request())

    history = job_manager.history()
    assert history.total == 2
    assert [item.download_id for item in history.items] == [second.id, first.id]


def test_remove_forgets_job(job_manager, offline_url_validation) -> None:
    job = job_manager.create_job(make_request())
    job_manager.remove(job.id)

    with pytest.raises(MediaFetchError):
        job_manager.get(job.id)
    assert job_manager.history().total == 0


def test_stats_report_load(job_manager, offline_url_validation) -> None:
    job_manager.create_job(make_request())
    job_manager.create_job(make_request())
    stats = job_manager.stats()

    assert stats.total == 2
    assert stats.queued == 2
    assert stats.active == 0


def test_expire_deletes_files(job_manager, offline_url_validation, api_settings) -> None:
    job = job_manager.create_job(make_request())
    work_dir = api_settings.download_dir / job.id
    work_dir.mkdir(parents=True, exist_ok=True)
    produced = work_dir / "video.mp4"
    produced.write_bytes(b"payload")

    job.file_path = produced
    job.temp_dir = work_dir
    job.mark_completed(ttl_seconds=60, filename="video.mp4")

    job_manager.expire(job)

    assert not produced.exists()
    assert job.status is JobStatus.EXPIRED
    assert job.file_path is None


def test_purge_finished_drops_old_entries(job_manager, offline_url_validation) -> None:
    job = job_manager.create_job(make_request())
    job.mark_completed(ttl_seconds=60, filename="video.mp4")
    job.expires_at = datetime.now(tz=UTC) - timedelta(hours=2)
    job.completed_at = datetime.now(tz=UTC) - timedelta(hours=2)

    assert job_manager.purge_finished() >= 1
    assert job_manager.history().total == 0


# --------------------------------------------------------------------------- #
# concurrency
# --------------------------------------------------------------------------- #
async def test_concurrency_limit_queues_extra_jobs(
    job_manager, offline_url_validation, monkeypatch, api_settings
) -> None:
    """At most MAX_CONCURRENT_DOWNLOADS jobs may run at the same time."""
    state = {"current": 0, "peak": 0}

    def fake_execute(job) -> None:
        state["current"] += 1
        state["peak"] = max(state["peak"], state["current"])
        time.sleep(0.12)
        job.status = JobStatus.COMPLETED
        state["current"] -= 1

    monkeypatch.setattr(job_manager, "_execute", fake_execute)

    jobs = [job_manager.create_job(make_request()) for _ in range(5)]
    for job in jobs:
        job_manager.submit(job)

    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if all(job.status.is_terminal for job in jobs):
            break
        await asyncio.sleep(0.05)

    assert all(job.status is JobStatus.COMPLETED for job in jobs)
    assert state["peak"] <= api_settings.max_concurrent_downloads


async def test_queued_jobs_stay_queued_while_slots_are_busy(
    job_manager, offline_url_validation, monkeypatch
) -> None:
    def slow_execute(job) -> None:
        time.sleep(0.3)
        job.status = JobStatus.COMPLETED

    monkeypatch.setattr(job_manager, "_execute", slow_execute)

    jobs = [job_manager.create_job(make_request()) for _ in range(4)]
    for job in jobs:
        job_manager.submit(job)

    await asyncio.sleep(0.1)
    queued = [job for job in jobs if job.status is JobStatus.QUEUED]
    assert queued, "expected at least one job to remain queued"

    await job_manager.shutdown()

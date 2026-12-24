"""Cleanup service tests: expiry, orphan sweeping and the periodic task."""

from __future__ import annotations

import asyncio
import os
import time
from datetime import UTC, datetime, timedelta

import pytest

from app.models.job import JobStatus
from app.services.cleanup import ORPHAN_GRACE_SECONDS, CleanupService

from tests.test_jobs import make_request


@pytest.fixture()
def cleanup_service(api_settings, job_manager) -> CleanupService:
    return CleanupService(settings=api_settings, jobs=job_manager, interval_seconds=5)


def _completed_job(job_manager, api_settings, *, expired: bool, name: str = "video.mp4"):
    job = job_manager.create_job(make_request())
    work_dir = api_settings.download_dir / job.id
    work_dir.mkdir(parents=True, exist_ok=True)
    produced = work_dir / name
    produced.write_bytes(b"payload")

    job.file_path = produced
    job.temp_dir = work_dir
    job.mark_completed(ttl_seconds=60, filename=name)
    if expired:
        job.expires_at = datetime.now(tz=UTC) - timedelta(seconds=5)
    return job, produced


def test_expired_file_is_deleted(job_manager, api_settings, offline_url_validation, cleanup_service) -> None:
    job, produced = _completed_job(job_manager, api_settings, expired=True)

    handled = cleanup_service.run_once()

    assert handled >= 1
    assert not produced.exists()
    assert not produced.parent.exists()
    assert job.status is JobStatus.EXPIRED


def test_unexpired_file_is_kept(job_manager, api_settings, offline_url_validation, cleanup_service) -> None:
    job, produced = _completed_job(job_manager, api_settings, expired=False)

    cleanup_service.run_once()

    assert produced.exists()
    assert job.status is JobStatus.COMPLETED


def test_failed_job_files_are_removed(job_manager, api_settings, offline_url_validation, cleanup_service) -> None:
    job = job_manager.create_job(make_request())
    work_dir = api_settings.download_dir / job.id
    work_dir.mkdir(parents=True, exist_ok=True)
    partial = work_dir / "partial.part"
    partial.write_bytes(b"x")
    job.temp_dir = work_dir
    job.mark_failed(error="boom", error_code="DOWNLOAD_FAILED", ttl_seconds=60)
    job.expires_at = datetime.now(tz=UTC) - timedelta(seconds=5)

    cleanup_service.run_once()

    assert not partial.exists()
    assert not job_manager.job_directory(job).exists()


def test_orphan_directory_is_swept(job_manager, api_settings, cleanup_service) -> None:
    orphan = api_settings.download_dir / "3f9a2c8d4e5b6a7c"
    orphan.mkdir(parents=True, exist_ok=True)
    (orphan / "leftover.mp4.part").write_bytes(b"junk")

    stale = time.time() - (ORPHAN_GRACE_SECONDS + 120)
    os.utime(orphan, (stale, stale))

    removed = cleanup_service.sweep_orphans()

    assert removed == 1
    assert not orphan.exists()


def test_orphan_file_is_swept(job_manager, api_settings, cleanup_service) -> None:
    stray = api_settings.download_dir / "stray.mp4"
    stray.write_bytes(b"junk")

    stale = time.time() - (ORPHAN_GRACE_SECONDS + 120)
    os.utime(stray, (stale, stale))

    assert cleanup_service.sweep_orphans() == 1
    assert not stray.exists()


def test_live_job_directory_is_preserved(job_manager, api_settings, offline_url_validation, cleanup_service) -> None:
    job = job_manager.create_job(make_request())
    work_dir = api_settings.download_dir / job.id
    work_dir.mkdir(parents=True, exist_ok=True)

    stale = time.time() - (ORPHAN_GRACE_SECONDS + 120)
    os.utime(work_dir, (stale, stale))

    cleanup_service.sweep_orphans()

    assert work_dir.exists()


def test_recent_orphan_is_left_alone(job_manager, api_settings, cleanup_service) -> None:
    fresh = api_settings.download_dir / "just-created"
    fresh.mkdir(parents=True, exist_ok=True)

    assert cleanup_service.sweep_orphans() == 0
    assert fresh.exists()


def test_sweep_tolerates_missing_directory(job_manager, api_settings, monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(api_settings, "download_dir", tmp_path / "nope")
    service = CleanupService(settings=api_settings, jobs=job_manager, interval_seconds=5)
    assert service.sweep_orphans() == 0


async def test_periodic_task_starts_and_stops(api_settings, job_manager) -> None:
    service = CleanupService(settings=api_settings, jobs=job_manager, interval_seconds=30)

    await service.start()
    assert service.running is True

    await service.stop()
    assert service.running is False


async def test_run_once_is_callable_from_the_loop(job_manager, api_settings, offline_url_validation) -> None:
    service = CleanupService(settings=api_settings, jobs=job_manager, interval_seconds=30)
    _completed_job(job_manager, api_settings, expired=True)

    await asyncio.to_thread(service.run_once)
    assert service.runs == 1

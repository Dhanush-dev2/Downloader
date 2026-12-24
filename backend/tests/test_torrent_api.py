"""Phase 4 tests for the torrent HTTP API.

The router is exercised through a real ``TestClient`` with a fake
``TorrentEngine`` injected into an isolated ``DownloadJobManager``. No real
torrent peers, DHT or network access are involved.
"""

from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from app.models.job import JobStatus, TorrentFile
from app.services.job_manager import DownloadJobManager
from app.utils.errors import ErrorCode, MediaFetchError
from tests.test_torrent_job_manager import FakeHandle, FakeTorrentEngine

MAGNET = "magnet:?xt=urn:btih:" + "a" * 40
TORRENT_INFO_HASH = "c" * 40


# --------------------------------------------------------------------------- #
# Fake engine with a .torrent upload path
# --------------------------------------------------------------------------- #
class ApiFakeEngine(FakeTorrentEngine):
    """Adds the ``.torrent`` surface the upload endpoints need."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.enabled_flag = True
        self.torrent_file_error: Exception | None = None
        self.torrent_files: list[bytes] = []

    @property
    def enabled(self) -> bool:
        return self.enabled_flag

    def add_torrent_file(self, data, *, destination: Path) -> FakeHandle:
        if self.torrent_file_error is not None:
            raise self.torrent_file_error
        self.torrent_files.append(bytes(data))
        path = Path(destination)
        path.mkdir(parents=True, exist_ok=True)
        handle = FakeHandle(info_hash=TORRENT_INFO_HASH, destination=path)
        handle.metadata = self._build_metadata(handle.info_hash)
        self.added.append(handle)
        return handle


# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture()
def engine(api_settings) -> ApiFakeEngine:
    return ApiFakeEngine(settings=api_settings)


@pytest.fixture()
def manager(api_settings, engine) -> DownloadJobManager:
    cache = Mock()
    cache.get.return_value = None
    return DownloadJobManager(
        settings=api_settings,
        analyzer=Mock(),
        downloader=Mock(),
        cache=cache,
        torrent_engine=engine,
    )


@pytest.fixture()
def api(client, manager, monkeypatch):
    """A TestClient whose torrent router uses the isolated manager."""
    monkeypatch.setattr("app.api.torrents.get_job_manager", lambda: manager)
    return client


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def wait_status(api, job_id: str, predicate, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    last: dict | None = None
    while time.monotonic() < deadline:
        response = api.get(f"/api/torrent/{job_id}/status")
        if response.status_code == 200:
            last = response.json()
            if predicate(last):
                return last
        time.sleep(0.01)
    raise AssertionError(f"torrent status condition not met; last={last}")


def start_job(api, *, indexes=(0,)) -> str:
    response = api.post(
        "/api/torrent/download", json={"url": MAGNET, "file_indexes": list(indexes)}
    )
    assert response.status_code == 202, response.text
    return response.json()["download_id"]


def completed_job(api, manager, *, content: bytes | None = None, name: str = "video.mkv") -> str:
    job_id = start_job(api)
    wait_status(api, job_id, lambda body: body["status"] == "completed")
    if content is not None:
        job = manager.get_torrent(job_id)
        assert job.destination is not None
        target = job.destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    return job_id


# --------------------------------------------------------------------------- #
# 1. Configuration / disabled behaviour
# --------------------------------------------------------------------------- #
def test_torrents_disabled_returns_clear_error(api, engine) -> None:
    engine.enabled_flag = False

    response = api.post("/api/torrent/metadata", json={"url": MAGNET})

    assert response.status_code == 422
    assert response.json()["error_code"] == ErrorCode.UNSUPPORTED_SOURCE.value


def test_media_endpoints_unaffected_when_torrents_disabled(api, engine) -> None:
    engine.enabled_flag = False

    assert api.get("/api/downloads").status_code == 200
    assert api.get("/api/health").status_code == 200


# --------------------------------------------------------------------------- #
# 2. Metadata
# --------------------------------------------------------------------------- #
def test_metadata_success(api) -> None:
    response = api.post("/api/torrent/metadata", json={"url": MAGNET})

    assert response.status_code == 200
    body = response.json()
    assert body["info_hash"] == "a" * 40
    assert body["name"] == "Fake Torrent"
    assert body["total_size"] == 1000
    assert body["file_count"] == 1
    assert body["files"] == [
        {"index": 0, "path": "video.mkv", "size": 1000, "selectable": True}
    ]


def test_metadata_invalid_magnet_rejected(api) -> None:
    response = api.post("/api/torrent/metadata", json={"url": "https://example.com/x.mp4"})

    assert response.status_code == 400
    assert response.json()["error_code"] == ErrorCode.INVALID_URL.value


def test_metadata_failure_is_reported(api, engine) -> None:
    engine.metadata_error = MediaFetchError(
        ErrorCode.MEDIA_UNAVAILABLE, "Timed out waiting for torrent metadata from peers."
    )

    response = api.post("/api/torrent/metadata", json={"url": MAGNET})

    assert response.status_code == 502
    assert response.json()["error_code"] == ErrorCode.MEDIA_UNAVAILABLE.value


def test_metadata_from_torrent_upload(api, engine) -> None:
    response = api.post(
        "/api/torrent/metadata/file",
        files={"file": ("collection.torrent", b"d4:infod...", "application/x-bittorrent")},
    )

    assert response.status_code == 200, response.text
    assert response.json()["info_hash"] == TORRENT_INFO_HASH
    assert engine.torrent_files == [b"d4:infod..."]


def test_invalid_torrent_upload_rejected(api, engine) -> None:
    engine.torrent_file_error = MediaFetchError(
        ErrorCode.INVALID_URL, "This .torrent file is not valid."
    )

    response = api.post(
        "/api/torrent/metadata/file",
        files={"file": ("bad.torrent", b"not a torrent", "application/x-bittorrent")},
    )

    assert response.status_code == 400
    assert response.json()["error_code"] == ErrorCode.INVALID_URL.value


def test_empty_torrent_upload_rejected(api) -> None:
    response = api.post(
        "/api/torrent/metadata/file",
        files={"file": ("empty.torrent", b"", "application/x-bittorrent")},
    )

    assert response.status_code == 400
    assert response.json()["error_code"] == ErrorCode.INVALID_URL.value


# --------------------------------------------------------------------------- #
# 3. Create download
# --------------------------------------------------------------------------- #
def test_create_torrent_download(api, engine) -> None:
    response = api.post(
        "/api/torrent/download", json={"url": MAGNET, "file_indexes": [0]}
    )

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["success"] is True
    assert body["download_id"]
    assert body["poll_url"] == f"/api/torrent/{body['download_id']}/status"

    wait_status(api, body["download_id"], lambda status: status["status"] == "completed")
    assert engine.added[0].selected == (0,)


def test_create_torrent_rejects_empty_selection(api) -> None:
    response = api.post("/api/torrent/download", json={"url": MAGNET, "file_indexes": []})

    assert response.status_code == 400
    assert response.json()["error_code"] == ErrorCode.INVALID_URL.value


def test_create_torrent_rejects_too_many_selected(api, api_settings) -> None:
    api_settings.torrent_max_selected_files = 1

    response = api.post(
        "/api/torrent/download", json={"url": MAGNET, "file_indexes": [0, 1]}
    )

    assert response.status_code == 413
    assert response.json()["error_code"] == ErrorCode.TOO_LARGE.value


def test_create_torrent_from_upload(api, engine) -> None:
    response = api.post(
        "/api/torrent/download/file",
        files={"file": ("collection.torrent", b"payload", "application/x-bittorrent")},
        data={"file_indexes": "0"},
    )

    assert response.status_code == 202, response.text
    assert response.json()["download_id"]
    assert engine.torrent_files == [b"payload"]


def test_create_torrent_upload_rejects_bad_indexes(api) -> None:
    response = api.post(
        "/api/torrent/download/file",
        files={"file": ("collection.torrent", b"payload", "application/x-bittorrent")},
        data={"file_indexes": "not-a-number"},
    )

    assert response.status_code == 400
    assert response.json()["error_code"] == ErrorCode.INVALID_URL.value


# --------------------------------------------------------------------------- #
# 4. Status
# --------------------------------------------------------------------------- #
def test_status_reports_progress(api, manager) -> None:
    job_id = completed_job(api, manager)
    body = wait_status(api, job_id, lambda status: status["status"] == "completed")

    assert body["progress"] == 100.0
    assert body["downloaded_bytes"] == 1000
    assert body["total_size"] == 1000
    assert body["selected_count"] == 1
    assert body["file_count"] == 1
    assert body["peers"] == 2
    assert body["seeds"] == 1
    assert body["upload_rate"] == 64
    assert body["files"][0]["selected"] is True


def test_status_uses_logical_selected_accounting(api, manager, engine, monkeypatch) -> None:
    """A partial selection must not leak libtorrent's piece-aligned totals."""
    engine.metadata_files = [
        ("Sintel/Sintel.de.srt", 1652),
        ("Sintel/Sintel.en.srt", 1514),
    ]
    real_progress = engine.progress

    def piece_aligned(handle):
        # Real libtorrent reports whole-piece bytes for total_done/total_wanted
        # even when only the 1514-byte file is selected; file_progress stays
        # logical. The API must surface the logical numbers.
        snapshot = real_progress(handle)
        return replace(snapshot, total_done=131072, total_wanted=131072)

    monkeypatch.setattr(engine, "progress", piece_aligned)

    job_id = start_job(api, indexes=(1,))
    body = wait_status(api, job_id, lambda status: status["status"] == "completed")

    assert body["total_size"] == 1514
    assert body["downloaded_bytes"] == 1514
    assert body["files"][1]["downloaded"] == 1514
    assert body["files"][0]["selected"] is False
    # The unselected file is reported for display but never counted in totals.
    assert body["files"][0]["downloaded"] == 1652
    assert body["downloaded_bytes"] <= body["total_size"]


def test_status_unknown_job_returns_404(api) -> None:
    response = api.get("/api/torrent/does-not-exist/status")

    assert response.status_code == 404
    assert response.json()["error_code"] == ErrorCode.JOB_NOT_FOUND.value


# --------------------------------------------------------------------------- #
# 5. Controls: pause / resume / cancel
# --------------------------------------------------------------------------- #
def test_pause_and_resume(api, manager, engine) -> None:
    engine.finish_after = 100000
    job_id = start_job(api)
    wait_status(api, job_id, lambda status: status["status"] == "downloading")

    paused = api.post(f"/api/torrent/{job_id}/pause")
    assert paused.status_code == 200
    assert paused.json()["paused"] is True
    assert manager.get_torrent(job_id).is_paused is True

    resumed = api.post(f"/api/torrent/{job_id}/resume")
    assert resumed.status_code == 200
    assert resumed.json()["paused"] is False
    assert manager.get_torrent(job_id).is_paused is False


def test_cancel_torrent(api, manager, engine) -> None:
    engine.finish_after = 100000
    job_id = start_job(api)
    wait_status(api, job_id, lambda status: status["status"] == "downloading")

    response = api.delete(f"/api/torrent/{job_id}")

    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"


def test_pause_finished_torrent_is_conflict(api, manager) -> None:
    job_id = completed_job(api, manager)

    response = api.post(f"/api/torrent/{job_id}/pause")

    assert response.status_code == 409
    assert response.json()["error_code"] == ErrorCode.CANCELLED.value


def test_cancel_unknown_torrent_returns_404(api) -> None:
    response = api.delete("/api/torrent/missing")

    assert response.status_code == 404
    assert response.json()["error_code"] == ErrorCode.JOB_NOT_FOUND.value


# --------------------------------------------------------------------------- #
# 6. Safe file serving
# --------------------------------------------------------------------------- #
def test_file_is_served_after_completion(api, manager) -> None:
    job_id = completed_job(api, manager, content=b"hello torrent")

    response = api.get(f"/api/torrent/{job_id}/files/0")

    assert response.status_code == 200
    assert response.content == b"hello torrent"
    assert "attachment" in response.headers["content-disposition"].lower()


def test_unselected_file_returns_404(api, manager, engine) -> None:
    engine.metadata_files = [("a.bin", 10), ("b.bin", 20)]
    job_id = start_job(api, indexes=(0,))
    wait_status(api, job_id, lambda status: status["status"] == "completed")

    job = manager.get_torrent(job_id)
    assert job.destination is not None
    (job.destination / "a.bin").write_bytes(b"a")

    assert api.get(f"/api/torrent/{job_id}/files/1").status_code == 404


def test_file_before_completion_returns_409(api, engine) -> None:
    engine.finish_after = 100000
    job_id = start_job(api)
    wait_status(api, job_id, lambda status: status["status"] == "downloading")

    response = api.get(f"/api/torrent/{job_id}/files/0")

    assert response.status_code == 409
    assert response.json()["error_code"] == ErrorCode.FILE_NOT_READY.value


def test_file_unknown_job_returns_404(api) -> None:
    assert api.get("/api/torrent/missing/files/0").status_code == 404


def test_torrent_file_path_cannot_escape_job_directory(manager, api_settings) -> None:
    """A malicious relative path is flattened, never allowed to escape."""
    job = manager.create_torrent_job(_magnet_job())
    destination = api_settings.download_dir / job.id
    destination.mkdir(parents=True, exist_ok=True)
    job.destination = destination
    job.files = [
        TorrentFile(index=0, path="../../../escape.txt", size=10, selected=True)
    ]
    job.status = JobStatus.COMPLETED

    path, filename = manager.torrent_file(job.id, 0)

    assert filename == "escape.txt"
    assert path.name == "escape.txt"
    resolved = path.resolve()
    assert destination.resolve() in resolved.parents
    assert resolved != (destination.parent / "escape.txt").resolve()


def _magnet_job():
    from app.models.job import TorrentJob

    return TorrentJob(url=MAGNET, file_indexes=(0,))

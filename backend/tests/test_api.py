"""HTTP contract tests for every documented endpoint."""

from __future__ import annotations

import time

import pytest

from app.models.media import MediaInfo
from app.services.analyzer import MediaAnalyzer
from app.utils.errors import ErrorCode, MediaFetchError

PUBLIC_URL = "https://93.184.216.34/video.mp4"


def _download_payload(**overrides) -> dict:
    payload = {
        "url": PUBLIC_URL,
        "format_id": "137",
        "media_type": "video",
        "output_format": "mp4",
    }
    payload.update(overrides)
    return payload


def _wait_for_terminal(client, job_id: str, timeout: float = 8.0) -> dict:
    deadline = time.time() + timeout
    body: dict = {}
    while time.time() < deadline:
        body = client.get(f"/api/download/{job_id}/status").json()
        if body.get("status") in {"completed", "failed", "cancelled", "expired"}:
            return body
        time.sleep(0.05)
    return body


# --------------------------------------------------------------------------- #
# system
# --------------------------------------------------------------------------- #
def test_health_endpoint(client) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200

    body = response.json()
    assert body["api"] is True
    assert isinstance(body["yt_dlp"], bool)
    assert isinstance(body["ffmpeg"], bool)
    assert body["download_dir_writable"] is True
    assert body["python_version"]
    assert isinstance(body["warnings"], list)


def test_root_serves_spa_or_banner(client) -> None:
    """`/` is the built SPA when it exists, otherwise an API banner."""
    response = client.get("/")
    assert response.status_code == 200

    content_type = response.headers["content-type"]
    if content_type.startswith("application/json"):
        assert response.json()["name"] == "MediaFetch"
    else:
        assert "text/html" in content_type
        assert 'id="root"' in response.text


def test_docs_are_exposed(client) -> None:
    assert client.get("/docs").status_code == 200
    assert client.get("/redoc").status_code == 200

    schema = client.get("/openapi.json").json()
    for path in (
        "/api/health",
        "/api/analyze",
        "/api/download",
        "/api/downloads",
        "/api/download/{download_id}",
        "/api/download/{download_id}/status",
        "/api/download/{download_id}/file",
        "/api/playlist/download",
        "/api/playlist/{playlist_id}/status",
        "/api/settings",
    ):
        assert path in schema["paths"]


def test_request_id_header_is_returned(client) -> None:
    response = client.get("/api/health")
    assert response.headers.get("X-Request-ID")


# --------------------------------------------------------------------------- #
# analyze
# --------------------------------------------------------------------------- #
def test_analyze_rejects_file_scheme(client) -> None:
    response = client.post("/api/analyze", json={"url": "file:///etc/passwd"})
    assert response.status_code == 400
    assert response.json()["error_code"] == ErrorCode.INVALID_URL.value
    assert response.json()["success"] is False


def test_analyze_rejects_loopback(client) -> None:
    response = client.post("/api/analyze", json={"url": "http://127.0.0.1:8000/video.mp4"})
    assert response.status_code == 400
    assert response.json()["error_code"] == ErrorCode.BLOCKED_TARGET.value


def test_analyze_rejects_private_network(client) -> None:
    response = client.post("/api/analyze", json={"url": "http://10.1.2.3/video.mp4"})
    assert response.status_code == 400
    assert response.json()["error_code"] == ErrorCode.BLOCKED_TARGET.value


def test_analyze_metadata_endpoint_is_blocked(client) -> None:
    response = client.post(
        "/api/analyze", json={"url": "http://169.254.169.254/latest/meta-data/"}
    )
    assert response.status_code == 400
    assert response.json()["error_code"] == ErrorCode.BLOCKED_TARGET.value


def test_analyze_rejects_malformed_body(client) -> None:
    response = client.post("/api/analyze", json={"url": "x"})
    assert response.status_code == 422
    assert response.json()["success"] is False


def test_analyze_returns_unsupported_source(client, monkeypatch) -> None:
    def fake_analyze(self, url, *, cancel_event=None):
        raise MediaFetchError(ErrorCode.UNSUPPORTED_SOURCE)

    monkeypatch.setattr(MediaAnalyzer, "analyze_sync", fake_analyze)

    response = client.post("/api/analyze", json={"url": "https://example.com/some/page"})
    assert response.status_code == 422
    body = response.json()
    assert body["error_code"] == ErrorCode.UNSUPPORTED_SOURCE.value
    assert body["message"] == "This source is not supported."


def test_analyze_returns_real_formats(client, monkeypatch, sample_media_info) -> None:
    monkeypatch.setattr(MediaAnalyzer, "analyze_sync", lambda self, url, **kw: sample_media_info)

    response = client.post("/api/analyze", json={"url": "https://example.com/watch?v=1"})
    assert response.status_code == 200

    body = response.json()
    assert body["success"] is True
    assert body["source"] == "YouTube"
    assert body["title"] == "Example Video"
    assert body["duration"] == 312
    assert body["uploader"] == "Example Channel"
    assert body["formats"]
    assert body["options"]["video_containers"]
    assert all("format_id" in fmt for fmt in body["formats"])


def test_analyze_reports_missing_formats(client, monkeypatch) -> None:
    empty = MediaInfo(url="https://example.com/x", source="Direct link", title="x", formats=[])
    monkeypatch.setattr(MediaAnalyzer, "analyze_sync", lambda self, url, **kw: empty)

    response = client.post("/api/analyze", json={"url": "https://example.com/x"})
    assert response.status_code == 502
    assert response.json()["error_code"] == ErrorCode.MEDIA_UNAVAILABLE.value


def test_analyze_is_rate_limited(client, monkeypatch) -> None:
    from app.api import analyze as analyze_module
    from app.utils.rate_limit import SlidingWindowRateLimiter

    # One shared limiter instance: a fresh object per call would never block.
    limiter = SlidingWindowRateLimiter(1, 60)
    monkeypatch.setattr(analyze_module, "get_analyze_limiter", lambda: limiter)

    first = client.post("/api/analyze", json={"url": "file:///etc/passwd"})
    second = client.post("/api/analyze", json={"url": "file:///etc/passwd"})

    assert first.status_code == 400
    assert second.status_code == 429
    assert second.json()["error_code"] == ErrorCode.RATE_LIMITED.value
    assert second.json()["retry_after"] >= 1


# --------------------------------------------------------------------------- #
# downloads
# --------------------------------------------------------------------------- #
def test_download_rejects_blocked_url(client) -> None:
    response = client.post("/api/download", json=_download_payload(url="http://192.168.0.9/v.mp4"))
    assert response.status_code == 400
    assert response.json()["error_code"] == ErrorCode.BLOCKED_TARGET.value


def test_download_unknown_job_returns_404(client) -> None:
    status = client.get("/api/download/missing/status")
    assert status.status_code == 404
    assert status.json()["error_code"] == ErrorCode.JOB_NOT_FOUND.value

    file_response = client.get("/api/download/missing/file")
    assert file_response.status_code == 404


def test_download_returns_202_and_reports_progress(
    client, monkeypatch, offline_url_validation
) -> None:
    def slow_analyze(self, url, *, cancel_event=None):
        time.sleep(0.6)
        raise MediaFetchError(ErrorCode.MEDIA_UNAVAILABLE)

    monkeypatch.setattr(MediaAnalyzer, "analyze_sync", slow_analyze)

    response = client.post("/api/download", json=_download_payload())
    assert response.status_code == 202

    body = response.json()
    job_id = body["download_id"]
    assert body["status"] == "queued"
    assert body["poll_url"] == f"/api/download/{job_id}/status"

    status = client.get(f"/api/download/{job_id}/status").json()
    assert status["status"] in {"queued", "analyzing", "downloading"}
    assert status["download_id"] == job_id

    not_ready = client.get(f"/api/download/{job_id}/file")
    assert not_ready.status_code == 409
    assert not_ready.json()["error_code"] == ErrorCode.FILE_NOT_READY.value


def test_download_can_be_cancelled(client, monkeypatch, offline_url_validation) -> None:
    def slow_analyze(self, url, *, cancel_event=None):
        time.sleep(1.5)
        raise MediaFetchError(ErrorCode.MEDIA_UNAVAILABLE)

    monkeypatch.setattr(MediaAnalyzer, "analyze_sync", slow_analyze)

    job_id = client.post("/api/download", json=_download_payload()).json()["download_id"]

    cancelled = client.delete(f"/api/download/{job_id}")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"

    status = client.get(f"/api/download/{job_id}/status").json()
    assert status["status"] == "cancelled"


def test_download_failure_surfaces_domain_error(client, monkeypatch, offline_url_validation) -> None:
    def failing(self, url, *, cancel_event=None):
        raise MediaFetchError(ErrorCode.MEDIA_UNAVAILABLE)

    monkeypatch.setattr(MediaAnalyzer, "analyze_sync", failing)

    job_id = client.post("/api/download", json=_download_payload()).json()["download_id"]
    status = _wait_for_terminal(client, job_id)

    assert status["status"] == "failed"
    assert status["error_code"] == ErrorCode.MEDIA_UNAVAILABLE.value
    assert status["error"]

    file_response = client.get(f"/api/download/{job_id}/file")
    assert file_response.status_code == 502
    assert file_response.json()["error_code"] == ErrorCode.MEDIA_UNAVAILABLE.value


def test_download_completes_and_serves_the_file(
    client, monkeypatch, offline_url_validation, sample_media_info, api_settings
) -> None:
    """The full happy path, with the transfer stubbed but the file real."""
    from app.services.downloader import ProducedMedia

    monkeypatch.setattr(MediaAnalyzer, "analyze_sync", lambda self, url, **kw: sample_media_info)

    def fake_produce(self, *, url, info, work_dir, format_id, media_type, output_format,
                     audio_bitrate, progress, cancel_event=None, **_kwargs):
        progress.process("downloading")
        progress.download(1_000_000, 2_000_000, 500_000.0, 2)
        target = work_dir / "video.mp4"
        target.write_bytes(b"fake-media-payload")
        return ProducedMedia(
            path=target,
            filename="Example Video - 1080p.mp4",
            quality_label="1080p",
            display_label="1080p MP4",
        )

    from app.services import downloader as downloader_module

    monkeypatch.setattr(downloader_module.MediaDownloader, "produce", fake_produce)

    job_id = client.post("/api/download", json=_download_payload()).json()["download_id"]
    status = _wait_for_terminal(client, job_id)

    assert status["status"] == "completed"
    assert status["progress"] == 100.0
    assert status["filename"] == "Example Video - 1080p.mp4"
    assert status["quality_label"] == "1080p MP4"

    file_response = client.get(f"/api/download/{job_id}/file")
    assert file_response.status_code == 200
    assert file_response.content == b"fake-media-payload"
    assert "attachment" in file_response.headers["content-disposition"]
    assert "Example Video - 1080p.mp4" in file_response.headers["content-disposition"]


def test_history_lists_and_clears(client, monkeypatch, offline_url_validation) -> None:
    def failing(self, url, *, cancel_event=None):
        raise MediaFetchError(ErrorCode.MEDIA_UNAVAILABLE)

    monkeypatch.setattr(MediaAnalyzer, "analyze_sync", failing)

    job_id = client.post("/api/download", json=_download_payload()).json()["download_id"]
    _wait_for_terminal(client, job_id)

    history = client.get("/api/downloads").json()
    assert history["total"] >= 1
    entry = next(item for item in history["items"] if item["download_id"] == job_id)
    assert entry["status"] == "failed"
    assert entry["downloadable"] is False

    cleared = client.delete("/api/history")
    assert cleared.status_code == 200
    assert cleared.json()["total"] == 0


# --------------------------------------------------------------------------- #
# settings
# --------------------------------------------------------------------------- #
def test_settings_can_be_read(client) -> None:
    response = client.get("/api/settings")
    assert response.status_code == 200

    body = response.json()
    assert body["app_name"] == "MediaFetch"
    assert body["download_dir"]
    assert body["temp_file_ttl"] >= 30
    assert body["max_concurrent_downloads"] >= 1


def test_settings_preferences_can_be_updated(client) -> None:
    response = client.patch(
        "/api/settings",
        json={
            "preferred_video_format": "mkv",
            "preferred_audio_format": "m4a",
            "default_quality": "1080p",
        },
    )
    assert response.status_code == 200

    body = response.json()
    assert body["preferred_video_format"] == "mkv"
    assert body["preferred_audio_format"] == "m4a"
    assert body["default_quality"] == "1080p"


def test_unknown_route_returns_structured_error(client) -> None:
    response = client.get("/api/does-not-exist")
    assert response.status_code == 404
    assert response.json()["success"] is False

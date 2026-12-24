"""Shared test fixtures.

The suite never performs real network I/O: DNS resolution and remote extraction
are stubbed so tests are fast and deterministic.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.models.media import MediaInfo  # noqa: E402
from app.models.schemas import MediaFormat  # noqa: E402
from app.utils.security import ValidatedURL  # noqa: E402

# --------------------------------------------------------------------------- #
# Sample extraction payload (shaped like real yt-dlp output)
# --------------------------------------------------------------------------- #
SAMPLE_INFO: dict = {
    "id": "dQw4w9WgXcQ",
    "title": "Example Video",
    "extractor_key": "Youtube",
    "extractor": "youtube",
    "uploader": "Example Channel",
    "duration": 312,
    "thumbnail": "https://i.example.com/thumb.jpg",
    "webpage_url": "https://www.example.com/watch?v=dQw4w9WgXcQ",
    "is_live": False,
    "format_id": "18",
    "ext": "mp4",
    "url": "https://cdn.example.com/v18.mp4",
    "vcodec": "avc1.42001E",
    "acodec": "mp4a.40.2",
    "height": 360,
    "width": 640,
    "formats": [
        {
            "format_id": "137",
            "ext": "mp4",
            "vcodec": "avc1.640028",
            "acodec": "none",
            "height": 1080,
            "width": 1920,
            "fps": 30,
            "filesize": 150_000_000,
            "tbr": 4000.0,
            "url": "https://cdn.example.com/v137.mp4",
            "protocol": "https",
        },
        {
            "format_id": "248",
            "ext": "webm",
            "vcodec": "vp9",
            "acodec": "none",
            "height": 1080,
            "width": 1920,
            "fps": 30,
            "filesize": 120_000_000,
            "url": "https://cdn.example.com/v248.webm",
            "protocol": "https",
        },
        {
            "format_id": "140",
            "ext": "m4a",
            "vcodec": "none",
            "acodec": "mp4a.40.2",
            "abr": 128.0,
            "filesize": 5_000_000,
            "url": "https://cdn.example.com/a140.m4a",
            "protocol": "https",
        },
        {
            "format_id": "251",
            "ext": "webm",
            "vcodec": "none",
            "acodec": "opus",
            "abr": 160.0,
            "filesize": 6_000_000,
            "url": "https://cdn.example.com/a251.webm",
            "protocol": "https",
        },
        {
            "format_id": "18",
            "ext": "mp4",
            "vcodec": "avc1.42001E",
            "acodec": "mp4a.40.2",
            "height": 360,
            "width": 640,
            "fps": 30,
            "filesize": 20_000_000,
            "url": "https://cdn.example.com/v18.mp4",
            "protocol": "https",
        },
        {
            "format_id": "sb0",
            "ext": "mhtml",
            "vcodec": "none",
            "acodec": "none",
            "url": "https://cdn.example.com/storyboard",
            "protocol": "mhtml",
            "format_note": "storyboard",
        },
    ],
}


@pytest.fixture()
def sample_info() -> dict:
    """A deep-ish copy of the sample payload."""
    import copy

    return copy.deepcopy(SAMPLE_INFO)


@pytest.fixture()
def sample_media_info() -> MediaInfo:
    from app.utils.media import parse_media_info

    return parse_media_info(SAMPLE_INFO, url="https://www.example.com/watch?v=dQw4w9WgXcQ")


def make_format(
    format_id: str = "137",
    *,
    label: str = "1080p MP4",
    kind: str = "video",
    height: int | None = 1080,
    ext: str | None = "mp4",
    has_video: bool = True,
    has_audio: bool = False,
    filesize: int | None = None,
) -> MediaFormat:
    return MediaFormat(
        format_id=format_id,
        label=label,
        kind=kind,  # type: ignore[arg-type]
        ext=ext,
        height=height,
        has_video=has_video,
        has_audio=has_audio,
        requires_merge=has_video and not has_audio,
        container=ext,
        filesize=filesize,
    )


@pytest.fixture()
def fake_validated_url():
    def _fake(url: str, *, max_length: int = 2048, allow_http: bool = True) -> ValidatedURL:
        from urllib.parse import urlsplit

        parts = urlsplit(url)
        return ValidatedURL(
            url=url,
            scheme=parts.scheme or "https",
            host=parts.hostname or "example.com",
            port=parts.port or 443,
            resolved_ips=("93.184.216.34",),
        )

    return _fake


@pytest.fixture()
def offline_url_validation(monkeypatch, fake_validated_url):
    """Replace DNS-resolving validation with a deterministic stub.

    Tests that exercise the real validator live in ``test_security.py`` and use
    IP literals so they never touch the network.
    """
    import app.services.analyzer as analyzer_module
    import app.services.direct_downloader as direct_module
    import app.services.job_manager as jobs_module
    import app.services.ytdlp_service as ytdlp_module

    monkeypatch.setattr(analyzer_module, "validate_public_url", fake_validated_url)
    monkeypatch.setattr(jobs_module, "validate_public_url", fake_validated_url)
    monkeypatch.setattr(direct_module, "validate_public_url", fake_validated_url)
    monkeypatch.setattr(ytdlp_module, "validate_public_url", fake_validated_url)
    return fake_validated_url


@pytest.fixture()
def api_settings(tmp_path, monkeypatch):
    """Point the download directory at a temporary folder."""
    from app.config import settings

    monkeypatch.setattr(settings, "download_dir", tmp_path / "downloads")
    monkeypatch.setattr(settings, "rate_limit_per_minute", 60)
    settings.ensure_directories()
    return settings


@pytest.fixture()
def client(api_settings, monkeypatch):
    """A TestClient with the application lifespan running."""
    from app.deps import reset_services

    reset_services()
    from app.main import app

    from fastapi.testclient import TestClient

    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
    reset_services()


@pytest.fixture()
def job_manager(api_settings):
    """A standalone job manager wired to the default services."""
    from app.deps import get_job_manager, reset_services

    reset_services()
    manager = get_job_manager()
    yield manager
    reset_services()

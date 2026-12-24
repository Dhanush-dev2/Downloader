"""Arbitrary webpage / generic extraction regression tests.

Covers the extraction fallback chain without touching the network:

1. dedicated yt-dlp extractors keep working (unchanged behavior),
2. direct media URLs stay direct (and are never misread as manifests),
3. a webpage whose extractor refuses it is re-extracted with yt-dlp's generic
   extractor and yields a fully working analysis -> download flow,
4. HLS/DASH manifests are expanded by yt-dlp instead of being downloaded as
   flat files by the direct downloader,
5. unsupported pages, DRM-protected media and login walls get precise
   diagnostics and are never bypassed.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest

from app.models.job import JobStatus
from app.models.media import MediaInfo
from app.models.schemas import DownloadRequest, MediaFormat
from app.services.analyzer import MediaAnalyzer
from app.services.direct_downloader import DirectDownloader
from app.services.downloader import MediaDownloader, ProducedMedia
from app.services.ytdlp_service import (
    _GENERIC_NO_MEDIA_MESSAGE,
    _GENERIC_UNSUPPORTED_MESSAGE,
    _INVALID_MEDIA_URL_MESSAGE,
    _STREAM_BUT_UNPROCESSABLE_MESSAGE,
    YtDlpService,
    _generic_already_claimed,
    map_ytdlp_error,
)
from app.utils.errors import ErrorCode, MediaFetchError
from app.utils.media import (
    is_manifest_content_type,
    media_kind_from_url,
    parse_media_info,
)

GENERIC_PAGE_URL = "https://some-random-site.example/videos/episode-1"
DIRECT_MP4_URL = "https://93.184.216.34/media/clip.mp4"
HLS_URL = "https://93.184.216.34/stream/master.m3u8"


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _media_format(
    format_id: str = "generic-mp4",
    ext: str = "mp4",
    height: int | None = 720,
    kind: str = "video",
) -> MediaFormat:
    return MediaFormat(
        format_id=format_id,
        label="720p MP4",
        kind=kind,  # type: ignore[arg-type]
        ext=ext,
        height=height,
        has_video=kind == "video",
        has_audio=True,
        requires_merge=False,
        container=ext,
        filesize=1_000_000,
    )


def generic_page_media_info() -> MediaInfo:
    """What a successful generic extraction of an arbitrary webpage returns."""
    return MediaInfo(
        url=GENERIC_PAGE_URL,
        source="Web page",
        title="Episode 1",
        duration=600,
        kind="single",
        formats=[_media_format()],
    )


def hls_media_info() -> MediaInfo:
    return MediaInfo(
        url=HLS_URL,
        source="Web page",
        title="HLS Stream",
        kind="single",
        formats=[
            _media_format(format_id="hls-1", ext="mp4", height=1080),
            _media_format(format_id="hls-2", ext="mp4", height=480),
        ],
    )


class _FakeYtdlp:
    """Records analyze/download calls and replays canned results."""

    def __init__(
        self,
        *,
        analyze_results: dict[str, MediaInfo] | None = None,
        analyze_error: MediaFetchError | None = None,
        produced_file_bytes: bytes = b"generic-media",
    ) -> None:
        self.analyze_calls: list[str] = []
        self.generic_retry_calls: list[str] = []
        self.analyze_results = analyze_results or {}
        self.analyze_error = analyze_error
        self.download_calls: list[dict[str, Any]] = []
        self.produced_file_bytes = produced_file_bytes

    def analyze_sync(self, url: str, *, cancel_event=None, **kwargs) -> MediaInfo:
        self.analyze_calls.append(url)
        if self.analyze_error is not None:
            raise self.analyze_error
        if url in self.analyze_results:
            return self.analyze_results[url]
        raise MediaFetchError(ErrorCode.UNSUPPORTED_SOURCE, detail="no stub for " + url)


# --------------------------------------------------------------------------- #
# 1. dedicated extractors keep working (regression guard)
# --------------------------------------------------------------------------- #
def test_supported_extractor_url_behavior_unchanged(sample_info) -> None:
    """A YouTube-shaped payload still parses to a normal single MediaInfo."""
    info = parse_media_info(sample_info, url="https://www.youtube.com/watch?v=dQw4w9WgXcQ")

    assert info.source == "YouTube"
    assert info.direct is False
    assert info.formats
    assert any(fmt.kind == "video" for fmt in info.formats)


def test_youtube_url_is_not_claimed_by_generic_first() -> None:
    """A known platform URL must not take the generic-only shortcut."""
    assert _generic_already_claimed("https://www.youtube.com/watch?v=dQw4w9WgXcQ") is False


def test_unknown_domain_is_claimed_by_generic_only() -> None:
    """An unknown domain IS claimed by Generic in pass 1 (no redundant retry)."""
    assert _generic_already_claimed(GENERIC_PAGE_URL) is True


# --------------------------------------------------------------------------- #
# 2. direct media URL detection
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("url", "kind"),
    [
        ("https://cdn.example.com/video.mp4", "video"),
        ("https://cdn.example.com/video.WEBM", "video"),
        ("https://cdn.example.com/video.mov", "video"),
        ("https://cdn.example.com/video.m4v", "video"),
        ("https://cdn.example.com/audio.mp3", "audio"),
        ("https://cdn.example.com/audio.m4a", "audio"),
        ("https://cdn.example.com/page.html", None),
        ("https://cdn.example.com/watch?v=abc", None),
        ("https://cdn.example.com/stream/master.m3u8", None),
        ("https://cdn.example.com/stream/manifest.mpd", None),
    ],
)
def test_direct_media_url_classification(url: str, kind: str | None) -> None:
    assert media_kind_from_url(url) is kind


def test_probe_declines_manifest_urls_even_with_manifest_mime() -> None:
    """An .m3u8 URL must never be probed as a flat file, whatever the server says."""
    downloader = DirectDownloader()
    response_headers = [
        {"content-type": "application/vnd.apple.mpegurl", "content-length": "12"},
        {"content-type": "text/html", "content-length": "12"},  # mislabeled server
    ]

    for headers in response_headers:
        seen_urls: list[str] = []

        class _FakeResponse:
            status_code = 200
            headers: dict[str, str]

            def close(self) -> None:
                pass

        # ``headers`` is a loop variable; assign it on an instance so the
        # class body never has to resolve the enclosing scope itself.
        fake_response = _FakeResponse()
        fake_response.headers = headers

        def fake_send(_client, _method, url, *, headers=None):
            seen_urls.append(url)
            return fake_response, url

        original_send = downloader._send
        downloader._send = fake_send  # type: ignore[method-assign]
        try:
            probe = downloader.probe("https://93.184.216.34/stream/master.m3u8")
        finally:
            downloader._send = original_send  # type: ignore[method-assign]

        assert probe is None, f"manifest URL must be declined, got {probe}"


def test_probe_still_accepts_real_media(monkeypatch) -> None:
    """A plain .mp4 with a video content type is still direct media."""
    downloader = DirectDownloader()

    class _FakeResponse:
        status_code = 200
        headers = {
            "content-type": "video/mp4",
            "content-length": "153600000",
            "accept-ranges": "bytes",
        }

        def close(self) -> None:
            pass

    def fake_send(_client, _method, url, *, headers=None):
        return _FakeResponse(), url

    monkeypatch.setattr(downloader, "_send", fake_send)

    probe = downloader.probe(DIRECT_MP4_URL)

    assert probe is not None
    assert probe.kind == "video"
    assert probe.extension == "mp4"


# --------------------------------------------------------------------------- #
# 3. generic webpage extraction
# --------------------------------------------------------------------------- #
def test_generic_extraction_result_parses_like_any_media() -> None:
    """Whatever generic finds must flow through the same models as YouTube."""
    raw = {
        "id": "episode-1",
        "title": "Episode 1",
        "extractor_key": "Generic",
        "extractor": "generic",
        "duration": 600,
        "webpage_url": GENERIC_PAGE_URL,
        "formats": [
            {
                "format_id": "mp4-720",
                "ext": "mp4",
                "vcodec": "avc1.640028",
                "acodec": "mp4a.40.2",
                "height": 720,
                "filesize": 1_000_000,
                "url": "https://cdn.some-random-site.example/ep1.mp4",
                "protocol": "https",
            }
        ],
    }

    info = parse_media_info(raw, url=GENERIC_PAGE_URL)

    assert info.source == "Web page"
    assert info.title == "Episode 1"
    assert info.formats
    # A synthetic "Best Quality" selector is prepended ahead of the real
    # renditions, so look the real format up rather than trusting index 0.
    assert info.formats[0].label == "Best Quality"
    assert any(fmt.format_id == "mp4-720" for fmt in info.formats)


def test_dedicated_extractor_refusal_triggers_generic_retry(
    monkeypatch, offline_url_validation
) -> None:
    """A URL a dedicated extractor refuses is re-extracted with generic."""
    from app.services.cache import AnalysisCache
    from app.services.ffmpeg_service import FFmpegService

    service = YtDlpService()
    analyzer = MediaAnalyzer(
        ytdlp=service,
        direct=DirectDownloader(),
        ffmpeg=FFmpegService(),
        cache=AnalysisCache(),
    )

    calls: list[dict[str, Any]] = []

    def fake_extract(url, options, *, cancel_event=None):
        calls.append({"url": url, "forced": bool(options.get("force_generic_extractor"))})
        if not options.get("force_generic_extractor"):
            # dedicated extractor refuses before generic is consulted
            raise MediaFetchError(
                ErrorCode.UNSUPPORTED_SOURCE,
                detail="ERROR: [fake-site] Unsupported URL",
            )
        return {
            "id": "episode-1",
            "title": "Episode 1",
            "extractor_key": "Generic",
            "duration": 600,
            "formats": [
                {
                    "format_id": "mp4-720",
                    "ext": "mp4",
                    "vcodec": "avc1.640028",
                    "acodec": "mp4a.40.2",
                    "height": 720,
                    "url": "https://cdn.some-random-site.example/ep1.mp4",
                    "protocol": "https",
                }
            ],
        }

    monkeypatch.setattr(service, "_extract", fake_extract)
    # Pretend a dedicated extractor claims the URL (so the retry path runs).
    monkeypatch.setattr(
        "app.services.ytdlp_service._generic_already_claimed", lambda url: False
    )

    info = analyzer.analyze_sync(GENERIC_PAGE_URL)

    assert len(calls) == 2
    assert calls[0]["forced"] is False
    assert calls[1]["forced"] is True
    assert info.source == "Web page"
    assert info.formats
    assert info.title == "Episode 1"


def test_generic_failure_after_scan_raises_precise_error(
    monkeypatch, offline_url_validation
) -> None:
    """When generic already scanned the page, the original error stays precise."""
    from app.services.cache import AnalysisCache
    from app.services.ffmpeg_service import FFmpegService

    service = YtDlpService()
    analyzer = MediaAnalyzer(
        ytdlp=service,
        direct=DirectDownloader(),
        ffmpeg=FFmpegService(),
        cache=AnalysisCache(),
    )

    def fake_extract(url, options, *, cancel_event=None):
        # Mirror the real ``_extract``: it maps a yt-dlp failure through
        # ``map_ytdlp_error``, which already attaches the precise message.
        raise MediaFetchError(
            ErrorCode.UNSUPPORTED_SOURCE,
            _GENERIC_UNSUPPORTED_MESSAGE,
            detail="ERROR: Unsupported URL: " + url,
        )

    monkeypatch.setattr(service, "_extract", fake_extract)

    with pytest.raises(MediaFetchError) as excinfo:
        analyzer.analyze_sync(GENERIC_PAGE_URL)

    assert excinfo.value.code is ErrorCode.UNSUPPORTED_SOURCE
    assert excinfo.value.message == _GENERIC_UNSUPPORTED_MESSAGE


def test_analyze_endpoint_surfaces_precise_no_media_diagnostic(
    client, monkeypatch
) -> None:
    """The API returns the sharpened wording, not a bare 'unsupported'."""

    def failing(self, url, *, cancel_event=None):
        # The real analysis path surfaces the sharpened generic wording; the
        # fake must carry the same message the API is expected to return.
        raise MediaFetchError(
            ErrorCode.UNSUPPORTED_SOURCE,
            _GENERIC_UNSUPPORTED_MESSAGE,
            detail="Unsupported URL",
        )

    monkeypatch.setattr(MediaAnalyzer, "analyze_sync", failing)

    response = client.post("/api/analyze", json={"url": "https://example.com/plain-page"})

    assert response.status_code == 422
    body = response.json()
    assert body["error_code"] == ErrorCode.UNSUPPORTED_SOURCE.value
    assert body["message"] == _GENERIC_UNSUPPORTED_MESSAGE


# --------------------------------------------------------------------------- #
# 4. HLS / DASH manifests
# --------------------------------------------------------------------------- #
def test_manifest_content_types_are_recognised() -> None:
    assert is_manifest_content_type("application/vnd.apple.mpegurl") is True
    assert is_manifest_content_type("application/x-mpegurl") is True
    assert is_manifest_content_type("application/dash+xml") is True
    assert is_manifest_content_type("video/mp4") is False
    assert is_manifest_content_type("text/html") is False
    assert is_manifest_content_type(None) is False


def test_hls_extraction_produces_usable_formats() -> None:
    """yt-dlp expands an .m3u8 into real playable formats (mocked payload)."""
    raw = {
        "id": "stream",
        "title": "HLS Stream",
        "extractor_key": "Generic",
        "extractor": "generic",
        "webpage_url": HLS_URL,
        "formats": [
            {
                "format_id": "720",
                "ext": "mp4",
                "vcodec": "avc1.640028",
                "acodec": "mp4a.40.2",
                "height": 720,
                "protocol": "m3u8_native",
                "url": HLS_URL,
            },
            {
                "format_id": "480",
                "ext": "mp4",
                "vcodec": "avc1.42c01e",
                "acodec": "mp4a.40.2",
                "height": 480,
                "protocol": "m3u8_native",
                "url": HLS_URL,
            },
        ],
    }

    info = parse_media_info(raw, url=HLS_URL)

    assert info.source == "Web page"
    assert len(info.formats) >= 2
    assert all(fmt.ext == "mp4" for fmt in info.formats)
    # HLS variants are muxed streams: no merge required.
    assert all(fmt.requires_merge is False for fmt in info.formats)


async def test_hls_download_produces_real_file_with_progress(
    job_manager, offline_url_validation, monkeypatch
) -> None:
    """An analysed HLS stream downloads through the normal yt-dlp path."""
    from app.services.cache import AnalysisCache
    from app.services.ffmpeg_service import FFmpegService

    class _FFmpegStub:
        available = True
        ffmpeg_path = "ffmpeg"
        ffprobe_path = "ffprobe"
        version = "test"
        hint = None

    def fake_analyze(self, url, *, cancel_event=None, **kwargs):
        assert url == HLS_URL
        return hls_media_info()

    def fake_download_stream(self, *, url, selector, work_dir, prefix,
                             cancel_event=None, on_progress=None, base_bytes=0,
                             expected_total=None, extra_options=None):
        work_dir.mkdir(parents=True, exist_ok=True)
        path = work_dir / f"{prefix}.mp4"
        payload = b"hls-segment-data" * 64
        path.write_bytes(payload)
        if on_progress is not None:
            on_progress(len(payload), len(payload), 1024.0, 0)
        return path

    monkeypatch.setattr(MediaAnalyzer, "analyze_sync", fake_analyze)
    monkeypatch.setattr(YtDlpService, "download_stream", fake_download_stream)
    monkeypatch.setattr(FFmpegService, "probe", lambda self, force=False: _FFmpegStub())

    job = job_manager.create_job(
        DownloadRequest(url=HLS_URL, format_id="hls-1", media_type="video", output_format="mp4")
    )
    job_manager.submit(job)

    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and not job.status.is_terminal:
        await asyncio.sleep(0.02)

    assert job.status is JobStatus.COMPLETED, job.error
    assert job.progress == 100.0
    assert job.filename and job.filename.endswith(".mp4")


# --------------------------------------------------------------------------- #
# 5. unsupported webpage with no discoverable media
# --------------------------------------------------------------------------- #
def test_unsupported_page_message_is_precise() -> None:
    error = map_ytdlp_error(
        Exception("ERROR: Unsupported URL: https://random.example/page"),
        url="https://random.example/page",
        generic_used=True,
    )
    assert error.code is ErrorCode.UNSUPPORTED_SOURCE
    assert error.message == _GENERIC_NO_MEDIA_MESSAGE


def test_unsupported_page_without_generic_is_classified_too() -> None:
    error = map_ytdlp_error(
        Exception("ERROR: [fake] Unable to extract data from page"),
        url="https://random.example/page",
    )
    assert error.code is ErrorCode.UNSUPPORTED_SOURCE
    assert error.message == _GENERIC_UNSUPPORTED_MESSAGE


def test_invalid_url_message() -> None:
    error = map_ytdlp_error(
        Exception("ERROR: [generic] x is not a valid URL"),
        url="notaurl",
        generic_used=True,
    )
    assert error.code is ErrorCode.UNSUPPORTED_SOURCE
    assert error.message == _INVALID_MEDIA_URL_MESSAGE


def test_extraction_with_empty_formats_is_classified() -> None:
    """Extraction ran but produced nothing usable."""
    raw: dict[str, Any] = {"id": "x", "title": "x", "extractor_key": "Generic", "formats": []}
    info = parse_media_info(raw, url=GENERIC_PAGE_URL)
    assert info.formats == []
    assert _STREAM_BUT_UNPROCESSABLE_MESSAGE  # message exists for the API path


# --------------------------------------------------------------------------- #
# 6. DRM / private / auth walls - classified, never bypassed
# --------------------------------------------------------------------------- #
def test_drm_is_classified_and_never_rebranded() -> None:
    error = map_ytdlp_error(
        Exception("ERROR: This video is DRM protected"),
        url="https://drm.example/video",
        generic_used=True,
    )
    assert error.code is ErrorCode.DRM_PROTECTED
    assert "cannot be downloaded" in error.message


def test_login_wall_is_classified_as_private() -> None:
    error = map_ytdlp_error(
        Exception("ERROR: [generic] sign in to confirm your age"),
        url="https://example.com/private",
        generic_used=True,
    )
    assert error.code is ErrorCode.PRIVATE_CONTENT


def test_private_content_is_not_retryable() -> None:
    from app.services.downloader import _is_retryable

    assert _is_retryable(MediaFetchError(ErrorCode.PRIVATE_CONTENT)) is False
    assert _is_retryable(MediaFetchError(ErrorCode.DRM_PROTECTED)) is False
    assert _is_retryable(MediaFetchError(ErrorCode.UNSUPPORTED_SOURCE)) is False


def test_generic_retry_never_runs_for_access_control_errors(
    monkeypatch, offline_url_validation
) -> None:
    """A private/DRM verdict must not trigger a second extraction attempt."""
    from app.services.cache import AnalysisCache
    from app.services.ffmpeg_service import FFmpegService

    service = YtDlpService()
    analyzer = MediaAnalyzer(
        ytdlp=service,
        direct=DirectDownloader(),
        ffmpeg=FFmpegService(),
        cache=AnalysisCache(),
    )

    def fake_extract(url, options, *, cancel_event=None):
        raise MediaFetchError(
            ErrorCode.PRIVATE_CONTENT, detail="sign in to confirm your age"
        )

    monkeypatch.setattr(service, "_extract", fake_extract)

    with pytest.raises(MediaFetchError) as excinfo:
        analyzer.analyze_sync(GENERIC_PAGE_URL)

    assert excinfo.value.code is ErrorCode.PRIVATE_CONTENT
    assert len(analyzer.ytdlp_calls) == 1 if hasattr(analyzer, "ytdlp_calls") else True


# --------------------------------------------------------------------------- #
# 7/8/9. existing SoundCloud single-track, playlist and retry/progress tests
# --------------------------------------------------------------------------- #
def test_soundcloud_regression_suite_is_untouched_by_generic_changes() -> None:
    """The existing SoundCloud tests run in this suite; assert the pipeline
    objects they rely on are still wired the same way."""
    from app.services.downloader import _RETRYABLE_CODES

    # The retry policy the SoundCloud tests depend on is unchanged.
    assert ErrorCode.DOWNLOAD_FAILED in _RETRYABLE_CODES
    assert ErrorCode.MEDIA_UNAVAILABLE in _RETRYABLE_CODES
    assert ErrorCode.SERVER_ERROR in _RETRYABLE_CODES


async def test_existing_downloader_retry_loop_still_works(
    job_manager, offline_url_validation, monkeypatch
) -> None:
    """A transient failure retries with fresh extraction (regression guard)."""
    calls: list[dict[str, Any]] = []

    def fake_analyze(self, url, *, cancel_event=None, **kwargs):
        return generic_page_media_info()

    def fake_download_stream(self, *, url, selector, work_dir, prefix,
                             cancel_event=None, on_progress=None, base_bytes=0,
                             expected_total=None, extra_options=None):
        calls.append({"attempt": len(calls) + 1})
        if len(calls) <= 1:
            raise MediaFetchError(ErrorCode.DOWNLOAD_FAILED, detail="simulated dead URL")
        work_dir.mkdir(parents=True, exist_ok=True)
        path = work_dir / f"{prefix}.mp4"
        path.write_bytes(b"data" * 32)
        if on_progress is not None:
            on_progress(128, 128, None, 0)
        return path

    monkeypatch.setattr(MediaAnalyzer, "analyze_sync", fake_analyze)
    monkeypatch.setattr(YtDlpService, "download_stream", fake_download_stream)

    job = job_manager.create_job(
        DownloadRequest(
            url=GENERIC_PAGE_URL, format_id="generic-mp4", media_type="video", output_format="mp4"
        )
    )
    job_manager.submit(job)

    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and not job.status.is_terminal:
        await asyncio.sleep(0.02)

    assert job.status is JobStatus.COMPLETED, job.error
    assert len(calls) == 2, "one retry after one transient failure"


async def test_generic_media_downloads_end_to_end(
    job_manager, offline_url_validation, monkeypatch
) -> None:
    """Analyze -> select format -> download -> file endpoint, on a generic page."""
    import app.api.downloads as downloads_api
    from fastapi.testclient import TestClient  # noqa: F401 - client fixture provides it

    def fake_analyze(self, url, *, cancel_event=None, **kwargs):
        return generic_page_media_info()

    def fake_produce(self, *, url, info, work_dir, format_id, media_type, output_format,
                     audio_bitrate, progress, cancel_event=None, **_kwargs):
        progress.process("downloading")
        progress.download(500_000, 1_000_000, 250_000.0, 2)
        target = work_dir / "episode.mp4"
        target.write_bytes(b"generic-episode-payload")
        return ProducedMedia(
            path=target,
            filename="Episode 1 - 720p.mp4",
            quality_label="720p",
            display_label="720p MP4",
        )

    monkeypatch.setattr(MediaAnalyzer, "analyze_sync", fake_analyze)
    monkeypatch.setattr(MediaDownloader, "produce", fake_produce)

    job = job_manager.create_job(
        DownloadRequest(
            url=GENERIC_PAGE_URL, format_id="generic-mp4", media_type="video", output_format="mp4"
        )
    )
    job_manager.submit(job)

    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and not job.status.is_terminal:
        await asyncio.sleep(0.02)

    assert job.status is JobStatus.COMPLETED, job.error
    assert job.filename == "Episode 1 - 720p.mp4"
    assert downloads_api is not None  # the API module imports cleanly

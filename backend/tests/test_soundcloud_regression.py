"""Regression tests for the two SoundCloud defects.

BUG 1 - a single SoundCloud track could loop: yt-dlp re-used a stale temporary
        media URL, restarted the transfer from byte 0, and the progress bar
        reset over and over. Fixed by owning a bounded retry policy (with a
        fresh extraction per attempt) and a retry-aware progress hook.

BUG 2 - a SoundCloud playlist was collapsed to its first entry. Fixed by
        modelling playlists explicitly: analysis returns ``type="playlist"``
        with every entry, and a download becomes a parent job with one child
        job per *selected* track.

No test touches the network: extraction and transfers are stubbed, but the real
downloader, retry loop, progress bridge and job manager all run.
"""

from __future__ import annotations

import asyncio
import time

import pytest

from app.models.job import JobStatus
from app.models.media import MediaInfo, PlaylistEntry
from app.models.schemas import (
    DownloadRequest,
    MediaFormat,
    OutputOptions,
    PlaylistDownloadRequest,
)
from app.services.analyzer import MediaAnalyzer
from app.services.downloader import MediaDownloader, ProducedMedia
from app.services.ffmpeg_service import FFmpegService
from app.services.ytdlp_service import (
    VIMEO_ACCOUNT_MESSAGE,
    YtDlpService,
    _ProgressBridge,
    map_ytdlp_error,
)
from app.utils.errors import ErrorCode, MediaFetchError

SOUNDCLOUD_TRACK = "https://soundcloud.com/pixychu/trad-wife-9"
SOUNDCLOUD_SET = "https://soundcloud.com/the-concept-band/sets/the-royal-concept-ep"

PLAYLIST_SIZE = 3


class _StubAnalyzer:
    """Minimal stand-in exposing what the API layer needs from an analyzer."""

    def output_options(self) -> OutputOptions:
        return OutputOptions()


class _FFmpegStatusStub:
    available = True
    ffmpeg_path = "ffmpeg"
    ffprobe_path = "ffprobe"
    version = "ffmpeg-test"
    hint = None


# --------------------------------------------------------------------------- #
# sample data
# --------------------------------------------------------------------------- #
def soundcloud_single() -> MediaInfo:
    """A SoundCloud track shaped like the real extraction result."""
    return MediaInfo(
        url=SOUNDCLOUD_TRACK,
        source="SoundCloud",
        title="TRAD WIFE",
        duration=121,
        kind="single",
        thumbnail="https://i1.sndcdn.com/artworks-x-large.jpg",
        formats=[
            MediaFormat(
                format_id="bestaudio/best",
                label="Best Audio",
                kind="audio",
                ext="m4a",
                abr=160.0,
                filesize=2_424_180,
                has_video=False,
                has_audio=True,
                container="m4a",
                recommended=True,
            ),
            MediaFormat(
                format_id="hls_mp3_1_0",
                label="128 kbps MP3",
                kind="audio",
                ext="mp3",
                abr=128.0,
                filesize=1_939_344,
                has_video=False,
                has_audio=True,
                container="mp3",
            ),
        ],
    )


def soundcloud_playlist(count: int = PLAYLIST_SIZE) -> MediaInfo:
    return MediaInfo(
        url=SOUNDCLOUD_SET,
        source="SoundCloud",
        title="The Royal Concept EP",
        kind="playlist",
        playlist_id="1234",
        entries=[
            PlaylistEntry(
                index=index,
                id=str(900000 + index),
                url=f"https://soundcloud.com/the-concept-band/track-{index}",
                title=f"Track {index}",
                duration=180 + index,
                thumbnail=f"https://i1.sndcdn.com/{index}.jpg",
                uploader="The Concept Band",
            )
            for index in range(1, count + 1)
        ],
    )


# --------------------------------------------------------------------------- #
# stubbing
# --------------------------------------------------------------------------- #
def install_pipeline_stubs(
    monkeypatch,
    *,
    patch_produce: bool = False,
    fail_times: int = 0,
    fail_indexes: set[int] | None = None,
) -> dict:
    """Wire the real pipeline to deterministic fakes.

    ``patch_produce`` bypasses the transfer step (used by the playlist tests);
    leaving it False exercises the real downloader and its retry loop.
    """
    calls: list[dict] = []
    analyze_calls: list[str] = []
    produce_calls: list[dict] = []
    fail_indexes = fail_indexes or set()

    def fake_analyze(self, url, *, cancel_event=None, **kwargs):
        analyze_calls.append(url)
        if url == SOUNDCLOUD_SET:
            return soundcloud_playlist()
        return soundcloud_single()

    def fake_download_stream(
        self,
        *,
        url,
        selector,
        work_dir,
        prefix,
        cancel_event=None,
        on_progress=None,
        base_bytes=0,
        expected_total=None,
        extra_options=None,
    ):
        calls.append(
            {
                "url": url,
                "selector": selector,
                "base_bytes": base_bytes,
                "expected_total": expected_total,
            }
        )
        if len(calls) <= fail_times:
            raise MediaFetchError(ErrorCode.DOWNLOAD_FAILED, detail="simulated expired URL")

        work_dir.mkdir(parents=True, exist_ok=True)
        path = work_dir / f"{prefix}.m4a"
        path.write_bytes(b"audio" * 64)
        if on_progress is not None:
            on_progress(base_bytes + 64, expected_total, 1024.0, 1)
            on_progress(base_bytes + 256, expected_total, None, 0)
            # A duplicate ``finished`` event must not look like a new download.
            on_progress(base_bytes + 256, expected_total, None, None)
        return path

    def fake_convert_audio(self, source, target, *, container="mp3", bitrate=None, cancel_event=None):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
        return target

    def fake_produce(
        self,
        *,
        url,
        info,
        work_dir,
        format_id,
        media_type,
        output_format,
        audio_bitrate,
        progress,
        cancel_event=None,
        refresh_info=None,
        output_stem=None,
    ):
        index = int(url.rsplit("-", 1)[-1]) if url.rsplit("-", 1)[-1].isdigit() else None
        produce_calls.append({"url": url, "output_stem": output_stem, "index": index})
        if index is not None and index in fail_indexes:
            raise MediaFetchError(ErrorCode.MEDIA_UNAVAILABLE, detail="simulated dead track")
        progress.process("downloading")
        work_dir.mkdir(parents=True, exist_ok=True)
        target = work_dir / f"{output_stem or info.title}.mp3"
        target.write_bytes(b"mp3-payload")
        return ProducedMedia(path=target, filename=target.name)

    monkeypatch.setattr(MediaAnalyzer, "analyze_sync", fake_analyze)
    monkeypatch.setattr(YtDlpService, "download_stream", fake_download_stream)
    monkeypatch.setattr(FFmpegService, "probe", lambda self, force=False: _FFmpegStatusStub())
    monkeypatch.setattr(FFmpegService, "convert_audio", fake_convert_audio)
    if patch_produce:
        monkeypatch.setattr(MediaDownloader, "produce", fake_produce)

    return {"calls": calls, "analyze_calls": analyze_calls, "produce_calls": produce_calls}


async def _wait(manager, job, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if job.status.is_terminal:
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"job {job.id} did not finish: {job.status}")


async def _wait_playlist(manager, playlist_id: str, timeout: float = 10.0):
    deadline = time.monotonic() + timeout
    status = manager.playlist_status(playlist_id)
    while time.monotonic() < deadline:
        status = manager.playlist_status(playlist_id)
        if not any(
            track.status in {"queued", "analyzing", "downloading", "processing"}
            for track in status.tracks
        ):
            return status
        await asyncio.sleep(0.02)
    return status


# --------------------------------------------------------------------------- #
# TEST 1 - a single SoundCloud track finishes exactly once
# --------------------------------------------------------------------------- #
async def test_single_soundcloud_track_completes_once(
    job_manager, offline_url_validation, monkeypatch
) -> None:
    records = install_pipeline_stubs(monkeypatch)

    job = job_manager.create_job(
        DownloadRequest(
            url=SOUNDCLOUD_TRACK,
            format_id="bestaudio/best",
            media_type="audio",
            output_format="mp3",
            audio_bitrate=192,
        )
    )
    job_manager.submit(job)
    await _wait(job_manager, job)

    assert job.status is JobStatus.COMPLETED, job.error
    assert job.progress == 100.0
    assert len(records["calls"]) == 1, "a finished transfer must never start another attempt"
    assert job.filename and job.filename.endswith(".mp3")


# --------------------------------------------------------------------------- #
# TEST 2 - a dead temporary media URL retries in a bounded way
# --------------------------------------------------------------------------- #
async def test_failed_transfer_retries_bounded_then_succeeds(
    job_manager, offline_url_validation, monkeypatch
) -> None:
    records = install_pipeline_stubs(monkeypatch, fail_times=2)

    job = job_manager.create_job(
        DownloadRequest(url=SOUNDCLOUD_TRACK, format_id="bestaudio/best", media_type="audio",
                        output_format="mp3", audio_bitrate=192)
    )
    job_manager.submit(job)
    await _wait(job_manager, job)

    assert job.status is JobStatus.COMPLETED, job.error
    assert len(records["calls"]) == 3, "two failures plus one success"
    # Every retry re-extracts a fresh URL instead of replaying the dead one.
    assert len(records["analyze_calls"]) >= 3


async def test_failed_transfer_stops_after_max_retries(
    job_manager, offline_url_validation, monkeypatch
) -> None:
    max_retries = job_manager.settings.download_max_retries
    records = install_pipeline_stubs(monkeypatch, fail_times=99)

    job = job_manager.create_job(
        DownloadRequest(url=SOUNDCLOUD_TRACK, format_id="bestaudio/best", media_type="audio",
                        output_format="mp3", audio_bitrate=192)
    )
    job_manager.submit(job)
    await _wait(job_manager, job)

    assert job.status is JobStatus.FAILED
    assert job.error_code == ErrorCode.DOWNLOAD_FAILED.value
    assert len(records["calls"]) == max_retries + 1, "the retry loop must be bounded"
    # One initial analysis plus one refresh per retry.
    assert len(records["analyze_calls"]) == max_retries + 1


def test_progress_bridge_handles_finished_once_and_ignores_postprocessing() -> None:
    events: list[tuple[int, int | None]] = []
    bridge = _ProgressBridge(lambda d, t, s, e: events.append((d, t)))

    bridge.hook({"status": "downloading", "downloaded_bytes": 762, "total_bytes": 9906})
    assert bridge.restarts == 0

    # The CDN ignores the resume request and the transfer starts over.
    bridge.hook({"status": "downloading", "downloaded_bytes": 0, "total_bytes": 9906})
    assert bridge.restarts == 1

    bridge.hook({"status": "finished", "total_bytes": 2048, "downloaded_bytes": 2048})
    finished_events = len(events)
    assert bridge.finished_bytes == 2048

    # A duplicate finish, a retry event and a postprocessing stage are all
    # *not* new downloads and must emit nothing.
    bridge.hook({"status": "finished", "total_bytes": 2048, "downloaded_bytes": 2048})
    bridge.hook({"status": "retrying"})
    bridge.hook({"status": "postprocessing"})
    assert len(events) == finished_events, "postprocessing must not look like progress"
    assert bridge.retries == 1

    # A genuine restart is reported honestly, but it is still the same job.
    bridge.hook({"status": "downloading", "downloaded_bytes": 10, "total_bytes": None})
    assert len(events) == finished_events + 1


# --------------------------------------------------------------------------- #
# TEST 3 - playlist analysis returns a playlist, not its first entry
# --------------------------------------------------------------------------- #
def test_playlist_analysis_returns_every_entry() -> None:
    from app.api.analyze import to_analyze_response

    response = to_analyze_response(soundcloud_playlist(12), _StubAnalyzer())

    assert response.type == "playlist"
    assert response.title == "The Royal Concept EP"
    assert response.entry_count == 12
    assert len(response.entries) == 12
    assert [entry.index for entry in response.entries] == list(range(1, 13))
    assert response.formats == []


# --------------------------------------------------------------------------- #
# TEST 4/5 - only the selected playlist tracks download
# --------------------------------------------------------------------------- #
async def test_playlist_selection_downloads_only_selected_tracks(
    job_manager, offline_url_validation, monkeypatch
) -> None:
    records = install_pipeline_stubs(monkeypatch, patch_produce=True)

    playlist = job_manager.create_playlist_job(
        PlaylistDownloadRequest(url=SOUNDCLOUD_SET, entry_indexes=[2], media_type="audio",
                                output_format="mp3", audio_bitrate=128)
    )
    job_manager.submit_playlist(playlist)
    status = await _wait_playlist(job_manager, playlist.id)

    assert status.status == "completed"
    assert status.total_count == 1
    assert [track.index for track in status.tracks] == [2]
    assert len(records["produce_calls"]) == 1


async def test_playlist_multiple_selection_downloads_only_those(
    job_manager, offline_url_validation, monkeypatch
) -> None:
    records = install_pipeline_stubs(monkeypatch, patch_produce=True)

    playlist = job_manager.create_playlist_job(
        PlaylistDownloadRequest(url=SOUNDCLOUD_SET, entry_indexes=[1, 3], media_type="audio",
                                output_format="mp3", audio_bitrate=128)
    )
    job_manager.submit_playlist(playlist)
    status = await _wait_playlist(job_manager, playlist.id)

    assert status.status == "completed"
    assert [track.index for track in status.tracks] == [1, 3]
    assert len(records["produce_calls"]) == 2
    stems = sorted(record["output_stem"] for record in records["produce_calls"])
    assert stems == ["01 - Track 1", "03 - Track 3"]


def test_playlist_rejects_an_empty_selection(
    job_manager, offline_url_validation, monkeypatch
) -> None:
    install_pipeline_stubs(monkeypatch, patch_produce=True)

    with pytest.raises(MediaFetchError) as excinfo:
        job_manager.create_playlist_job(
            PlaylistDownloadRequest(url=SOUNDCLOUD_SET, entry_indexes=[], all_entries=False)
        )
    assert excinfo.value.code is ErrorCode.INVALID_URL


def test_playlist_rejects_a_single_media_url(
    job_manager, offline_url_validation, monkeypatch
) -> None:
    install_pipeline_stubs(monkeypatch, patch_produce=True)

    with pytest.raises(MediaFetchError) as excinfo:
        job_manager.create_playlist_job(
            PlaylistDownloadRequest(url=SOUNDCLOUD_TRACK, all_entries=True)
        )
    assert excinfo.value.code is ErrorCode.INVALID_URL


# --------------------------------------------------------------------------- #
# TEST 6 - the whole playlist is processed when asked for
# --------------------------------------------------------------------------- #
async def test_download_entire_playlist(job_manager, offline_url_validation, monkeypatch) -> None:
    records = install_pipeline_stubs(monkeypatch, patch_produce=True)

    playlist = job_manager.create_playlist_job(
        PlaylistDownloadRequest(url=SOUNDCLOUD_SET, all_entries=True, media_type="audio",
                                output_format="mp3", audio_bitrate=128)
    )
    job_manager.submit_playlist(playlist)
    status = await _wait_playlist(job_manager, playlist.id)

    assert status.total_count == PLAYLIST_SIZE
    assert status.status == "completed"
    assert status.progress == 100.0
    assert len(records["produce_calls"]) == PLAYLIST_SIZE


# --------------------------------------------------------------------------- #
# TEST 7 - a failing track does not stop the others
# --------------------------------------------------------------------------- #
async def test_playlist_with_one_failed_track_reports_partial(
    job_manager, offline_url_validation, monkeypatch
) -> None:
    install_pipeline_stubs(monkeypatch, patch_produce=True, fail_indexes={2})

    playlist = job_manager.create_playlist_job(
        PlaylistDownloadRequest(url=SOUNDCLOUD_SET, all_entries=True, media_type="audio",
                                output_format="mp3", audio_bitrate=128)
    )
    job_manager.submit_playlist(playlist)
    status = await _wait_playlist(job_manager, playlist.id)

    assert status.status == "partial"
    assert status.completed_count == PLAYLIST_SIZE - 1
    assert status.failed_count == 1
    assert 0 < status.progress < 100
    assert [track.index for track in status.tracks if track.status == "failed"] == [2]


# --------------------------------------------------------------------------- #
# TEST 8/9/10 - single URLs keep their existing behaviour
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("extractor", "source", "url"),
    [
        ("Youtube", "YouTube", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
        ("Instagram", "Instagram", "https://www.instagram.com/reel/abc123/"),
        ("Facebook", "Facebook", "https://www.facebook.com/watch/?v=123456"),
    ],
)
def test_single_source_urls_stay_single(extractor, source, url) -> None:
    from app.api.analyze import to_analyze_response
    from app.utils.media import parse_media_info

    payload = {
        "id": "abc",
        "title": "Example",
        "extractor_key": extractor,
        "duration": 30,
        "formats": [
            {
                "format_id": "18",
                "ext": "mp4",
                "vcodec": "avc1.42001E",
                "acodec": "mp4a.40.2",
                "height": 360,
                "filesize": 1_000_000,
                "url": "https://cdn.example.com/18.mp4",
                "protocol": "https",
            }
        ],
    }
    response = to_analyze_response(parse_media_info(payload, url=url), _StubAnalyzer())

    assert response.type == "single"
    assert response.source == source
    assert response.entry_count == 0
    assert response.entries == []
    assert response.formats


def test_one_entry_playlist_is_treated_as_a_single_item() -> None:
    """Archive.org models a single-file item as a one-entry playlist."""
    from app.api.analyze import to_analyze_response
    from app.services.ytdlp_service import _collapse_single_entry
    from app.utils.media import parse_media_info

    payload = {
        "_type": "playlist",
        "id": "ElephantsDream",
        "title": "Elephants Dream",
        "extractor_key": "archive.org",
        "entries": [
            {
                "id": "ed",
                "format_id": "http-512kb",
                "title": "Elephants Dream",
                "ext": "mp4",
                "url": "https://archive.org/download/ElephantsDream/ed.mp4",
                "vcodec": "h264",
                "acodec": "aac",
                "width": 1024,
                "height": 512,
            }
        ],
    }

    collapsed = _collapse_single_entry(payload)
    assert collapsed.get("_type") is None

    info = parse_media_info(collapsed, url="https://archive.org/details/ElephantsDream")
    response = to_analyze_response(info, _StubAnalyzer())

    assert response.type == "single"
    assert response.formats
    assert response.title == "Elephants Dream"


def test_single_url_creates_exactly_one_job(
    job_manager, offline_url_validation, monkeypatch
) -> None:
    install_pipeline_stubs(monkeypatch)

    job = job_manager.create_job(
        DownloadRequest(url=SOUNDCLOUD_TRACK, format_id="bestaudio/best", media_type="audio",
                        output_format="mp3", audio_bitrate=192)
    )

    assert job.parent_id is None
    assert len(job_manager.list_jobs()) == 1
    assert len(job_manager.list_playlists()) == 0


# --------------------------------------------------------------------------- #
# error classification (Vimeo / rate limit / server error)
# --------------------------------------------------------------------------- #
def test_vimeo_account_restriction_gets_a_specific_message() -> None:
    error = Exception("ERROR: This video is only available to Vimeo users. Use --username to log in")
    mapped = map_ytdlp_error(error, url="https://vimeo.com/12345")

    assert mapped.code is ErrorCode.PRIVATE_CONTENT
    assert mapped.message == VIMEO_ACCOUNT_MESSAGE


def test_non_account_vimeo_failure_is_not_private_content() -> None:
    mapped = map_ytdlp_error(Exception("ERROR: HTTP Error 404: Not Found"), url="https://vimeo.com/9")

    assert mapped.code is ErrorCode.MEDIA_UNAVAILABLE


def test_rate_limit_and_server_errors_are_distinguished() -> None:
    assert map_ytdlp_error(Exception("HTTP Error 429: Too Many Requests")).code is ErrorCode.RATE_LIMITED
    assert map_ytdlp_error(Exception("HTTP Error 503: Service Unavailable")).code is ErrorCode.SERVER_ERROR


def test_permanent_failures_are_never_retried() -> None:
    from app.services.downloader import _is_retryable

    assert _is_retryable(MediaFetchError(ErrorCode.DOWNLOAD_FAILED)) is True
    assert _is_retryable(MediaFetchError(ErrorCode.MEDIA_UNAVAILABLE)) is True
    assert _is_retryable(MediaFetchError(ErrorCode.PRIVATE_CONTENT)) is False
    assert _is_retryable(MediaFetchError(ErrorCode.UNSUPPORTED_SOURCE)) is False
    assert _is_retryable(MediaFetchError(ErrorCode.FORMAT_UNAVAILABLE)) is False

"""The Media Analyzer.

Decides what a URL actually is:

1. validate it (SSRF guard),
2. inspect the HTTP headers - if it is a plain media file, describe it directly,
3. otherwise hand it to yt-dlp and report whatever the extraction engine finds.

Nothing here is site specific. If the installed yt-dlp supports a platform, it
works; if it does not, a clean ``UNSUPPORTED_SOURCE`` is returned.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from threading import Event

from app.models.media import MediaInfo
from app.models.schemas import MediaFormat, OutputOptions
from app.services.cache import AnalysisCache
from app.services.direct_downloader import DirectDownloader, DirectProbe
from app.services.ffmpeg_service import FFmpegService
from app.services.ytdlp_service import YtDlpService
from app.utils.errors import ErrorCode, MediaFetchError
from app.utils.media import human_size
from app.utils.security import safe_url_for_logging, validate_public_url

logger = logging.getLogger("mediafetch.analyzer")

DEFAULT_VIDEO_CONTAINERS = ["mp4", "mkv", "webm"]
DEFAULT_AUDIO_CONTAINERS = ["original", "mp3", "m4a", "opus"]
DEFAULT_AUDIO_BITRATES = [128, 192, 256, 320]


def title_from_filename(filename: str) -> str:
    """``my-great_clip.mp4`` -> ``My Great Clip``."""
    stem = Path(filename).stem
    cleaned = stem.replace("_", " ").replace("-", " ").strip()
    cleaned = " ".join(cleaned.split())
    if not cleaned:
        return "Direct media file"
    return cleaned[:1].upper() + cleaned[1:]


class MediaAnalyzer:
    """Analyse media URLs using the direct probe and yt-dlp."""

    def __init__(
        self,
        *,
        ytdlp: YtDlpService,
        direct: DirectDownloader,
        ffmpeg: FFmpegService,
        cache: AnalysisCache,
        max_url_length: int = 2048,
        playlist_max_entries: int = 500,
        playlist_metadata_limit: int = 100,
    ) -> None:
        self.ytdlp = ytdlp
        self.direct = direct
        self.ffmpeg = ffmpeg
        self.cache = cache
        self.max_url_length = max_url_length
        self.playlist_max_entries = playlist_max_entries
        self.playlist_metadata_limit = playlist_metadata_limit

    # ------------------------------------------------------------------ API
    def analyze_sync(self, url: str, *, cancel_event: Event | None = None) -> MediaInfo:
        """Blocking analysis; call from a worker thread or ``asyncio.to_thread``."""
        started = time.monotonic()
        validated = validate_public_url(url, max_length=self.max_url_length)
        normalized = validated.url

        cached = self.cache.get(normalized)
        if cached is not None:
            logger.debug("analysis cache hit", extra={"domain": safe_url_for_logging(normalized)})
            return cached

        probe = self._probe_direct(normalized)
        if probe is not None:
            info = self._describe_direct(probe)
        else:
            info = self.ytdlp.analyze(
                normalized,
                max_url_length=self.max_url_length,
                cancel_event=cancel_event,
                max_playlist_entries=self.playlist_max_entries,
                playlist_metadata_limit=self.playlist_metadata_limit,
            )

        info.warnings.extend(self._environment_warnings(info))
        self.cache.put(normalized, info)

        logger.info(
            "analyzed url",
            extra={
                "operation": "analyze",
                "domain": safe_url_for_logging(normalized),
                "status": "ok" if info.formats else "no-formats",
                "duration": round(time.monotonic() - started, 3),
            },
        )
        return info

    def output_options(self) -> OutputOptions:
        """What the client may offer, based on server capabilities."""
        status = self.ffmpeg.probe()
        if status.available:
            return OutputOptions(
                video_containers=list(DEFAULT_VIDEO_CONTAINERS),
                audio_containers=list(DEFAULT_AUDIO_CONTAINERS),
                audio_bitrates=list(DEFAULT_AUDIO_BITRATES),
                ffmpeg_available=True,
            )
        return OutputOptions(
            video_containers=["original"],
            audio_containers=["original"],
            audio_bitrates=[],
            ffmpeg_available=False,
            ffmpeg_hint=status.hint,
        )

    # -------------------------------------------------------------- internals
    def _probe_direct(self, url: str) -> DirectProbe | None:
        try:
            return self.direct.probe(url, max_url_length=self.max_url_length)
        except MediaFetchError as exc:
            if exc.code in {ErrorCode.INVALID_URL, ErrorCode.BLOCKED_TARGET}:
                raise
            logger.info(
                "direct probe failed, falling back to extraction",
                extra={
                    "operation": "probe",
                    "domain": safe_url_for_logging(url),
                    "error_type": exc.code.value,
                },
            )
            return None
        except Exception as exc:  # pragma: no cover - defensive
            logger.info(
                "direct probe errored, falling back to extraction",
                extra={"error_type": type(exc).__name__},
            )
            return None

    def _describe_direct(self, probe: DirectProbe) -> MediaInfo:
        extension = probe.extension or ""
        suffix = f" {extension.upper()}" if extension else ""
        size_text = human_size(probe.content_length)
        note = "Fetched directly over HTTP"
        if size_text:
            note += f" ({size_text})"
        if probe.accept_ranges:
            note += " - resumable"

        original = MediaFormat(
            format_id="direct",
            label=f"Original{suffix}",
            kind=probe.kind,  # type: ignore[arg-type]
            ext=extension or None,
            resolution=None,
            filesize=probe.content_length,
            has_video=probe.kind == "video",
            has_audio=True,
            requires_merge=False,
            container=extension or None,
            note=note,
            recommended=True,
        )

        formats: list[MediaFormat] = [original]

        # A direct video file can still have its audio track extracted, but only
        # when FFmpeg is present.
        if probe.kind == "video" and self.ffmpeg.available:
            formats.append(
                MediaFormat(
                    format_id="direct-audio",
                    label="Audio track",
                    kind="audio",
                    ext=extension or None,
                    resolution=None,
                    filesize=None,
                    has_video=False,
                    has_audio=True,
                    requires_merge=False,
                    container=extension or None,
                    note="Extract the audio track from the original file",
                    recommended=True,
                )
            )

        return MediaInfo(
            url=probe.url,
            source="Direct link",
            title=title_from_filename(probe.filename),
            formats=formats,
            thumbnail=None,
            duration=None,
            uploader=None,
            description=None,
            is_live=False,
            direct=True,
            webpage_url=probe.final_url,
            ext=extension or None,
            content_type=probe.content_type,
            filesize=probe.content_length,
        )

    def _environment_warnings(self, info: MediaInfo) -> list[str]:
        warnings: list[str] = []
        needs_ffmpeg = any(fmt.requires_merge for fmt in info.formats)
        if needs_ffmpeg and not self.ffmpeg.available:
            warnings.append(
                "Some high quality variants need FFmpeg to merge separate video and "
                "audio streams. FFmpeg is not installed on this server, so those "
                "variants cannot be produced."
            )
        return warnings

"""Media production pipeline.

Turns a validated request plus its analysis result into a single file on disk:

* direct media URLs are streamed with the HTTP downloader,
* extracted media is fetched as one or more streams and, when necessary,
  merged / remuxed / converted with FFmpeg.

FFmpeg is only invoked when it is genuinely required: a muxed format in the
requested container is downloaded and handed over untouched.
"""

from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Callable

from app.config import Settings
from app.models.media import MediaInfo
from app.services.direct_downloader import DirectDownloader
from app.services.ffmpeg_service import FFmpegService, container_supports
from app.services.ytdlp_service import YtDlpService, build_download_plan
from app.utils.errors import DownloadCancelledError, ErrorCode, MediaFetchError
from app.utils.filenames import build_output_filename, unique_path

logger = logging.getLogger("mediafetch.downloader")

DownloadCallback = Callable[[int, int | None, float | None, int | None], None]
ProcessCallback = Callable[[str], None]
RetryCallback = Callable[[int, int], None]
InfoRefresher = Callable[[], MediaInfo | None]

# Failures that are worth another attempt with a freshly extracted URL. A
# successful transfer never reaches this set: the retry loop returns first.
_RETRYABLE_CODES = frozenset(
    {
        ErrorCode.DOWNLOAD_FAILED,
        ErrorCode.MEDIA_UNAVAILABLE,
        ErrorCode.SERVER_ERROR,
        ErrorCode.PROCESSING_FAILED,
    }
)

AUDIO_CONTAINERS = frozenset({"mp3", "m4a", "opus", "aac", "ogg", "flac", "wav"})

# Containers whose audio track can be pulled out into these formats.
_FALLBACK_AUDIO_CONTAINER = "m4a"

# Extension -> most likely codec, used to decide whether a plain stream copy
# can land in the requested container.
_EXTENSION_VIDEO_CODEC: dict[str, str] = {
    "mp4": "avc1",
    "m4v": "avc1",
    "mov": "avc1",
    "webm": "vp9",
    "mkv": "h264",
    "flv": "h264",
    "ts": "h264",
}

_EXTENSION_AUDIO_CODEC: dict[str, str] = {
    "m4a": "aac",
    "aac": "aac",
    "mp3": "mp3",
    "opus": "opus",
    "ogg": "vorbis",
    "oga": "vorbis",
    "weba": "opus",
    "webm": "opus",
    "flac": "flac",
    "wav": "pcm",
}


@dataclass
class TransferProgress:
    """Callbacks used to report real transfer and processing progress."""

    on_download: DownloadCallback | None = None
    on_process: ProcessCallback | None = None
    on_retry: RetryCallback | None = None

    def download(self, downloaded: int, total: int | None, speed: float | None, eta: int | None) -> None:
        if self.on_download is not None:
            self.on_download(downloaded, total, speed, eta)

    def process(self, label: str) -> None:
        if self.on_process is not None:
            self.on_process(label)

    def retry(self, attempt: int, max_retries: int) -> None:
        """Report that a transfer is being retried (never a new download)."""
        if self.on_retry is not None:
            self.on_retry(attempt, max_retries)


@dataclass
class ProducedMedia:
    """The finished file handed back to the job manager."""

    path: Path
    filename: str
    quality_label: str | None = None
    display_label: str | None = None


def container_matches(path: Path, container: str) -> bool:
    return path.suffix.lower().lstrip(".") == container.lower().lstrip(".")


def _is_retryable(error: MediaFetchError) -> bool:
    """True for transient failures that a fresh attempt could recover from.

    Permanent outcomes (private/DRM content, unsupported sources, a missing
    format, an oversized file, a cancellation) are never retried.
    """
    return error.code in _RETRYABLE_CODES


class MediaDownloader:
    """Produce a single downloadable file for a job."""

    def __init__(
        self,
        *,
        settings: Settings,
        ytdlp: YtDlpService,
        direct: DirectDownloader,
        ffmpeg: FFmpegService,
    ) -> None:
        self.settings = settings
        self.ytdlp = ytdlp
        self.direct = direct
        self.ffmpeg = ffmpeg

    # ------------------------------------------------------------------ API
    def produce(
        self,
        *,
        url: str,
        info: MediaInfo,
        work_dir: Path,
        format_id: str,
        media_type: str,
        output_format: str | None,
        audio_bitrate: int | None,
        progress: TransferProgress,
        cancel_event: Event | None = None,
        refresh_info: InfoRefresher | None = None,
        output_stem: str | None = None,
    ) -> ProducedMedia:
        """Download and post-process the requested media."""
        work_dir.mkdir(parents=True, exist_ok=True)

        if info.direct:
            path, suffix, display = self._produce_direct(
                url=url,
                info=info,
                work_dir=work_dir,
                media_type=media_type,
                output_format=output_format,
                audio_bitrate=audio_bitrate,
                progress=progress,
                cancel_event=cancel_event,
                refresh_info=refresh_info,
            )
        else:
            path, suffix, display = self._produce_extracted(
                url=url,
                info=info,
                work_dir=work_dir,
                format_id=format_id,
                media_type=media_type,
                output_format=output_format,
                audio_bitrate=audio_bitrate,
                progress=progress,
                cancel_event=cancel_event,
                refresh_info=refresh_info,
            )

        extension = path.suffix.lstrip(".") or "bin"
        # Playlist tracks get a stable, collision-free name such as
        # "01 - Track Name.mp3" instead of the quality suffix.
        filename = build_output_filename(
            output_stem or info.title,
            extension,
            quality_label=None if output_stem else suffix,
        )
        final_path = unique_path(self.settings.download_dir / work_dir.name, filename)

        if path.resolve() != final_path.resolve():
            final_path.parent.mkdir(parents=True, exist_ok=True)
            if final_path.exists():
                final_path.unlink()
            try:
                shutil.move(str(path), str(final_path))
            except OSError:
                shutil.copy2(path, final_path)
                path.unlink(missing_ok=True)

        logger.info(
            "media produced",
            extra={
                "operation": "download",
                "status": "completed",
                "bytes": final_path.stat().st_size if final_path.exists() else 0,
                "domain": info.source,
            },
        )
        return ProducedMedia(
            path=final_path,
            filename=final_path.name,
            quality_label=suffix,
            display_label=display,
        )

    # -------------------------------------------------------------- direct
    def _produce_direct(
        self,
        *,
        url: str,
        info: MediaInfo,
        work_dir: Path,
        media_type: str,
        output_format: str | None,
        audio_bitrate: int | None,
        progress: TransferProgress,
        cancel_event: Event | None,
        refresh_info: InfoRefresher | None = None,
    ) -> tuple[Path, str | None, str | None]:
        probe = self.direct.probe(url, max_url_length=self.settings.max_url_length)
        extension = (
            (probe.extension if probe else None) or info.ext or "bin"
        ).lower()

        source = work_dir / f"source.{extension}"
        progress.process("downloading")

        self._download_direct_with_retries(
            url=url,
            source=source,
            progress=progress,
            cancel_event=cancel_event,
            refresh_info=refresh_info,
        )

        requires_extraction = media_type == "audio" and info.get_format("direct-audio") is not None
        if not requires_extraction:
            return source, None, None

        container = self._resolve_audio_container(output_format, extension)
        if container == extension:
            return source, None, container.upper()

        if not self.ffmpeg.available:
            raise MediaFetchError(
                ErrorCode.FFMPEG_UNAVAILABLE,
                "Extracting audio from this file requires FFmpeg, which is not installed "
                "on the server.",
            )

        progress.process("converting audio")
        target = work_dir / f"audio.{container}"
        self.ffmpeg.convert_audio(
            source,
            target,
            container=container,
            bitrate=audio_bitrate,
            cancel_event=cancel_event,
        )
        source.unlink(missing_ok=True)

        suffix = f"{container.upper()}"
        display = f"{container.upper()}{f' {audio_bitrate}kbps' if audio_bitrate else ''}"
        return target, suffix, display

    def _resolve_audio_container(self, output_format: str | None, source_extension: str) -> str:
        """Pick a real audio container for a direct download."""
        candidate = (output_format or "original").strip().lower().lstrip(".")
        if not candidate or candidate in {"original", "auto", "best"}:
            if source_extension in AUDIO_CONTAINERS:
                return source_extension
            # The source is a video container: "original" has no meaning when
            # extracting audio, so use a broadly compatible default.
            return _FALLBACK_AUDIO_CONTAINER
        if candidate == source_extension:
            return source_extension
        if candidate not in AUDIO_CONTAINERS:
            raise MediaFetchError(
                ErrorCode.FORMAT_UNAVAILABLE,
                f"The audio format '{output_format}' is not supported.",
                detail=f"unsupported audio container: {output_format}",
            )
        return candidate

    # ------------------------------------------------------------ transfers
    def _download_stream_with_retries(
        self,
        *,
        url: str,
        request,
        work_dir: Path,
        base_bytes: int,
        expected_total: int | None,
        progress: TransferProgress,
        cancel_event: Event | None,
        refresh_info: InfoRefresher | None,
        extra_options: dict,
    ) -> Path:
        """Download one stream with a bounded, honest retry policy.

        Each attempt is a fresh yt-dlp run, which re-resolves the temporary
        media URL instead of replaying a stale one. The loop returns on the
        first success, so a finished transfer is never retried, and the attempt
        count is capped by ``download_max_retries``.
        """
        max_retries = max(0, int(self.settings.download_max_retries))
        attempts = max_retries + 1

        for attempt in range(1, attempts + 1):
            try:
                path = self.ytdlp.download_stream(
                    url=url,
                    selector=request.selector,
                    work_dir=work_dir,
                    prefix=request.role,
                    cancel_event=cancel_event,
                    on_progress=progress.download,
                    base_bytes=base_bytes,
                    expected_total=expected_total,
                    extra_options=extra_options,
                )
                if attempt > 1:
                    logger.info(
                        "download succeeded after retry",
                        extra={
                            "operation": "download",
                            "status": "completed",
                            "detail": f"attempt {attempt}/{attempts}",
                        },
                    )
                return path
            except DownloadCancelledError:
                raise
            except MediaFetchError as exc:
                if attempt >= attempts or not _is_retryable(exc):
                    raise
                logger.warning(
                    "download attempt failed, retrying with a fresh extraction",
                    extra={
                        "operation": "download",
                        "status": "retrying",
                        "error_code": exc.code.value,
                        "detail": f"attempt {attempt}/{attempts}: {exc.detail[:200]}",
                    },
                )
                self._clear_attempt_files(work_dir, request.role)
                progress.retry(attempt, max_retries)
                self._refresh_analysis(refresh_info)

        raise MediaFetchError(  # pragma: no cover - the loop always returns or raises
            ErrorCode.DOWNLOAD_FAILED,
            "MediaFetch could not download this media.",
            detail=f"exhausted {attempts} attempts for selector {request.selector!r}",
        )

    def _download_direct_with_retries(
        self,
        *,
        url: str,
        source: Path,
        progress: TransferProgress,
        cancel_event: Event | None,
        refresh_info: InfoRefresher | None,
    ) -> int:
        """Stream a direct URL with the same bounded retry policy."""
        max_retries = max(0, int(self.settings.download_max_retries))
        attempts = max_retries + 1

        for attempt in range(1, attempts + 1):
            try:
                return self.direct.download(
                    url,
                    source,
                    on_progress=progress.download,
                    cancel_event=cancel_event,
                    max_bytes=self.settings.max_file_size,
                    max_url_length=self.settings.max_url_length,
                )
            except DownloadCancelledError:
                raise
            except MediaFetchError as exc:
                if attempt >= attempts or not _is_retryable(exc):
                    raise
                logger.warning(
                    "direct download failed, retrying with a fresh extraction",
                    extra={
                        "operation": "download",
                        "status": "retrying",
                        "error_code": exc.code.value,
                        "detail": f"attempt {attempt}/{attempts}: {exc.detail[:200]}",
                    },
                )
                source.unlink(missing_ok=True)
                progress.retry(attempt, max_retries)
                self._refresh_analysis(refresh_info)

        return 0  # pragma: no cover - the loop always returns or raises

    @staticmethod
    def _refresh_analysis(refresh_info: InfoRefresher | None) -> None:
        """Drop the cached analysis so the next attempt resolves fresh URLs.

        The analysis cache may hold temporary media links; a retry must never
        replay one, so it is invalidated and the URL re-resolved.
        """
        if refresh_info is None:
            return
        try:
            refresh_info()
        except MediaFetchError:
            pass

    @staticmethod
    def _clear_attempt_files(work_dir: Path, prefix: str) -> None:
        """Remove partial output from a failed attempt before retrying."""
        for pattern in (f"{prefix}.*", f"{prefix}.*.part", f"{prefix}.*.ytdl"):
            for leftover in work_dir.glob(pattern):
                if leftover.is_file():
                    leftover.unlink(missing_ok=True)

    # ----------------------------------------------------------- extracted
    def _produce_extracted(
        self,
        *,
        url: str,
        info: MediaInfo,
        work_dir: Path,
        format_id: str,
        media_type: str,
        output_format: str | None,
        audio_bitrate: int | None,
        progress: TransferProgress,
        cancel_event: Event | None,
        refresh_info: InfoRefresher | None = None,
    ) -> tuple[Path, str | None, str | None]:
        plan = build_download_plan(
            media_info=info,
            format_id=format_id,
            media_type=media_type,
            output_format=output_format,
            audio_bitrate=audio_bitrate,
        )

        if (plan.needs_merge or plan.needs_conversion or plan.delegate_to_ytdlp) and not (
            self.ffmpeg.available
        ):
            raise MediaFetchError(
                ErrorCode.FFMPEG_UNAVAILABLE,
                "This quality needs FFmpeg to combine or convert streams, but FFmpeg is "
                "not installed on the server. Pick a ready-made format instead.",
                detail="ffmpeg missing while plan requires processing",
            )

        expected_total = self._estimate_total(info, format_id, plan)
        progress.process("downloading")

        extra_options = (
            {"merge_output_format": plan.merge_output_format}
            if plan.merge_output_format
            else None
        )

        downloaded_paths: dict[str, Path] = {}
        base = 0
        for request in plan.streams:
            path = self._download_stream_with_retries(
                url=url,
                request=request,
                work_dir=work_dir,
                base_bytes=base,
                expected_total=expected_total,
                progress=progress,
                cancel_event=cancel_event,
                refresh_info=refresh_info,
                extra_options=extra_options,
            )
            downloaded_paths[request.role] = path
            base += path.stat().st_size

        current = downloaded_paths["media"]

        if plan.needs_merge:
            audio_path = downloaded_paths.get("audio")
            if audio_path is None:
                raise MediaFetchError(
                    ErrorCode.DOWNLOAD_FAILED,
                    "The audio stream needed to complete this download was not produced.",
                    detail="merge planned but no audio stream downloaded",
                )
            progress.process("merging video and audio")
            current = self._merge_streams(
                current, audio_path, plan.container, cancel_event=cancel_event
            )

        if plan.target_kind == "audio":
            return self._finish_audio(
                current=current,
                work_dir=work_dir,
                plan=plan,
                info=info,
                format_id=format_id,
                audio_bitrate=audio_bitrate,
                progress=progress,
                cancel_event=cancel_event,
            )

        if not container_matches(current, plan.container):
            progress.process(f"remuxing to {plan.container.upper()}")
            target = work_dir / f"remux.{plan.container}"
            current = self.ffmpeg.remux_video(
                current, target, container=plan.container, cancel_event=cancel_event
            )

        fmt = info.get_format(format_id)
        suffix = f"{fmt.height}p" if fmt and fmt.height else plan.container.upper()
        display = (
            f"{fmt.height}p {plan.container.upper()}"
            if fmt and fmt.height
            else plan.container.upper()
        )
        return current, suffix, display

    def _finish_audio(
        self,
        *,
        current: Path,
        work_dir: Path,
        plan,
        info: MediaInfo,
        format_id: str,
        audio_bitrate: int | None,
        progress: TransferProgress,
        cancel_event: Event | None,
    ) -> tuple[Path, str | None, str | None]:
        container = plan.container
        if container == "original" or container_matches(current, container):
            fmt = info.get_format(format_id)
            return current, None, fmt.label if fmt else "Audio"

        if not self.ffmpeg.available:
            raise MediaFetchError(
                ErrorCode.FFMPEG_UNAVAILABLE,
                "Converting audio requires FFmpeg, which is not installed on the server.",
            )

        progress.process(f"converting audio to {container.upper()}")
        target = work_dir / f"audio.{container}"
        self.ffmpeg.convert_audio(
            current,
            target,
            container=container,
            bitrate=audio_bitrate,
            cancel_event=cancel_event,
        )
        current.unlink(missing_ok=True)

        suffix = f"{container.upper()}"
        display = f"{container.upper()}{f' {audio_bitrate}kbps' if audio_bitrate else ''}"
        return target, suffix, display

    # -------------------------------------------------------------- helpers
    def _merge_streams(
        self, video: Path, audio: Path, container: str, *, cancel_event: Event | None
    ) -> Path:
        """Merge two streams, remuxing when the target container needs it."""
        video_ext = video.suffix.lower().lstrip(".")
        audio_ext = audio.suffix.lower().lstrip(".")

        # Matroska stores anything, so a stream copy always works there. For
        # every other container, check whether the codecs can live in it.
        direct_copy = container == "mkv" or container_supports(
            container,
            _EXTENSION_VIDEO_CODEC.get(video_ext, "h264"),
            _EXTENSION_AUDIO_CODEC.get(audio_ext, "aac"),
        )

        if direct_copy:
            target = video.with_name(f"merged.{container}")
            return self.ffmpeg.merge_video_audio(
                video, audio, target, container=container, cancel_event=cancel_event
            )

        # Merge into Matroska (accepts any codec with -c copy), then remux.
        intermediate = video.with_name("merged.mkv")
        self.ffmpeg.merge_video_audio(
            video, audio, intermediate, container="mkv", cancel_event=cancel_event
        )
        if container == "mkv":
            return intermediate

        target = video.with_name(f"merged.{container}")
        return self.ffmpeg.remux_video(
            intermediate, target, container=container, cancel_event=cancel_event
        )

    @staticmethod
    def _estimate_total(info: MediaInfo, format_id: str, plan) -> int | None:
        total = 0
        media_format = info.get_format(format_id)
        audio_format = info.best_audio()
        for request in plan.streams:
            if request.role == "audio":
                if audio_format is not None:
                    total += audio_format.filesize or 0
            elif media_format is not None:
                total += media_format.filesize or 0
        return total or None

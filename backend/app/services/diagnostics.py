"""Startup validation and health reporting."""

from __future__ import annotations

import logging
import os
import platform
import sys
import uuid
from pathlib import Path

from app.config import Settings
from app.models.schemas import HealthResponse
from app.services.ffmpeg_service import (
    FFMPEG_INSTALL_HINT,
    FFPROBE_MISSING_WARNING,
    FFmpegService,
)
from app.services.job_manager import DownloadJobManager
from app.services.ytdlp_service import YtDlpService

logger = logging.getLogger("mediafetch.startup")

MINIMUM_PYTHON = (3, 12)


def check_download_dir(path: Path) -> tuple[bool, str | None]:
    """Create the download directory and prove it is writable."""
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, f"cannot create {path}: {type(exc).__name__}: {exc}"

    probe = path / f".mediafetch-write-test-{uuid.uuid4().hex[:8]}"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True, None
    except OSError as exc:
        return False, f"cannot write to {path}: {type(exc).__name__}: {exc}"


def validate_environment(
    settings: Settings,
    ytdlp: YtDlpService,
    ffmpeg: FFmpegService,
) -> tuple[list[str], list[str]]:
    """Check the runtime prerequisites.

    Returns ``(errors, warnings)``. Errors are fatal for some features but are
    logged rather than raised so the API can still report a useful ``/api/health``.
    """
    errors: list[str] = []
    warnings: list[str] = []

    if sys.version_info < MINIMUM_PYTHON:
        errors.append(
            f"Python {MINIMUM_PYTHON[0]}.{MINIMUM_PYTHON[1]}+ is required, "
            f"found {platform.python_version()}."
        )

    if not ytdlp.available:
        errors.append(
            "yt-dlp is not available, so no platform sources can be analysed. "
            "Install it with: pip install -r backend/requirements.txt"
        )

    if settings.effective_ffmpeg_location:
        configured = Path(settings.effective_ffmpeg_location)
        if not configured.exists():
            warnings.append(
                f"FFMPEG_LOCATION is set to '{configured}', which does not exist."
            )
        elif configured.is_dir() and not any(
            (configured / name).is_file() for name in ("ffmpeg", "ffmpeg.exe")
        ):
            warnings.append(
                f"FFMPEG_LOCATION is set to '{configured}', which does not contain "
                "`ffmpeg` or `ffmpeg.exe`; falling back to PATH detection."
            )

    ffmpeg_status = ffmpeg.probe()
    if not ffmpeg_status.available:
        errors.append(FFMPEG_INSTALL_HINT)
    elif not ffmpeg_status.ffprobe_path:
        warnings.append(FFPROBE_MISSING_WARNING)

    writable, detail = check_download_dir(settings.download_dir)
    if not writable:
        errors.append(f"The download directory is not usable: {detail}")

    if settings.max_concurrent_downloads > 4:
        warnings.append(
            f"MAX_CONCURRENT_DOWNLOADS={settings.max_concurrent_downloads} is high; "
            "bandwidth and CPU may suffer."
        )

    if settings.max_file_size == 0:
        warnings.append("MAX_FILE_SIZE=0 means no application-level size limit is enforced.")

    if not settings.cors_origin_list:
        warnings.append("CORS_ORIGINS is empty; browser clients on other origins will be blocked.")

    return errors, warnings


def log_startup_report(
    settings: Settings,
    ytdlp: YtDlpService,
    ffmpeg: FFmpegService,
) -> tuple[list[str], list[str]]:
    """Write the startup diagnostics to the log."""
    errors, warnings = validate_environment(settings, ytdlp, ffmpeg)

    ytdlp_status = ytdlp.status
    ffmpeg_status = ffmpeg.probe()

    logger.info(
        "startup validation",
        extra={
            "operation": "startup",
            "status": "ok" if not errors else "degraded",
            "python_version": platform.python_version(),
            "yt_dlp_version": ytdlp_status.version,
            "ffmpeg_version": ffmpeg_status.version,
            "ffprobe_version": ffmpeg_status.ffprobe_version,
            "download_dir": str(settings.download_dir),
            "os": os.name,
        },
    )

    for warning in warnings:
        logger.warning("startup warning", extra={"operation": "startup", "detail": warning})

    for error in errors:
        # Deliberately loud: these are the actionable setup problems.
        logger.error("STARTUP ERROR: %s", error, extra={"operation": "startup"})

    return errors, warnings


def collect_health(
    settings: Settings,
    ytdlp: YtDlpService,
    ffmpeg: FFmpegService,
    jobs: DownloadJobManager,
) -> HealthResponse:
    """Build the ``GET /api/health`` payload."""
    ytdlp_status = ytdlp.status
    ffmpeg_status = ffmpeg.probe()
    writable, detail = check_download_dir(settings.download_dir)
    errors, warnings = validate_environment(settings, ytdlp, ffmpeg)
    stats = jobs.stats()

    if not writable and detail:
        warnings.append(detail)

    return HealthResponse(
        api=True,
        yt_dlp=ytdlp_status.available,
        ffmpeg=ffmpeg_status.available,
        ffprobe=bool(ffmpeg_status.ffprobe_path),
        version=settings.app_name,
        yt_dlp_version=ytdlp_status.version,
        ffmpeg_version=ffmpeg_status.version,
        ffprobe_version=ffmpeg_status.ffprobe_version,
        download_dir=str(settings.download_dir),
        download_dir_writable=writable,
        active_downloads=stats.active,
        queued_downloads=stats.queued,
        max_concurrent_downloads=settings.max_concurrent_downloads,
        python_version=platform.python_version(),
        warnings=[*errors, *warnings],
    )

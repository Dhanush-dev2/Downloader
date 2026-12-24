"""Settings endpoints.

Server-side values (download directory, limits, TTLs) come from the
environment and are read-only at runtime. The user preferences stored here are
non-secret UI defaults kept in memory for the lifetime of the process.
"""

from __future__ import annotations

import logging
import threading

from fastapi import APIRouter

from app.deps import get_ffmpeg_service, get_settings_dep, get_ytdlp_service
from app.models.schemas import SettingsResponse, SettingsUpdate

logger = logging.getLogger("mediafetch.api.settings")

router = APIRouter(tags=["settings"])

_lock = threading.Lock()
_preferences: dict[str, str] = {
    "preferred_video_format": "mp4",
    "preferred_audio_format": "mp3",
    "default_quality": "best",
}


def _snapshot() -> SettingsResponse:
    settings = get_settings_dep()
    with _lock:
        prefs = dict(_preferences)

    return SettingsResponse(
        app_name=settings.app_name,
        download_dir=str(settings.download_dir),
        download_dir_is_default=settings.download_dir.name == "downloads",
        temp_file_ttl=settings.temp_file_ttl,
        cleanup_interval_seconds=settings.cleanup_interval_seconds,
        max_concurrent_downloads=settings.max_concurrent_downloads,
        rate_limit_per_minute=settings.rate_limit_per_minute,
        max_file_size=settings.max_file_size,
        max_url_length=settings.max_url_length,
        cors_origins=settings.cors_origin_list,
        ffmpeg_available=get_ffmpeg_service().available,
        yt_dlp_available=get_ytdlp_service().available,
        preferred_video_format=prefs["preferred_video_format"],
        preferred_audio_format=prefs["preferred_audio_format"],
        default_quality=prefs["default_quality"],
    )


@router.get(
    "/settings",
    response_model=SettingsResponse,
    summary="Read settings",
    description=(
        "Returns the effective server configuration. The download directory lives "
        "on the server, not in the browser."
    ),
)
async def read_settings() -> SettingsResponse:
    return _snapshot()


@router.patch(
    "/settings",
    response_model=SettingsResponse,
    summary="Update preferences",
    description="Stores non-secret UI defaults. Environment-backed settings cannot be changed here.",
)
async def update_settings(payload: SettingsUpdate) -> SettingsResponse:
    with _lock:
        for key in ("preferred_video_format", "preferred_audio_format", "default_quality"):
            value = getattr(payload, key)
            if value:
                _preferences[key] = value.strip().lower()

    logger.info("settings updated", extra={"operation": "settings", "status": "ok"})
    return _snapshot()

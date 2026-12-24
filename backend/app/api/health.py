"""Health and readiness endpoints."""

from __future__ import annotations

from fastapi import APIRouter

from app.deps import get_ffmpeg_service, get_job_manager, get_settings_dep, get_ytdlp_service
from app.models.schemas import HealthResponse
from app.services.diagnostics import collect_health

router = APIRouter(tags=["system"])


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Service health",
    description=(
        "Reports whether the API, yt-dlp and FFmpeg are available, whether the "
        "download directory is writable and how many jobs are currently running."
    ),
)
async def health() -> HealthResponse:
    return collect_health(
        get_settings_dep(),
        get_ytdlp_service(),
        get_ffmpeg_service(),
        get_job_manager(),
    )

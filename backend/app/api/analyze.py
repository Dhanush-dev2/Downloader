"""``POST /api/analyze`` - inspect a public media URL."""

from __future__ import annotations

import asyncio
import logging
import time

from fastapi import APIRouter, Request

from app.deps import (
    get_analysis_semaphore,
    get_analyze_limiter,
    get_analyzer,
)
from app.middleware import client_ip
from app.models.media import MediaInfo
from app.models.schemas import (
    AnalyzeRequest,
    AnalyzeResponse,
    ErrorResponse,
    PlaylistEntryResponse,
)
from app.utils.errors import ErrorCode, MediaFetchError
from app.utils.rate_limit import enforce_rate_limit
from app.utils.security import safe_url_for_logging

logger = logging.getLogger("mediafetch.api.analyze")

router = APIRouter(tags=["media"])


def to_analyze_response(info: MediaInfo, analyzer) -> AnalyzeResponse:
    return AnalyzeResponse(
        type="playlist" if info.is_playlist else "single",
        url=info.url,
        source=info.source,
        title=info.title,
        thumbnail=info.thumbnail,
        duration=info.duration,
        uploader=info.uploader,
        description=info.description,
        is_live=info.is_live,
        direct=info.direct,
        webpage_url=info.webpage_url,
        formats=info.formats,
        options=analyzer.output_options(),
        warnings=info.warnings,
        entry_count=info.entry_count,
        entries=[
            PlaylistEntryResponse(
                index=entry.index,
                id=entry.id,
                url=entry.url,
                title=entry.title,
                duration=entry.duration,
                thumbnail=entry.thumbnail,
                uploader=entry.uploader,
            )
            for entry in info.entries
        ],
    )


@router.post(
    "/analyze",
    response_model=AnalyzeResponse,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid or blocked URL"},
        422: {"model": ErrorResponse, "description": "Unsupported source or bad request"},
        429: {"model": ErrorResponse, "description": "Rate limited"},
        502: {"model": ErrorResponse, "description": "Media unavailable upstream"},
    },
    summary="Analyze a media URL",
    description=(
        "Validates the URL, checks whether it points directly at a media file, "
        "and otherwise extracts real metadata and the available formats with "
        "yt-dlp. Format identifiers returned here are the ones accepted by "
        "`POST /api/download`."
    ),
)
async def analyze(payload: AnalyzeRequest, request: Request) -> AnalyzeResponse:
    await enforce_rate_limit(get_analyze_limiter(), f"analyze:{client_ip(request)}")

    analyzer = get_analyzer()
    started = time.monotonic()

    # Extractions are blocking, so they run in a thread pool. The semaphore
    # bounds how many run at once; further requests wait their turn.
    async with get_analysis_semaphore():
        info = await asyncio.to_thread(analyzer.analyze_sync, payload.url)

    logger.info(
        "analyze request served",
        extra={
            "operation": "analyze",
            "domain": safe_url_for_logging(payload.url),
            "status": "ok",
            "duration": round(time.monotonic() - started, 3),
            "format_count": len(info.formats),
        },
    )

    if info.is_playlist:
        if not info.entries:
            raise MediaFetchError(
                ErrorCode.MEDIA_UNAVAILABLE,
                "No playable entries were found in this playlist.",
                detail=f"empty playlist for {info.source}",
            )
        return to_analyze_response(info, analyzer)

    if not info.formats:
        raise _no_formats(info)

    return to_analyze_response(info, analyzer)


def _no_formats(info: MediaInfo) -> MediaFetchError:
    return MediaFetchError(
        ErrorCode.MEDIA_UNAVAILABLE,
        "No downloadable formats were found for this URL.",
        detail=f"empty format list for {info.source}",
    )

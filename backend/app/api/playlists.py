"""Playlist download endpoints.

A playlist is a **parent job** with one child job per selected track:

* ``POST   /api/playlist/download``            - create the parent + children
* ``GET    /api/playlist/{playlist_id}/status`` - aggregate + per-track progress
* ``DELETE /api/playlist/{playlist_id}``        - cancel every track

Nothing here invents a playlist: the selection comes from the analysis, and the
client must say explicitly whether it wants individual tracks or the whole
list.
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Request, status

from app.deps import get_download_limiter, get_job_manager
from app.middleware import client_ip
from app.models.schemas import (
    ErrorResponse,
    PlaylistCreateResponse,
    PlaylistDownloadRequest,
    PlaylistStatusResponse,
)
from app.utils.rate_limit import enforce_rate_limit

logger = logging.getLogger("mediafetch.api.playlists")

router = APIRouter(tags=["playlists"])


@router.post(
    "/playlist/download",
    response_model=PlaylistCreateResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid URL or selection"},
        413: {"model": ErrorResponse, "description": "Too many tracks selected"},
        429: {"model": ErrorResponse, "description": "Rate limited"},
    },
    summary="Start a playlist download",
    description=(
        "Analyses a playlist URL and queues one child job per selected entry. "
        "Set `entry_indexes` for a subset or `all_entries` for the whole list; "
        "an empty selection is rejected so a playlist is never downloaded by "
        "accident."
    ),
)
async def create_playlist_download(
    payload: PlaylistDownloadRequest, request: Request
) -> PlaylistCreateResponse:
    await enforce_rate_limit(
        get_download_limiter(), f"playlist:{client_ip(request)}"
    )

    manager = get_job_manager()
    playlist = await asyncio.to_thread(manager.create_playlist_job, payload)
    manager.submit_playlist(playlist)

    return PlaylistCreateResponse(
        playlist_id=playlist.id,
        status=playlist.status.value,
        title=playlist.title,
        entry_count=len(playlist.child_ids),
        poll_url=f"/api/playlist/{playlist.id}/status",
    )


@router.get(
    "/playlist/{playlist_id}/status",
    response_model=PlaylistStatusResponse,
    responses={404: {"model": ErrorResponse, "description": "Unknown playlist job"}},
    summary="Playlist status",
    description=(
        "Overall playlist progress (finished tracks plus the running track) and "
        "the status of every selected track."
    ),
)
async def playlist_status(playlist_id: str) -> PlaylistStatusResponse:
    return get_job_manager().playlist_status(playlist_id)


@router.delete(
    "/playlist/{playlist_id}",
    response_model=PlaylistStatusResponse,
    responses={404: {"model": ErrorResponse, "description": "Unknown playlist job"}},
    summary="Cancel a playlist download",
    description="Cancels every track still running and deletes partial files.",
)
async def cancel_playlist(playlist_id: str) -> PlaylistStatusResponse:
    return get_job_manager().cancel_playlist(playlist_id)

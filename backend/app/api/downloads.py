"""Download job endpoints.

* ``POST   /api/download``                    - create a job (returns immediately)
* ``GET    /api/downloads``                   - in-memory history
* ``GET    /api/download/{id}/status``        - real progress
* ``GET    /api/download/{id}/file``          - streamed file response
* ``DELETE /api/download/{id}``               - cancel
* ``DELETE /api/history``                     - clear finished entries
"""

from __future__ import annotations

import logging
import mimetypes

from fastapi import APIRouter, Request, status
from starlette.responses import FileResponse

from app.deps import get_download_limiter, get_job_manager
from app.middleware import client_ip
from app.models.job import JobStatus
from app.models.schemas import (
    DownloadCreateResponse,
    DownloadRequest,
    ErrorResponse,
    HistoryResponse,
    JobStatusResponse,
)
from app.utils.errors import ErrorCode, MediaFetchError
from app.utils.filenames import content_disposition
from app.utils.rate_limit import enforce_rate_limit

logger = logging.getLogger("mediafetch.api.downloads")

router = APIRouter(tags=["downloads"])


def _error_code_from(value: str | None) -> ErrorCode:
    if not value:
        return ErrorCode.DOWNLOAD_FAILED
    try:
        return ErrorCode(value)
    except ValueError:
        return ErrorCode.SERVER_ERROR


@router.post(
    "/download",
    response_model=DownloadCreateResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid or blocked URL"},
        403: {"model": ErrorResponse, "description": "Private or DRM protected content"},
        429: {"model": ErrorResponse, "description": "Rate limited"},
    },
    summary="Start a download",
    description=(
        "Queues a background download job and returns its id immediately. Poll "
        "`/api/download/{download_id}/status` for real progress, then fetch "
        "`/api/download/{download_id}/file` once the job is `completed`."
    ),
)
async def create_download(payload: DownloadRequest, request: Request) -> DownloadCreateResponse:
    await enforce_rate_limit(get_download_limiter(), f"download:{client_ip(request)}")

    manager = get_job_manager()
    job = manager.create_job(payload)
    manager.submit(job)

    return DownloadCreateResponse(
        download_id=job.id,
        status=job.status.value,
        filename=job.filename,
        poll_url=f"/api/download/{job.id}/status",
    )


@router.get(
    "/downloads",
    response_model=HistoryResponse,
    summary="Download history",
    description="In-memory list of every job this process has handled, newest first.",
)
async def list_downloads() -> HistoryResponse:
    return get_job_manager().history()


@router.get(
    "/download/{download_id}/status",
    response_model=JobStatusResponse,
    responses={404: {"model": ErrorResponse, "description": "Unknown job"}},
    summary="Download status",
    description="Real progress reported by the transfer hooks. Poll this while the job is active.",
)
async def download_status(download_id: str) -> JobStatusResponse:
    return get_job_manager().get(download_id).to_public()


@router.get(
    "/download/{download_id}/file",
    response_class=FileResponse,
    responses={
        404: {"model": ErrorResponse, "description": "Unknown job"},
        409: {"model": ErrorResponse, "description": "Job not finished"},
        410: {"model": ErrorResponse, "description": "File expired"},
    },
    summary="Fetch the finished file",
    description=(
        "Streams the produced file to the browser. The file is written to disk by "
        "the worker and served with a sanitised `Content-Disposition` header."
    ),
)
async def download_file(download_id: str) -> FileResponse:
    manager = get_job_manager()
    job = manager.get(download_id)

    if job.is_downloadable and job.file_path is not None:
        filename = job.filename or job.file_path.name
        media_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        logger.info(
            "serving file",
            extra={
                "operation": "download",
                "job_id": job.id,
                "status": "completed",
                "bytes": job.total_bytes,
            },
        )
        return FileResponse(
            path=job.file_path,
            media_type=media_type,
            headers={
                "Content-Disposition": content_disposition(filename),
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    if job.status is JobStatus.COMPLETED:
        raise MediaFetchError(
            ErrorCode.FILE_EXPIRED,
            "This file is no longer available. Please download it again.",
            detail=f"file missing for job {job.id}",
        )
    if job.status is JobStatus.EXPIRED:
        raise MediaFetchError(ErrorCode.FILE_EXPIRED, detail=f"job {job.id} expired")
    if job.status is JobStatus.CANCELLED:
        raise MediaFetchError(
            ErrorCode.CANCELLED,
            "This download was cancelled.",
            detail=f"job {job.id} cancelled",
        )
    if job.status is JobStatus.FAILED:
        raise MediaFetchError(
            _error_code_from(job.error_code),
            job.error or None,
            detail=f"job {job.id} failed",
        )

    raise MediaFetchError(
        ErrorCode.FILE_NOT_READY,
        "The download is still in progress.",
        detail=f"job {job.id} is {job.status.value}",
    )


@router.delete(
    "/download/{download_id}",
    response_model=JobStatusResponse,
    responses={404: {"model": ErrorResponse, "description": "Unknown job"}},
    summary="Cancel a download",
    description="Signals the worker to stop, aborts FFmpeg and deletes partial files.",
)
async def cancel_download(download_id: str) -> JobStatusResponse:
    return get_job_manager().cancel(download_id).to_public()


@router.delete(
    "/history",
    response_model=HistoryResponse,
    summary="Clear finished history",
    description="Removes finished, failed and cancelled jobs from the in-memory history.",
)
async def clear_history() -> HistoryResponse:
    manager = get_job_manager()
    for job in manager.list_jobs():
        if job.status.is_terminal:
            manager.remove(job.id)
    for playlist in manager.list_playlists():
        if playlist.status.is_terminal:
            manager.remove_playlist(playlist.id)
    return manager.history()

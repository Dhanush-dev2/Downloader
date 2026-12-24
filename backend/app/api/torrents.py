"""Torrent endpoints.

* ``POST   /api/torrent/metadata``              - inspect a magnet link
* ``POST   /api/torrent/metadata/file``         - inspect an uploaded .torrent
* ``POST   /api/torrent/download``              - start a magnet download
* ``POST   /api/torrent/download/file``         - start an uploaded .torrent download
* ``GET    /api/torrent/{id}/status``           - real torrent progress
* ``POST   /api/torrent/{id}/pause``            - pause
* ``POST   /api/torrent/{id}/resume``           - resume
* ``DELETE /api/torrent/{id}``                  - cancel
* ``GET    /api/torrent/{id}/files/{index}``    - stream one selected file

Every torrent operation is delegated to the job manager / ``TorrentEngine``;
nothing here talks to ``libtorrent`` directly or builds a filesystem path from a
request parameter.
"""

from __future__ import annotations

import logging
import mimetypes

from fastapi import APIRouter, File, Form, Request, UploadFile, status
from starlette.responses import FileResponse

from app.deps import get_download_limiter, get_job_manager, get_settings_dep
from app.middleware import client_ip
from app.models.job import JobStatus, TorrentJob
from app.models.schemas import (
    ErrorResponse,
    TorrentCreateResponse,
    TorrentDownloadRequest,
    TorrentFileOption,
    TorrentMetadataRequest,
    TorrentMetadataResponse,
    TorrentStatusResponse,
)
from app.services.job_manager import DownloadJobManager
from app.services.torrent_engine import TorrentMetadata
from app.utils.errors import ErrorCode, MediaFetchError
from app.utils.filenames import content_disposition
from app.utils.rate_limit import enforce_rate_limit
from app.utils.security import validate_magnet_uri

logger = logging.getLogger("mediafetch.api.torrents")

router = APIRouter(tags=["torrents"])


# --------------------------------------------------------------------- helpers
def _require_torrents_enabled(manager: DownloadJobManager) -> None:
    """Fail clearly when an operator has not switched torrents on."""
    if not manager.torrent_engine.enabled:
        raise MediaFetchError(
            ErrorCode.UNSUPPORTED_SOURCE,
            "Torrent downloads are disabled on this server.",
            detail="TORRENT_ENABLED is false",
        )


async def _read_torrent_upload(file: UploadFile) -> bytes:
    """Read an uploaded .torrent, refusing anything over the configured cap."""
    limit = get_settings_dep().torrent_max_torrent_file_size
    data = await file.read(limit + 1)
    if not data:
        raise MediaFetchError(
            ErrorCode.INVALID_URL,
            "The uploaded .torrent file is empty.",
            detail="empty .torrent upload",
        )
    if len(data) > limit:
        raise MediaFetchError(
            ErrorCode.TOO_LARGE,
            f"A .torrent file may be at most {limit} bytes.",
            detail=f"received more than {limit} bytes",
        )
    return data


def _parse_file_indexes(raw: str) -> tuple[int, ...]:
    if not raw:
        raise MediaFetchError(
            ErrorCode.INVALID_URL,
            "Select at least one file to download.",
            detail="empty torrent file selection",
        )
    indexes: list[int] = []
    for part in raw.split(","):
        token = part.strip()
        if not token:
            continue
        try:
            indexes.append(int(token))
        except ValueError as exc:
            raise MediaFetchError(
                ErrorCode.INVALID_URL,
                "File indexes must be whole numbers.",
                detail=f"invalid file index {token!r}",
            ) from exc
    if not indexes:
        raise MediaFetchError(
            ErrorCode.INVALID_URL,
            "Select at least one file to download.",
            detail="empty torrent file selection",
        )
    return tuple(indexes)


def _metadata_response(metadata: TorrentMetadata) -> TorrentMetadataResponse:
    return TorrentMetadataResponse(
        info_hash=metadata.info_hash,
        name=metadata.name,
        total_size=metadata.total_size,
        file_count=metadata.file_count,
        files=[
            TorrentFileOption(
                index=entry.index,
                path=entry.path,
                size=entry.size,
                selectable=True,
            )
            for entry in metadata.files
        ],
    )


def _create_response(job: TorrentJob) -> TorrentCreateResponse:
    return TorrentCreateResponse(
        download_id=job.id,
        status=job.status.value,
        info_hash=job.info_hash or None,
        poll_url=f"/api/torrent/{job.id}/status",
    )


def _error_code_from(value: str | None) -> ErrorCode:
    if not value:
        return ErrorCode.DOWNLOAD_FAILED
    try:
        return ErrorCode(value)
    except ValueError:
        return ErrorCode.SERVER_ERROR


# -------------------------------------------------------------------- metadata
@router.post(
    "/torrent/metadata",
    response_model=TorrentMetadataResponse,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid magnet link"},
        413: {"model": ErrorResponse, "description": "Torrent limits exceeded"},
        422: {"model": ErrorResponse, "description": "Torrents disabled"},
        429: {"model": ErrorResponse, "description": "Rate limited"},
        502: {"model": ErrorResponse, "description": "Metadata could not be resolved"},
    },
    summary="Inspect a magnet link",
    description=(
        "Resolves a torrent's name, total size and file list without downloading "
        "anything. File indexes are returned for the client to select from."
    ),
)
async def torrent_metadata(
    payload: TorrentMetadataRequest, request: Request
) -> TorrentMetadataResponse:
    await enforce_rate_limit(get_download_limiter(), f"torrent:{client_ip(request)}")

    manager = get_job_manager()
    _require_torrents_enabled(manager)

    magnet = validate_magnet_uri(payload.url)
    metadata = await manager.probe_torrent(magnet=magnet)
    return _metadata_response(metadata)


@router.post(
    "/torrent/metadata/file",
    response_model=TorrentMetadataResponse,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid .torrent file"},
        413: {"model": ErrorResponse, "description": "Torrent limits exceeded"},
        422: {"model": ErrorResponse, "description": "Torrents disabled"},
        429: {"model": ErrorResponse, "description": "Rate limited"},
    },
    summary="Inspect an uploaded .torrent file",
    description="Resolves metadata from a `multipart/form-data` .torrent upload.",
)
async def torrent_metadata_file(
    request: Request, file: UploadFile = File(...)
) -> TorrentMetadataResponse:
    await enforce_rate_limit(get_download_limiter(), f"torrent:{client_ip(request)}")

    manager = get_job_manager()
    _require_torrents_enabled(manager)

    data = await _read_torrent_upload(file)
    metadata = await manager.probe_torrent(torrent_data=data)
    return _metadata_response(metadata)


# -------------------------------------------------------------------- download
@router.post(
    "/torrent/download",
    response_model=TorrentCreateResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid magnet or empty selection"},
        413: {"model": ErrorResponse, "description": "Too many or too-large files selected"},
        422: {"model": ErrorResponse, "description": "Torrents disabled"},
        429: {"model": ErrorResponse, "description": "Rate limited"},
    },
    summary="Start a torrent download from a magnet link",
    description=(
        "Queues a torrent job with an explicit file selection. An empty "
        "selection is rejected so a torrent is never downloaded in full by "
        "accident. Poll `/api/torrent/{download_id}/status` for progress."
    ),
)
async def create_torrent_download(
    payload: TorrentDownloadRequest, request: Request
) -> TorrentCreateResponse:
    await enforce_rate_limit(get_download_limiter(), f"torrent:{client_ip(request)}")

    manager = get_job_manager()
    _require_torrents_enabled(manager)

    job = TorrentJob(url=payload.url, file_indexes=tuple(payload.file_indexes))
    manager.create_torrent_job(job)
    manager.submit_torrent(job)
    return _create_response(job)


@router.post(
    "/torrent/download/file",
    response_model=TorrentCreateResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid .torrent or empty selection"},
        413: {"model": ErrorResponse, "description": "Too many or too-large files selected"},
        422: {"model": ErrorResponse, "description": "Torrents disabled"},
        429: {"model": ErrorResponse, "description": "Rate limited"},
    },
    summary="Start a torrent download from an uploaded .torrent",
    description=(
        "Accepts a `multipart/form-data` upload with the `.torrent` file and a "
        "comma-separated `file_indexes` selection."
    ),
)
async def create_torrent_download_file(
    request: Request,
    file: UploadFile = File(...),
    file_indexes: str = Form(""),
) -> TorrentCreateResponse:
    await enforce_rate_limit(get_download_limiter(), f"torrent:{client_ip(request)}")

    manager = get_job_manager()
    _require_torrents_enabled(manager)

    data = await _read_torrent_upload(file)
    indexes = _parse_file_indexes(file_indexes)

    job = TorrentJob(url="torrent:upload", file_indexes=indexes, torrent_data=data)
    manager.create_torrent_job(job)
    manager.submit_torrent(job)
    return _create_response(job)


# ---------------------------------------------------------------- status/control
@router.get(
    "/torrent/{download_id}/status",
    response_model=TorrentStatusResponse,
    responses={404: {"model": ErrorResponse, "description": "Unknown torrent job"}},
    summary="Torrent status",
    description=(
        "Real torrent progress: state, bytes, rates, peers, seeds and per-file "
        "progress for the selected files."
    ),
)
async def torrent_status(download_id: str) -> TorrentStatusResponse:
    return get_job_manager().torrent_status(download_id)


@router.post(
    "/torrent/{download_id}/pause",
    response_model=TorrentStatusResponse,
    responses={
        404: {"model": ErrorResponse, "description": "Unknown torrent job"},
        409: {"model": ErrorResponse, "description": "Torrent already finished"},
    },
    summary="Pause a torrent",
    description="Pauses the underlying torrent without discarding its files.",
)
async def pause_torrent(download_id: str) -> TorrentStatusResponse:
    return get_job_manager().pause_torrent(download_id).to_public()


@router.post(
    "/torrent/{download_id}/resume",
    response_model=TorrentStatusResponse,
    responses={
        404: {"model": ErrorResponse, "description": "Unknown torrent job"},
        409: {"model": ErrorResponse, "description": "Torrent already finished"},
    },
    summary="Resume a torrent",
    description="Resumes a torrent previously paused through this API.",
)
async def resume_torrent(download_id: str) -> TorrentStatusResponse:
    return get_job_manager().resume_torrent(download_id).to_public()


@router.delete(
    "/torrent/{download_id}",
    response_model=TorrentStatusResponse,
    responses={404: {"model": ErrorResponse, "description": "Unknown torrent job"}},
    summary="Cancel a torrent",
    description="Stops the torrent, detaches its handle and deletes partial files.",
)
async def cancel_torrent(download_id: str) -> TorrentStatusResponse:
    return get_job_manager().cancel_torrent(download_id).to_public()


@router.get(
    "/torrent/{download_id}/files/{file_index}",
    response_class=FileResponse,
    responses={
        404: {"model": ErrorResponse, "description": "Unknown job or unselected file"},
        409: {"model": ErrorResponse, "description": "Torrent not finished"},
        410: {"model": ErrorResponse, "description": "File expired"},
    },
    summary="Fetch one finished torrent file",
    description=(
        "Streams a single selected file. The on-disk path is rebuilt from the "
        "job's sanitised relative path, so a request can never escape the "
        "torrent's working directory."
    ),
)
async def download_torrent_file(download_id: str, file_index: int) -> FileResponse:
    manager = get_job_manager()
    job = manager.get_torrent(download_id)

    if job.status is JobStatus.CANCELLED:
        raise MediaFetchError(
            ErrorCode.CANCELLED,
            "This torrent download was cancelled.",
            detail=f"torrent {job.id} cancelled",
        )
    if job.status is JobStatus.FAILED:
        raise MediaFetchError(
            _error_code_from(job.error_code),
            job.error or None,
            detail=f"torrent {job.id} failed",
        )
    if job.status is JobStatus.EXPIRED:
        raise MediaFetchError(ErrorCode.FILE_EXPIRED, detail=f"torrent {job.id} expired")
    if not job.status.is_terminal:
        raise MediaFetchError(
            ErrorCode.FILE_NOT_READY,
            "The torrent is still in progress.",
            detail=f"torrent {job.id} is {job.status.value}",
        )
    if not job.is_downloadable:
        raise MediaFetchError(
            ErrorCode.FILE_EXPIRED,
            "This file is no longer available. Please download it again.",
            detail=f"files missing for torrent {job.id}",
        )

    path, filename = manager.torrent_file(download_id, file_index)
    if not path.exists():
        raise MediaFetchError(
            ErrorCode.FILE_EXPIRED,
            "This file is no longer available. Please download it again.",
            detail=f"missing torrent file {file_index}",
        )

    media_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    logger.info(
        "serving torrent file",
        extra={
            "operation": "download",
            "job_id": job.id,
            "status": "completed",
            "file_index": file_index,
        },
    )
    return FileResponse(
        path=path,
        media_type=media_type,
        headers={
            "Content-Disposition": content_disposition(filename),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )

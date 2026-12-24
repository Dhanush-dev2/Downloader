"""Pydantic models describing the MediaFetch HTTP contract."""

from app.models.job import DownloadJob, JobStatus, TorrentFile, TorrentJob
from app.models.schemas import (
    AnalyzeRequest,
    AnalyzeResponse,
    DownloadCreateResponse,
    DownloadRequest,
    HealthResponse,
    HistoryItem,
    HistoryResponse,
    JobStatusResponse,
    MediaFormat,
    OutputOptions,
    SettingsResponse,
    SettingsUpdate,
    TorrentFileStatus,
    TorrentStatusResponse,
)

__all__ = [
    "AnalyzeRequest",
    "AnalyzeResponse",
    "DownloadCreateResponse",
    "DownloadJob",
    "DownloadRequest",
    "HealthResponse",
    "HistoryItem",
    "HistoryResponse",
    "JobStatus",
    "JobStatusResponse",
    "MediaFormat",
    "OutputOptions",
    "SettingsResponse",
    "SettingsUpdate",
    "TorrentFile",
    "TorrentFileStatus",
    "TorrentJob",
    "TorrentStatusResponse",
]

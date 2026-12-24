"""Request and response schemas for the MediaFetch API."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

MediaKind = Literal["video", "audio"]
MediaTarget = Literal["single", "playlist"]


class AnalyzeRequest(BaseModel):
    """Body of ``POST /api/analyze``."""

    model_config = ConfigDict(
        json_schema_extra={"example": {"url": "https://example.com/video"}}
    )

    url: str = Field(min_length=4, max_length=8192, description="Public media URL")


class MediaFormat(BaseModel):
    """One selectable rendition, derived from real extraction data."""

    format_id: str = Field(description="Identifier understood by the extractor")
    label: str = Field(description="Short human label, e.g. '1080p MP4'")
    kind: MediaKind
    ext: str | None = None
    resolution: str | None = Field(default=None, description="e.g. 1920x1080")
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    vcodec: str | None = None
    acodec: str | None = None
    filesize: int | None = Field(default=None, description="Bytes, when reported")
    tbr: float | None = Field(default=None, description="Total bitrate, kbit/s")
    abr: float | None = Field(default=None, description="Audio bitrate, kbit/s")
    vbr: float | None = Field(default=None, description="Video bitrate, kbit/s")
    has_video: bool = False
    has_audio: bool = False
    requires_merge: bool = Field(
        default=False, description="True when FFmpeg must combine video with a separate audio stream"
    )
    container: str | None = Field(default=None, description="Container the source stream uses")
    note: str | None = None
    recommended: bool = False


class OutputOptions(BaseModel):
    """Output choices the client is allowed to offer."""

    video_containers: list[str] = Field(default_factory=lambda: ["mp4", "mkv", "webm"])
    audio_containers: list[str] = Field(default_factory=lambda: ["original", "mp3", "m4a", "opus"])
    audio_bitrates: list[int] = Field(default_factory=lambda: [128, 192, 256, 320])
    ffmpeg_available: bool = False
    ffmpeg_hint: str | None = None


class PlaylistEntryResponse(BaseModel):
    """One analysed playlist track. Metadata only - nothing was downloaded."""

    index: int = Field(description="1-based position inside the playlist")
    id: str | None = None
    url: str = Field(description="Page URL of the track, used when downloading it")
    title: str
    duration: int | None = None
    thumbnail: str | None = None
    uploader: str | None = None


class AnalyzeResponse(BaseModel):
    """Body of a successful ``POST /api/analyze``."""

    success: bool = True
    type: MediaTarget = Field(
        default="single",
        description="'single' for one media item, 'playlist' for a collection",
    )
    url: str
    source: str
    title: str
    thumbnail: str | None = None
    duration: int | None = None
    uploader: str | None = None
    description: str | None = None
    is_live: bool = False
    direct: bool = Field(default=False, description="True for plain HTTP media files")
    webpage_url: str | None = None
    formats: list[MediaFormat] = Field(default_factory=list)
    options: OutputOptions = Field(default_factory=OutputOptions)
    warnings: list[str] = Field(default_factory=list)
    # Playlist payload - populated only when ``type == "playlist"``.
    entry_count: int = 0
    entries: list[PlaylistEntryResponse] = Field(default_factory=list)


class DownloadRequest(BaseModel):
    """Body of ``POST /api/download``."""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "url": "https://example.com/video",
                "format_id": "137",
                "media_type": "video",
                "output_format": "mp4",
            }
        }
    )

    url: str = Field(min_length=4, max_length=8192)
    format_id: str = Field(min_length=1, max_length=200)
    media_type: MediaKind = "video"
    output_format: str = Field(default="mp4", max_length=16)
    audio_bitrate: int | None = Field(default=None, ge=64, le=320)
    quality_label: str | None = Field(default=None, max_length=40)

    @field_validator("output_format")
    @classmethod
    def _lower_format(cls, value: str) -> str:
        return value.strip().lower()


class DownloadCreateResponse(BaseModel):
    """Body of a successful ``POST /api/download``."""

    success: bool = True
    download_id: str
    status: str
    filename: str | None = None
    poll_url: str | None = None


class PlaylistDownloadRequest(BaseModel):
    """Body of ``POST /api/playlist/download``.

    The client must be explicit: either pick entry indexes or set
    ``all_entries``. An empty selection is rejected, so a playlist download can
    never silently fall back to "just the first track" or "everything".
    """

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "url": "https://soundcloud.com/artist/sets/album",
                "entry_indexes": [1, 2, 3],
                "media_type": "audio",
                "output_format": "mp3",
                "audio_bitrate": 192,
            }
        }
    )

    url: str = Field(min_length=4, max_length=8192)
    entry_indexes: list[int] = Field(default_factory=list)
    all_entries: bool = False
    media_type: MediaKind = "audio"
    output_format: str = Field(default="mp3", max_length=16)
    audio_bitrate: int | None = Field(default=None, ge=64, le=320)
    quality_label: str | None = Field(default=None, max_length=40)
    format_id: str | None = Field(default=None, max_length=200)

    @field_validator("output_format")
    @classmethod
    def _lower_format(cls, value: str) -> str:
        return value.strip().lower()


class PlaylistCreateResponse(BaseModel):
    """Body of a successful ``POST /api/playlist/download``."""

    success: bool = True
    playlist_id: str
    status: str
    title: str
    entry_count: int
    poll_url: str | None = None


class PlaylistTrackStatus(BaseModel):
    """Per-track status inside a playlist job."""

    index: int
    download_id: str
    title: str
    status: str
    progress: float = 0.0
    downloaded_bytes: int = 0
    total_bytes: int | None = None
    filename: str | None = None
    duration: int | None = None
    downloadable: bool = False
    error: str | None = None
    error_code: str | None = None


class PlaylistStatusResponse(BaseModel):
    """Body of ``GET /api/playlist/{playlist_id}/status``."""

    success: bool = True
    playlist_id: str
    status: str
    title: str
    source: str | None = None
    thumbnail: str | None = None
    media_type: str | None = None
    output_format: str | None = None
    quality_label: str | None = None
    # Overall progress = finished tracks + the running track's own progress.
    progress: float = 0.0
    total_count: int = 0
    completed_count: int = 0
    failed_count: int = 0
    cancelled_count: int = 0
    active_count: int = 0
    current_index: int | None = None
    current_title: str | None = None
    current_progress: float = 0.0
    tracks: list[PlaylistTrackStatus] = Field(default_factory=list)
    error: str | None = None
    error_code: str | None = None
    created_at: datetime
    completed_at: datetime | None = None
    expires_at: datetime | None = None


class JobStatusResponse(BaseModel):
    """Body of ``GET /api/download/{download_id}/status``."""

    success: bool = True
    download_id: str
    status: str
    progress: float = Field(default=0.0, ge=0.0, le=100.0)
    speed: str | None = Field(default=None, description="Pre-formatted, e.g. '4.8 MB/s'")
    speed_bytes: float | None = None
    eta: int | None = Field(default=None, description="Seconds remaining")
    downloaded_bytes: int = 0
    total_bytes: int | None = None
    filename: str | None = None
    title: str
    source: str | None = None
    media_type: str | None = None
    output_format: str | None = None
    quality_label: str | None = None
    thumbnail: str | None = None
    duration: int | None = None
    error: str | None = None
    error_code: str | None = None
    created_at: datetime
    completed_at: datetime | None = None
    expires_at: datetime | None = None


class TorrentFileStatus(BaseModel):
    """One file inside a torrent job, as tracked by the job manager."""

    index: int
    path: str = Field(description="Sanitised, job-relative POSIX path")
    size: int = 0
    downloaded: int = 0
    selected: bool = False


class TorrentStatusResponse(BaseModel):
    """Body of ``GET /api/torrent/{download_id}/status``."""

    success: bool = True
    download_id: str
    status: str
    download_type: str = "torrent"
    info_hash: str = ""
    title: str
    source: str | None = None
    total_size: int = 0
    downloaded_bytes: int = 0
    progress: float = Field(default=0.0, ge=0.0, le=100.0)
    speed: float | None = Field(default=None, description="Bytes per second")
    eta: int | None = Field(default=None, description="Seconds remaining")
    peers: int = 0
    seeds: int = 0
    upload_rate: int = 0
    download_rate: int = 0
    file_count: int = 0
    selected_count: int = 0
    files: list[TorrentFileStatus] = Field(default_factory=list)
    paused: bool = False
    downloadable: bool = False
    error: str | None = None
    error_code: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    expires_at: datetime | None = None


class TorrentMetadataRequest(BaseModel):
    """Body of ``POST /api/torrent/metadata`` (magnet link)."""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {"url": "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567"}
        }
    )

    url: str = Field(min_length=4, max_length=8192, description="Magnet URI")


class TorrentFileOption(BaseModel):
    """One selectable file advertised by a torrent's metadata."""

    index: int = Field(description="0-based file index used for selection")
    path: str = Field(description="Sanitised, job-relative POSIX path")
    size: int = 0
    selectable: bool = Field(default=True, description="Whether the file may be selected")


class TorrentMetadataResponse(BaseModel):
    """Body of a successful torrent metadata probe. Nothing has been downloaded."""

    success: bool = True
    info_hash: str
    name: str
    total_size: int = 0
    file_count: int = 0
    files: list[TorrentFileOption] = Field(default_factory=list)


class TorrentDownloadRequest(BaseModel):
    """Body of ``POST /api/torrent/download`` (magnet link + explicit selection)."""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "url": "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567",
                "file_indexes": [0, 2],
            }
        }
    )

    url: str = Field(min_length=4, max_length=8192, description="Magnet URI")
    # Explicit only. An empty selection is rejected, never read as "everything".
    file_indexes: list[int] = Field(default_factory=list)


class TorrentCreateResponse(BaseModel):
    """Body of a successful ``POST /api/torrent/download``."""

    success: bool = True
    download_id: str
    status: str
    info_hash: str | None = None
    poll_url: str | None = None


class HistoryItem(BaseModel):
    """One row of the download history."""

    download_id: str
    title: str
    source: str | None = None
    media_type: str | None = None
    output_format: str | None = None
    quality_label: str | None = None
    status: str
    progress: float = 0.0
    filesize: int | None = None
    created_at: datetime
    completed_at: datetime | None = None
    expires_at: datetime | None = None
    downloadable: bool = False
    error: str | None = None


class HistoryResponse(BaseModel):
    """Body of ``GET /api/downloads``."""

    success: bool = True
    items: list[HistoryItem] = Field(default_factory=list)
    total: int = 0


class HealthDependency(BaseModel):
    name: str
    available: bool
    detail: str | None = None


class HealthResponse(BaseModel):
    """Body of ``GET /api/health``."""

    api: bool = True
    yt_dlp: bool = False
    ffmpeg: bool = False
    ffprobe: bool = False
    version: str | None = None
    yt_dlp_version: str | None = None
    ffmpeg_version: str | None = None
    ffprobe_version: str | None = None
    download_dir: str | None = None
    download_dir_writable: bool = False
    active_downloads: int = 0
    queued_downloads: int = 0
    max_concurrent_downloads: int = 2
    python_version: str | None = None
    warnings: list[str] = Field(default_factory=list)


class SettingsResponse(BaseModel):
    """Server-side configuration shown on the Settings page."""

    success: bool = True
    app_name: str
    download_dir: str
    download_dir_is_default: bool
    temp_file_ttl: int
    cleanup_interval_seconds: int
    max_concurrent_downloads: int
    rate_limit_per_minute: int
    max_file_size: int
    max_url_length: int
    cors_origins: list[str]
    ffmpeg_available: bool
    yt_dlp_available: bool
    preferred_video_format: str = "mp4"
    preferred_audio_format: str = "mp3"
    default_quality: str = "best"


class SettingsUpdate(BaseModel):
    """Client-side preferences. These are non-secret and browser-scoped."""

    preferred_video_format: str | None = Field(default=None, max_length=16)
    preferred_audio_format: str | None = Field(default=None, max_length=16)
    default_quality: str | None = Field(default=None, max_length=32)


class ErrorResponse(BaseModel):
    """Standard error envelope."""

    success: bool = False
    error_code: str
    message: str
    request_id: str | None = None

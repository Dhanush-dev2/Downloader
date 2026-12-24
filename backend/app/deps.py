"""Process-wide service singletons.

Centralised here so routers never construct services themselves (which would
break the concurrency limits) and so tests can reset everything with
:func:`reset_services`.
"""

from __future__ import annotations

import asyncio
from functools import lru_cache

from app.config import Settings, settings
from app.services.analyzer import MediaAnalyzer
from app.services.cache import AnalysisCache
from app.services.cleanup import CleanupService
from app.services.direct_downloader import DirectDownloader
from app.services.downloader import MediaDownloader
from app.services.ffmpeg_service import FFmpegService
from app.services.job_manager import DownloadJobManager
from app.services.torrent_engine import TorrentEngine
from app.services.ytdlp_service import YtDlpService
from app.utils.rate_limit import SlidingWindowRateLimiter


def get_settings_dep() -> Settings:
    return settings


# --------------------------------------------------------------------- core
@lru_cache(maxsize=1)
def get_ffmpeg_service() -> FFmpegService:
    return FFmpegService(settings.effective_ffmpeg_location)


@lru_cache(maxsize=1)
def get_ytdlp_service() -> YtDlpService:
    ffmpeg_location = get_ffmpeg_service().resolved_dir or settings.effective_ffmpeg_location
    return YtDlpService(
        socket_timeout=settings.ytdlp_socket_timeout,
        retries=settings.ytdlp_retries,
        ffmpeg_location=ffmpeg_location,
        enable_remote_components=settings.ytdlp_enable_remote_components,
        max_filesize=settings.max_file_size,
    )


@lru_cache(maxsize=1)
def get_direct_downloader() -> DirectDownloader:
    return DirectDownloader(timeout=max(30, settings.ytdlp_socket_timeout * 2))


@lru_cache(maxsize=1)
def get_analysis_cache() -> AnalysisCache:
    return AnalysisCache(ttl_seconds=900, max_entries=128)


# ----------------------------------------------------------------- pipeline
@lru_cache(maxsize=1)
def get_analyzer() -> MediaAnalyzer:
    return MediaAnalyzer(
        ytdlp=get_ytdlp_service(),
        direct=get_direct_downloader(),
        ffmpeg=get_ffmpeg_service(),
        cache=get_analysis_cache(),
        max_url_length=settings.max_url_length,
        playlist_max_entries=settings.playlist_max_entries,
        playlist_metadata_limit=settings.playlist_metadata_limit,
    )


@lru_cache(maxsize=1)
def get_media_downloader() -> MediaDownloader:
    return MediaDownloader(
        settings=settings,
        ytdlp=get_ytdlp_service(),
        direct=get_direct_downloader(),
        ffmpeg=get_ffmpeg_service(),
    )


@lru_cache(maxsize=1)
@lru_cache(maxsize=1)
def get_torrent_engine() -> TorrentEngine:
    return TorrentEngine(settings=settings)


@lru_cache(maxsize=1)
def get_job_manager() -> DownloadJobManager:
    return DownloadJobManager(
        settings=settings,
        analyzer=get_analyzer(),
        downloader=get_media_downloader(),
        cache=get_analysis_cache(),
        torrent_engine=get_torrent_engine(),
    )


@lru_cache(maxsize=1)
def get_cleanup_service() -> CleanupService:
    return CleanupService(settings=settings, jobs=get_job_manager())


# ------------------------------------------------------------------- limits
@lru_cache(maxsize=1)
def get_analyze_limiter() -> SlidingWindowRateLimiter:
    return SlidingWindowRateLimiter(settings.rate_limit_per_minute, 60)


@lru_cache(maxsize=1)
def get_download_limiter() -> SlidingWindowRateLimiter:
    return SlidingWindowRateLimiter(settings.rate_limit_per_minute, 60)


@lru_cache(maxsize=1)
def get_analysis_semaphore() -> asyncio.Semaphore:
    return asyncio.Semaphore(settings.max_concurrent_analyses)


def reset_services() -> None:
    """Drop every cached singleton (used between tests)."""
    for factory in (
        get_ffmpeg_service,
        get_ytdlp_service,
        get_direct_downloader,
        get_analysis_cache,
        get_analyzer,
        get_media_downloader,
        get_torrent_engine,
        get_job_manager,
        get_cleanup_service,
        get_analyze_limiter,
        get_download_limiter,
        get_analysis_semaphore,
    ):
        factory.cache_clear()

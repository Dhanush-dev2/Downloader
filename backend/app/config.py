"""Application settings.

Every knob is read from the environment (see ``.env.example``). Values are
validated by Pydantic so a bad configuration fails loudly at import time
instead of producing confusing runtime errors later.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# mediafetch/backend/app/config.py -> mediafetch/
PROJECT_ROOT: Path = Path(__file__).resolve().parents[2]
BACKEND_ROOT: Path = PROJECT_ROOT / "backend"


class Settings(BaseSettings):
    """Runtime configuration for the MediaFetch API."""

    model_config = SettingsConfigDict(
        env_file=(PROJECT_ROOT / ".env", BACKEND_ROOT / ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ---------------------------------------------------------------- app
    app_name: str = "MediaFetch"
    app_host: str = "0.0.0.0"
    app_port: int = Field(default=8000, ge=1, le=65535)
    log_level: str = "INFO"
    debug: bool = False

    # ------------------------------------------------------------ storage
    download_dir: Path = Path("./downloads")
    temp_file_ttl: int = Field(default=3600, ge=30)
    cleanup_interval_seconds: int = Field(default=300, ge=10)

    # ------------------------------------------------------------- limits
    max_concurrent_downloads: int = Field(default=2, ge=1, le=16)
    max_concurrent_analyses: int = Field(default=4, ge=1, le=32)
    rate_limit_per_minute: int = Field(default=10, ge=0)
    max_file_size: int = Field(default=0, ge=0)
    max_url_length: int = Field(default=2048, ge=32, le=8192)

    # --------------------------------------------------------- networking
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    ytdlp_socket_timeout: int = Field(default=20, ge=5, le=120)
    ytdlp_retries: int = Field(default=3, ge=0, le=10)
    ytdlp_enable_remote_components: bool = False

    # ------------------------------------------------------------ transfers
    # Bounded retries owned by MediaFetch itself. Temporary media URLs (for
    # example SoundCloud's signed CDN links) are re-extracted on every retry
    # instead of being reused, and a transfer is never retried once it has
    # finished successfully.
    download_max_retries: int = Field(default=3, ge=0, le=6)

    # ------------------------------------------------------------- playlists
    # Hard cap on how many playlist entries are enumerated during analysis.
    playlist_max_entries: int = Field(default=500, ge=1, le=5000)
    # Above this size MediaFetch keeps the cheap flat metadata (titles may be
    # missing) instead of resolving every entry individually, which costs one
    # metadata request per track.
    playlist_metadata_limit: int = Field(default=50, ge=0, le=500)

    # ------------------------------------------------------------- ffmpeg
    ffmpeg_location: str = ""

    # ------------------------------------------------------------- torrents
    # BitTorrent support is opt-in: the endpoint stays unavailable until an
    # operator explicitly enables it.
    torrent_enabled: bool = False
    # Largest accepted .torrent upload. Real torrent files are a few KB.
    torrent_max_torrent_file_size: int = Field(
        default=2 * 1024 * 1024, ge=1024, le=64 * 1024 * 1024
    )
    # Hard cap on the combined size of the files a client selects. 0 disables
    # the application-level limit (the disk-space check still applies).
    torrent_max_selected_size: int = Field(default=20 * 1024**3, ge=0)
    # Largest accepted number of files in one torrent and in one selection.
    torrent_max_selected_files: int = Field(default=200, ge=1, le=5000)
    # How long to wait for magnet metadata (BEP 9) before giving up.
    torrent_metadata_timeout: int = Field(default=120, ge=5, le=1800)
    # Torrents are long-lived, so they get their own concurrency budget rather
    # than competing with media downloads for max_concurrent_downloads.
    torrent_max_concurrent: int = Field(default=1, ge=1, le=8)
    # Seeding after completion is off by default: it uploads to strangers and
    # is never required to finish a download.
    torrent_seeding_enabled: bool = False

    # ------------------------------------------------------------ derived
    @field_validator("log_level")
    @classmethod
    def _normalise_log_level(cls, value: str) -> str:
        level = value.strip().upper()
        allowed = {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG", "TRACE"}
        return level if level in allowed else "INFO"

    @field_validator("download_dir")
    @classmethod
    def _expand_download_dir(cls, value: Path) -> Path:
        raw = str(value).strip() or "./downloads"
        path = Path(raw)
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        return path

    @field_validator("cors_origins")
    @classmethod
    def _strip_origins(cls, value: str) -> str:
        return ",".join(part.strip() for part in value.split(",") if part.strip())

    @property
    def cors_origin_list(self) -> list[str]:
        """Allowed CORS origins as a list. ``*`` enables every origin."""
        if not self.cors_origins:
            return []
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def effective_ffmpeg_location(self) -> str | None:
        """Explicit FFmpeg directory, or ``None`` to search ``PATH``."""
        value = self.ffmpeg_location.strip()
        return value or None

    def ensure_directories(self) -> Path:
        """Create the download directory if it does not exist yet."""
        self.download_dir.mkdir(parents=True, exist_ok=True)
        return self.download_dir


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings singleton."""
    return Settings()


def reset_settings_cache() -> None:
    """Clear the cached settings (used by tests)."""
    get_settings.cache_clear()


settings = get_settings()

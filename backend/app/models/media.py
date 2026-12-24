"""Internal representation of an analysed media target."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from app.models.schemas import MediaFormat


@dataclass
class PlaylistEntry:
    """One track inside an analysed playlist.

    Only metadata is captured here - playlist entries are never downloaded
    during analysis.
    """

    index: int
    url: str
    title: str
    id: str | None = None
    duration: int | None = None
    thumbnail: str | None = None
    uploader: str | None = None


@dataclass
class MediaInfo:
    """Everything MediaFetch knows about a URL after analysis."""

    url: str
    source: str
    title: str
    formats: list[MediaFormat] = field(default_factory=list)
    thumbnail: str | None = None
    duration: int | None = None
    uploader: str | None = None
    description: str | None = None
    is_live: bool = False
    direct: bool = False
    webpage_url: str | None = None
    ext: str | None = None
    content_type: str | None = None
    filesize: int | None = None
    warnings: list[str] = field(default_factory=list)
    fetched_at: float = field(default_factory=time.monotonic)

    # ``single`` for one media item, ``playlist`` for a collection. A playlist
    # keeps its full entry list so the client can choose what to download.
    kind: str = "single"
    playlist_id: str | None = None
    entries: list[PlaylistEntry] = field(default_factory=list)

    @property
    def is_playlist(self) -> bool:
        return self.kind == "playlist"

    @property
    def entry_count(self) -> int:
        return len(self.entries)

    def get_format(self, format_id: str) -> MediaFormat | None:
        """Look up one of the reported formats by id."""
        for fmt in self.formats:
            if fmt.format_id == format_id:
                return fmt
        return None

    def best_video(self) -> MediaFormat | None:
        for fmt in self.formats:
            if fmt.kind == "video" and fmt.recommended:
                return fmt
        for fmt in self.formats:
            if fmt.kind == "video":
                return fmt
        return None

    def best_audio(self) -> MediaFormat | None:
        for fmt in self.formats:
            if fmt.kind == "audio" and fmt.recommended:
                return fmt
        for fmt in self.formats:
            if fmt.kind == "audio":
                return fmt
        return None

    @property
    def has_video(self) -> bool:
        return any(fmt.kind == "video" for fmt in self.formats)

    @property
    def has_audio(self) -> bool:
        return any(fmt.kind == "audio" for fmt in self.formats)

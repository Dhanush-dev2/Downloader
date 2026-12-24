"""Media helpers: human formatting, MIME/extension mapping and format parsing.

The format list is derived *only* from what the extractor returned. Synthetic
entries ("Best Quality", "Best Audio") are explicit yt-dlp selectors, never
invented renditions.
"""

from __future__ import annotations

from typing import Any, Iterable

from app.models.media import MediaInfo, PlaylistEntry
from app.models.schemas import MediaFormat

SIZE_UNITS = ("B", "KB", "MB", "GB", "TB", "PB")

VIDEO_EXTENSIONS = frozenset(
    {
        "mp4",
        "webm",
        "mkv",
        "mov",
        "m4v",
        "avi",
        "flv",
        "wmv",
        "mpg",
        "mpeg",
        "3gp",
        "ts",
        "m2ts",
        "ogv",
    }
)

# Streaming manifests are not media files themselves: the bytes are a playlist
# that describes segments. They must be handed to yt-dlp (which knows how to
# expand them), never probed/downloaded as if they were one flat file.
MANIFEST_EXTENSIONS = frozenset({"m3u8", "mpd"})

AUDIO_EXTENSIONS = frozenset(
    {"mp3", "m4a", "aac", "wav", "ogg", "oga", "opus", "flac", "wma", "weba", "aiff", "alac"}
)

CONTENT_TYPE_EXTENSIONS: dict[str, str] = {
    "video/mp4": "mp4",
    "video/webm": "webm",
    "video/x-matroska": "mkv",
    "video/quicktime": "mov",
    "video/x-msvideo": "avi",
    "video/x-flv": "flv",
    "video/mpeg": "mpg",
    "video/3gpp": "3gp",
    "audio/mpeg": "mp3",
    "audio/mp4": "m4a",
    "audio/x-m4a": "m4a",
    "audio/aac": "aac",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/ogg": "ogg",
    "audio/opus": "opus",
    "audio/flac": "flac",
    "audio/x-flac": "flac",
    "audio/webm": "weba",
}

SOURCE_DISPLAY_NAMES: dict[str, str] = {
    "youtube": "YouTube",
    "youtube:tab": "YouTube",
    "youtube:shorts": "YouTube Shorts",
    "vimeo": "Vimeo",
    "tiktok": "TikTok",
    "instagram": "Instagram",
    "facebook": "Facebook",
    "reddit": "Reddit",
    "twitter": "X",
    "twitter:broadcast": "X",
    "twitch": "Twitch",
    "twitch:stream": "Twitch",
    "twitch:clips": "Twitch",
    "soundcloud": "SoundCloud",
    "dailymotion": "Dailymotion",
    "bitchute": "BitChute",
    "rumble": "Rumble",
    "odysee": "Odysee",
    "bandcamp": "Bandcamp",
    "streamable": "Streamable",
    "archive.org": "Internet Archive",
    "pornhub": "Pornhub",
    "bilibili": "Bilibili",
    "nicovideo": "Niconico",
    # yt-dlp's generic extractor found media on an arbitrary webpage that no
    # dedicated extractor claims. "Web page" is honest; "Direct link" is
    # reserved for URLs MediaFetch downloaded without extraction at all.
    "generic": "Web page",
}

# Formats that are never user-selectable media.
_SKIP_CONTAINERS = frozenset({"mhtml", "html", "json", "jpg", "jpeg", "png", "webp", "gif"})
_SKIP_PROTOCOLS = frozenset({"mhtml", "data", "storyboard"})
_STORYBOARD_MARKERS = ("storyboard", "sprite", "thumbnail")

MAX_VIDEO_FORMATS = 18


# --------------------------------------------------------------------------- #
# Human readable formatting
# --------------------------------------------------------------------------- #
def human_size(num_bytes: int | float | None) -> str | None:
    """``153600000`` -> ``'146 MB'``."""
    if num_bytes is None:
        return None
    value = float(num_bytes)
    if value < 0:
        return None
    for unit in SIZE_UNITS:
        if value < 1024 or unit == SIZE_UNITS[-1]:
            if unit == "B":
                return f"{int(value)} B"
            precision = 0 if value >= 100 else 1
            return f"{value:.{precision}f} {unit}"
        value /= 1024
    return None


def human_speed(bytes_per_second: float | None) -> str | None:
    """``5023000`` -> ``'4.8 MB/s'``."""
    if not bytes_per_second or bytes_per_second <= 0:
        return None
    size = human_size(bytes_per_second)
    return f"{size}/s" if size else None


def human_duration(seconds: int | float | None) -> str | None:
    """``17`` -> ``'00:17'``, ``3725`` -> ``'01:02:05'``."""
    if seconds is None:
        return None
    total = int(max(0, seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def display_source(extractor_key: str | None, extractor: str | None = None) -> str:
    """Map an extractor key onto a friendly platform name."""
    for candidate in (extractor_key, extractor):
        if not candidate:
            continue
        key = str(candidate).lower()
        if key in SOURCE_DISPLAY_NAMES:
            return SOURCE_DISPLAY_NAMES[key]
        root = key.split(":", 1)[0]
        if root in SOURCE_DISPLAY_NAMES:
            return SOURCE_DISPLAY_NAMES[root]
    if extractor_key:
        return str(extractor_key).replace(":", " ")
    return "Public source"


# --------------------------------------------------------------------------- #
# URL / MIME inspection
# --------------------------------------------------------------------------- #
def extension_from_url(url: str) -> str | None:
    """Return the lowercase extension of ``url``'s path, if any."""
    path = url.split("?", 1)[0].split("#", 1)[0]
    last = path.rstrip("/").rpartition("/")[2]
    if "." not in last:
        return None
    extension = last.rpartition(".")[2].lower()
    return extension if extension.isalnum() and 1 <= len(extension) <= 8 else None


def media_kind_from_url(url: str) -> str | None:
    """Guess whether a URL points directly at a video or audio file.

    Manifests (``.m3u8``/``.mpd``) deliberately return ``None`` so callers hand
    them to the extraction engine instead of treating them as plain files.
    """
    extension = extension_from_url(url)
    if not extension:
        return None
    if extension in MANIFEST_EXTENSIONS:
        return None
    if extension in VIDEO_EXTENSIONS:
        return "video"
    if extension in AUDIO_EXTENSIONS:
        return "audio"
    return None


def extension_from_content_type(content_type: str | None) -> str | None:
    if not content_type:
        return None
    mime = content_type.split(";", 1)[0].strip().lower()
    return CONTENT_TYPE_EXTENSIONS.get(mime)


def media_kind_from_content_type(content_type: str | None) -> str | None:
    if not content_type:
        return None
    mime = content_type.split(";", 1)[0].strip().lower()
    if mime.startswith("video/"):
        return "video"
    if mime.startswith("audio/"):
        return "audio"
    if mime in {"application/ogg", "application/x-matroska"}:
        return "audio" if mime == "application/ogg" else "video"
    return "video" if mime == "application/vnd.apple.mpegurl" else None


def is_manifest_content_type(content_type: str | None) -> bool:
    """True for HLS/DASH manifest MIME types (the response is a playlist)."""
    if not content_type:
        return False
    mime = content_type.split(";", 1)[0].strip().lower()
    return mime in {
        "application/vnd.apple.mpegurl",
        "application/x-mpegurl",
        "application/dash+xml",
    }


def is_streamable_content_type(content_type: str | None) -> bool:
    """True for media MIME types we can hand straight to the browser."""
    if not content_type:
        return False
    mime = content_type.split(";", 1)[0].strip().lower()
    if mime.startswith(("video/", "audio/")):
        return True
    return mime in {
        "application/ogg",
        "application/vnd.apple.mpegurl",
        "application/x-mpegurl",
        "application/octet-stream",
    }


# --------------------------------------------------------------------------- #
# yt-dlp format parsing
# --------------------------------------------------------------------------- #
def _coerce_int(value: Any) -> int | None:
    try:
        if value is None or value == "":
            return None
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _coerce_float(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _clean_codec(value: Any) -> str | None:
    if not value or value == "none":
        return None
    text = str(value)
    # "avc1.640028" -> "avc1"; "mp4a.40.2" -> "mp4a"
    return text.split(".", 1)[0] or None


def _resolution_label(fmt: dict[str, Any], height: int | None, width: int | None) -> str | None:
    raw = fmt.get("resolution")
    if isinstance(raw, str) and raw and "audio" not in raw.lower():
        return raw
    if width and height:
        return f"{width}x{height}"
    if height:
        return f"{height}p"
    return None


def _kind_from_extension(extension: str | None) -> str | None:
    """Fallback kind for extractors that do not report codecs.

    Archive.org (and some generic extractors) return real media without any
    ``vcodec``/``acodec`` metadata, so the container extension is the only
    signal available. Unknown containers are rejected rather than guessed.
    """
    if not extension:
        return None
    if extension in VIDEO_EXTENSIONS:
        return "video"
    if extension in AUDIO_EXTENSIONS:
        return "audio"
    return None


def is_usable_format(fmt: dict[str, Any]) -> bool:
    """Filter out storyboards, thumbnails and non-media entries."""
    if not isinstance(fmt, dict):
        return False
    if not fmt.get("url"):
        return False

    extension = str(fmt.get("ext") or "").lower()
    if extension in _SKIP_CONTAINERS:
        return False

    protocol = str(fmt.get("protocol") or "").lower()
    if protocol in _SKIP_PROTOCOLS:
        return False

    vcodec = str(fmt.get("vcodec") or "none").lower()
    acodec = str(fmt.get("acodec") or "none").lower()
    if vcodec == "none" and acodec == "none" and _kind_from_extension(extension) is None:
        # No codec information *and* not a media container: not a rendition we
        # can offer. A known media container with unknown codecs is still
        # downloadable (see ``to_media_format``).
        return False

    note = str(fmt.get("format_note") or "").lower()
    if any(marker in note for marker in _STORYBOARD_MARKERS):
        return False

    format_id = str(fmt.get("format_id") or "")
    if not format_id or "storyboard" in format_id.lower():
        return False

    return True


def to_media_format(fmt: dict[str, Any]) -> MediaFormat | None:
    """Convert one raw yt-dlp format dict into a :class:`MediaFormat`."""
    if not is_usable_format(fmt):
        return None

    extension = str(fmt.get("ext") or "").lower() or None

    vcodec = _clean_codec(fmt.get("vcodec"))
    acodec = _clean_codec(fmt.get("acodec"))
    has_video = vcodec is not None
    has_audio = acodec is not None
    if not has_video and not has_audio:
        # Some extractors never report codecs. Treat a recognised media
        # container as one already-muxed file so it downloads as-is, without
        # triggering a merge FFmpeg cannot satisfy.
        inferred = _kind_from_extension(extension)
        if inferred is None:
            return None
        has_video = inferred == "video"
        has_audio = True

    height = _coerce_int(fmt.get("height"))
    width = _coerce_int(fmt.get("width"))
    fps = _coerce_float(fmt.get("fps"))
    abr = _coerce_float(fmt.get("abr"))
    vbr = _coerce_float(fmt.get("vbr"))
    tbr = _coerce_float(fmt.get("tbr"))
    filesize = _coerce_int(fmt.get("filesize")) or _coerce_int(fmt.get("filesize_approx"))

    kind = "video" if has_video else "audio"

    if kind == "video":
        quality = f"{height}p" if height else (fmt.get("format_note") or "Video")
    else:
        bitrate = abr or tbr
        quality = f"{int(bitrate)} kbps" if bitrate else (fmt.get("format_note") or "Audio")

    label = f"{quality} {extension.upper()}" if extension else str(quality)

    return MediaFormat(
        format_id=str(fmt.get("format_id")),
        label=label,
        kind=kind,
        ext=extension,
        resolution=_resolution_label(fmt, height, width),
        width=width,
        height=height,
        fps=fps,
        vcodec=vcodec,
        acodec=acodec,
        filesize=filesize,
        tbr=tbr,
        abr=abr,
        vbr=vbr,
        has_video=has_video,
        has_audio=has_audio,
        requires_merge=has_video and not has_audio,
        container=extension,
        note=str(fmt.get("format_note")) if fmt.get("format_note") else None,
    )


def _dedupe(formats: Iterable[MediaFormat]) -> list[MediaFormat]:
    """Keep the most useful entry for each visual/audible variant."""
    best: dict[tuple, MediaFormat] = {}
    for fmt in formats:
        if fmt.kind == "video":
            key = (fmt.kind, fmt.height or 0, fmt.ext, fmt.has_audio, int(fmt.fps or 0))
        else:
            key = (fmt.kind, fmt.ext, int(fmt.abr or fmt.tbr or 0) // 16)

        current = best.get(key)
        if current is None:
            best[key] = fmt
            continue

        current_score = (current.filesize or 0, current.tbr or 0)
        candidate_score = (fmt.filesize or 0, fmt.tbr or 0)
        if candidate_score > current_score:
            best[key] = fmt
        elif candidate_score == current_score and fmt.container == "mp4" and current.container != "mp4":
            best[key] = fmt

    return list(best.values())


def _synthetic_best_video(
    video_formats: list[MediaFormat], audio_formats: list[MediaFormat]
) -> MediaFormat | None:
    """A "Best Quality" entry backed by a real yt-dlp selector.

    A merge is only advertised when the extractor actually offers separate
    audio renditions. Sources that publish finished files without codec
    metadata (Archive.org) get a plain ``best`` selector instead, so no
    FFmpeg merge is attempted against a stream that has no audio twin.
    """
    if not video_formats:
        return None

    top_height = max((fmt.height or 0) for fmt in video_formats)
    tallest = [fmt for fmt in video_formats if (fmt.height or 0) == top_height]
    tallest.sort(key=lambda item: (item.filesize or 0, item.tbr or 0), reverse=True)
    reference = tallest[0]

    merge_available = bool(audio_formats)

    if not merge_available:
        selector = f"best[height<={top_height}]/best"
    elif reference.ext:
        # Best video plus best audio, matching the container of the reference
        # stream so the merge can usually be a remux rather than a re-encode.
        selector = (
            f"bestvideo[height<={top_height}][ext={reference.ext}]+bestaudio[ext=m4a]"
            f"/bestvideo[height<={top_height}]+bestaudio/best[height<={top_height}]/best"
        )
    else:
        selector = f"bestvideo[height<={top_height}]+bestaudio/best"

    estimated = sum(fmt.filesize or 0 for fmt in video_formats if fmt.requires_merge) or None

    return MediaFormat(
        format_id=selector,
        label="Best Quality",
        kind="video",
        ext=reference.ext,
        resolution=reference.resolution,
        width=reference.width,
        height=reference.height or None,
        fps=reference.fps,
        vcodec=reference.vcodec,
        acodec="best available" if merge_available else None,
        filesize=(reference.filesize or estimated),
        has_video=True,
        has_audio=True,
        requires_merge=merge_available,
        container=reference.ext,
        note=(
            "Highest resolution video merged with the best audio track"
            if merge_available
            else "Highest quality file published by the source"
        ),
        recommended=True,
    )


def _synthetic_best_audio(audio_formats: list[MediaFormat]) -> MediaFormat | None:
    if not audio_formats:
        return None
    ranked = sorted(
        audio_formats,
        key=lambda item: (item.abr or item.tbr or 0, item.filesize or 0),
        reverse=True,
    )
    reference = ranked[0]
    return MediaFormat(
        format_id="bestaudio/best",
        label="Best Audio",
        kind="audio",
        ext=reference.ext,
        abr=reference.abr,
        tbr=reference.tbr,
        filesize=reference.filesize,
        has_video=False,
        has_audio=True,
        requires_merge=False,
        container=reference.ext,
        note="Highest quality audio track offered by the source",
        recommended=True,
    )


def build_formats(info: dict[str, Any]) -> list[MediaFormat]:
    """Turn a yt-dlp info dict into the selectable format list.

    Only renditions the extractor actually reported are returned, plus two
    clearly-labelled "best" selectors.
    """
    raw_formats = info.get("formats") or []
    parsed = [fmt for fmt in (to_media_format(raw) for raw in raw_formats) if fmt is not None]

    if not parsed and info.get("url"):
        # A single-format extraction (some direct links) still yields one entry.
        fallback = to_media_format(info)
        if fallback:
            parsed.append(fallback)

    deduped = _dedupe(parsed)

    video = [fmt for fmt in deduped if fmt.kind == "video"]
    audio = [fmt for fmt in deduped if fmt.kind == "audio"]

    video.sort(
        key=lambda item: (item.height or 0, item.has_audio, item.filesize or 0, item.tbr or 0),
        reverse=True,
    )
    audio.sort(key=lambda item: (item.abr or item.tbr or 0, item.filesize or 0), reverse=True)

    video = video[:MAX_VIDEO_FORMATS]
    audio = audio[:8]

    # Prefer a muxed (video+audio) alternative when it is available at the same
    # height, so a plain download needs no FFmpeg run.
    ordered: list[MediaFormat] = []
    best_video = _synthetic_best_video(video, audio)
    if best_video:
        ordered.append(best_video)
    ordered.extend(video)

    best_audio = _synthetic_best_audio(audio)
    if best_audio:
        ordered.append(best_audio)
    ordered.extend(audio)

    if not ordered and info.get("url"):
        return []

    return ordered


def _coerce_duration(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, float):
        return int(round(value))
    if isinstance(value, int):
        return value
    return _coerce_int(value)


def is_playlist_info(info: dict[str, Any]) -> bool:
    """True when yt-dlp reported a collection rather than a single item."""
    return info.get("_type") == "playlist"


def normalise_entry_url(entry: dict[str, Any]) -> str | None:
    """Best-effort playable URL for one playlist entry."""
    for key in ("webpage_url", "url", "original_url"):
        candidate = entry.get(key)
        if isinstance(candidate, str) and candidate.startswith(("http://", "https://")):
            return candidate
    return None


def build_playlist_entries(
    info: dict[str, Any], *, max_entries: int = 500
) -> list[PlaylistEntry]:
    """Turn a playlist info dict into an ordered, metadata-only entry list.

    Entries that the extractor could not describe (or that have no usable URL)
    are skipped, but the ``index`` of the entries that remain is preserved so
    the UI can still say "Track 3 of 12".
    """
    raw_entries = info.get("entries") or []
    entries: list[PlaylistEntry] = []

    for position, raw in enumerate(raw_entries, start=1):
        if len(entries) >= max_entries:
            break
        if not isinstance(raw, dict):
            continue

        url = normalise_entry_url(raw)
        if not url:
            continue

        title = (raw.get("title") or "").strip()
        if not title:
            # Flat playlist entries frequently omit the title; keep an honest
            # placeholder rather than inventing metadata.
            title = f"Track {position}"

        thumbnails = raw.get("thumbnails")
        thumbnail = raw.get("thumbnail")
        if not thumbnail and isinstance(thumbnails, list) and thumbnails:
            thumbnail = thumbnails[-1].get("url") if isinstance(thumbnails[-1], dict) else None

        entries.append(
            PlaylistEntry(
                index=len(entries) + 1,
                url=url,
                title=title,
                id=str(raw["id"]) if raw.get("id") is not None else None,
                duration=_coerce_duration(raw.get("duration")),
                thumbnail=thumbnail if isinstance(thumbnail, str) else None,
                uploader=raw.get("uploader") or raw.get("channel") or raw.get("creator"),
            )
        )

    return entries


def _parse_single_info(info: dict[str, Any], *, url: str) -> MediaInfo:
    """Build a :class:`MediaInfo` for one media item."""
    extractor_key = info.get("extractor_key") or info.get("extractor")
    duration = _coerce_duration(info.get("duration"))

    title = (info.get("title") or "").strip() or "Untitled media"
    webpage_url = info.get("webpage_url") or url

    return MediaInfo(
        url=url,
        source=display_source(extractor_key, info.get("extractor")),
        title=title,
        formats=build_formats(info),
        thumbnail=info.get("thumbnail"),
        duration=duration,
        uploader=info.get("uploader") or info.get("channel") or info.get("creator"),
        description=(info.get("description") or None),
        is_live=bool(info.get("is_live")),
        direct=False,
        webpage_url=webpage_url,
        ext=info.get("ext"),
        kind="single",
    )


def _parse_playlist_info(
    info: dict[str, Any], *, url: str, max_entries: int
) -> MediaInfo:
    """Build a playlist :class:`MediaInfo` - never a download job per entry."""
    extractor_key = info.get("extractor_key") or info.get("extractor")
    total = _coerce_int(info.get("playlist_count"))
    entries = build_playlist_entries(info, max_entries=max_entries)

    warnings: list[str] = []
    if total is not None and total > len(entries):
        warnings.append(
            f"This playlist has {total} entries; MediaFetch analysed the first "
            f"{len(entries)}."
        )
    if not entries:
        warnings.append("No playable entries were found in this playlist.")

    first_thumbnail = next((entry.thumbnail for entry in entries if entry.thumbnail), None)
    title = (info.get("title") or "").strip() or "Untitled playlist"

    return MediaInfo(
        url=url,
        source=display_source(extractor_key, info.get("extractor")),
        title=title,
        formats=[],
        thumbnail=info.get("thumbnail") or first_thumbnail,
        duration=None,
        uploader=info.get("uploader") or info.get("channel") or info.get("uploader_id"),
        description=(info.get("description") or None),
        is_live=False,
        direct=False,
        webpage_url=info.get("webpage_url") or url,
        kind="playlist",
        playlist_id=str(info["id"]) if info.get("id") is not None else None,
        entries=entries,
        warnings=warnings,
    )


def parse_media_info(
    info: dict[str, Any], *, url: str, max_playlist_entries: int = 500
) -> MediaInfo:
    """Build a :class:`MediaInfo` from a yt-dlp info dict.

    Playlists are modelled as playlists (with their entry list) instead of
    being silently collapsed to their first entry.
    """
    if is_playlist_info(info):
        return _parse_playlist_info(info, url=url, max_entries=max_playlist_entries)
    return _parse_single_info(info, url=url)

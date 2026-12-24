"""yt-dlp integration.

yt-dlp is the extraction engine: whichever public platforms the installed
version supports are available automatically, with no per-site code here.
Format identifiers always come from the real extraction result - nothing is
guessed or invented.

Downloading is split into explicit stream requests so that MediaFetch (not
yt-dlp) decides how streams are combined. Merge, remux and audio conversion
therefore all run through :class:`~app.services.ffmpeg_service.FFmpegService`.
"""

from __future__ import annotations

import logging
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from typing import Any, Callable

from app.models.media import MediaInfo
from app.models.schemas import MediaFormat
from app.utils.errors import DownloadCancelledError, ErrorCode, MediaFetchError
from app.utils.media import is_playlist_info, parse_media_info
from app.utils.security import safe_url_for_logging, validate_public_url

logger = logging.getLogger("mediafetch.ytdlp")


def _generic_already_claimed(url: str) -> bool:
    """True when yt-dlp's Generic extractor already claims ``url``.

    Generic is the fallback extractor: when it is the first (only) suitable
    one, pass 1 already ran the generic webpage scan and a forced second pass
    would just re-download the same page. Only a URL claimed by a *dedicated*
    extractor that then refused it can benefit from the generic retry.
    """
    try:
        from yt_dlp import list_extractors  # noqa: PLC0415 - lazy import

        return not any(
            ie.ie_key() != "Generic" and ie.suitable(url)
            for ie in list_extractors()
        )
    except Exception:  # pragma: no cover - defensive: probe must never crash analysis
        return False

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)

VIDEO_CONTAINERS = ("mp4", "mkv", "webm", "mov")
AUDIO_CONTAINERS = ("original", "mp3", "m4a", "opus", "aac", "ogg", "flac", "wav")
LOSSLESS_AUDIO_CONTAINERS = frozenset({"flac", "wav"})

DEFAULT_VIDEO_CONTAINER = "mp4"
DEFAULT_AUDIO_CONTAINER = "mp3"

ProgressCallback = Callable[[int, int | None, float | None, int | None], None]
PhaseCallback = Callable[[str], None]

_DRM_HINTS = ("drm", "widevine", "playready", "fairplay", "protected by drm")
_FORMAT_HINTS = (
    "requested format is not available",
    "requested format not available",
    "no video formats found",
    "requested downloading of video is not available",
)
_PRIVATE_HINTS = (
    "private video",
    "this video is private",
    "login required",
    "sign in",
    "sign in to confirm",
    "members-only",
    "members only",
    "requires authentication",
    "only visible to followers",
    "age-restricted",
    "age restricted",
    "confirm your age",
    "cookies",
    "account is required",
    "log in",
    "not authorized",
)
_UNSUPPORTED_HINTS = (
    "unsupported url",
    "no suitable extractor",
    "is not a valid url",
    "no video could be found",
    "unable to extract",
    "not a valid url",
)

# Refinements for URLs that reached yt-dlp's generic extractor and still
# produced nothing. A page that generic scanned without finding a stream is a
# different (and more useful) diagnosis than a URL no extractor understood.
_GENERIC_NO_MEDIA_MESSAGE = (
    "No publicly downloadable media was found on this page. The page was "
    "fetched and scanned, but it does not contain a media stream MediaFetch "
    "can access."
)
_GENERIC_UNSUPPORTED_MESSAGE = (
    "The website is not currently supported and no public media stream was "
    "discovered on this page."
)
_INVALID_MEDIA_URL_MESSAGE = "The URL is not a valid or supported media/page URL."
_STREAM_BUT_UNPROCESSABLE_MESSAGE = (
    "A media stream was found but it could not be processed for download."
)
_GEO_HINTS = ("not available in your country", "geo restricted", "geo-restricted")
_UNAVAILABLE_HINTS = (
    "video unavailable",
    "this video is not available",
    "no longer available",
    "has been removed",
    "removed by the uploader",
    "deleted",
    "http error 404",
    "http error 410",
    "does not exist",
    "unavailable",
)
_LIVE_HINTS = ("live event will begin", "premieres in")
_RATE_LIMIT_HINTS = (
    "http error 429",
    "too many requests",
    "rate limit",
    "ratelimit",
    "429 too many",
)
# Anti-bot challenges are temporary server/platform restrictions, not private
# videos. Checked after rate limits (so HTTP 429 stays RATE_LIMITED) and before
# _PRIVATE_HINTS (since YouTube's prompt starts with "Sign in to confirm").
_BOT_CHECK_HINTS = (
    "sign in to confirm you're not a bot",
    "sign in to confirm you are not a bot",
    "confirm you're not a bot",
    "confirm you are not a bot",
    "not a bot",
    "bot detection",
    "automated queries",
    "unusual traffic",
    "verify you are human",
    "captcha",
    "recaptcha",
    "turnstile",
    "challenge required",
)
YOUTUBE_BOT_CHECK_MESSAGE = (
    "YouTube is temporarily restricting automated requests from this server. "
    "Please try again later."
)
PLATFORM_BOT_CHECK_MESSAGE = (
    "The source is temporarily restricting automated requests from this server. "
    "Please try again later."
)
_SERVER_ERROR_HINTS = (
    "http error 500",
    "http error 502",
    "http error 503",
    "http error 504",
    "internal server error",
    "bad gateway",
    "service unavailable",
    "gateway timeout",
)

# Vimeo needs a signed-in account for some videos. MediaFetch never uses
# account credentials, so those are reported as ``PRIVATE_CONTENT`` with an
# explicit explanation instead of being retried or guessed at.
_VIMEO_AUTH_HINTS = (
    "only available to vimeo",
    "vimeo users",
    "log in",
    "login",
    "logged in",
    "password",
    "requires authentication",
    "account",
    "not granted permission",
    "permission for it to be embedded",
    "private video",
    "review this video",
)
VIMEO_ACCOUNT_MESSAGE = (
    "Vimeo requires account access for this video. MediaFetch does not use "
    "account credentials, so this video cannot be downloaded."
)


def _looks_like_vimeo(extractor: str | None, url: str | None) -> bool:
    if extractor and "vimeo" in extractor.lower():
        return True
    if url and "vimeo.com" in url.lower():
        return True
    return False


def _looks_like_youtube(extractor: str | None, url: str | None) -> bool:
    if extractor and "youtube" in extractor.lower():
        return True
    if url:
        lowered_url = url.lower()
        if any(
            host in lowered_url
            for host in ("youtube.com", "youtu.be", "youtube-nocookie.com")
        ):
            return True
    return False


# --------------------------------------------------------------------------- #
# yt-dlp availability
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class YtDlpStatus:
    available: bool
    version: str | None = None
    detail: str | None = None


def probe_yt_dlp() -> YtDlpStatus:
    """Import yt-dlp and report its version without side effects."""
    try:
        import yt_dlp  # noqa: PLC0415 - optional dependency probe
    except Exception as exc:  # pragma: no cover - depends on the environment
        return YtDlpStatus(False, detail=f"{type(exc).__name__}: {exc}")

    version: str | None = None
    try:
        from yt_dlp.version import __version__ as yt_version

        version = yt_version
    except Exception:  # pragma: no cover
        version = getattr(yt_dlp, "version", None)

    return YtDlpStatus(True, version=version)


# --------------------------------------------------------------------------- #
# Error translation
# --------------------------------------------------------------------------- #
def _unsupported_message(lowered: str, *, generic_used: bool) -> str:
    """Pick a precise wording for an unsupported/no-media outcome.

    The three cases are meaningfully different for a user who pasted a URL:

    * a syntactically broken URL (never reached any extractor),
    * a real webpage that generic scanned and found no stream on, and
    * anything else (typically a domain no dedicated extractor claims and
      whose page generic could not make sense of).
    """
    if "is not a valid url" in lowered or "not a valid url" in lowered:
        return _INVALID_MEDIA_URL_MESSAGE
    if "no video could be found" in lowered:
        return _GENERIC_NO_MEDIA_MESSAGE if generic_used else _GENERIC_UNSUPPORTED_MESSAGE
    if generic_used:
        return _GENERIC_NO_MEDIA_MESSAGE
    return _GENERIC_UNSUPPORTED_MESSAGE


def map_ytdlp_error(
    exc: BaseException,
    *,
    extractor: str | None = None,
    url: str | None = None,
    generic_used: bool = False,
) -> MediaFetchError:
    """Translate a yt-dlp failure into a documented MediaFetch error.

    ``extractor``/``url`` are optional context used to tell provider specific
    restrictions (for example Vimeo's account requirement) apart from generic
    failures. Every failure is still classified as precisely as possible.

    ``generic_used`` marks failures that happened *after* yt-dlp's generic
    webpage extractor scanned the page. It only sharpens the wording of
    unsupported/no-media outcomes; it never changes a security-relevant or
    access-control classification.
    """
    message = f"{exc}"
    lowered = message.lower().replace("\u2019", "'")
    class_name = type(exc).__name__

    if "unsupported url" in lowered or "no suitable extractor" in lowered:
        return MediaFetchError(
            ErrorCode.UNSUPPORTED_SOURCE,
            _unsupported_message(lowered, generic_used=generic_used),
            detail=message,
        )

    if "larger than max-filesize" in lowered or "max-filesize" in lowered:
        return MediaFetchError(
            ErrorCode.TOO_LARGE,
            "The media exceeds the configured size limit.",
            detail=message,
        )

    if any(hint in lowered for hint in _DRM_HINTS):
        return MediaFetchError(
            ErrorCode.DRM_PROTECTED,
            "This content is DRM protected and cannot be downloaded.",
            detail=message,
        )

    if _looks_like_vimeo(extractor, url) and any(
        hint in lowered for hint in _VIMEO_AUTH_HINTS
    ):
        return MediaFetchError(
            ErrorCode.PRIVATE_CONTENT,
            VIMEO_ACCOUNT_MESSAGE,
            detail=message,
        )

    if any(hint in lowered for hint in _RATE_LIMIT_HINTS):
        return MediaFetchError(
            ErrorCode.RATE_LIMITED,
            "The source is rate limiting MediaFetch. Please try again shortly.",
            detail=message,
        )

    if any(hint in lowered for hint in _BOT_CHECK_HINTS):
        bot_message = (
            YOUTUBE_BOT_CHECK_MESSAGE
            if _looks_like_youtube(extractor, url)
            else PLATFORM_BOT_CHECK_MESSAGE
        )
        return MediaFetchError(
            ErrorCode.PLATFORM_RESTRICTED,
            bot_message,
            detail=message,
        )

    if any(hint in lowered for hint in _SERVER_ERROR_HINTS):
        return MediaFetchError(
            ErrorCode.SERVER_ERROR,
            "The media source is having trouble right now. Please try again shortly.",
            detail=message,
        )

    if any(hint in lowered for hint in _FORMAT_HINTS):
        return MediaFetchError(
            ErrorCode.FORMAT_UNAVAILABLE,
            "The requested format is not available for this media.",
            detail=message,
        )

    if any(hint in lowered for hint in _PRIVATE_HINTS):
        return MediaFetchError(
            ErrorCode.PRIVATE_CONTENT,
            "This source cannot be downloaded by MediaFetch because it requires "
            "a signed-in account or is otherwise restricted.",
            detail=message,
        )

    if any(hint in lowered for hint in _GEO_HINTS):
        return MediaFetchError(
            ErrorCode.MEDIA_UNAVAILABLE,
            "This media is not available from the server's region.",
            detail=message,
        )

    if any(hint in lowered for hint in _UNSUPPORTED_HINTS):
        return MediaFetchError(
            ErrorCode.UNSUPPORTED_SOURCE,
            _unsupported_message(lowered, generic_used=generic_used),
            detail=message,
        )

    if any(hint in lowered for hint in _LIVE_HINTS):
        return MediaFetchError(
            ErrorCode.MEDIA_UNAVAILABLE,
            "This stream has not started yet.",
            detail=message,
        )

    if any(hint in lowered for hint in _UNAVAILABLE_HINTS):
        return MediaFetchError(
            ErrorCode.MEDIA_UNAVAILABLE,
            "The media is currently unavailable.",
            detail=message,
        )

    return MediaFetchError(
        ErrorCode.DOWNLOAD_FAILED,
        "MediaFetch could not download this media.",
        detail=f"{class_name}: {message}",
    )


# --------------------------------------------------------------------------- #
# Download planning
# --------------------------------------------------------------------------- #
def looks_like_selector(format_id: str) -> bool:
    """True when ``format_id`` is already a yt-dlp selector expression."""
    return any(token in format_id for token in ("+", "[", "/"))


def _playlist_entry_count(info: dict[str, Any]) -> int:
    """How many entries a playlist extraction reported (best effort)."""
    declared = info.get("playlist_count")
    if isinstance(declared, int) and declared > 0:
        return declared
    return sum(1 for entry in (info.get("entries") or []) if entry)


def _collapse_single_entry(info: dict[str, Any]) -> dict[str, Any]:
    """Turn a one-entry "playlist" back into a single media item.

    Some extractors (notably Archive.org) model a single-file item as a
    playlist. That is one media item, so the entry's fields are merged over the
    parent instead of being reported as a playlist with no formats.
    """
    entries = [entry for entry in (info.get("entries") or []) if isinstance(entry, dict)]
    if len(entries) != 1:
        return info

    entry = entries[0]
    merged = {key: value for key, value in info.items() if key not in {"_type", "entries"}}
    for key, value in entry.items():
        if value not in (None, "", [], {}):
            merged[key] = value
    merged["title"] = (entry.get("title") or info.get("title") or "").strip() or "Untitled media"
    return merged


@dataclass
class StreamRequest:
    """One yt-dlp invocation producing a single file."""

    role: str  # "media" | "audio"
    selector: str
    description: str


@dataclass
class DownloadPlan:
    """How a requested output will be produced."""

    streams: list[StreamRequest] = field(default_factory=list)
    needs_merge: bool = False
    needs_conversion: bool = False
    container: str = DEFAULT_VIDEO_CONTAINER
    target_kind: str = "video"
    audio_bitrate: int | None = None
    # Set when we let yt-dlp handle the merge itself (unknown format id).
    delegate_to_ytdlp: bool = False
    merge_output_format: str | None = None
    warnings: list[str] = field(default_factory=list)


def resolve_video_container(requested: str | None, fmt: MediaFormat | None) -> str:
    """Validate/normalise the requested video container."""
    candidate = (requested or "").strip().lower().lstrip(".")
    if not candidate or candidate in {"original", "auto", "best"}:
        candidate = (fmt.container if fmt and fmt.container else DEFAULT_VIDEO_CONTAINER)
    if candidate not in VIDEO_CONTAINERS:
        raise MediaFetchError(
            ErrorCode.FORMAT_UNAVAILABLE,
            f"The video container '{requested}' is not supported.",
            detail=f"unsupported video container: {requested}",
        )
    return candidate


def resolve_audio_container(requested: str | None) -> str:
    candidate = (requested or "").strip().lower().lstrip(".")
    if not candidate:
        candidate = "original"
    if candidate not in AUDIO_CONTAINERS:
        raise MediaFetchError(
            ErrorCode.FORMAT_UNAVAILABLE,
            f"The audio format '{requested}' is not supported.",
            detail=f"unsupported audio container: {requested}",
        )
    return candidate


def build_download_plan(
    *,
    media_info: MediaInfo,
    format_id: str,
    media_type: str,
    output_format: str | None,
    audio_bitrate: int | None,
) -> DownloadPlan:
    """Decide which streams to fetch and what processing is required."""
    fmt = media_info.get_format(format_id)
    requested = (format_id or "").strip()

    if media_type == "audio":
        container = resolve_audio_container(output_format)
        if not requested or requested in {"best", "bestaudio"} or not fmt:
            selector = (
                "bestaudio[ext=m4a]/bestaudio/best"
                if container in {"m4a", "mp3", "aac"}
                else "bestaudio/best"
            )
        elif looks_like_selector(requested):
            selector = requested
        else:
            selector = f"{requested}/bestaudio/best"

        source_container = (fmt.container if fmt else None) or None
        plan = DownloadPlan(
            streams=[StreamRequest(role="media", selector=selector, description="audio stream")],
            container=container,
            target_kind="audio",
            audio_bitrate=audio_bitrate,
        )
        if container != "original" and container != source_container:
            plan.needs_conversion = True
        return plan

    # ---- video ----------------------------------------------------------
    container = resolve_video_container(output_format, fmt)

    if fmt is None:
        # The analysis cache no longer knows this id: let yt-dlp pick and merge.
        selector = requested if requested and looks_like_selector(requested) else (
            f"{requested}+bestaudio/{requested}/best" if requested else "bestvideo+bestaudio/best"
        )
        return DownloadPlan(
            streams=[StreamRequest(role="media", selector=selector, description="video stream")],
            container=container,
            target_kind="video",
            delegate_to_ytdlp=True,
            merge_output_format=container,
        )

    plan = DownloadPlan(container=container, target_kind="video")

    if fmt.requires_merge:
        plan.streams.append(
            StreamRequest(role="media", selector=fmt.format_id, description="video stream")
        )
        plan.streams.append(
            StreamRequest(
                role="audio",
                selector="bestaudio[ext=m4a]/bestaudio/best",
                description="audio stream",
            )
        )
        plan.needs_merge = True
    else:
        selector = fmt.format_id if not looks_like_selector(requested) else requested
        plan.streams.append(
            StreamRequest(role="media", selector=selector, description="video stream")
        )

    if fmt.container and container != fmt.container:
        plan.needs_conversion = True

    return plan


# --------------------------------------------------------------------------- #
# Service
# --------------------------------------------------------------------------- #
class _YtDlpLogger:
    """Forward yt-dlp messages into the structured logger (never to stdout)."""

    def debug(self, message: str) -> None:
        if message.startswith("[debug]"):
            logger.debug("yt-dlp", extra={"detail": message[:500]})

    def info(self, message: str) -> None:
        logger.debug("yt-dlp", extra={"detail": str(message)[:500]})

    def warning(self, message: str) -> None:
        logger.info("yt-dlp warning", extra={"detail": str(message)[:500]})

    def error(self, message: str) -> None:
        logger.warning("yt-dlp error", extra={"detail": str(message)[:500]})


class _ProgressBridge:
    """Accumulate bytes across multiple yt-dlp passes into one progress stream.

    Only two hook states describe the transfer itself:

    * ``downloading`` - forward progress for the current attempt,
    * ``finished``    - the current stream is complete.

    Every other state yt-dlp emits (``retrying``, ``error``, ``postprocessing``)
    describes something that is *not* new data for the same stream. They are
    tracked explicitly so a restart can never be mistaken for a new job and a
    successful finish is only ever reported once.
    """

    def __init__(
        self,
        on_progress: ProgressCallback | None,
        *,
        base_bytes: int = 0,
        expected_total: int | None = None,
    ) -> None:
        self.on_progress = on_progress
        self.base_bytes = base_bytes
        self.expected_total = expected_total
        self.cancel_event: Event | None = None
        self.finished_bytes: int = base_bytes
        self.retries: int = 0
        self.restarts: int = 0
        self._attempt_bytes: int = 0
        self._emitted_finished: bool = False

    def hook(self, data: dict[str, Any]) -> None:
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise DownloadCancelledError()

        status = data.get("status")

        if status == "downloading":
            pass_downloaded = int(data.get("downloaded_bytes") or 0)

            # yt-dlp re-uses the same hook for a retried transfer. When the
            # byte counter moves backwards the CDN ignored the resume request
            # (or the signed URL expired) and the transfer started over: that
            # is a restart, not progress, and it must be counted as one.
            if pass_downloaded + 1 < self._attempt_bytes:
                self.restarts += 1
                logger.info(
                    "transfer restarted",
                    extra={
                        "operation": "download",
                        "detail": f"restart #{self.restarts} at {pass_downloaded} bytes",
                    },
                )
            self._attempt_bytes = max(self._attempt_bytes, pass_downloaded)

            downloaded = self.base_bytes + pass_downloaded
            pass_total = data.get("total_bytes") or data.get("total_bytes_estimate")

            # ``expected_total`` is the sum of every stream in the plan, so the
            # bar does not reset when a second stream starts.
            total = self.expected_total
            if not total and pass_total:
                total = self.base_bytes + int(pass_total)

            speed = data.get("speed")
            eta = data.get("eta")
            self.finished_bytes = downloaded
            if self.on_progress is not None:
                self.on_progress(
                    downloaded,
                    int(total) if total else None,
                    float(speed) if speed else None,
                    int(eta) if eta is not None else None,
                )

        elif status == "finished":
            # Exactly once per stream: a duplicate hook (or a postprocessing
            # event arriving afterwards) must never look like another download.
            if self._emitted_finished:
                return
            self._emitted_finished = True

            pass_bytes = int(data.get("total_bytes") or data.get("downloaded_bytes") or 0)
            self.finished_bytes = self.base_bytes + pass_bytes
            if self.on_progress is not None:
                self.on_progress(self.finished_bytes, self.expected_total, None, None)

        elif status in {"retrying", "error"}:
            # A retry is not progress and not a completion.
            self.retries += 1
            logger.debug(
                "yt-dlp reported %s",
                status,
                extra={"operation": "download", "detail": f"attempt {self.retries}"},
            )
        # ``postprocessing`` and any future state are intentionally ignored: the
        # FFmpeg stage is owned by MediaFetch, not by yt-dlp.


class YtDlpService:
    """Extract metadata and download streams with yt-dlp."""

    def __init__(
        self,
        *,
        socket_timeout: int = 20,
        retries: int = 3,
        ffmpeg_location: str | None = None,
        enable_remote_components: bool = False,
        max_filesize: int = 0,
        user_agent: str = USER_AGENT,
    ) -> None:
        self.socket_timeout = socket_timeout
        self.retries = retries
        self.ffmpeg_location = ffmpeg_location
        self.enable_remote_components = enable_remote_components
        self.max_filesize = max_filesize
        self.user_agent = user_agent
        self._status: YtDlpStatus | None = None

    # ------------------------------------------------------------ discovery
    @property
    def status(self) -> YtDlpStatus:
        if self._status is None:
            self._status = probe_yt_dlp()
        return self._status

    @property
    def available(self) -> bool:
        return self.status.available

    @property
    def version(self) -> str | None:
        return self.status.version

    def require(self) -> Any:
        if not self.available:
            raise MediaFetchError(
                ErrorCode.SERVER_ERROR,
                "The extraction engine (yt-dlp) is not installed on the server.",
                detail=self.status.detail or "yt-dlp import failed",
            )
        from yt_dlp import YoutubeDL  # noqa: PLC0415

        return YoutubeDL

    # -------------------------------------------------------------- options
    def _base_options(
        self,
        *,
        cancel_event: Event | None = None,
        internal_retries: int | None = None,
        allow_playlist: bool = False,
    ) -> dict[str, Any]:
        options: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "no_color": True,
            # Playlist handling is explicit: analysis enumerates a playlist,
            # a single download always targets exactly one item.
            "noplaylist": not allow_playlist,
            "cachedir": False,
            "consoletitle": False,
            "socket_timeout": self.socket_timeout,
            # ``internal_retries`` is the number of times yt-dlp may restart a
            # whole transfer on its own. Downloads set this to 0 because
            # MediaFetch owns a bounded, progress-honest retry policy.
            "retries": self.retries if internal_retries is None else internal_retries,
            "fragment_retries": self.retries,
            "extractor_retries": 1,
            "file_access_retries": 1,
            "ignoreerrors": False,
            "ignore_no_formats_error": False,
            "logger": _YtDlpLogger(),
            "http_headers": {"User-Agent": self.user_agent},
            "nocheckcertificate": False,
        }
        if self.ffmpeg_location:
            options["ffmpeg_location"] = self.ffmpeg_location
        deno_path = shutil.which("deno")
        if deno_path:
            options["js_runtimes"] = {"deno": {"path": deno_path}}
        if self.enable_remote_components:
            options["remote_components"] = ["ejs:github"]
        if self.max_filesize > 0:
            options["max_filesize"] = self.max_filesize

        def _cancelled(_data: dict[str, Any]) -> None:
            if cancel_event is not None and cancel_event.is_set():
                raise DownloadCancelledError()

        options["progress_hooks"] = [_cancelled]
        return options

    # -------------------------------------------------------------- analyze
    def analyze(
        self,
        url: str,
        *,
        max_url_length: int = 2048,
        cancel_event: Event | None = None,
        max_playlist_entries: int = 500,
        playlist_metadata_limit: int = 100,
    ) -> MediaInfo:
        """Extract metadata for ``url``.

        A playlist URL is modelled as a playlist (its entries are enumerated,
        never downloaded); a normal URL stays a single media item.
        """
        YoutubeDL = self.require()
        validate_public_url(url, max_length=max_url_length)

        started = time.monotonic()
        # Pass 1 is deliberately cheap: single items are still fully extracted,
        # while playlist entries only fetch flat metadata.
        options = {
            **self._base_options(cancel_event=cancel_event, allow_playlist=True),
            "skip_download": True,
            "extract_flat": "in_playlist",
        }
        try:
            info = self._extract(url, options, cancel_event=cancel_event)
        except MediaFetchError as exc:
            info = self._retry_with_generic_extractor(url, options, exc, cancel_event=cancel_event)

        if not info:
            raise MediaFetchError(
                ErrorCode.UNSUPPORTED_SOURCE,
                _GENERIC_UNSUPPORTED_MESSAGE,
                detail="extractor returned no metadata",
            )

        if is_playlist_info(info) and _playlist_entry_count(info) > 1:
            info = self._enrich_playlist(
                url,
                info,
                cancel_event=cancel_event,
                metadata_limit=playlist_metadata_limit,
            )
            media = parse_media_info(info, url=url, max_playlist_entries=max_playlist_entries)
            media.source = media.source or "Public source"
            if not media.entries:
                raise MediaFetchError(
                    ErrorCode.MEDIA_UNAVAILABLE,
                    "No playable entries were found in this playlist.",
                    detail=f"empty playlist for {media.source}",
                )
            logger.info(
                "playlist analysis complete",
                extra={
                    "operation": "analyze",
                    "domain": media.source,
                    "format_count": media.entry_count,
                    "duration": round(time.monotonic() - started, 3),
                },
            )
            return media

        if is_playlist_info(info):
            # A one-entry "playlist" is one media item (Archive.org items, for
            # example); collapse it rather than reporting no formats.
            info = _collapse_single_entry(info)
        elif str(info.get("extractor_key") or info.get("extractor") or "").lower() == "generic":
            # Generic extraction succeeded on an arbitrary webpage: make that
            # provenance visible instead of presenting it as a known source.
            logger.info(
                "generic extraction discovered media",
                extra={"operation": "analyze", "domain": safe_url_for_logging(url)},
            )

        media = parse_media_info(info, url=url, max_playlist_entries=max_playlist_entries)
        media.source = media.source or "Public source"

        if not media.formats:
            # Extraction "succeeded" but produced nothing usable. Distinguish a
            # DRM-protected stream from one that simply cannot be processed.
            if info.get("_has_drm"):
                raise MediaFetchError(
                    ErrorCode.DRM_PROTECTED,
                    "This content is DRM protected and cannot be downloaded.",
                    detail=f"extraction flagged DRM for {media.source}",
                )
            raise MediaFetchError(
                ErrorCode.MEDIA_UNAVAILABLE,
                _STREAM_BUT_UNPROCESSABLE_MESSAGE,
                detail=f"formats list empty for {media.source}",
            )

        if media.is_live:
            media.warnings.append(
                "This is a live stream. MediaFetch can analyse it but cannot record it."
            )

        logger.info(
            "analysis complete",
            extra={
                "operation": "analyze",
                "domain": media.source,
                "format_count": len(media.formats),
                "duration": round(time.monotonic() - started, 3),
            },
        )
        return media

    def _extract(
        self,
        url: str,
        options: dict[str, Any],
        *,
        cancel_event: Event | None = None,
    ) -> dict[str, Any] | None:
        """One extraction pass, translating failures into MediaFetch errors."""
        YoutubeDL = self.require()
        generic_used = bool(options.get("force_generic_extractor"))
        try:
            with YoutubeDL(options) as ydl:
                return ydl.extract_info(url, download=False)
        except DownloadCancelledError:
            raise
        except Exception as exc:
            if cancel_event is not None and cancel_event.is_set():
                raise DownloadCancelledError() from exc
            generic_used = generic_used or "[generic]" in str(exc).lower()
            raise map_ytdlp_error(exc, url=url, generic_used=generic_used) from exc

    def _retry_with_generic_extractor(
        self,
        url: str,
        options: dict[str, Any],
        original_error: MediaFetchError,
        *,
        cancel_event: Event | None,
    ) -> dict[str, Any] | None:
        """Give yt-dlp's generic webpage extractor a second chance.

        yt-dlp picks the first extractor that claims a URL. Two distinct
        situations reach this point with ``UNSUPPORTED_SOURCE``:

        * a dedicated extractor claimed the URL and refused it before generic
          was ever consulted - in that case the URL is re-extracted with
          ``force_generic_extractor`` so publicly embedded/linked media on an
          arbitrary page is still discovered;
        * generic already ran in pass 1 (an unknown domain is claimed by
          Generic straight away) and found nothing - in that case the page was
          already scanned, so a second fetch would only repeat the work and
          the original (already precise) error is raised again.

        Only ``UNSUPPORTED_SOURCE`` from pass 1 triggers this - never a
        private/DRM/geo verdict, which is an access-control statement that a
        second extraction must not second-guess.
        """
        if original_error.code is not ErrorCode.UNSUPPORTED_SOURCE:
            raise original_error

        if _generic_already_claimed(url):
            # Generic extractor ran during pass 1; the page has been scanned.
            logger.info(
                "generic extraction already scanned the page",
                extra={
                    "operation": "analyze",
                    "domain": safe_url_for_logging(url),
                    "detail": original_error.detail[:200],
                },
            )
            raise original_error

        logger.info(
            "no dedicated extractor accepted the URL, retrying with generic extraction",
            extra={
                "operation": "analyze",
                "domain": safe_url_for_logging(url),
                "detail": original_error.detail[:200],
            },
        )

        generic_options = {**options, "force_generic_extractor": True}
        try:
            info = self._extract(url, generic_options, cancel_event=cancel_event)
        except MediaFetchError as generic_error:
            # Generic scanned the actual page, so its verdict is the sharper
            # diagnosis ("no media found on this page" beats "unsupported").
            # Permanent access-control outcomes survive unchanged through the
            # mapping; nothing here weakens them.
            logger.info(
                "generic extraction also failed",
                extra={
                    "operation": "analyze",
                    "domain": safe_url_for_logging(url),
                    "error_type": generic_error.code.value,
                },
            )
            raise generic_error from original_error

        if not info:
            raise original_error
        return info

    def _enrich_playlist(
        self,
        url: str,
        flat_info: dict[str, Any],
        *,
        cancel_event: Event | None,
        metadata_limit: int,
    ) -> dict[str, Any]:
        """Resolve full metadata for a small playlist, never downloading it.

        Flat playlist entries often omit title/duration. When the playlist is
        small enough this second metadata-only pass fills those in; for very
        large playlists the cheap flat entries are kept instead of hammering
        the source once per track.
        """
        entry_count = _playlist_entry_count(flat_info)
        if metadata_limit <= 0 or entry_count > metadata_limit:
            return flat_info

        entries = [entry for entry in (flat_info.get("entries") or []) if isinstance(entry, dict)]
        if entries and all((entry.get("title") or "").strip() for entry in entries):
            return flat_info

        options = {
            **self._base_options(cancel_event=cancel_event, allow_playlist=True),
            "skip_download": True,
            "extract_flat": False,
            "playlist_items": f"1:{metadata_limit}",
        }
        try:
            enriched = self._extract(url, options, cancel_event=cancel_event)
        except MediaFetchError as exc:
            logger.info(
                "playlist metadata enrichment skipped",
                extra={"operation": "analyze", "error_type": exc.code.value},
            )
            return flat_info

        if enriched and (enriched.get("entries") or []):
            return enriched
        return flat_info

    # ------------------------------------------------------------- download
    def download_stream(
        self,
        *,
        url: str,
        selector: str,
        work_dir: Path,
        prefix: str,
        cancel_event: Event | None = None,
        on_progress: ProgressCallback | None = None,
        base_bytes: int = 0,
        expected_total: int | None = None,
        extra_options: dict[str, Any] | None = None,
    ) -> Path:
        """Run one yt-dlp pass and return the downloaded file path.

        yt-dlp's own whole-transfer retry is disabled here (``retries=0``) so a
        restart is never hidden inside a single pass: MediaFetch retries in
        :class:`~app.services.downloader.MediaDownloader` with a bounded policy
        that re-extracts fresh media URLs and resets progress honestly.
        """
        YoutubeDL = self.require()
        work_dir.mkdir(parents=True, exist_ok=True)

        bridge = _ProgressBridge(
            on_progress, base_bytes=base_bytes, expected_total=expected_total
        )
        bridge.cancel_event = cancel_event

        options = self._base_options(
            cancel_event=cancel_event, internal_retries=0, allow_playlist=False
        )
        options.update(
            {
                "format": selector,
                "outtmpl": str(work_dir / f"{prefix}.%(ext)s"),
                "overwrites": True,
                "continuedl": True,
                "nopart": False,
                "writethumbnail": False,
                "writesubtitles": False,
                "writeinfojson": False,
                "postprocessors": [],
                "keepvideo": False,
                "progress_hooks": [bridge.hook],
            }
        )
        if extra_options:
            options.update(extra_options)

        try:
            with YoutubeDL(options) as ydl:
                ydl.download([url])
        except DownloadCancelledError:
            raise
        except Exception as exc:
            if cancel_event is not None and cancel_event.is_set():
                raise DownloadCancelledError() from exc
            inner = getattr(exc, "exc_info", None)
            if inner and isinstance(inner[1], DownloadCancelledError):
                raise inner[1] from exc
            raise map_ytdlp_error(exc, url=url) from exc

        produced = self._find_produced_file(work_dir, prefix)
        if produced is None:
            raise MediaFetchError(
                ErrorCode.DOWNLOAD_FAILED,
                "MediaFetch could not download this media.",
                detail=f"no file produced for selector {selector!r}",
            )
        return produced

    @staticmethod
    def _find_produced_file(work_dir: Path, prefix: str) -> Path | None:
        candidates = [
            path
            for path in work_dir.glob(f"{prefix}.*")
            if path.is_file()
            and not path.name.endswith((".part", ".ytdl", ".temp"))
            and path.stat().st_size > 0
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda item: item.stat().st_size, reverse=True)
        return candidates[0]

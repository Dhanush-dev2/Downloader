"""Direct HTTP(S) downloader.

Used when a URL points straight at a media file rather than a page that needs
extraction. Bytes are streamed to disk in fixed-size chunks so a multi-gigabyte
file never has to fit in memory.

Every request - including each redirect hop - is re-validated with
:func:`~app.utils.security.validate_public_url` before it is sent.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Callable
from urllib.parse import unquote, urljoin, urlsplit

import httpx

from app.utils.errors import DownloadCancelledError, ErrorCode, MediaFetchError
from app.utils.filenames import sanitize_filename
from app.utils.media import (
    extension_from_content_type,
    extension_from_url,
    is_streamable_content_type,
    is_manifest_content_type,
    MANIFEST_EXTENSIONS,
    media_kind_from_content_type,
    media_kind_from_url,
)
from app.utils.security import validate_public_url

logger = logging.getLogger("mediafetch.direct")

CHUNK_SIZE = 512 * 1024  # 512 KiB
MAX_REDIRECTS = 5
REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})
PROGRESS_INTERVAL = 0.2  # seconds between progress callbacks

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36 MediaFetch/1.0"
)

ProgressCallback = Callable[[int, int | None, float | None, int | None], None]


@dataclass(frozen=True, slots=True)
class DirectProbe:
    """What the server told us about a direct media URL."""

    url: str
    final_url: str
    content_type: str | None
    content_length: int | None
    filename: str
    extension: str | None
    kind: str
    accept_ranges: bool


def _int_or_none(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        parsed = int(value.strip())
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _total_from_content_range(value: str | None) -> int | None:
    """Parse ``bytes 0-0/1536000`` into ``1536000``."""
    if not value or "/" not in value:
        return None
    total = value.rsplit("/", 1)[1].strip()
    if total == "*":
        return None
    return _int_or_none(total)


def filename_from_disposition(disposition: str | None) -> str | None:
    """Extract a filename from a ``Content-Disposition`` header."""
    if not disposition:
        return None

    for part in disposition.split(";"):
        item = part.strip()
        lowered = item.lower()
        if lowered.startswith("filename*="):
            value = item.split("=", 1)[1].strip().strip('"')
            if "''" in value:
                value = value.split("''", 1)[1]
            try:
                return sanitize_filename(unquote(value))
            except Exception:  # pragma: no cover - defensive
                return None
        if lowered.startswith("filename="):
            value = item.split("=", 1)[1].strip().strip('"')
            if value:
                return sanitize_filename(unquote(value))
    return None


def filename_from_url(url: str) -> str | None:
    path = urlsplit(url).path
    last = unquote(path.rstrip("/").rpartition("/")[2])
    if not last:
        return None
    return sanitize_filename(last)


class _SpeedMeter:
    """Smooth instantaneous throughput so the UI does not flicker."""

    def __init__(self) -> None:
        self.started = time.monotonic()
        self._window_start = self.started
        self._window_bytes = 0
        self.speed: float | None = None

    def add(self, chunk_bytes: int) -> float | None:
        self._window_bytes += chunk_bytes
        now = time.monotonic()
        elapsed = now - self._window_start
        if elapsed >= 0.5:
            instant = self._window_bytes / elapsed
            # Exponential moving average, weighted towards the newest sample.
            self.speed = instant if self.speed is None else (self.speed * 0.4 + instant * 0.6)
            self._window_start = now
            self._window_bytes = 0
        return self.speed


class DirectDownloader:
    """Probe and download plain HTTP(S) media URLs."""

    def __init__(self, *, timeout: int = 30, user_agent: str = USER_AGENT) -> None:
        self.timeout = timeout
        self.user_agent = user_agent

    # ------------------------------------------------------------------ http
    def _client(self) -> httpx.Client:
        return httpx.Client(
            timeout=httpx.Timeout(connect=15.0, read=self.timeout, write=30.0, pool=15.0),
            follow_redirects=False,
            headers={
                "User-Agent": self.user_agent,
                "Accept": "*/*",
                # Keep the byte counter honest: no transparent decompression.
                "Accept-Encoding": "identity",
            },
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
        )

    def _send(
        self,
        client: httpx.Client,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> tuple[httpx.Response, str]:
        """Send a request, validating and following redirects manually."""
        current = url

        for _hop in range(MAX_REDIRECTS + 1):
            validated = validate_public_url(current)
            request = client.build_request(method, validated.url, headers=headers or {})
            response = client.send(request, follow_redirects=False)

            if response.status_code in REDIRECT_CODES:
                location = response.headers.get("location")
                response.close()
                if not location:
                    raise MediaFetchError(
                        ErrorCode.MEDIA_UNAVAILABLE,
                        "The server returned a redirect without a destination.",
                    )
                current = urljoin(validated.url, location)
                continue

            return response, validated.url

        raise MediaFetchError(
            ErrorCode.MEDIA_UNAVAILABLE,
            "The link redirects too many times to be followed.",
            detail=f"more than {MAX_REDIRECTS} redirects",
        )

    # ----------------------------------------------------------------- probe
    def probe(self, url: str, *, max_url_length: int = 2048) -> DirectProbe | None:
        """Inspect headers to decide whether ``url`` is a direct media file.

        Returns ``None`` when the target does not look like media, so the
        caller can fall back to the extraction engine.
        """
        validate_public_url(url, max_length=max_url_length)

        with self._client() as client:
            response, final_url = self._send(client, "HEAD", url)
            try:
                content_type = response.headers.get("content-type")
                length = _int_or_none(response.headers.get("content-length"))
                accept_ranges = "bytes" in (response.headers.get("accept-ranges") or "").lower()
                disposition = response.headers.get("content-disposition")

                if response.status_code >= 400 or not content_type:
                    allow_header_probe = response.status_code in {403, 405, 501} or not content_type
                    if not allow_header_probe:
                        return None
                    response.close()
                    response, final_url = self._send(
                        client, "GET", url, headers={"Range": "bytes=0-0"}
                    )
                    content_type = response.headers.get("content-type")
                    length = _int_or_none(response.headers.get("content-length"))
                    ranged_total = _total_from_content_range(
                        response.headers.get("content-range")
                    )
                    if ranged_total is not None:
                        length = ranged_total
                    accept_ranges = response.status_code == 206 or accept_ranges
                    disposition = (
                        response.headers.get("content-disposition") or disposition
                    )

                if response.status_code >= 400:
                    return None

                mime = (content_type or "").split(";", 1)[0].strip().lower()
                url_extension = extension_from_url(final_url) or extension_from_url(url)
                url_kind = media_kind_from_url(final_url) or media_kind_from_url(url)
                kind = media_kind_from_content_type(mime) or url_kind

                # HLS/DASH manifests describe media, they are not media. Their
                # bytes are a playlist of segments, so handing them to the
                # direct downloader would save that playlist as "the file".
                # yt-dlp expands them (and plays HLS/DASH through FFmpeg), so
                # they always fall through to extraction here.
                url_path_extension = extension_from_url(final_url) or extension_from_url(url)
                if (
                    url_path_extension in MANIFEST_EXTENSIONS
                    or is_manifest_content_type(mime)
                ):
                    return None

                looks_like_page = mime.startswith("text/") or mime in {
                    "application/json",
                    "application/xml",
                }
                if looks_like_page or kind is None:
                    return None

                # ``application/octet-stream`` only counts when the URL itself
                # advertises a media extension, otherwise let yt-dlp try.
                if not is_streamable_content_type(mime) and not url_kind:
                    return None

                filename = (
                    filename_from_disposition(disposition)
                    or filename_from_url(final_url)
                    or filename_from_url(url)
                )
                extension = (
                    extension_from_url(filename) if filename else None
                ) or extension_from_content_type(mime) or url_extension

                if filename is None:
                    filename = f"media.{extension}" if extension else "media"

                return DirectProbe(
                    url=url,
                    final_url=final_url,
                    content_type=content_type,
                    content_length=length,
                    filename=filename,
                    extension=extension,
                    kind=kind,
                    accept_ranges=accept_ranges,
                )
            finally:
                response.close()

    # -------------------------------------------------------------- download
    def download(
        self,
        url: str,
        destination: Path,
        *,
        on_progress: ProgressCallback | None = None,
        cancel_event: Event | None = None,
        max_bytes: int = 0,
        max_url_length: int = 2048,
    ) -> int:
        """Stream ``url`` into ``destination`` and return the byte count."""
        validate_public_url(url, max_length=max_url_length)
        destination.parent.mkdir(parents=True, exist_ok=True)

        with self._client() as client:
            response, final_url = self._send(client, "GET", url)

            if response.status_code >= 400:
                error_code = ErrorCode.MEDIA_UNAVAILABLE
                message = f"The server responded with HTTP {response.status_code}."
                if response.status_code in {401, 403}:
                    error_code = ErrorCode.PRIVATE_CONTENT
                    message = "The server refused access to this file."
                elif response.status_code == 404:
                    message = "The file no longer exists on the server."
                response.close()
                raise MediaFetchError(error_code, message, detail=f"{final_url} -> {response.status_code}")

            total = _int_or_none(response.headers.get("content-length"))
            ranged_total = _total_from_content_range(response.headers.get("content-range"))
            if ranged_total:
                total = ranged_total

            if max_bytes and total and total > max_bytes:
                response.close()
                raise MediaFetchError(
                    ErrorCode.TOO_LARGE,
                    "The file exceeds the configured size limit.",
                    detail=f"{total} bytes > MAX_FILE_SIZE={max_bytes}",
                )

            meter = _SpeedMeter()
            downloaded = 0
            last_report = 0.0

            try:
                with destination.open("wb") as handle:
                    for chunk in response.iter_bytes(CHUNK_SIZE):
                        if cancel_event is not None and cancel_event.is_set():
                            raise DownloadCancelledError()

                        handle.write(chunk)
                        downloaded += len(chunk)

                        if max_bytes and downloaded > max_bytes:
                            raise MediaFetchError(
                                ErrorCode.TOO_LARGE,
                                "The file exceeds the configured size limit.",
                                detail=f"aborted after {downloaded} bytes",
                            )

                        speed = meter.add(len(chunk))
                        if on_progress is not None:
                            now = time.monotonic()
                            if now - last_report >= PROGRESS_INTERVAL or (
                                total and downloaded >= total
                            ):
                                last_report = now
                                eta = None
                                if speed and total:
                                    eta = max(0, int((total - downloaded) / speed))
                                on_progress(downloaded, total, speed, eta)
            except (httpx.HTTPError, OSError) as exc:
                destination.unlink(missing_ok=True)
                raise MediaFetchError(
                    ErrorCode.DOWNLOAD_FAILED,
                    "The connection to the media server failed.",
                    detail=f"{type(exc).__name__}: {exc}",
                ) from exc
            except Exception:
                destination.unlink(missing_ok=True)
                raise
            finally:
                response.close()

            if on_progress is not None:
                on_progress(downloaded, total or downloaded, meter.speed, 0)

            if total and downloaded < total:
                raise MediaFetchError(
                    ErrorCode.DOWNLOAD_FAILED,
                    "The download ended before the whole file was received.",
                    detail=f"received {downloaded} of {total} bytes",
                )

            logger.info(
                "direct download finished",
                extra={"operation": "direct_download", "bytes": downloaded},
            )
            return downloaded

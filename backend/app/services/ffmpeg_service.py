"""FFmpeg integration.

FFmpeg is used for three things only:

* merging a separate video and audio stream into one container,
* remuxing (``-c copy``) so the merged file lands in the requested container
  without touching the encoded streams,
* converting/extracting audio for the MP3/M4A/Opus output options.

Re-encoding happens only when a plain copy is impossible (for example an
incompatible codec for the requested container). Nothing here uses
``shell=True`` - every argument is passed as a list element.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from threading import Event

from app.utils.errors import DownloadCancelledError, ErrorCode, MediaFetchError

logger = logging.getLogger("mediafetch.ffmpeg")

FFMPEG_INSTALL_HINT = (
    "FFmpeg was not found. Install it and make sure `ffmpeg` is available on PATH:\n"
    "  Windows : winget install --id Gyan.FFmpeg -e   (then open a new terminal)\n"
    "  macOS   : brew install ffmpeg\n"
    "  Debian  : sudo apt install ffmpeg\n"
    "  Docker  : the bundled backend image already contains FFmpeg.\n"
    "Alternatively set FFMPEG_LOCATION in your .env to the folder containing ffmpeg."
)

# Codecs that can be stored in each container without re-encoding.
_CONTAINER_VIDEO_CODECS: dict[str, set[str]] = {
    "mp4": {"avc1", "avc3", "h264", "hev1", "hvc1", "av01", "mp4v"},
    "mov": {"avc1", "avc3", "h264", "hev1", "hvc1", "av01", "mp4v"},
    "mkv": {"avc1", "avc3", "h264", "hev1", "hvc1", "av01", "vp8", "vp9", "mpeg4", "theora"},
    "webm": {"vp8", "vp9", "av01", "av1"},
}

_CONTAINER_AUDIO_CODECS: dict[str, set[str]] = {
    "mp4": {"mp4a", "aac", "mp3", "ac3", "eac3"},
    "mov": {"mp4a", "aac", "mp3", "ac3", "eac3"},
    "mkv": {"mp4a", "aac", "mp3", "opus", "vorbis", "flac", "ac3", "eac3"},
    "webm": {"opus", "vorbis"},
}

_AUDIO_ENCODER_ARGS: dict[str, list[str]] = {
    "mp3": ["-c:a", "libmp3lame"],
    "m4a": ["-c:a", "aac"],
    "aac": ["-c:a", "aac"],
    "opus": ["-c:a", "libopus"],
    "ogg": ["-c:a", "libvorbis"],
    "flac": ["-c:a", "flac"],
    "wav": ["-c:a", "pcm_s16le"],
}

# Audio formats that cannot actually carry a chosen bitrate.
LOSSLESS_AUDIO_FORMATS = frozenset({"flac", "wav", "alac", "aiff"})

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass(frozen=True, slots=True)
class FFmpegStatus:
    """Result of probing the host for FFmpeg."""

    available: bool
    ffmpeg_path: str | None = None
    ffprobe_path: str | None = None
    version: str | None = None
    detail: str | None = None

    @property
    def hint(self) -> str | None:
        return None if self.available else FFMPEG_INSTALL_HINT


def container_supports(container: str, vcodec: str | None, acodec: str | None) -> bool:
    """True when both codecs can be stored in ``container`` without re-encoding."""
    key = (container or "").lower().lstrip(".")

    def _ok(codec: str | None, table: dict[str, set[str]]) -> bool:
        if not codec or codec == "none":
            return True
        allowed = table.get(key)
        if not allowed:
            return False
        name = codec.split(".", 1)[0].lower()
        return name in allowed

    return _ok(vcodec, _CONTAINER_VIDEO_CODECS) and _ok(acodec, _CONTAINER_AUDIO_CODECS)


class FFmpegService:
    """Thin, cancellation-aware wrapper around the FFmpeg CLI."""

    def __init__(self, location: str | None = None) -> None:
        self._location = location
        self._status: FFmpegStatus | None = None

    # ------------------------------------------------------------- discovery
    def _winget_candidate_dirs(self) -> list[Path]:
        """Standard per-user winget install locations, environment-derived.

        winget's user-scoped installs (for example the common Gyan.FFmpeg
        package) land under ``%LOCALAPPDATA%\\Microsoft\\WinGet`` and are
        exposed through the ``Links`` shim directory. A process whose PATH was
        captured *before* such an install never sees that directory, so a
        short, environment-derived search keeps discovery working without any
        machine-specific configuration. No personal paths are hardcoded.
        """
        if os.name != "nt":
            return []
        local_app_data = os.environ.get("LOCALAPPDATA")
        if not local_app_data:
            return []
        winget_root = Path(local_app_data) / "Microsoft" / "WinGet"
        candidates = [winget_root / "Links"]
        packages = winget_root / "Packages"
        if packages.is_dir():
            # Shallow, name-based glob: package folder, version folder, bin.
            candidates.extend(sorted(packages.glob("*FFmpeg*/*/bin")))
        return candidates

    @staticmethod
    def _binary_runs(path: Path) -> bool:
        """True when ``path`` is an executable that answers ``-version``."""
        try:
            completed = subprocess.run(  # noqa: S603 - fixed argv, no shell
                [str(path), "-hide_banner", "-version"],
                capture_output=True,
                text=True,
                timeout=10,
                shell=False,
                creationflags=_CREATE_NO_WINDOW,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        return completed.returncode == 0

    def _resolve(self, binary: str) -> str | None:
        if self._location:
            candidate = Path(self._location)
            if candidate.is_dir():
                for name in (binary, f"{binary}.exe"):
                    found = candidate / name
                    if found.exists():
                        return str(found)
            elif candidate.exists():
                return str(candidate)
        found = shutil.which(binary)
        if found:
            return found
        # Windows fallback for a stale process PATH: a backend started before
        # winget installed FFmpeg cannot see the shim directory on PATH. Every
        # candidate must actually execute before it is accepted.
        for directory in self._winget_candidate_dirs():
            for name in (binary, f"{binary}.exe"):
                candidate = directory / name
                if candidate.exists() and self._binary_runs(candidate):
                    return str(candidate)
        return None

    def probe(self, *, force: bool = False) -> FFmpegStatus:
        """Locate FFmpeg/FFprobe and read the version string."""
        if self._status is not None and not force:
            return self._status

        ffmpeg_path = self._resolve("ffmpeg")
        if not ffmpeg_path:
            self._status = FFmpegStatus(
                available=False,
                detail="The `ffmpeg` executable was not found on PATH.",
            )
            return self._status

        version: str | None = None
        try:
            completed = subprocess.run(  # noqa: S603 - fixed argv, no shell
                [ffmpeg_path, "-hide_banner", "-version"],
                capture_output=True,
                text=True,
                timeout=15,
                shell=False,
                creationflags=_CREATE_NO_WINDOW,
            )
            if completed.returncode == 0:
                version = completed.stdout.splitlines()[0].strip() if completed.stdout else None
        except (OSError, subprocess.SubprocessError) as exc:
            self._status = FFmpegStatus(
                available=False,
                ffmpeg_path=ffmpeg_path,
                detail=f"FFmpeg could not be executed: {type(exc).__name__}",
            )
            return self._status

        self._status = FFmpegStatus(
            available=True,
            ffmpeg_path=ffmpeg_path,
            ffprobe_path=self._resolve("ffprobe"),
            version=version,
        )
        return self._status

    @property
    def available(self) -> bool:
        return self.probe().available

    @property
    def path(self) -> str | None:
        return self.probe().ffmpeg_path

    @property
    def version(self) -> str | None:
        return self.probe().version

    def require(self) -> str:
        """Return the FFmpeg path or raise ``FFMPEG_UNAVAILABLE``."""
        status = self.probe()
        if not status.available or not status.ffmpeg_path:
            raise MediaFetchError(
                ErrorCode.FFMPEG_UNAVAILABLE,
                "FFmpeg is required for this operation but is not installed on the server.",
                detail=FFMPEG_INSTALL_HINT,
            )
        return status.ffmpeg_path

    # -------------------------------------------------------------- runners
    def _run(
        self,
        args: list[str],
        *,
        cancel_event: Event | None = None,
        timeout: int = 3600,
    ) -> None:
        """Run FFmpeg, honouring cancellation, without a shell."""
        binary = self.require()
        command = [binary, "-hide_banner", "-nostdin", "-loglevel", "error", "-y", *args]

        logger.info("running ffmpeg", extra={"operation": args[0] if args else "ffmpeg"})
        started = time.monotonic()

        try:
            process = subprocess.Popen(  # noqa: S603 - list args, shell=False
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                text=True,
                shell=False,
                creationflags=_CREATE_NO_WINDOW,
            )
        except OSError as exc:
            raise MediaFetchError(
                ErrorCode.FFMPEG_UNAVAILABLE,
                "FFmpeg could not be started on the server.",
                detail=f"{type(exc).__name__}: {exc}",
            ) from exc

        deadline = started + timeout
        while process.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                process.kill()
                process.wait(timeout=10)
                raise DownloadCancelledError("Download cancelled while processing media")
            if time.monotonic() > deadline:
                process.kill()
                process.wait(timeout=10)
                raise MediaFetchError(
                    ErrorCode.PROCESSING_FAILED,
                    detail=f"ffmpeg timed out after {timeout}s",
                )
            time.sleep(0.15)

        _, stderr = process.communicate()
        if process.returncode != 0:
            tail = (stderr or "").strip().splitlines()[-8:]
            raise MediaFetchError(
                ErrorCode.PROCESSING_FAILED,
                "Processing the media with FFmpeg failed.",
                detail="ffmpeg exited with code "
                f"{process.returncode}: {' | '.join(tail) or 'no output'}",
            )

        logger.info(
            "ffmpeg finished",
            extra={"operation": "ffmpeg", "duration": round(time.monotonic() - started, 3)},
        )

    # ------------------------------------------------------------ operations
    def merge_video_audio(
        self,
        video_path: Path,
        audio_path: Path,
        output_path: Path,
        *,
        container: str = "mp4",
        cancel_event: Event | None = None,
    ) -> Path:
        """Combine a video-only and an audio-only file.

        Tries a stream copy first (fast, lossless) and only re-encodes when the
        container cannot hold the source codecs.
        """
        self.require()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        extra = ["-movflags", "+faststart"] if container in {"mp4", "mov"} else []

        copy_args = [
            "-i", str(video_path),
            "-i", str(audio_path),
            "-map", "0:v:0",
            "-map", "1:a:0",
            "-c", "copy",
            "-map_metadata", "0",
            *extra,
            str(output_path),
        ]
        try:
            self._run(copy_args, cancel_event=cancel_event)
            return output_path
        except MediaFetchError as exc:
            logger.warning(
                "stream copy merge failed, re-encoding",
                extra={"error_type": type(exc).__name__, "detail": exc.detail[:300]},
            )
            if output_path.exists():
                output_path.unlink(missing_ok=True)

        encode_args = [
            "-i", str(video_path),
            "-i", str(audio_path),
            "-map", "0:v:0",
            "-map", "1:a:0",
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "20",
            "-c:a", "aac",
            "-b:a", "192k",
            "-map_metadata", "0",
            *extra,
            str(output_path),
        ]
        self._run(encode_args, cancel_event=cancel_event)
        return output_path

    def remux_video(
        self,
        source_path: Path,
        output_path: Path,
        *,
        container: str = "mp4",
        cancel_event: Event | None = None,
    ) -> Path:
        """Put ``source_path`` into ``container``, copying streams when possible."""
        self.require()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        if output_path.exists() and output_path != source_path:
            output_path.unlink(missing_ok=True)

        extra = ["-movflags", "+faststart"] if container in {"mp4", "mov"} else []
        copy_args = ["-i", str(source_path), "-c", "copy", *extra, str(output_path)]
        try:
            self._run(copy_args, cancel_event=cancel_event)
            return output_path
        except MediaFetchError as exc:
            logger.warning(
                "remux failed, re-encoding",
                extra={"error_type": type(exc).__name__, "detail": exc.detail[:300]},
            )
            output_path.unlink(missing_ok=True)

        encode_args = [
            "-i", str(source_path),
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "20",
            "-c:a", "aac",
            "-b:a", "192k",
            *extra,
            str(output_path),
        ]
        self._run(encode_args, cancel_event=cancel_event)
        return output_path

    def convert_audio(
        self,
        source_path: Path,
        output_path: Path,
        *,
        container: str = "mp3",
        bitrate: int | None = 192,
        cancel_event: Event | None = None,
    ) -> Path:
        """Extract or transcode audio into ``container``.

        ``bitrate`` is only applied to lossy codecs; converting a low bitrate
        source to a higher one does not restore quality, it only avoids a
        second generation of loss.
        """
        self.require()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        if output_path.exists():
            output_path.unlink(missing_ok=True)

        key = (container or "mp3").lower().lstrip(".")
        encoder = _AUDIO_ENCODER_ARGS.get(key)
        if encoder is None:
            raise MediaFetchError(
                ErrorCode.FORMAT_UNAVAILABLE,
                f"The audio format '{container}' is not supported.",
                detail=f"unsupported audio container: {container}",
            )

        args = ["-i", str(source_path), "-vn", "-map_metadata", "0", *encoder]
        if key not in LOSSLESS_AUDIO_FORMATS and bitrate:
            args += ["-b:a", f"{int(bitrate)}k"]
        args.append(str(output_path))

        self._run(args, cancel_event=cancel_event)
        return output_path

    def cleanup_temp(self, directory: Path) -> None:
        """Remove a scratch directory produced during processing."""
        shutil.rmtree(directory, ignore_errors=True)


def describe_environment() -> str:
    """Human readable platform hint used in startup diagnostics."""
    return f"python {sys.version.split()[0]} on {os.name}"

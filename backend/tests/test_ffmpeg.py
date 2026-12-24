"""Tests for FFmpeg/FFprobe detection, configuration, diagnostics, and processing."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from app.config import Settings
from app.services.diagnostics import validate_environment
from app.services.ffmpeg_service import (
    FFMPEG_INSTALL_HINT,
    FFPROBE_MISSING_WARNING,
    FFmpegService,
    FFmpegStatus,
)
from app.services.ytdlp_service import YtDlpService
from app.utils.errors import ErrorCode, MediaFetchError


def _fake_versions(mapping: dict[str, str | None]):
    def _reader(path: str) -> str | None:
        return mapping.get(path)

    return _reader


# --------------------------------------------------------------------------- #
# PATH & FFMPEG_LOCATION detection
# --------------------------------------------------------------------------- #
def test_detects_ffmpeg_and_ffprobe_from_path(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.ffmpeg_service.shutil.which",
        lambda name: f"/usr/bin/{name}" if name in {"ffmpeg", "ffprobe"} else None,
    )
    monkeypatch.setattr(
        FFmpegService,
        "_read_version",
        staticmethod(
            _fake_versions(
                {
                    "/usr/bin/ffmpeg": "ffmpeg version 7.0",
                    "/usr/bin/ffprobe": "ffprobe version 7.0",
                }
            )
        ),
    )

    service = FFmpegService()
    status = service.probe(force=True)

    assert status.available is True
    assert status.ffprobe_available is True
    assert status.ffmpeg_path == "/usr/bin/ffmpeg"
    assert status.ffprobe_path == "/usr/bin/ffprobe"
    assert status.version == "ffmpeg version 7.0"
    assert status.ffprobe_version == "ffprobe version 7.0"
    assert Path(service.resolved_dir or "") == Path("/usr/bin")


def test_custom_ffmpeg_location_directory(tmp_path, monkeypatch) -> None:
    bin_dir = tmp_path / "custom-ffmpeg"
    bin_dir.mkdir()
    ffmpeg_bin = bin_dir / "ffmpeg"
    ffprobe_bin = bin_dir / "ffprobe"
    ffmpeg_bin.write_bytes(b"fake")
    ffprobe_bin.write_bytes(b"fake")

    monkeypatch.setattr("app.services.ffmpeg_service.shutil.which", lambda _: None)
    monkeypatch.setattr(
        FFmpegService,
        "_read_version",
        staticmethod(
            _fake_versions(
                {
                    str(ffmpeg_bin): "ffmpeg version custom",
                    str(ffprobe_bin): "ffprobe version custom",
                }
            )
        ),
    )

    service = FFmpegService(str(bin_dir))
    status = service.probe(force=True)

    assert status.available is True
    assert status.ffprobe_available is True
    assert status.ffmpeg_path == str(ffmpeg_bin)
    assert status.ffprobe_path == str(ffprobe_bin)
    assert service.resolved_dir == str(bin_dir)


def test_custom_ffmpeg_location_file_resolves_sibling_ffprobe(tmp_path, monkeypatch) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    ffmpeg_bin = bin_dir / "ffmpeg.exe"
    ffprobe_bin = bin_dir / "ffprobe.exe"
    ffmpeg_bin.write_bytes(b"fake")
    ffprobe_bin.write_bytes(b"fake")

    monkeypatch.setattr("app.services.ffmpeg_service.shutil.which", lambda _: None)
    monkeypatch.setattr(
        FFmpegService,
        "_read_version",
        staticmethod(
            _fake_versions(
                {
                    str(ffmpeg_bin): "ffmpeg version win",
                    str(ffprobe_bin): "ffprobe version win",
                }
            )
        ),
    )

    service = FFmpegService(str(ffmpeg_bin))
    status = service.probe(force=True)

    assert status.available is True
    assert status.ffmpeg_path == str(ffmpeg_bin)
    # Must resolve to sibling ffprobe.exe rather than returning ffmpeg.exe itself.
    assert status.ffprobe_path == str(ffprobe_bin)
    assert status.ffprobe_path != status.ffmpeg_path


def test_custom_ffmpeg_location_file_without_sibling_ffprobe(tmp_path, monkeypatch) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    ffmpeg_bin = bin_dir / "ffmpeg.exe"
    ffmpeg_bin.write_bytes(b"fake")

    monkeypatch.setattr("app.services.ffmpeg_service.shutil.which", lambda _: None)
    monkeypatch.setattr(FFmpegService, "_winget_candidate_dirs", lambda self: [])
    monkeypatch.setattr(
        FFmpegService,
        "_read_version",
        staticmethod(_fake_versions({str(ffmpeg_bin): "ffmpeg version win"})),
    )

    service = FFmpegService(str(ffmpeg_bin))
    status = service.probe(force=True)

    assert status.available is True
    assert status.ffprobe_available is False
    assert status.ffprobe_path is None


# --------------------------------------------------------------------------- #
# Missing / broken executable handling & diagnostics
# --------------------------------------------------------------------------- #
def test_missing_ffmpeg_reports_unavailable_and_raises(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("app.services.ffmpeg_service.shutil.which", lambda _: None)
    monkeypatch.setattr(FFmpegService, "_winget_candidate_dirs", lambda self: [])

    service = FFmpegService()
    status = service.probe(force=True)

    assert status.available is False
    assert status.ffprobe_available is False
    assert status.hint == FFMPEG_INSTALL_HINT

    with pytest.raises(MediaFetchError) as excinfo:
        service.require()
    assert excinfo.value.code is ErrorCode.FFMPEG_UNAVAILABLE

    settings = Settings(download_dir=tmp_path / "downloads", ffmpeg_location="")
    errors, _warnings = validate_environment(settings, YtDlpService(), service)
    assert FFMPEG_INSTALL_HINT in errors


def test_missing_ffprobe_emits_warning_when_ffmpeg_available(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.ffmpeg_service.shutil.which",
        lambda name: "/usr/bin/ffmpeg" if name == "ffmpeg" else None,
    )
    monkeypatch.setattr(FFmpegService, "_winget_candidate_dirs", lambda self: [])
    monkeypatch.setattr(
        FFmpegService,
        "_read_version",
        staticmethod(_fake_versions({"/usr/bin/ffmpeg": "ffmpeg version 7.0"})),
    )

    service = FFmpegService()
    status = service.probe(force=True)

    assert status.available is True
    assert status.ffprobe_available is False

    settings = Settings(download_dir=tmp_path / "downloads", ffmpeg_location="")
    errors, warnings = validate_environment(settings, YtDlpService(), service)
    assert not any("FFmpeg (and FFprobe) were not found" in e for e in errors)
    assert FFPROBE_MISSING_WARNING in warnings


def test_unrunnable_ffprobe_is_marked_unavailable(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.ffmpeg_service.shutil.which",
        lambda name: f"/usr/bin/{name}" if name in {"ffmpeg", "ffprobe"} else None,
    )
    monkeypatch.setattr(
        FFmpegService,
        "_read_version",
        staticmethod(
            _fake_versions(
                {
                    "/usr/bin/ffmpeg": "ffmpeg version 7.0",
                    "/usr/bin/ffprobe": None,
                }
            )
        ),
    )

    status = FFmpegService().probe(force=True)

    assert status.available is True
    assert status.ffprobe_available is False
    assert status.ffprobe_path is None
    assert status.ffprobe_version is None


def test_invalid_ffmpeg_location_warns_in_diagnostics(tmp_path, monkeypatch) -> None:
    missing_dir = tmp_path / "does-not-exist"
    empty_dir = tmp_path / "empty-dir"
    empty_dir.mkdir()

    fake_status = FFmpegStatus(
        available=True,
        ffmpeg_path="/usr/bin/ffmpeg",
        ffprobe_path="/usr/bin/ffprobe",
        version="ffmpeg 7.0",
        ffprobe_version="ffprobe 7.0",
    )
    monkeypatch.setattr(FFmpegService, "probe", lambda self, force=False: fake_status)

    _, warnings_missing = validate_environment(
        Settings(download_dir=tmp_path / "dl1", ffmpeg_location=str(missing_dir)),
        YtDlpService(),
        FFmpegService(str(missing_dir)),
    )
    assert any("does not exist" in w for w in warnings_missing)

    _, warnings_empty = validate_environment(
        Settings(download_dir=tmp_path / "dl2", ffmpeg_location=str(empty_dir)),
        YtDlpService(),
        FFmpegService(str(empty_dir)),
    )
    assert any("does not contain `ffmpeg`" in w for w in warnings_empty)


def test_health_endpoint_reports_missing_ffmpeg_and_ffprobe(client, monkeypatch) -> None:
    missing_status = FFmpegStatus(available=False, detail="missing")
    monkeypatch.setattr(FFmpegService, "probe", lambda self, force=False: missing_status)

    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["ffmpeg"] is False
    assert body["ffprobe"] is False
    assert any("winget install --id Gyan.FFmpeg -e" in w for w in body["warnings"])


# --------------------------------------------------------------------------- #
# yt-dlp wiring
# --------------------------------------------------------------------------- #
def test_ytdlp_base_options_passes_ffmpeg_location() -> None:
    opts_with = YtDlpService(ffmpeg_location="/opt/ffmpeg/bin")._base_options()
    assert opts_with["ffmpeg_location"] == "/opt/ffmpeg/bin"

    opts_without = YtDlpService(ffmpeg_location=None)._base_options()
    assert "ffmpeg_location" not in opts_without


def test_deps_passes_resolved_ffmpeg_dir_to_ytdlp(monkeypatch) -> None:
    from app import deps

    deps.reset_services()
    monkeypatch.setattr(deps.settings, "ffmpeg_location", "")
    monkeypatch.setattr(
        FFmpegService,
        "probe",
        lambda self, force=False: FFmpegStatus(
            available=True,
            ffmpeg_path="/custom/bin/ffmpeg",
            ffprobe_path="/custom/bin/ffprobe",
        ),
    )

    try:
        ytdlp = deps.get_ytdlp_service()
        assert ytdlp.ffmpeg_location == str(Path("/custom/bin/ffmpeg").parent)
    finally:
        deps.reset_services()


# --------------------------------------------------------------------------- #
# Real FFmpeg/FFprobe merge, remux, and audio conversion tests
# --------------------------------------------------------------------------- #
def _ffprobe_streams(ffprobe_path: str, media_path: Path) -> list[dict]:
    completed = subprocess.run(
        [
            ffprobe_path,
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,codec_name",
            "-of",
            "json",
            str(media_path),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    return json.loads(completed.stdout).get("streams", [])


def test_real_ffmpeg_merge_remux_and_audio_conversion(tmp_path) -> None:
    service = FFmpegService()
    status = service.probe(force=True)
    if not status.available or not status.ffmpeg_path or not status.ffprobe_path:
        pytest.skip("FFmpeg and FFprobe are not installed in this environment")

    video_only = tmp_path / "video_only.mp4"
    audio_only = tmp_path / "audio_only.m4a"
    merged_mp4 = tmp_path / "merged.mp4"
    remuxed_mkv = tmp_path / "remuxed.mkv"
    converted_mp3 = tmp_path / "converted.mp3"

    # Generate tiny synthetic streams (0.5s) without touching the network.
    subprocess.run(
        [
            status.ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=160x120:d=0.5",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(video_only),
        ],
        check=True,
        timeout=30,
    )
    subprocess.run(
        [
            status.ffmpeg_path,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=0.5",
            "-c:a",
            "aac",
            str(audio_only),
        ],
        check=True,
        timeout=30,
    )

    service.merge_video_audio(video_only, audio_only, merged_mp4, container="mp4")
    merged_streams = _ffprobe_streams(status.ffprobe_path, merged_mp4)
    merged_types = {s.get("codec_type") for s in merged_streams}
    assert merged_types == {"video", "audio"}

    service.remux_video(merged_mp4, remuxed_mkv, container="mkv")
    remuxed_types = {s.get("codec_type") for s in _ffprobe_streams(status.ffprobe_path, remuxed_mkv)}
    assert remuxed_types == {"video", "audio"}

    service.convert_audio(audio_only, converted_mp3, container="mp3", bitrate=128)
    mp3_streams = _ffprobe_streams(status.ffprobe_path, converted_mp3)
    assert any(s.get("codec_type") == "audio" and s.get("codec_name") == "mp3" for s in mp3_streams)

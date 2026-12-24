"""Filename sanitisation, path traversal and header tests."""

from __future__ import annotations

import pytest

from app.utils.errors import MediaFetchError
from app.utils.filenames import (
    ascii_filename,
    build_output_filename,
    content_disposition,
    safe_join,
    sanitize_extension,
    sanitize_filename,
    sanitize_stem,
    unique_path,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("../../evil.exe", "evil.exe"),
        ("..\\..\\evil.exe", "evil.exe"),
        ("/etc/passwd", "passwd"),
        ("C:\\Windows\\System32\\cmd.exe", "cmd.exe"),
        ("my video.mp4", "my video.mp4"),
        ("My Video - 1080p.mp4", "My Video - 1080p.mp4"),
        ("...", "media"),
        ("", "media"),
        ("..", "media"),
        ("/", "media"),
    ],
)
def test_sanitize_filename_removes_paths(value: str, expected: str) -> None:
    assert sanitize_filename(value) == expected


def test_sanitize_filename_strips_control_characters() -> None:
    assert sanitize_filename("bad\x00na\x1fme.mp4") == "badname.mp4"


def test_sanitize_filename_removes_windows_reserved_characters() -> None:
    assert sanitize_filename('a<b>c:d"e|f?g*h.mp4') == "abcdefgh.mp4"


def test_sanitize_filename_protects_windows_reserved_names() -> None:
    assert sanitize_filename("CON.txt") == "file_CON.txt"
    assert sanitize_filename("nul") == "file_nul"
    assert sanitize_filename("COM1.mp4") == "file_COM1.mp4"


def test_sanitize_filename_truncates_long_names() -> None:
    result = sanitize_filename("x" * 400 + ".mp4", max_length=60)
    assert len(result) <= 60
    assert result.endswith(".mp4")


def test_sanitize_filename_keeps_unicode() -> None:
    assert sanitize_filename("café ☕.mp4") == "café ☕.mp4"


def test_sanitize_filename_collapses_dot_runs() -> None:
    assert sanitize_filename("video...mp4") == "video.mp4"


def test_sanitize_stem_fallback() -> None:
    assert sanitize_stem("") == "media"
    assert sanitize_stem("   ") == "media"
    assert sanitize_stem("....") == "media"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("mp4", "mp4"),
        (".MP4", "mp4"),
        ("./../../etc/passwd", ""),
        ("", ""),
        ("x" * 20, ""),
        ("m4a", "m4a"),
        ("tar.gz", ""),
    ],
)
def test_sanitize_extension(value: str, expected: str) -> None:
    assert sanitize_extension(value) == expected


def test_build_output_filename_appends_quality() -> None:
    assert build_output_filename("My Video", "mp4", quality_label="1080p") == (
        "My Video - 1080p.mp4"
    )


def test_build_output_filename_without_quality() -> None:
    assert build_output_filename("My Video", "mp3") == "My Video.mp3"


def test_build_output_filename_sanitises_title() -> None:
    assert build_output_filename("../../evil", "mp4") == "evil.mp4"
    assert "/" not in build_output_filename("a/b", "mp4")


def test_build_output_filename_uses_fallback_for_empty_title() -> None:
    assert build_output_filename("", "mp4") == "mediafetch-download.mp4"


# --------------------------------------------------------------------------- #
# safe_join / unique_path
# --------------------------------------------------------------------------- #
def test_safe_join_keeps_files_inside_the_directory(tmp_path) -> None:
    result = safe_join(tmp_path, "../../evil.exe")
    assert result.parent == tmp_path.resolve()
    assert result.name == "evil.exe"


def test_safe_join_flattens_nested_paths(tmp_path) -> None:
    result = safe_join(tmp_path, "sub/dir/file.mp4")
    assert result.parent == tmp_path.resolve()
    assert result.name == "file.mp4"


def test_safe_join_rejects_absolute_escape(tmp_path) -> None:
    result = safe_join(tmp_path, "C:\\Windows\\evil.exe")
    assert result.parent == tmp_path.resolve()


def test_safe_join_raises_on_empty_result(tmp_path) -> None:
    # sanitize_filename always returns something, so traversal is neutralised
    # rather than erroring - but the result must never leave the directory.
    assert safe_join(tmp_path, "..").parent == tmp_path.resolve()


def test_unique_path_avoids_collisions(tmp_path) -> None:
    first = unique_path(tmp_path, "video.mp4")
    first.write_bytes(b"x")
    second = unique_path(tmp_path, "video.mp4")
    assert second != first
    assert second.name == "video (1).mp4"


# --------------------------------------------------------------------------- #
# HTTP headers
# --------------------------------------------------------------------------- #
def test_content_disposition_is_rfc5987_compliant() -> None:
    header = content_disposition("My Video - 1080p.mp4")
    assert header.startswith("attachment;")
    assert 'filename="My Video - 1080p.mp4"' in header
    assert "filename*=UTF-8''" in header


def test_content_disposition_sanitises_traversal() -> None:
    header = content_disposition("../../evil.exe")
    assert "../" not in header
    assert "evil.exe" in header


def test_content_disposition_handles_non_ascii() -> None:
    header = content_disposition("vídeo café.mp4")
    assert "filename*=UTF-8''v%C3%ADdeo%20caf%C3%A9.mp4" in header
    assert 'filename="video cafe.mp4"' in header


def test_ascii_filename_fallback() -> None:
    assert ascii_filename("vídeo.mp4") == "video.mp4"
    assert ascii_filename("") == "download"


def test_sanitize_filename_is_idempotent() -> None:
    once = sanitize_filename("../../My Video: Part 1.mp4")
    assert sanitize_filename(once) == once


@pytest.mark.parametrize(
    "crafted",
    [
        "../../etc/passwd",
        "..\\..\\Windows\\System32\\drivers\\etc\\hosts",
        "....//....//evil.sh",
        "%2e%2e%2fevil.sh",
    ],
)
def test_crafted_names_never_escape_the_base_directory(tmp_path, crafted: str) -> None:
    resolved = safe_join(tmp_path, crafted)
    assert resolved.parent == tmp_path.resolve()
    assert ".." not in resolved.parts

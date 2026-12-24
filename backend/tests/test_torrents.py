"""Phase 1 tests: magnet validation and torrent path sanitisation.

Everything here is pure and offline: no DNS, no sockets, no libtorrent import.
"""

from __future__ import annotations

import base64
from pathlib import Path, PurePosixPath

import pytest

from app.utils.errors import ErrorCode, MediaFetchError
from app.utils.security import validate_magnet_uri, validate_public_url
from app.utils.torrents import (
    safe_torrent_destination,
    sanitize_torrent_component,
    sanitize_torrent_path,
)

# --------------------------------------------------------------------------- #
# Fixtures / constants
# --------------------------------------------------------------------------- #
INFO_HASH_HEX = "c12fe1c06bba254a9dc9f519b335aa7c1367a88a"
# 40 hex characters is the base32 representation of the same 20 bytes.
INFO_HASH_BASE32 = base64.b32encode(bytes.fromhex(INFO_HASH_HEX)).decode("ascii")
BTMH_HASH = "1220" + "a" * 64


def _magnet(**params: str) -> str:
    query = "&".join(f"{key}={value}" for key, value in params.items())
    return f"magnet:?{query}"


# --------------------------------------------------------------------------- #
# validate_magnet_uri - accepted forms
# --------------------------------------------------------------------------- #
def test_valid_magnet_with_hex_info_hash() -> None:
    result = validate_magnet_uri(_magnet(xt=f"urn:btih:{INFO_HASH_HEX}"))
    assert result.hash_kind == "btih"
    assert result.info_hash == INFO_HASH_HEX
    assert result.display_name is None


def test_hex_info_hash_is_lowercased() -> None:
    result = validate_magnet_uri(_magnet(xt=f"urn:btih:{INFO_HASH_HEX.upper()}"))
    assert result.info_hash == INFO_HASH_HEX


def test_valid_magnet_with_base32_info_hash() -> None:
    result = validate_magnet_uri(_magnet(xt=f"urn:btih:{INFO_HASH_BASE32}"))
    assert result.hash_kind == "btih"
    assert result.info_hash == INFO_HASH_HEX


def test_base32_all_zero_hash_literal() -> None:
    result = validate_magnet_uri(_magnet(xt=f"urn:btih:{'A' * 32}"))
    assert result.info_hash == "0" * 40


def test_valid_magnet_with_btmh() -> None:
    result = validate_magnet_uri(_magnet(xt=f"urn:btmh:{BTMH_HASH}"))
    assert result.hash_kind == "btmh"
    assert result.info_hash == BTMH_HASH


def test_display_name_is_captured() -> None:
    result = validate_magnet_uri(
        _magnet(**{"xt": f"urn:btih:{INFO_HASH_HEX}", "dn": "Public%20Domain%20Film"})
    )
    assert result.display_name == "Public Domain Film"


def test_uri_is_trimmed() -> None:
    raw = f"  {_magnet(xt=f'urn:btih:{INFO_HASH_HEX}')}  "
    assert validate_magnet_uri(raw).uri.startswith("magnet:?")


def test_supported_xt_survives_an_unsupported_one() -> None:
    magnet = (
        f"magnet:?xt=urn:sha1:zzzz&xt=urn:btih:{INFO_HASH_HEX}"
    )
    assert validate_magnet_uri(magnet).info_hash == INFO_HASH_HEX


# --------------------------------------------------------------------------- #
# validate_magnet_uri - rejections
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "uri",
    [
        "",
        "   ",
        "magnet:",
        "magnet:?",
        "magnet:?dn=no-hash-here",
        "magnet:?xt=",
        "not a magnet at all",
        "https://example.com/file.torrent",
        "magnet:?xt=urn:btih:tooshort",
        # 39 hex characters: one short of a valid btih.
        "magnet:?xt=urn:btih:" + "a" * 39,
        # Correct length but not hex (and not valid base32 either).
        "magnet:?xt=urn:btih:" + "z" * 40,
        # btmh with an odd number of hex digits.
        "magnet:?xt=urn:btmh:1220abc",
    ],
)
def test_malformed_magnets_are_rejected(uri: str) -> None:
    with pytest.raises(MediaFetchError) as excinfo:
        validate_magnet_uri(uri)
    assert excinfo.value.code is ErrorCode.INVALID_URL


def test_missing_xt_is_rejected() -> None:
    with pytest.raises(MediaFetchError) as excinfo:
        validate_magnet_uri("magnet:?dn=Some%20File&tr=udp%3A%2F%2Ftracker.example")
    assert excinfo.value.code is ErrorCode.INVALID_URL
    assert "xt" in excinfo.value.detail


@pytest.mark.parametrize(
    "uri",
    [
        "magnet:?xt=urn:sha1:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "magnet:?xt=urn:sha1:abc&xt=urn:sha256:def",
        "magnet:?xt=urn:md5:abc&xt=urn:ed2k:xyz&xt=urn:tree:tiger:abc",
    ],
)
def test_multiple_unsupported_xt_values_are_rejected(uri: str) -> None:
    with pytest.raises(MediaFetchError) as excinfo:
        validate_magnet_uri(uri)
    assert excinfo.value.code is ErrorCode.INVALID_URL


def test_conflicting_info_hashes_are_rejected() -> None:
    other = "0" * 40
    magnet = f"magnet:?xt=urn:btih:{INFO_HASH_HEX}&xt=urn:btih:{other}"
    with pytest.raises(MediaFetchError) as excinfo:
        validate_magnet_uri(magnet)
    assert excinfo.value.code is ErrorCode.INVALID_URL


@pytest.mark.parametrize(
    "uri",
    [
        f"magnet:?xt=urn:btih:{INFO_HASH_HEX}\x00",
        f"magnet:?xt=urn:btih:{INFO_HASH_HEX}\n",
        f"magnet:?xt=urn:btih:\t{INFO_HASH_HEX}",
        "magnet:?dn=bad\x07name&xt=urn:btih:" + INFO_HASH_HEX,
    ],
)
def test_control_characters_are_rejected(uri: str) -> None:
    with pytest.raises(MediaFetchError) as excinfo:
        validate_magnet_uri(uri)
    assert excinfo.value.code is ErrorCode.INVALID_URL
    assert "control" in excinfo.value.detail.lower()


def test_excessive_uri_length_is_rejected() -> None:
    oversized = f"magnet:?xt=urn:btih:{INFO_HASH_HEX}&dn=" + "x" * 5000
    with pytest.raises(MediaFetchError) as excinfo:
        validate_magnet_uri(oversized)
    assert excinfo.value.code is ErrorCode.INVALID_URL


def test_custom_max_length_is_honoured() -> None:
    magnet = _magnet(xt=f"urn:btih:{INFO_HASH_HEX}")
    assert validate_magnet_uri(magnet, max_length=len(magnet)).info_hash == INFO_HASH_HEX
    with pytest.raises(MediaFetchError):
        validate_magnet_uri(magnet, max_length=10)


def test_non_string_magnet_is_rejected() -> None:
    with pytest.raises(MediaFetchError):
        validate_magnet_uri(None)  # type: ignore[arg-type]


def test_magnets_do_not_pass_through_http_url_validation() -> None:
    """HTTP/HTTPS validation is unchanged: it still refuses the magnet scheme."""
    with pytest.raises(MediaFetchError) as excinfo:
        validate_public_url(f"magnet:?xt=urn:btih:{INFO_HASH_HEX}")
    assert excinfo.value.code is ErrorCode.INVALID_URL


# --------------------------------------------------------------------------- #
# sanitize_torrent_path - escape attempts
# --------------------------------------------------------------------------- #
def test_relative_traversal_is_flattened() -> None:
    assert sanitize_torrent_path("../../evil.sh") == PurePosixPath("evil.sh")
    assert sanitize_torrent_path("../../../etc/passwd") == PurePosixPath("etc/passwd")
    assert sanitize_torrent_path("..\\..\\win.exe") == PurePosixPath("win.exe")


def test_mixed_separators_cannot_escape() -> None:
    assert sanitize_torrent_path("a/../../b") == PurePosixPath("a/b")
    assert sanitize_torrent_path("logs/../../../etc/shadow") == PurePosixPath(
        "logs/etc/shadow"
    )


def test_leading_separator_is_stripped() -> None:
    assert sanitize_torrent_path("/etc/passwd") == PurePosixPath("etc/passwd")
    assert sanitize_torrent_path("/absolute/path/x.bin") == PurePosixPath("absolute/path/x.bin")


def test_absolute_windows_paths_are_neutralised() -> None:
    assert sanitize_torrent_path("C:\\Windows\\System32\\evil.dll") == PurePosixPath(
        "Windows/System32/evil.dll"
    )
    assert sanitize_torrent_path("C:/Program Files/app.exe") == PurePosixPath(
        "Program Files/app.exe"
    )
    # Drive-relative form without a separator.
    assert sanitize_torrent_path("D:payload.exe") == PurePosixPath("payload.exe")


def test_unc_paths_are_neutralised() -> None:
    assert sanitize_torrent_path("\\\\server\\share\\payload.exe") == PurePosixPath(
        "server/share/payload.exe"
    )
    assert sanitize_torrent_path("//host/share/file.bin") == PurePosixPath(
        "host/share/file.bin"
    )


def test_control_characters_are_stripped_from_paths() -> None:
    assert sanitize_torrent_path("dir/bad\x00name.txt") == PurePosixPath("dir/badname.txt")


@pytest.mark.parametrize(
    "raw",
    ["..", ".", "/", "\\", "./.", "C:", "", "   "],
)
def test_unusable_paths_are_rejected(raw: str) -> None:
    with pytest.raises(MediaFetchError) as excinfo:
        sanitize_torrent_path(raw)
    assert excinfo.value.code is ErrorCode.INVALID_URL


def test_non_string_path_is_rejected() -> None:
    with pytest.raises(MediaFetchError):
        sanitize_torrent_path(None)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# reserved Windows names
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("raw", "expected_prefix"),
    [
        ("CON", "file_"),
        ("nul", "file_"),
        ("COM1", "file_"),
        ("LPT9", "file_"),
        ("aux.txt", "file_"),
        ("LPT1.mp4", "file_"),
        ("con.mkv", "file_"),
    ],
)
def test_reserved_names_are_neutralised(raw: str, expected_prefix: str) -> None:
    component = sanitize_torrent_component(raw)
    assert component.startswith(expected_prefix)


def test_reserved_name_inside_a_path_is_neutralised() -> None:
    sanitized = sanitize_torrent_path("season 1/CON.txt")
    assert sanitized.parts[-1].startswith("file_")
    assert sanitized.parts[0] == "season 1"


def test_non_reserved_names_are_untouched() -> None:
    assert sanitize_torrent_component("console.log") == "console.log"
    assert sanitize_torrent_component("contents.mp4") == "contents.mp4"


# --------------------------------------------------------------------------- #
# safe nested paths
# --------------------------------------------------------------------------- #
def test_safe_nested_paths_are_preserved() -> None:
    assert sanitize_torrent_path("Season 01/Episode 01 - Pilot.mkv") == PurePosixPath(
        "Season 01/Episode 01 - Pilot.mkv"
    )
    assert sanitize_torrent_path("album/track 03.mp3") == PurePosixPath("album/track 03.mp3")


def test_windows_invalid_characters_are_removed() -> None:
    assert sanitize_torrent_path('dir/a:b*c?.txt') == PurePosixPath("dir/abc.txt")


def test_deep_paths_are_capped() -> None:
    deep = "/".join(f"d{i}" for i in range(40)) + "/file.bin"
    sanitized = sanitize_torrent_path(deep)
    assert len(sanitized.parts) <= 16


def test_long_paths_are_shortened() -> None:
    long_path = "/".join(["deep-directory-name"] * 30) + "/" + "x" * 200 + ".bin"
    sanitized = sanitize_torrent_path(long_path)
    assert len(str(sanitized)) <= 240


# --------------------------------------------------------------------------- #
# safe_torrent_destination - containment
# --------------------------------------------------------------------------- #
def test_destination_stays_inside_base_for_traversal(tmp_path: Path) -> None:
    base = tmp_path / "job"
    destination = safe_torrent_destination(base, "../../escape.sh")

    assert destination.resolve() == (base / "escape.sh").resolve()
    assert base.resolve() in destination.resolve().parents


def test_destination_stays_inside_base_for_windows_and_unc_paths(tmp_path: Path) -> None:
    base = tmp_path / "job"

    for raw in (
        "C:\\Windows\\System32\\evil.dll",
        "\\\\server\\share\\payload.exe",
        "/etc/passwd",
        "..\\..\\..\\win.ini",
    ):
        destination = safe_torrent_destination(base, raw)
        resolved_base = base.resolve()
        assert resolved_base in destination.resolve().parents


def test_destination_builds_nested_paths(tmp_path: Path) -> None:
    base = tmp_path / "job"
    destination = safe_torrent_destination(base, "Show/S01/01 - Pilot.mkv")

    assert destination.resolve() == (base / "Show" / "S01" / "01 - Pilot.mkv").resolve()
    assert base.resolve() in destination.resolve().parents


def test_destination_rejects_unusable_entries(tmp_path: Path) -> None:
    base = tmp_path / "job"
    with pytest.raises(MediaFetchError):
        safe_torrent_destination(base, "..")


def test_create_parents_materialises_directories(tmp_path: Path) -> None:
    base = tmp_path / "job"
    destination = safe_torrent_destination(base, "a/b/c.bin", create_parents=True)
    assert destination.parent.is_dir()

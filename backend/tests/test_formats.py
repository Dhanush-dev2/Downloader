"""Format parsing, real-format filtering and download-plan tests."""

from __future__ import annotations

import pytest

from app.models.media import MediaInfo
from app.services.ffmpeg_service import container_supports
from app.services.ytdlp_service import (
    build_download_plan,
    looks_like_selector,
    resolve_audio_container,
    resolve_video_container,
)
from app.utils.errors import ErrorCode, MediaFetchError
from app.utils.media import (
    build_formats,
    extension_from_url,
    human_duration,
    human_size,
    human_speed,
    media_kind_from_url,
    parse_media_info,
    to_media_format,
)


# --------------------------------------------------------------------------- #
# human formatting
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        (0, "0 B"),
        (999, "999 B"),
        (1024, "1.0 KB"),
        (1536, "1.5 KB"),
        (150_000_000, "143 MB"),
        (1_073_741_824, "1.0 GB"),
    ],
)
def test_human_size(value, expected) -> None:
    assert human_size(value) == expected


def test_human_speed() -> None:
    assert human_speed(None) is None
    assert human_speed(0) is None
    assert human_speed(5_033_164) == "4.8 MB/s"


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [(None, None), (0, "00:00"), (17, "00:17"), (95, "01:35"), (3725, "01:02:05")],
)
def test_human_duration(seconds, expected) -> None:
    assert human_duration(seconds) == expected


# --------------------------------------------------------------------------- #
# extension / kind detection
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("url", "extension", "kind"),
    [
        ("https://cdn.example.com/a/b/video.mp4", "mp4", "video"),
        ("https://cdn.example.com/song.MP3?x=1", "mp3", "audio"),
        ("https://cdn.example.com/clip.webm#t=5", "webm", "video"),
        ("https://cdn.example.com/watch?v=abc", None, None),
        ("https://cdn.example.com/archive.tar.gz", "gz", None),
    ],
)
def test_url_media_detection(url, extension, kind) -> None:
    assert extension_from_url(url) == extension
    assert media_kind_from_url(url) == kind


# --------------------------------------------------------------------------- #
# raw format filtering
# --------------------------------------------------------------------------- #
def test_storyboard_and_image_formats_are_filtered() -> None:
    assert to_media_format(
        {"format_id": "sb0", "ext": "mhtml", "vcodec": "none", "acodec": "none", "url": "x"}
    ) is None
    assert to_media_format(
        {"format_id": "1", "ext": "jpg", "vcodec": "none", "acodec": "none", "url": "x"}
    ) is None
    assert to_media_format(
        {"format_id": "2", "ext": "zip", "vcodec": "none", "acodec": "none", "url": "x"}
    ) is None
    assert to_media_format({"format_id": "3", "ext": "mp4", "vcodec": "avc1", "acodec": "none"}) is None


def test_codec_less_media_container_is_accepted() -> None:
    """Archive.org reports real files without any codec metadata."""
    fmt = to_media_format(
        {
            "format_id": "1",
            "ext": "mp4",
            "vcodec": None,
            "acodec": None,
            "height": 360,
            "filesize": 61878609,
            "url": "x",
        }
    )
    assert fmt is not None
    assert fmt.kind == "video"
    assert fmt.has_audio is True
    # A finished file must never be treated as two streams to merge.
    assert fmt.requires_merge is False

    audio = to_media_format(
        {"format_id": "0", "ext": "ogg", "vcodec": None, "acodec": None, "url": "x"}
    )
    assert audio is not None
    assert audio.kind == "audio"


def test_storyboard_note_is_filtered() -> None:
    assert to_media_format(
        {
            "format_id": "9",
            "ext": "mp4",
            "vcodec": "avc1",
            "acodec": "none",
            "url": "x",
            "format_note": "storyboard",
        }
    ) is None


def test_muxed_format_is_parsed_correctly() -> None:
    fmt = to_media_format(
        {
            "format_id": "18",
            "ext": "mp4",
            "vcodec": "avc1.42001E",
            "acodec": "mp4a.40.2",
            "height": 360,
            "width": 640,
            "fps": 30,
            "filesize": 20_000_000,
            "url": "https://cdn.example.com/v18.mp4",
            "protocol": "https",
        }
    )
    assert fmt is not None
    assert fmt.kind == "video"
    assert fmt.has_video is True
    assert fmt.has_audio is True
    assert fmt.requires_merge is False
    assert fmt.vcodec == "avc1"
    assert fmt.acodec == "mp4a"
    assert fmt.resolution == "640x360"
    assert fmt.label == "360p MP4"


def test_audio_only_format_is_parsed_correctly() -> None:
    fmt = to_media_format(
        {
            "format_id": "140",
            "ext": "m4a",
            "vcodec": "none",
            "acodec": "mp4a.40.2",
            "abr": 128,
            "filesize": 5_000_000,
            "url": "https://cdn.example.com/a140.m4a",
            "protocol": "https",
        }
    )
    assert fmt is not None
    assert fmt.kind == "audio"
    assert fmt.has_video is False
    assert fmt.requires_merge is False
    assert fmt.label == "128 kbps M4A"


# --------------------------------------------------------------------------- #
# build_formats
# --------------------------------------------------------------------------- #
def test_build_formats_returns_real_formats_only(sample_info) -> None:
    formats = build_formats(sample_info)
    ids = {fmt.format_id for fmt in formats}

    assert "137" in ids
    assert "140" in ids
    assert "sb0" not in ids
    assert all(fmt.ext != "mhtml" for fmt in formats)
    assert all(fmt.kind in {"video", "audio"} for fmt in formats)


def test_best_quality_entry_is_first_and_recommended(sample_info) -> None:
    formats = build_formats(sample_info)
    best = formats[0]

    assert best.recommended is True
    assert best.label == "Best Quality"
    assert best.kind == "video"
    assert "bestvideo" in best.format_id
    assert best.requires_merge is True


def test_best_audio_entry_is_present(sample_info) -> None:
    formats = build_formats(sample_info)
    audio = [fmt for fmt in formats if fmt.kind == "audio"]

    assert audio[0].label == "Best Audio"
    assert audio[0].recommended is True
    assert audio[0].format_id == "bestaudio/best"


def test_video_formats_are_sorted_by_height(sample_info) -> None:
    formats = [fmt for fmt in build_formats(sample_info) if fmt.kind == "video"]
    heights = [fmt.height or 0 for fmt in formats if fmt.height]
    assert heights == sorted(heights, reverse=True)


def test_build_formats_handles_single_format_info() -> None:
    info = {
        "format_id": "single",
        "ext": "mp4",
        "vcodec": "avc1",
        "acodec": "mp4a",
        "height": 720,
        "url": "https://cdn.example.com/single.mp4",
    }
    formats = build_formats(info)
    assert any(fmt.format_id == "single" for fmt in formats)


def test_build_formats_returns_empty_for_junk() -> None:
    assert build_formats({"formats": []}) == []


# --------------------------------------------------------------------------- #
# parse_media_info
# --------------------------------------------------------------------------- #
def test_parse_media_info_extracts_metadata(sample_info) -> None:
    info = parse_media_info(sample_info, url="https://www.example.com/watch?v=1")

    assert info.title == "Example Video"
    assert info.source == "YouTube"
    assert info.duration == 312
    assert info.uploader == "Example Channel"
    assert info.thumbnail == "https://i.example.com/thumb.jpg"
    assert info.direct is False
    assert info.formats


def test_parse_media_info_unknown_extractor_uses_generic_label() -> None:
    info = parse_media_info({"title": "x", "extractor_key": "SomeNewSite"}, url="https://x.example")
    assert info.source == "SomeNewSite"


def test_parse_media_info_models_a_playlist_as_a_playlist() -> None:
    """A playlist keeps its title and every entry - it is never collapsed."""
    payload = {
        "_type": "playlist",
        "id": "album-1",
        "title": "Playlist",
        "extractor_key": "Vimeo",
        "playlist_count": 2,
        "entries": [
            {"id": "1", "title": "First", "url": "https://vimeo.com/1", "duration": 30},
            {"id": "2", "title": "Second", "url": "https://vimeo.com/2", "duration": 40},
        ],
    }
    info = parse_media_info(payload, url="https://vimeo.com/album")

    assert info.is_playlist is True
    assert info.title == "Playlist"
    assert info.entry_count == 2
    assert [entry.title for entry in info.entries] == ["First", "Second"]
    assert [entry.index for entry in info.entries] == [1, 2]
    assert info.formats == []


# --------------------------------------------------------------------------- #
# download planning
# --------------------------------------------------------------------------- #
def test_selector_detection() -> None:
    assert looks_like_selector("137") is False
    assert looks_like_selector("bestvideo+bestaudio") is True
    assert looks_like_selector("bestvideo[height<=1080]+bestaudio") is True
    assert looks_like_selector("bestaudio/best") is True


def test_plan_for_video_only_format_merges_audio(sample_media_info: MediaInfo) -> None:
    plan = build_download_plan(
        media_info=sample_media_info,
        format_id="137",
        media_type="video",
        output_format="mp4",
        audio_bitrate=None,
    )
    assert plan.needs_merge is True
    assert len(plan.streams) == 2
    assert plan.streams[0].selector == "137"
    assert "bestaudio" in plan.streams[1].selector
    assert plan.container == "mp4"
    assert plan.needs_conversion is False


def test_plan_for_muxed_format_downloads_once(sample_media_info: MediaInfo) -> None:
    plan = build_download_plan(
        media_info=sample_media_info,
        format_id="18",
        media_type="video",
        output_format="mp4",
        audio_bitrate=None,
    )
    assert plan.needs_merge is False
    assert len(plan.streams) == 1
    assert plan.needs_conversion is False


def test_plan_marks_container_change(sample_media_info: MediaInfo) -> None:
    plan = build_download_plan(
        media_info=sample_media_info,
        format_id="137",
        media_type="video",
        output_format="webm",
        audio_bitrate=None,
    )
    assert plan.container == "webm"
    assert plan.needs_conversion is True


def test_plan_for_audio_conversion(sample_media_info: MediaInfo) -> None:
    plan = build_download_plan(
        media_info=sample_media_info,
        format_id="140",
        media_type="audio",
        output_format="mp3",
        audio_bitrate=320,
    )
    assert plan.target_kind == "audio"
    assert plan.container == "mp3"
    assert plan.needs_conversion is True
    assert plan.audio_bitrate == 320


def test_plan_for_original_audio_needs_no_conversion(sample_media_info: MediaInfo) -> None:
    plan = build_download_plan(
        media_info=sample_media_info,
        format_id="140",
        media_type="audio",
        output_format="original",
        audio_bitrate=None,
    )
    assert plan.container == "original"
    assert plan.needs_conversion is False


def test_plan_with_unknown_format_id_delegates(sample_media_info: MediaInfo) -> None:
    plan = build_download_plan(
        media_info=sample_media_info,
        format_id="999-does-not-exist",
        media_type="video",
        output_format="mp4",
        audio_bitrate=None,
    )
    assert plan.delegate_to_ytdlp is True
    assert "999-does-not-exist" in plan.streams[0].selector


def test_invalid_container_is_rejected() -> None:
    with pytest.raises(MediaFetchError) as excinfo:
        resolve_video_container("avi", None)
    assert excinfo.value.code is ErrorCode.FORMAT_UNAVAILABLE

    with pytest.raises(MediaFetchError) as excinfo:
        resolve_audio_container("xyz")
    assert excinfo.value.code is ErrorCode.FORMAT_UNAVAILABLE


def _format_with_ext(extension: str):
    from app.models.schemas import MediaFormat

    return MediaFormat(format_id="1", label="x", kind="video", ext=extension, container=extension)


def test_container_defaults_to_source() -> None:
    assert resolve_video_container(None, _format_with_ext("webm")) == "webm"
    assert resolve_video_container("original", _format_with_ext("mkv")) == "mkv"
    assert resolve_audio_container(None) == "original"


# --------------------------------------------------------------------------- #
# ffmpeg container compatibility
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("container", "vcodec", "acodec", "expected"),
    [
        ("mp4", "avc1", "mp4a", True),
        ("mp4", "vp9", "opus", False),
        ("mkv", "vp9", "opus", True),
        ("webm", "vp9", "opus", True),
        ("webm", "avc1", "aac", False),
        ("mp4", None, None, True),
    ],
)
def test_container_supports(container, vcodec, acodec, expected) -> None:
    assert container_supports(container, vcodec, acodec) is expected

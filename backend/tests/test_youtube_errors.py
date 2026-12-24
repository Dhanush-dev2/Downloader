"""Focused tests for YouTube error classification and Deno JS runtime config."""

from __future__ import annotations

import pytest

from app.services.analyzer import MediaAnalyzer
from app.services.downloader import _is_retryable
from app.services.ytdlp_service import (
    PLATFORM_BOT_CHECK_MESSAGE,
    YOUTUBE_BOT_CHECK_MESSAGE,
    YtDlpService,
    map_ytdlp_error,
)
from app.utils.errors import ErrorCode, MediaFetchError

YOUTUBE_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


@pytest.mark.parametrize(
    "raw_message",
    [
        "ERROR: [youtube] dQw4w9WgXcQ: Sign in to confirm you're not a bot.",
        "ERROR: [youtube] dQw4w9WgXcQ: Sign in to confirm you\u2019re not a bot.",
        (
            "ERROR: [youtube] dQw4w9WgXcQ: Sign in to confirm you're not a bot. "
            "Use --cookies-from-browser or --cookies for the authentication."
        ),
        "ERROR: [youtube] dQw4w9WgXcQ: Sign in to confirm you are not a bot.",
        "ERROR: [youtube] dQw4w9WgXcQ: Unusual traffic detected, please verify you are human.",
        "ERROR: [youtube] dQw4w9WgXcQ: CAPTCHA challenge required.",
        "ERROR: [youtube] dQw4w9WgXcQ: Automated queries blocked by bot detection.",
    ],
)
def test_youtube_bot_check_is_platform_restricted(raw_message: str) -> None:
    mapped = map_ytdlp_error(Exception(raw_message), url=YOUTUBE_URL)

    assert mapped.code is ErrorCode.PLATFORM_RESTRICTED
    assert mapped.status_code == 503
    assert mapped.message == YOUTUBE_BOT_CHECK_MESSAGE
    assert "cookies" not in mapped.message.lower()
    assert "authentication" not in mapped.message.lower()
    assert "dQw4w9WgXcQ" not in mapped.message


def test_youtube_short_url_and_extractor_match_youtube_message() -> None:
    msg = "Sign in to confirm you're not a bot"
    assert map_ytdlp_error(Exception(msg), url="https://youtu.be/abc123").message == (
        YOUTUBE_BOT_CHECK_MESSAGE
    )
    assert map_ytdlp_error(Exception(msg), extractor="Youtube").message == (
        YOUTUBE_BOT_CHECK_MESSAGE
    )


def test_non_youtube_bot_check_uses_generic_message() -> None:
    mapped = map_ytdlp_error(
        Exception("ERROR: [generic] Please verify you are human (turnstile)"),
        url="https://example.com/video",
    )

    assert mapped.code is ErrorCode.PLATFORM_RESTRICTED
    assert mapped.status_code == 503
    assert mapped.message == PLATFORM_BOT_CHECK_MESSAGE


@pytest.mark.parametrize(
    "raw_message",
    [
        "ERROR: [youtube] abc: HTTP Error 429: Too Many Requests",
        "ERROR: [youtube] abc: 429 Too Many Requests",
        "ERROR: [youtube] abc: HTTP Error 429: Too Many Requests. Sign in to confirm you're not a bot.",
    ],
)
def test_http_429_is_classified_as_rate_limited(raw_message: str) -> None:
    mapped = map_ytdlp_error(Exception(raw_message), url=YOUTUBE_URL)

    assert mapped.code is ErrorCode.RATE_LIMITED
    assert mapped.status_code == 429


@pytest.mark.parametrize(
    "raw_message",
    [
        "ERROR: [youtube] abc: Private video. Sign in if you've been granted access to this video",
        "ERROR: [youtube] abc: This video is private",
        "ERROR: [youtube] abc: Join this channel to get access to members-only content",
        "ERROR: [youtube] abc: Sign in to confirm your age. This video may be inappropriate for some users.",
        "ERROR: [youtube] abc: Login required",
        "ERROR: [youtube] abc: Use --cookies-from-browser or --cookies for the authentication.",
    ],
)
def test_genuine_auth_and_private_errors_stay_private_content(raw_message: str) -> None:
    mapped = map_ytdlp_error(Exception(raw_message), url=YOUTUBE_URL)

    assert mapped.code is ErrorCode.PRIVATE_CONTENT
    assert mapped.status_code == 403


def test_platform_restricted_is_not_retryable() -> None:
    assert _is_retryable(MediaFetchError(ErrorCode.PLATFORM_RESTRICTED)) is False


def test_analyze_endpoint_returns_platform_restricted(client, monkeypatch) -> None:
    def fake_analyze(self, url, *, cancel_event=None):
        raise map_ytdlp_error(
            Exception("ERROR: [youtube] abc: Sign in to confirm you're not a bot."),
            url=url,
        )

    monkeypatch.setattr(MediaAnalyzer, "analyze_sync", fake_analyze)

    response = client.post("/api/analyze", json={"url": YOUTUBE_URL})

    assert response.status_code == 503
    body = response.json()
    assert body["success"] is False
    assert body["error_code"] == ErrorCode.PLATFORM_RESTRICTED.value
    assert body["message"] == YOUTUBE_BOT_CHECK_MESSAGE


def test_base_options_configures_deno_when_available(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.ytdlp_service.shutil.which",
        lambda name: "/usr/local/bin/deno" if name == "deno" else None,
    )
    options = YtDlpService()._base_options()

    assert options["js_runtimes"] == {"deno": {"path": "/usr/local/bin/deno"}}


def test_base_options_omits_js_runtimes_when_deno_missing(monkeypatch) -> None:
    monkeypatch.setattr("app.services.ytdlp_service.shutil.which", lambda name: None)
    options = YtDlpService()._base_options()

    assert "js_runtimes" not in options

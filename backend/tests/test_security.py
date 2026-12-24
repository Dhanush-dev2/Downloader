"""URL validation and SSRF protection tests.

Every case here uses an IP literal, a single-label hostname or a syntactic
error, so no DNS lookup is performed.
"""

from __future__ import annotations

import ipaddress

import pytest

from app.utils.errors import ErrorCode, MediaFetchError
from app.utils.security import (
    is_public_ip,
    safe_url_for_logging,
    validate_public_url,
)


# --------------------------------------------------------------------------- #
# is_public_ip
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "address",
    [
        "8.8.8.8",
        "1.1.1.1",
        "93.184.216.34",
        "2606:4700:4700::1111",
        "2a00:1450:4001:80f::200e",
    ],
)
def test_public_addresses_are_allowed(address: str) -> None:
    assert is_public_ip(address) is True


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "127.1.2.3",
        "0.0.0.0",
        "10.0.0.1",
        "10.255.255.254",
        "172.16.5.4",
        "172.31.255.1",
        "192.168.0.1",
        "192.168.1.1",
        "169.254.169.254",  # cloud metadata service
        "100.64.0.1",  # carrier grade NAT
        "198.18.0.1",
        "240.0.0.1",
        "::1",
        "::",
        "fe80::1",
        "fc00::1",
        "fd12:3456::1",
        "::ffff:127.0.0.1",  # IPv4-mapped loopback
        "::ffff:10.0.0.5",  # IPv4-mapped private
        "not-an-ip",
        "",
    ],
)
def test_internal_addresses_are_rejected(address: str) -> None:
    assert is_public_ip(address) is False


def test_ipv6_public_address_is_recognised() -> None:
    assert is_public_ip(ipaddress.ip_address("2606:4700::1111")) is True


# --------------------------------------------------------------------------- #
# validate_public_url - rejections
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/file.mp4",
        "gopher://example.com/",
        "data:text/plain;base64,SGVsbG8=",
        "javascript:alert(1)",
        "//example.com/video.mp4",
        "example.com/video.mp4",
        "",
        "   ",
    ],
)
def test_unsupported_schemes_are_rejected(url: str) -> None:
    with pytest.raises(MediaFetchError) as excinfo:
        validate_public_url(url)
    assert excinfo.value.code is ErrorCode.INVALID_URL


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/video.mp4",
        "http://localhost:8000/",
        "http://127.0.0.1/video.mp4",
        "http://127.0.0.1:8000/api/health",
        "http://0.0.0.0/",
        "http://10.0.0.5/video.mp4",
        "http://192.168.1.10/video.mp4",
        "http://172.16.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://kubernetes.default.svc/",
        "http://box.local/video.mp4",
        "http://router.lan/",
        "http://intranet/video.mp4",
        "http://device.home.arpa/",
    ],
)
def test_internal_targets_are_blocked(url: str) -> None:
    with pytest.raises(MediaFetchError) as excinfo:
        validate_public_url(url)
    assert excinfo.value.code is ErrorCode.BLOCKED_TARGET


@pytest.mark.parametrize(
    "url",
    [
        "https://user:secret@93.184.216.34/video.mp4",
        "https://user@93.184.216.34/video.mp4",
    ],
)
def test_urls_with_credentials_are_rejected(url: str) -> None:
    with pytest.raises(MediaFetchError) as excinfo:
        validate_public_url(url)
    assert excinfo.value.code is ErrorCode.INVALID_URL


def test_oversized_url_is_rejected() -> None:
    with pytest.raises(MediaFetchError) as excinfo:
        validate_public_url("https://93.184.216.34/" + "a" * 300, max_length=100)
    assert excinfo.value.code is ErrorCode.INVALID_URL


def test_whitespace_inside_url_is_rejected() -> None:
    with pytest.raises(MediaFetchError):
        validate_public_url("https://93.184.216.34/vi deo.mp4")


def test_invalid_port_is_rejected() -> None:
    with pytest.raises(MediaFetchError) as excinfo:
        validate_public_url("https://93.184.216.34:99999/video.mp4")
    assert excinfo.value.code is ErrorCode.INVALID_URL


def test_missing_hostname_is_rejected() -> None:
    with pytest.raises(MediaFetchError) as excinfo:
        validate_public_url("https:///video.mp4")
    assert excinfo.value.code is ErrorCode.INVALID_URL


def test_http_can_be_disallowed() -> None:
    with pytest.raises(MediaFetchError):
        validate_public_url("http://93.184.216.34/video.mp4", allow_http=False)


# --------------------------------------------------------------------------- #
# validate_public_url - normalisation
# --------------------------------------------------------------------------- #
def test_public_url_is_normalised() -> None:
    result = validate_public_url("HTTPS://93.184.216.34/Video.mp4?token=abc#frag")
    assert result.scheme == "https"
    assert result.host == "93.184.216.34"
    assert result.port == 443
    assert result.url == "https://93.184.216.34/Video.mp4?token=abc"
    assert result.resolved_ips == ("93.184.216.34",)


def test_ipv6_literal_is_bracketed_and_checked() -> None:
    result = validate_public_url("https://[2606:4700:4700::1111]/v.mp4")
    assert result.host == "2606:4700:4700::1111"
    assert result.url.startswith("https://[2606:4700:4700::1111]")


def test_fragment_is_dropped() -> None:
    assert "#" not in validate_public_url("https://93.184.216.34/a.mp4#x").url


# --------------------------------------------------------------------------- #
# logging helper
# --------------------------------------------------------------------------- #
def test_safe_url_for_logging_hides_query_and_credentials() -> None:
    value = safe_url_for_logging("https://user:pass@93.184.216.34/media.mp4?token=secret")
    assert "secret" not in value
    assert "pass" not in value
    assert value == "https://93.184.216.34/media.mp4"


def test_safe_url_for_logging_handles_garbage() -> None:
    assert safe_url_for_logging("::::") == "<no-scheme>"
    assert safe_url_for_logging("not a url") == "<no-scheme>"
    assert safe_url_for_logging("https://") == "https"

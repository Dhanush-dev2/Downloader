"""SSRF-safe URL validation.

The downloader fetches URLs supplied by an untrusted client, which makes it a
prime target for Server-Side Request Forgery. Every outbound URL - including
each redirect hop - must pass :func:`validate_public_url`.

Rejected outright:

* anything that is not ``http``/``https`` (``file:``, ``gopher:``, ``data:``,
  ``ftp:``, ``javascript:`` ...)
* URLs carrying embedded credentials
* hostnames that are loopback / private / link-local / reserved / multicast
* well-known internal names (``localhost``, ``*.local``, ``*.internal``,
  ``metadata.google.internal``, ``kubernetes.default``, ...)
* hosts that fail to resolve

DNS rebinding is mitigated by returning the addresses that were validated so
callers can pin the connection to them.
"""

from __future__ import annotations

import base64
import binascii
import ipaddress
import logging
import re
import socket
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit, urlunsplit

from app.utils.errors import ErrorCode, MediaFetchError

logger = logging.getLogger("mediafetch.security")

ALLOWED_SCHEMES = frozenset({"http", "https"})
DEFAULT_HTTP_PORT = 80
DEFAULT_HTTPS_PORT = 443

# --------------------------------------------------------------------------- #
# Magnet links
# --------------------------------------------------------------------------- #
# A magnet URI is not fetched by MediaFetch's HTTP client, so it must not pass
# through validate_public_url (which only accepts http/https). It is validated
# on its own terms: a magnet: scheme and at least one supported info hash.
MAGNET_SCHEME = "magnet"
DEFAULT_MAGNET_MAX_LENGTH = 4096

# BitTorrent info hashes (BEP 3 / BEP 9 / BEP 52).
_BTIH_HEX_LENGTH = 40
_BTIH_BASE32_LENGTH = 32
_BTIH_BYTES = 20
_BTMH_MAX_HEX_LENGTH = 128

_HEX = re.compile(r"^[0-9a-fA-F]+$")
_TORRENT_MAGNET_SCHEMES = (MAGNET_SCHEME,)
BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "instance-data",
        "kubernetes",
        "kubernetes.default",
        "kubernetes.default.svc",
        "kubernetes.default.svc.cluster.local",
    }
)

BLOCKED_HOST_SUFFIXES = (
    ".localhost",
    ".local",
    ".localdomain",
    ".internal",
    ".intranet",
    ".corp",
    ".home.arpa",
    ".lan",
    ".test",
    ".example",
    ".invalid",
)


@dataclass(frozen=True, slots=True)
class ValidatedURL:
    """A URL that has passed every SSRF check."""

    url: str
    scheme: str
    host: str
    port: int
    resolved_ips: tuple[str, ...]

    @property
    def domain(self) -> str:
        """Host without the port - safe to write into logs."""
        return self.host

    @property
    def origin(self) -> str:
        return f"{self.scheme}://{self.host}:{self.port}"


@dataclass(frozen=True, slots=True)
class ValidatedMagnet:
    """A magnet URI that carries one supported, normalised info hash."""

    uri: str
    # ``btih`` hashes are normalised to 40 lowercase hex characters, whether
    # they arrived as hex or as Base32. ``btmh`` values keep their multihash
    # hex form.
    info_hash: str
    hash_kind: str  # "btih" | "btmh"
    display_name: str | None = None


def _invalid(message: str, detail: str | None = None) -> MediaFetchError:
    return MediaFetchError(ErrorCode.INVALID_URL, message, detail=detail or message)


def _blocked(message: str, detail: str | None = None) -> MediaFetchError:
    return MediaFetchError(ErrorCode.BLOCKED_TARGET, message, detail=detail or message)


def is_public_ip(value: str | ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return ``True`` only for globally routable, non-internal addresses."""
    try:
        ip = ipaddress.ip_address(value) if isinstance(value, str) else value
    except ValueError:
        return False

    # Unwrap IPv4-mapped / 6to4 style addresses so they cannot smuggle a
    # private IPv4 target past the IPv6 checks.
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return is_public_ip(ip.ipv4_mapped)
        if getattr(ip, "sixtofour", None) is not None:
            return is_public_ip(ip.sixtofour)
        if getattr(ip, "teredo", None) is not None and any(ip.teredo):
            return False
        if ip.is_site_local or ip.is_private or ip.is_loopback or ip.is_link_local:
            return False
        if ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            return False
        return bool(ip.is_global)

    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return False

    # Blocks 0.0.0.0/8, 240.0.0.0/4 and anything not globally routable.
    return bool(ip.is_global)


def _normalise_host(host: str) -> str:
    # Bracket-wrapped IPv6 literals keep their brackets for urlsplit but the
    # addresses themselves must be unwrapped.
    return host.strip().strip("[]").rstrip(".").lower()


def resolve_host_ips(host: str, port: int) -> tuple[str, ...]:
    """Resolve ``host`` to every address it advertises. Empty tuple on failure."""
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError, OSError) as exc:
        logger.info("dns resolution failed", extra={"domain": host, "error_type": type(exc).__name__})
        return ()
    return tuple(sorted({info[4][0] for info in infos}))


def assert_public_host(host: str, port: int) -> tuple[str, ...]:
    """Validate a hostname/IP and return the addresses it resolves to."""
    normalised = _normalise_host(host)
    if not normalised:
        raise _invalid("The URL is missing a hostname.", "empty host")

    if normalised in BLOCKED_HOSTNAMES or any(
        normalised.endswith(suffix) for suffix in BLOCKED_HOST_SUFFIXES
    ):
        raise _blocked(
            "This URL points to a blocked or internal address.",
            f"blocked hostname: {normalised}",
        )

    # --- IP literal -----------------------------------------------------
    try:
        literal = ipaddress.ip_address(normalised)
    except ValueError:
        literal = None

    if literal is not None:
        if not is_public_ip(literal):
            raise _blocked(
                "This URL points to a blocked or internal address.",
                f"non-public IP literal: {normalised}",
            )
        return (str(literal),)

    # --- DNS name -------------------------------------------------------
    if "." not in normalised:
        # Bare hostnames (e.g. ``intranet``) resolve through local search
        # domains and are never legitimate public media sources.
        raise _blocked(
            "This URL points to a blocked or internal address.",
            f"single-label hostname: {normalised}",
        )

    addresses = resolve_host_ips(normalised, port)
    if not addresses:
        raise _invalid(
            "The URL could not be resolved. Check the address and try again.",
            f"unresolvable host: {normalised}",
        )

    for address in addresses:
        if not is_public_ip(address):
            raise _blocked(
                "This URL points to a blocked or internal address.",
                f"host {normalised} resolves to non-public address {address}",
            )

    return addresses


def validate_public_url(
    url: str,
    *,
    max_length: int = 2048,
    allow_http: bool = True,
) -> ValidatedURL:
    """Validate an untrusted URL and normalise it.

    Raises :class:`~app.utils.errors.MediaFetchError` with ``INVALID_URL`` or
    ``BLOCKED_TARGET`` when the URL must not be fetched.
    """
    if not isinstance(url, str):
        raise _invalid("The URL must be a string.")

    candidate = url.strip()
    if not candidate:
        raise _invalid("Please provide a URL.")

    if len(candidate) > max_length:
        raise _invalid(f"The URL is too long (maximum {max_length} characters).")

    if any(char.isspace() for char in candidate) or any(ord(char) < 0x20 for char in candidate):
        raise _invalid("The URL contains whitespace or control characters.")

    try:
        parts = urlsplit(candidate)
    except ValueError as exc:
        raise _invalid("The URL could not be parsed.", str(exc)) from exc

    scheme = (parts.scheme or "").lower()
    if not scheme:
        raise _invalid("The URL must start with http:// or https://.")
    if scheme not in ALLOWED_SCHEMES:
        raise _invalid(
            f"The '{scheme}:' protocol is not supported. Use http:// or https://.",
            f"unsupported scheme: {scheme}",
        )
    if scheme == "http" and not allow_http:
        raise _invalid("Only https:// URLs are accepted.")

    if parts.username or parts.password:
        # Credentials must never be forwarded (or logged).
        raise _invalid("URLs containing credentials are not supported.")

    host = parts.hostname or ""
    if not host:
        raise _invalid("The URL is missing a hostname.")

    try:
        port = parts.port
    except ValueError as exc:
        raise _invalid("The URL contains an invalid port.", str(exc)) from exc

    if port is None:
        port = DEFAULT_HTTPS_PORT if scheme == "https" else DEFAULT_HTTP_PORT
    if not 0 < port < 65536:
        raise _invalid("The URL contains an invalid port.")

    addresses = assert_public_host(host, port)

    normalised_host = _normalise_host(host)
    netloc = normalised_host
    if ":" in normalised_host:  # IPv6 literal
        netloc = f"[{normalised_host}]"
    default_port = DEFAULT_HTTPS_PORT if scheme == "https" else DEFAULT_HTTP_PORT
    if port != default_port:
        netloc = f"{netloc}:{port}"

    normalised = urlunsplit(
        (scheme, netloc, parts.path or "/", parts.query, "")  # fragments are dropped
    )

    return ValidatedURL(
        url=normalised,
        scheme=scheme,
        host=normalised_host,
        port=port,
        resolved_ips=addresses,
    )


def _has_control_characters(value: str) -> bool:
    return any(ord(char) < 0x20 or ord(char) == 0x7F for char in value)


def _normalise_btih(value: str) -> str | None:
    """Return the 40-character lowercase hex hash, or ``None`` if invalid."""
    candidate = value.strip()
    if len(candidate) == _BTIH_HEX_LENGTH and _HEX.match(candidate):
        return candidate.lower()
    if len(candidate) == _BTIH_BASE32_LENGTH:
        try:
            decoded = base64.b32decode(candidate.upper(), casefold=True)
        except (binascii.Error, ValueError):
            return None
        if len(decoded) == _BTIH_BYTES:
            return decoded.hex()
    return None


def _normalise_btmh(value: str) -> str | None:
    """Return the btmh multihash in lowercase hex, or ``None`` if invalid."""
    candidate = value.strip()
    if not candidate or len(candidate) > _BTMH_MAX_HEX_LENGTH or len(candidate) % 2:
        return None
    if not _HEX.match(candidate):
        return None
    return candidate.lower()


def _parse_magnet_xt(value: str) -> tuple[str, str] | None:
    """Parse one ``xt`` value into ``(kind, normalised_hash)``.

    Anything that is not a supported ``urn:btih:`` / ``urn:btmh:`` URN is
    treated as absent, so a magnet whose only ``xt`` entries are unsupported is
    rejected.
    """
    candidate = value.strip()
    if not candidate.lower().startswith("urn:"):
        return None
    kind, separator, rest = candidate[4:].partition(":")
    if not separator:
        return None
    kind = kind.lower()
    if kind == "btih":
        normalised = _normalise_btih(rest)
        return ("btih", normalised) if normalised else None
    if kind == "btmh":
        normalised = _normalise_btmh(rest)
        return ("btmh", normalised) if normalised else None
    return None


def validate_magnet_uri(
    uri: str,
    *,
    max_length: int = DEFAULT_MAGNET_MAX_LENGTH,
) -> ValidatedMagnet:
    """Validate an untrusted magnet link.

    Raises :class:`~app.utils.errors.MediaFetchError` with ``INVALID_URL`` when
    the URI is not a well-formed magnet link carrying a supported info hash.
    This never delegates to :func:`validate_public_url`: a magnet is not an
    HTTP(S) target.
    """
    if not isinstance(uri, str):
        raise _invalid("The magnet link must be a string.")

    if _has_control_characters(uri):
        raise _invalid("The magnet link contains control characters.")

    candidate = uri.strip()
    if not candidate:
        raise _invalid("Please provide a magnet link.")

    if len(candidate) > max_length:
        raise _invalid(f"The magnet link is too long (maximum {max_length} characters).")

    try:
        parts = urlsplit(candidate)
    except ValueError as exc:
        raise _invalid("The magnet link could not be parsed.", str(exc)) from exc

    scheme = (parts.scheme or "").lower()
    if scheme not in _TORRENT_MAGNET_SCHEMES:
        raise _invalid(
            "The link must be a magnet: URI.",
            f"unsupported scheme: {scheme or '<none>'}",
        )

    if not parts.query:
        raise _invalid(
            "The magnet link is missing its parameters.",
            "magnet URI without a query string",
        )

    try:
        params = parse_qs(parts.query, keep_blank_values=True)
    except ValueError as exc:
        raise _invalid("The magnet link could not be parsed.", str(exc)) from exc

    xt_values = params.get("xt") or []
    if not xt_values:
        raise _invalid(
            "The magnet link is missing the required 'xt' parameter.",
            "no xt parameter",
        )

    supported = [parsed for raw in xt_values if (parsed := _parse_magnet_xt(raw)) is not None]
    if not supported:
        raise _invalid(
            "The magnet link does not contain a supported info hash "
            "(urn:btih: or urn:btmh:).",
            f"unsupported xt values: {xt_values!r}",
        )

    hashes = {info_hash for _, info_hash in supported}
    if len(hashes) > 1:
        raise _invalid(
            "The magnet link contains conflicting info hashes.",
            f"multiple distinct info hashes: {sorted(hashes)}",
        )

    kind, info_hash = supported[0]

    display_name: str | None = None
    names = params.get("dn") or []
    if names:
        name = names[0].strip()
        if name and not _has_control_characters(name):
            display_name = name

    return ValidatedMagnet(
        uri=candidate,
        info_hash=info_hash,
        hash_kind=kind,
        display_name=display_name,
    )


def safe_url_for_logging(url: str) -> str:
    """Return a URL stripped of query strings and credentials, for logs."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "<unparsable-url>"
    host = parts.hostname or ""
    if not host:
        return parts.scheme or "<no-scheme>"
    return f"{parts.scheme}://{host}{parts.path}"

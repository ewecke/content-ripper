"""URL validation and public DNS resolution for crawler requests."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


class URLValidationError(ValueError):
    """Raised when a target cannot safely be fetched."""


@dataclass(frozen=True)
class ValidatedTarget:
    url: str
    hostname: str
    port: int
    addresses: tuple[str, ...]


Resolver = Callable[[str, int], Awaitable[Sequence[str]]]

# Tracking-only query parameters are dropped during URL canonicalization.
_TRACKING_KEYS = {"fbclid", "gclid", "mc_cid", "mc_eid", "igshid"}


async def resolve_host(hostname: str, port: int) -> Sequence[str]:
    """Resolve all A/AAAA records using the system resolver."""
    loop = asyncio.get_running_loop()
    try:
        records = await loop.getaddrinfo(
            hostname,
            port,
            family=socket.AF_UNSPEC,
            type=socket.SOCK_STREAM,
        )
    except OSError as exc:
        raise URLValidationError("URL hostname could not be resolved") from exc

    # Collect unique IPv4 and IPv6 addresses returned by the system resolver.
    addresses = []
    for family, _socktype, _protocol, _canonical_name, sockaddr in records:
        if family in (socket.AF_INET, socket.AF_INET6):
            addresses.append(sockaddr[0].split("%", maxsplit=1)[0])
    return tuple(dict.fromkeys(addresses))


def _parse_network_url(
    url: str,
    blocked_domains: Sequence[str] = (),
) -> tuple[str, str, int]:
    """Parse and validate a network URL before DNS and address checks."""
    if not url or url != url.strip() or any(char.isspace() for char in url):
        raise URLValidationError("URL must not contain whitespace")

    try:
        parsed = urlsplit(url)
        explicit_port = parsed.port
    except (ValueError, UnicodeError) as exc:
        raise URLValidationError("URL is malformed") from exc

    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise URLValidationError("Only HTTP and HTTPS URLs are allowed")
    if not parsed.hostname:
        raise URLValidationError("URL must include a hostname")
    if parsed.username is not None or parsed.password is not None:
        raise URLValidationError("Embedded URL credentials are not allowed")

    port = explicit_port or (443 if scheme == "https" else 80)
    if port not in {80, 443}:
        raise URLValidationError("Only ports 80 and 443 are allowed")

    try:
        hostname = parsed.hostname.rstrip(".").encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise URLValidationError("URL hostname is invalid") from exc

    if hostname == "localhost" or hostname.endswith(".localhost"):
        raise URLValidationError("Localhost is not an allowed crawl target")
    if hostname.endswith((".local", ".internal")):
        raise URLValidationError("Local network hostnames are not allowed")
    if any(hostname == domain or hostname.endswith(f".{domain}") for domain in blocked_domains):
        raise URLValidationError("URL hostname is on the configured blocklist")

    return scheme, hostname, port


async def validate_url(
    url: str,
    resolver: Resolver = resolve_host,
    *,
    blocked_domains: Sequence[str] = (),
) -> ValidatedTarget:
    """Validate URL syntax and reject every non-public DNS answer.

    The returned addresses are pinned by the HTTP transport so the connection does
    not perform a second, potentially rebinding, DNS lookup.
    """
    scheme, hostname, port = _parse_network_url(url, blocked_domains)
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        try:
            addresses = tuple(await resolver(hostname, port))
        except OSError as exc:
            raise URLValidationError("URL hostname could not be resolved") from exc
    else:
        addresses = (str(address),)

    if not addresses:
        raise URLValidationError("URL hostname has no usable IP addresses")

    # Reject the hostname if any DNS answer is non-public; pin the accepted addresses afterward.
    normalized_addresses: list[str] = []
    for raw_address in addresses:
        try:
            ip = ipaddress.ip_address(raw_address.split("%", maxsplit=1)[0])
        except ValueError as exc:
            raise URLValidationError("URL hostname resolved to an invalid IP address") from exc
        if not ip.is_global:
            raise URLValidationError("URL hostname must resolve only to globally routable IPs")
        normalized_addresses.append(str(ip))

    parsed = urlsplit(url)
    authority_host = f"[{hostname}]" if ":" in hostname else hostname
    authority = authority_host
    if parsed.port is not None:
        authority = f"{authority}:{parsed.port}"
    normalized_url = urlunsplit((scheme, authority, parsed.path or "/", parsed.query, ""))
    return ValidatedTarget(
        url=normalized_url,
        hostname=hostname,
        port=port,
        addresses=tuple(dict.fromkeys(normalized_addresses)),
    )


def normalize_url(url: str) -> str:
    """Canonicalize a URL for queue de-duplication."""
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as exc:
        raise URLValidationError("URL is malformed") from exc

    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise URLValidationError("Only absolute HTTP and HTTPS URLs can be normalized")
    if parsed.username is not None or parsed.password is not None:
        raise URLValidationError("Embedded URL credentials are not allowed")

    try:
        hostname = parsed.hostname.rstrip(".").encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise URLValidationError("URL hostname is invalid") from exc
    scheme = parsed.scheme.lower()
    default_port = 443 if scheme == "https" else 80
    authority_host = f"[{hostname}]" if ":" in hostname else hostname
    authority = authority_host if port in (None, default_port) else f"{authority_host}:{port}"
    path = parsed.path or "/"
    if path != "/":
        path = path.rstrip("/") or "/"

    # Preserve semantic query parameters while removing known tracking-only values.
    query_items = []
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        lowered = key.lower()
        if lowered in _TRACKING_KEYS or lowered.startswith("utm_"):
            continue
        query_items.append((key, value))
    return urlunsplit((scheme, authority, path, urlencode(query_items, doseq=True), ""))


def is_same_site(url: str, origin_hostname: str) -> bool:
    """Accept only the original host, with or without its conventional www prefix."""
    try:
        hostname = urlsplit(url).hostname
        if not hostname:
            return False
        hostname = hostname.rstrip(".").encode("idna").decode("ascii").lower()
    except (ValueError, UnicodeError):
        return False
    origin_hostname = origin_hostname.lower()
    return hostname == origin_hostname or hostname.removeprefix(
        "www."
    ) == origin_hostname.removeprefix("www.")

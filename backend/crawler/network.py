"""HTTP requests with per-hop DNS validation, IP pinning, and bounded bodies."""

from __future__ import annotations

import asyncio
import ssl
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpcore
import httpx
from httpcore._backends.anyio import AnyIOBackend
from httpcore._backends.base import SOCKET_OPTION, AsyncNetworkBackend, AsyncNetworkStream

from backend.crawler.url_validation import (
    Resolver,
    URLValidationError,
    ValidatedTarget,
    normalize_url,
    validate_url,
)

USER_AGENT = "RebuildPackGenerator/0.1 (authorized website documentation crawler)"
DEFAULT_REQUEST_TIMEOUT = 15.0
DEFAULT_MAX_BODY_BYTES = 5 * 1024 * 1024
MAX_REDIRECTS = 5


class SafeFetchError(RuntimeError):
    """A request failed without exposing response content or secret query values."""


class ResponseTooLarge(SafeFetchError):
    """Raised when a response exceeds the configured byte limit."""


class _PinnedNetworkBackend(AsyncNetworkBackend):
    def __init__(self, target: ValidatedTarget) -> None:
        """Initialize _PinnedNetworkBackend with its dependencies and runtime state."""
        self._target = target
        self._backend = AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: tuple[SOCKET_OPTION, ...] | None = None,
    ) -> AsyncNetworkStream:
        """Open a TCP connection only to the address pinned during URL validation."""
        if host.rstrip(".").lower() != self._target.hostname or port != self._target.port:
            raise httpcore.ConnectError("Connection target does not match the validated hostname")
        return await self._backend.connect_tcp(
            self._target.addresses[0],
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: tuple[SOCKET_OPTION, ...] | None = None,
    ) -> AsyncNetworkStream:
        """Reject Unix-socket connections because crawl targets must be network hosts."""
        raise httpcore.ConnectError("Unix sockets are not available to the crawler")

    async def sleep(self, seconds: float) -> None:
        """Wait for the requested transport delay without changing the pinned destination."""
        await self._backend.sleep(seconds)


class PinnedHTTPTransport(httpx.AsyncHTTPTransport):
    """HTTPX transport that connects only to a previously validated IP."""

    def __init__(self, target: ValidatedTarget) -> None:
        """Initialize PinnedHTTPTransport with its dependencies and runtime state."""
        super().__init__(
            trust_env=False, limits=httpx.Limits(max_connections=1, max_keepalive_connections=0)
        )
        self._pool = httpcore.AsyncConnectionPool(
            ssl_context=ssl.create_default_context(),
            max_connections=1,
            max_keepalive_connections=0,
            retries=0,
            network_backend=_PinnedNetworkBackend(target),
        )


TransportFactory = Callable[[ValidatedTarget], httpx.AsyncBaseTransport]
Clock = Callable[[], float]
Sleeper = Callable[[float], Awaitable[None]]


class DomainRateLimiter:
    """Enforce a minimum interval between requests to each hostname."""

    def __init__(
        self,
        minimum_interval: float = 1.0,
        *,
        clock: Clock = time.monotonic,
        sleeper: Sleeper = asyncio.sleep,
    ) -> None:
        """Initialize DomainRateLimiter with its dependencies and runtime state."""
        self.minimum_interval = max(0.0, minimum_interval)
        self._clock = clock
        self._sleeper = sleeper
        # Track the next permitted request time and serialize waits independently per domain.
        self._next_request: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def wait(self, hostname: str, crawl_delay: float | None = None) -> None:
        """Enforce the per-domain request interval and any robots crawl-delay value."""
        domain = hostname.lower()
        lock = self._locks.setdefault(domain, asyncio.Lock())
        interval = max(self.minimum_interval, crawl_delay or 0.0)
        async with lock:
            now = self._clock()
            wait_for = max(0.0, self._next_request.get(domain, now) - now)
            if wait_for:
                await self._sleeper(wait_for)
            self._next_request[domain] = self._clock() + interval


@dataclass(frozen=True)
class FetchResponse:
    status_code: int
    url: str
    headers: httpx.Headers
    body: bytes


class SafeFetcher:
    """A small HTTP client that validates and pins every request and redirect hop."""

    def __init__(
        self,
        *,
        resolver: Resolver,
        transport_factory: TransportFactory = PinnedHTTPTransport,
        rate_limiter: DomainRateLimiter | None = None,
        timeout: float = DEFAULT_REQUEST_TIMEOUT,
        max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
        user_agent: str = USER_AGENT,
        blocked_domains: Sequence[str] = (),
    ) -> None:
        """Initialize SafeFetcher with its dependencies and runtime state."""
        self.resolver = resolver
        self.transport_factory = transport_factory
        self.rate_limiter = rate_limiter or DomainRateLimiter()
        self.timeout = timeout
        self.max_body_bytes = max_body_bytes
        self.user_agent = user_agent
        self.blocked_domains = tuple(blocked_domains)

    async def request(
        self,
        url: str,
        *,
        method: str = "GET",
        crawl_delay: float | None = None,
        max_body_bytes: int | None = None,
        origin_hostname: str | None = None,
        rate_domain_key: str | None = None,
    ) -> FetchResponse:
        """Send a bounded HTTP request through the pinned transport and validate redirects."""
        method = method.upper()
        if method not in {"GET", "HEAD"}:
            raise SafeFetchError("Only GET and HEAD requests are allowed")

        try:
            initial = await validate_url(
                url,
                resolver=self.resolver,
                blocked_domains=self.blocked_domains,
            )
        except URLValidationError as exc:
            raise SafeFetchError(str(exc)) from exc
        origin_hostname = origin_hostname or initial.hostname
        current_url = initial.url
        body_limit = self.max_body_bytes if max_body_bytes is None else max_body_bytes
        requires_https = urlsplit(initial.url).scheme.lower() == "https"

        for hop in range(MAX_REDIRECTS + 1):
            try:
                target = await validate_url(
                    current_url,
                    resolver=self.resolver,
                    blocked_domains=self.blocked_domains,
                )
            except URLValidationError as exc:
                raise SafeFetchError(str(exc)) from exc

            if not _same_site_hostname(target.hostname, origin_hostname):
                raise SafeFetchError("Cross-domain redirects are not followed")
            if requires_https and urlsplit(target.url).scheme.lower() != "https":
                raise SafeFetchError("HTTPS redirects may not downgrade to HTTP")

            await self.rate_limiter.wait(
                rate_domain_key or origin_hostname,
                crawl_delay=crawl_delay,
            )
            transport = self.transport_factory(target)
            try:
                async with httpx.AsyncClient(
                    transport=transport,
                    follow_redirects=False,
                    timeout=self.timeout,
                    trust_env=False,
                    headers={
                        "User-Agent": self.user_agent,
                        "Accept": "text/html,application/xml,*/*;q=0.5",
                    },
                ) as client:
                    async with client.stream(method, target.url) as response:
                        status = response.status_code
                        headers = httpx.Headers(response.headers)
                        location = response.headers.get("location")
                        if status in {301, 302, 303, 307, 308} and location:
                            if hop >= MAX_REDIRECTS:
                                raise SafeFetchError("Redirect limit exceeded")
                            next_url = urljoin(target.url, location)
                            try:
                                next_parts = urlsplit(next_url)
                            except ValueError as exc:
                                raise SafeFetchError("Redirect target is malformed") from exc
                            if not next_parts.hostname or not _same_site_hostname(
                                next_parts.hostname.encode("idna").decode().lower(),
                                origin_hostname,
                            ):
                                raise SafeFetchError("Cross-domain redirects are not followed")
                            if next_parts.scheme.lower() == "https":
                                requires_https = True
                            current_url = normalize_url(next_url)
                            continue

                        content_length = response.headers.get("content-length")
                        if (
                            content_length
                            and content_length.isdecimal()
                            and int(content_length) > body_limit
                        ):
                            raise ResponseTooLarge("Response exceeds the configured size limit")

                        body = bytearray()
                        if method != "HEAD":
                            async for chunk in response.aiter_bytes():
                                if len(body) + len(chunk) > body_limit:
                                    raise ResponseTooLarge(
                                        "Response exceeds the configured size limit"
                                    )
                                body.extend(chunk)
                        return FetchResponse(
                            status_code=status,
                            url=target.url,
                            headers=headers,
                            body=bytes(body),
                        )
            except httpx.HTTPError as exc:
                raise SafeFetchError("HTTP request failed") from exc

        raise SafeFetchError("Redirect limit exceeded")


def _same_site_hostname(hostname: str, origin_hostname: str) -> bool:
    """Check whether a host is the site origin or an allowed www alias."""
    hostname = hostname.rstrip(".").lower()
    origin_hostname = origin_hostname.rstrip(".").lower()
    return hostname == origin_hostname or hostname.removeprefix(
        "www."
    ) == origin_hostname.removeprefix("www.")

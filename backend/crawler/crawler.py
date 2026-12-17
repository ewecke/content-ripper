"""Authorized same-site crawl orchestration."""

from __future__ import annotations

import json
import re
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol
from urllib.parse import parse_qsl, urlsplit
from uuid import uuid4

from backend.config import get_settings
from backend.crawler.extraction import extract_page
from backend.crawler.network import (
    DEFAULT_MAX_BODY_BYTES,
    USER_AGENT,
    DomainRateLimiter,
    FetchResponse,
    SafeFetcher,
    SafeFetchError,
    TransportFactory,
)
from backend.crawler.render import PlaywrightRenderer
from backend.crawler.robots import discover_sitemap_urls, fetch_robots_policy
from backend.crawler.url_validation import (
    Resolver,
    URLValidationError,
    is_same_site,
    normalize_url,
    resolve_host,
    validate_url,
)
from backend.schemas import CrawlRequest, PageRecord

NEARLY_EMPTY_TEXT_CHARACTERS = 120
MAX_CALENDAR_URLS_PER_PATTERN = 3
MAX_QUERY_VARIANT_URLS_PER_PATH = 5
_RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_CALENDAR_PATH = re.compile(
    r"/(?:calendar|events?)(?:/\d{4}(?:/\d{1,2})?(?:/\d{1,2})?)?/?$",
    re.I,
)


class CrawlerError(RuntimeError):
    """Base exception for a crawl that cannot safely proceed."""


class CrawlAuthorizationError(CrawlerError):
    """Raised when explicit authorization was not confirmed."""


class RobotsDeniedError(CrawlerError):
    """Raised when robots policy disallows the crawl entry point."""


class Renderer(Protocol):
    # Render HTML when JavaScript execution is enabled.
    async def render(
        self,
        html: str,
        base_url: str,
        resource_loader: Callable[[str, str], Awaitable[FetchResponse]],
    ) -> str: ...

    # Release the browser resources owned by the renderer.
    async def close(self) -> None: ...


@dataclass
class CrawlResult:
    run_id: str
    pages: list[PageRecord] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class WebsiteCrawler:
    """Crawl an authorized public website while obeying robots and request limits."""

    def __init__(
        self,
        *,
        data_dir: Path | None = None,
        resolver: Resolver = resolve_host,
        transport_factory: TransportFactory | None = None,
        renderer: Renderer | None = None,
        minimum_request_interval: float = 1.0,
        timeout: float = 15.0,
        max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
        max_broken_link_checks: int = 100,
        blocked_domains: tuple[str, ...] | None = None,
    ) -> None:
        """Initialize WebsiteCrawler with its dependencies and runtime state."""
        settings = get_settings() if data_dir is None or blocked_domains is None else None
        self.data_dir = data_dir if data_dir is not None else settings.data_dir
        self.blocked_domains = (
            tuple(blocked_domains) if blocked_domains is not None else settings.blocked_domains
        )
        self.resolver = resolver
        self.transport_factory = transport_factory
        self.renderer = renderer
        self.minimum_request_interval = minimum_request_interval
        self.timeout = timeout
        self.max_body_bytes = max_body_bytes
        self.max_broken_link_checks = max(0, max_broken_link_checks)

    async def crawl(
        self,
        request: CrawlRequest,
        *,
        run_id: str | None = None,
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> CrawlResult:
        """Crawl the authorized site while applying robots, depth, and page-count limits."""
        if request.authorization_confirmed is not True:
            raise CrawlAuthorizationError("Authorization must be confirmed before crawling")

        selected_run_id = run_id or uuid4().hex
        if not _RUN_ID_PATTERN.fullmatch(selected_run_id):
            raise CrawlerError("run_id contains invalid characters")

        try:
            target = await validate_url(
                request.url,
                resolver=self.resolver,
                blocked_domains=self.blocked_domains,
            )
        except URLValidationError as exc:
            raise CrawlerError(str(exc)) from exc

        limiter = DomainRateLimiter(minimum_interval=self.minimum_request_interval)
        # Keep fetch limits and crawler policy together for the safe HTTP client.
        fetcher_options = {
            "resolver": self.resolver,
            "rate_limiter": limiter,
            "timeout": self.timeout,
            "max_body_bytes": self.max_body_bytes,
            "blocked_domains": self.blocked_domains,
        }
        if self.transport_factory is not None:
            fetcher_options["transport_factory"] = self.transport_factory
        fetcher = SafeFetcher(**fetcher_options)
        renderer = self.renderer or PlaywrightRenderer(timeout_ms=int(self.timeout * 1000))
        result = CrawlResult(run_id=selected_run_id)

        try:
            policy = await fetch_robots_policy(
                target.url,
                fetcher,
                user_agent=USER_AGENT,
            )
            if policy.unavailable:
                raise RobotsDeniedError("robots.txt could not be fetched safely; crawl stopped")
            if not policy.can_fetch(target.url, USER_AGENT):
                raise RobotsDeniedError("robots.txt disallows crawling the entry page")

            sitemap_urls = await discover_sitemap_urls(
                target.url,
                fetcher,
                policy,
                user_agent=USER_AGENT,
                max_urls=request.max_pages * 20,
            )
            # Track discovery counts and validation outcomes for the active crawl.
            trap_counts: dict[str, int] = {}
            sitemap_urls = _limit_sitemap_traps(sitemap_urls, request.max_pages, trap_counts)
            queue: deque[tuple[str, int]] = deque([(normalize_url(target.url), 0)])
            # De-duplicate discovered URLs before queueing them for network access.
            enqueued = {normalize_url(target.url)}
            for sitemap_url in sitemap_urls:
                depth = _path_depth(sitemap_url)
                if depth <= request.max_depth and sitemap_url not in enqueued:
                    queue.append((sitemap_url, depth))
                    enqueued.add(sitemap_url)

            # Reuse same-site link status checks when a destination appears more than once.
            broken_status_cache: dict[str, bool] = {}
            broken_link_checks = 0
            broken_link_limit_warning_added = False
            pages_dir = self.data_dir / selected_run_id / "pages"

            while queue and len(result.pages) < request.max_pages:
                page_url, depth = queue.popleft()
                if depth > request.max_depth or not policy.can_fetch(page_url, USER_AGENT):
                    continue

                try:
                    response = await fetcher.request(
                        page_url,
                        crawl_delay=policy.crawl_delay_seconds,
                        rate_domain_key=target.hostname,
                    )
                except SafeFetchError:
                    result.warnings.append(
                        "A page fetch failed or was blocked by URL safety checks."
                    )
                    continue

                if not _looks_like_html(response):
                    continue
                html = _decode_response(response)
                if request.render_js or _is_nearly_empty(html):

                    async def load_resource(resource_url: str, method: str) -> FetchResponse:
                        """Fetch and return a same-site resource under crawler safety limits."""
                        if not is_same_site(resource_url, target.hostname):
                            raise SafeFetchError("Cross-site browser resources are blocked")
                        normalized_resource = normalize_url(resource_url)
                        if not policy.can_fetch(normalized_resource, USER_AGENT):
                            raise SafeFetchError("robots.txt disallows this browser resource")
                        return await fetcher.request(
                            normalized_resource,
                            method=method,
                            crawl_delay=policy.crawl_delay_seconds,
                            rate_domain_key=target.hostname,
                        )

                    try:
                        html = await renderer.render(html, response.url, load_resource)
                    except Exception:
                        result.warnings.append(
                            "JavaScript rendering failed; extracted the fetched HTML instead."
                        )

                extracted = extract_page(html, response.url, dict(response.headers))
                # Preserve failed same-site links for evidence and recommendations.
                broken_links: list[str] = []
                for link in extracted.links.internal:
                    if link in broken_status_cache:
                        broken = broken_status_cache[link]
                    elif not policy.can_fetch(link, USER_AGENT):
                        broken = False
                    elif broken_link_checks >= self.max_broken_link_checks:
                        broken = False
                        if not broken_link_limit_warning_added:
                            result.warnings.append(
                                "Broken-link check limit reached; remaining internal "
                                "links were not checked."
                            )
                            broken_link_limit_warning_added = True
                    else:
                        broken_link_checks += 1
                        try:
                            link_response = await fetcher.request(
                                link,
                                method="HEAD",
                                crawl_delay=policy.crawl_delay_seconds,
                                rate_domain_key=target.hostname,
                            )
                            broken = _is_broken_status(link_response.status_code)
                        except SafeFetchError:
                            broken = False
                        broken_status_cache[link] = broken
                    if broken:
                        broken_links.append(link)

                extracted.links.broken = broken_links
                page_record = PageRecord(
                    page_id=f"p_{len(result.pages) + 1:03d}",
                    url=response.url,
                    status=response.status_code,
                    title=extracted.title,
                    meta_description=extracted.meta_description,
                    canonical_url=extracted.canonical_url,
                    language=extracted.language,
                    headings=extracted.headings,
                    main_text=extracted.main_text,
                    links=extracted.links,
                    forms=extracted.forms,
                    images=extracted.images,
                    detected_tech=extracted.detected_tech,
                    depth=depth,
                    fetched_at=datetime.now(UTC),
                )
                result.pages.append(page_record)
                _save_page_record(pages_dir, page_record)
                if progress_callback is not None:
                    progress_callback(len(result.pages), request.max_pages)

                if depth < request.max_depth:
                    for link in extracted.links.internal:
                        if link in enqueued or not is_same_site(link, target.hostname):
                            continue
                        trap_key = _crawl_trap_key(link)
                        if trap_key:
                            count = trap_counts.get(trap_key, 0)
                            cap = (
                                MAX_CALENDAR_URLS_PER_PATTERN
                                if trap_key.startswith("calendar:")
                                else MAX_QUERY_VARIANT_URLS_PER_PATH
                            )
                            if count >= cap:
                                continue
                            trap_counts[trap_key] = count + 1
                        normalized = normalize_url(link)
                        enqueued.add(normalized)
                        queue.append((normalized, depth + 1))

            return result
        finally:
            await renderer.close()


def _looks_like_html(response: FetchResponse) -> bool:
    """Detect whether a response body appears to contain HTML."""
    content_type = response.headers.get("content-type", "").lower()
    if "text/html" in content_type or "application/xhtml+xml" in content_type:
        return True
    sample = response.body[:256].lstrip().lower()
    return sample.startswith((b"<!doctype html", b"<html", b"<head", b"<body"))


def _decode_response(response: FetchResponse) -> str:
    """Decode a fetched response using its declared or detected character set."""
    from backend.crawler.extraction import decode_html

    return decode_html(response.body, response.headers.get("content-type"))


def _is_nearly_empty(html: str) -> bool:
    """Detect pages whose extracted content is too sparse to analyze."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    return len(soup.get_text(" ", strip=True)) < NEARLY_EMPTY_TEXT_CHARACTERS


def _path_depth(url: str) -> int:
    """Count the meaningful path segments used for crawl-depth limits."""
    # Ignore empty path segments so repeated slashes do not inflate crawl depth.
    parts = [part for part in urlsplit(url).path.split("/") if part]
    return len(parts)


def _crawl_trap_key(url: str) -> str | None:
    """Normalize a URL into a key used to recognize crawl traps."""
    parts = urlsplit(url)
    if _CALENDAR_PATH.fullmatch(parts.path):
        return f"calendar:{parts.path.split('/')[1].casefold()}"
    query_keys = sorted(
        key.casefold()
        for key, _value in parse_qsl(parts.query, keep_blank_values=True)
        if key.casefold() in {"page", "offset", "start", "date", "month", "year"}
    )
    if query_keys:
        return f"query:{parts.path.casefold()}:{','.join(query_keys)}"
    return None


def _limit_sitemap_traps(
    urls: list[str],
    max_pages: int,
    counts: dict[str, int],
) -> list[str]:
    """Remove sitemap URLs that match known infinite-crawl patterns."""
    # Preserve accepted sitemap order while dropping duplicates and crawl-trap paths.
    accepted: list[str] = []
    for url in urls[: max_pages * 20]:
        key = _crawl_trap_key(url)
        if key:
            cap = (
                MAX_CALENDAR_URLS_PER_PATTERN
                if key.startswith("calendar:")
                else MAX_QUERY_VARIANT_URLS_PER_PATH
            )
            if counts.get(key, 0) >= cap:
                continue
            counts[key] = counts.get(key, 0) + 1
        accepted.append(url)
    return accepted


def _is_broken_status(status_code: int) -> bool:
    """Classify an HTTP status as a broken-link result."""
    return status_code >= 400 and status_code not in {401, 403, 405, 501}


def _save_page_record(pages_dir: Path, page: PageRecord) -> None:
    """Persist one crawled page record as run data."""
    pages_dir.mkdir(parents=True, exist_ok=True)
    destination = pages_dir / f"{page.page_id}.json"
    temporary = destination.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(page.model_dump(mode="json"), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary.replace(destination)

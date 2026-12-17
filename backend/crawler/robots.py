"""Robots policy and bounded sitemap discovery."""

from __future__ import annotations

import math
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

from defusedxml import ElementTree

from backend.crawler.network import SafeFetcher, SafeFetchError
from backend.crawler.url_validation import URLValidationError, is_same_site, normalize_url

MAX_SITEMAPS = 10


@dataclass(frozen=True)
class RobotsPolicy:
    parser: RobotFileParser
    crawl_delay_seconds: float | None
    sitemaps: tuple[str, ...]
    unavailable: bool = False

    def can_fetch(self, url: str, user_agent: str) -> bool:
        return self.parser.can_fetch(user_agent, url)


def _deny_all_parser(robots_url: str) -> RobotFileParser:
    parser = RobotFileParser(robots_url)
    parser.parse(["User-agent: *", "Disallow: /"])
    return parser


async def fetch_robots_policy(
    home_url: str,
    fetcher: SafeFetcher,
    *,
    user_agent: str,
) -> RobotsPolicy:
    parts = urlsplit(home_url)
    robots_url = urlunsplit((parts.scheme, parts.netloc, "/robots.txt", "", ""))
    parser = RobotFileParser(robots_url)
    try:
        response = await fetcher.request(robots_url, origin_hostname=parts.hostname)
    except SafeFetchError:
        return RobotsPolicy(_deny_all_parser(robots_url), None, (), unavailable=True)

    if response.status_code in {404, 410}:
        parser.parse([])
    elif 200 <= response.status_code < 300:
        try:
            text = response.body.decode("utf-8", errors="replace")
        except UnicodeDecodeError:
            text = ""
        parser.parse(text.splitlines())
    else:
        return RobotsPolicy(_deny_all_parser(robots_url), None, (), unavailable=True)

    try:
        delay = parser.crawl_delay(user_agent)
        if delay is None:
            delay = parser.crawl_delay("*")
        if delay is not None:
            delay = float(delay)
            if not math.isfinite(delay) or delay < 0:
                delay = None
    except (TypeError, ValueError):
        delay = None

    sitemaps = parser.site_maps() or []
    valid_sitemaps_list = []
    for sitemap in sitemaps:
        if not is_same_site(sitemap, parts.hostname or ""):
            continue
        try:
            valid_sitemaps_list.append(normalize_url(sitemap))
        except URLValidationError:
            continue
    valid_sitemaps = tuple(valid_sitemaps_list)
    return RobotsPolicy(parser, delay, valid_sitemaps)


async def discover_sitemap_urls(
    home_url: str,
    fetcher: SafeFetcher,
    policy: RobotsPolicy,
    *,
    user_agent: str,
    max_urls: int,
) -> list[str]:
    """Read sitemap files and indexes without following cross-domain locations."""
    parts = urlsplit(home_url)
    root_sitemap = urlunsplit((parts.scheme, parts.netloc, "/sitemap.xml", "", ""))
    sitemap_queue = list(policy.sitemaps) or [root_sitemap]
    visited_sitemaps: set[str] = set()
    pages: list[str] = []
    seen_pages: set[str] = set()

    while sitemap_queue and len(visited_sitemaps) < MAX_SITEMAPS and len(pages) < max_urls:
        sitemap_url = sitemap_queue.pop(0)
        try:
            sitemap_url = normalize_url(sitemap_url)
        except URLValidationError:
            continue
        if sitemap_url in visited_sitemaps or not is_same_site(sitemap_url, parts.hostname or ""):
            continue
        visited_sitemaps.add(sitemap_url)
        if not policy.can_fetch(sitemap_url, user_agent):
            continue

        try:
            response = await fetcher.request(
                sitemap_url,
                crawl_delay=policy.crawl_delay_seconds,
                origin_hostname=parts.hostname,
                rate_domain_key=parts.hostname,
            )
        except SafeFetchError:
            continue
        if not 200 <= response.status_code < 300:
            continue

        try:
            root = ElementTree.fromstring(response.body)
        except (ElementTree.ParseError, ValueError):
            continue

        root_name = root.tag.rsplit("}", maxsplit=1)[-1].lower()
        locations = [
            (node.text or "").strip()
            for node in root.iter()
            if node.tag.rsplit("}", maxsplit=1)[-1].lower() == "loc" and node.text
        ]
        if root_name == "sitemapindex":
            for location in locations:
                if is_same_site(location, parts.hostname or ""):
                    sitemap_queue.append(location)
            continue

        for location in locations:
            if not is_same_site(location, parts.hostname or ""):
                continue
            try:
                normalized = normalize_url(location)
            except URLValidationError:
                continue
            if normalized not in seen_pages:
                seen_pages.add(normalized)
                pages.append(normalized)
                if len(pages) >= max_urls:
                    break

    return pages

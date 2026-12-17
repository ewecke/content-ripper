"""Security, discovery, extraction, and crawl contract tests using local fixtures."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from urllib.robotparser import RobotFileParser

import httpx
import pytest

from backend.crawler.crawler import (
    CrawlAuthorizationError,
    RobotsDeniedError,
    WebsiteCrawler,
    _crawl_trap_key,
)
from backend.crawler.extraction import extract_page
from backend.crawler.network import (
    USER_AGENT,
    DomainRateLimiter,
    ResponseTooLarge,
    SafeFetcher,
    SafeFetchError,
)
from backend.crawler.robots import RobotsPolicy, discover_sitemap_urls
from backend.crawler.url_validation import URLValidationError, normalize_url, validate_url
from backend.schemas import CrawlRequest, PageRecord
from tests.fixtures.site_server import FIXTURE_HOSTS, FixtureRenderer, FixtureSite, fixture_resolver


def run(coro):
    """Run an awaitable to completion for a synchronous test assertion."""
    return asyncio.run(coro)


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/",
        "http://service.localhost/",
        "http://127.0.0.1/",
        "http://[::1]/",
        "http://10.0.0.4/",
        "http://169.254.169.254/latest/meta-data/",
        "file:///etc/passwd",
        "https://user:pass@example.com/",
        "https://example.com:8443/",
        "https://bad host.example/",
    ],
)
def test_url_validation_rejects_hostile_or_invalid_urls(url: str) -> None:
    """Test url validation rejects hostile or invalid urls."""
    with pytest.raises(URLValidationError):
        run(validate_url(url, resolver=fixture_resolver))


@pytest.mark.parametrize("hostname", ["2130706433", "0x7f000001", "127.1"])
def test_url_validation_rejects_legacy_loopback_ip_forms(hostname: str) -> None:
    """Test url validation rejects legacy loopback ip forms."""

    async def resolver(_host: str, _port: int) -> tuple[str, ...]:
        """Return the DNS answers configured for this URL validation case."""
        return ("127.0.0.1",)

    with pytest.raises(URLValidationError):
        run(validate_url(f"http://{hostname}/", resolver=resolver))


def test_url_validation_rejects_mixed_public_and_private_dns_answers() -> None:
    """Test url validation rejects mixed public and private dns answers."""

    async def resolver(_host: str, _port: int) -> tuple[str, ...]:
        """Return the DNS answers configured for this URL validation case."""
        return ("93.184.216.34", "10.0.0.2")

    with pytest.raises(URLValidationError):
        run(validate_url("https://mixed.example/", resolver=resolver))


def test_url_validation_rejects_configured_blocklist_domains_and_subdomains() -> None:
    """Test url validation rejects configured blocklist domains and subdomains."""
    with pytest.raises(URLValidationError, match="blocklist"):
        run(
            validate_url(
                "https://sub.blocked.example/",
                resolver=fixture_resolver,
                blocked_domains=("blocked.example",),
            )
        )


def test_url_validation_accepts_public_ip_literal_and_pins_it() -> None:
    """Test url validation accepts public ip literal and pins it."""
    target = run(validate_url("https://93.184.216.34/path", resolver=fixture_resolver))
    assert target.addresses == ("93.184.216.34",)
    assert target.port == 443


def test_normalize_url_removes_tracking_fragment_and_trailing_slash() -> None:
    """Test normalize url removes tracking fragment and trailing slash."""
    assert normalize_url("https://Example.com/products/?utm_source=x&b=2#a") == (
        "https://example.com/products?b=2"
    )


def test_normalize_url_preserves_semantic_query_order() -> None:
    """Test normalize url preserves semantic query order."""
    assert normalize_url("https://example.test/search?a=1&b=2") != normalize_url(
        "https://example.test/search?b=2&a=1"
    )


def test_rate_limiter_enforces_one_request_per_second_per_domain() -> None:
    """Test rate limiter enforces one request per second per domain."""
    now = [0.0]
    waits: list[float] = []

    async def sleep(delay: float) -> None:
        """Accumulate requested limiter delays without waiting in real time."""
        waits.append(delay)
        now[0] += delay

    limiter = DomainRateLimiter(1.0, clock=lambda: now[0], sleeper=sleep)

    async def run_limiter() -> None:
        """Request twice for one host and once for another to check per-host spacing."""
        await limiter.wait("example.test")
        await limiter.wait("example.test")
        await limiter.wait("other.test")

    run(run_limiter())
    assert waits == [1.0]


def test_safe_fetcher_follows_same_host_redirects_with_user_agent() -> None:
    """Test safe fetcher follows same host redirects with user agent."""
    requests: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        """Return a controlled HTTP response for the mocked API request."""
        requests.append(request.url.path)
        assert request.headers["user-agent"] == USER_AGENT
        if request.url.path == "/start":
            return httpx.Response(302, headers={"location": "/final"}, request=request)
        return httpx.Response(200, text="ok", request=request)

    fetcher = SafeFetcher(
        resolver=fixture_resolver,
        transport_factory=lambda _target: httpx.MockTransport(handler),
        rate_limiter=DomainRateLimiter(0),
    )
    response = run(fetcher.request("https://static.fixture.test/start"))

    assert response.status_code == 200
    assert response.body == b"ok"
    assert requests == ["/start", "/final"]


def test_safe_fetcher_allows_www_alias_redirects() -> None:
    """Test safe fetcher allows www alias redirects."""
    request_hosts: list[str] = []

    async def resolver(_host: str, _port: int) -> tuple[str, ...]:
        """Return the DNS answers configured for this URL validation case."""
        return ("93.184.216.34",)

    async def handler(request: httpx.Request) -> httpx.Response:
        """Return a controlled HTTP response for the mocked API request."""
        request_hosts.append(request.url.host)
        if request.url.host == "example.test":
            return httpx.Response(
                301,
                headers={"location": "https://www.example.test/final"},
                request=request,
            )
        return httpx.Response(200, text="ok", request=request)

    fetcher = SafeFetcher(
        resolver=resolver,
        transport_factory=lambda _target: httpx.MockTransport(handler),
        rate_limiter=DomainRateLimiter(0),
    )
    response = run(fetcher.request("https://example.test/start"))
    assert response.status_code == 200
    assert request_hosts == ["example.test", "www.example.test"]


def test_safe_fetcher_rejects_cross_domain_redirects() -> None:
    """Test safe fetcher rejects cross domain redirects."""
    request_count = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        """Return a controlled HTTP response for the mocked API request."""
        nonlocal request_count
        request_count += 1
        return httpx.Response(
            302,
            headers={"location": "http://bad.fixture.test/metadata"},
            request=request,
        )

    fetcher = SafeFetcher(
        resolver=fixture_resolver,
        transport_factory=lambda _target: httpx.MockTransport(handler),
        rate_limiter=DomainRateLimiter(0),
    )
    with pytest.raises(SafeFetchError, match="Cross-domain"):
        run(fetcher.request("https://static.fixture.test/start"))
    assert request_count == 1


def test_safe_fetcher_re_resolves_and_blocks_dns_rebinding_on_redirect() -> None:
    """Test safe fetcher re resolves and blocks dns rebinding on redirect."""
    resolution_count = 0
    request_count = 0

    async def resolver(_host: str, _port: int) -> tuple[str, ...]:
        """Return the DNS answers configured for this URL validation case."""
        nonlocal resolution_count
        resolution_count += 1
        if resolution_count <= 2:
            return ("93.184.216.34",)
        return ("169.254.169.254",)

    async def handler(request: httpx.Request) -> httpx.Response:
        """Return a controlled HTTP response for the mocked API request."""
        nonlocal request_count
        request_count += 1
        return httpx.Response(302, headers={"location": "/next"}, request=request)

    fetcher = SafeFetcher(
        resolver=resolver,
        transport_factory=lambda _target: httpx.MockTransport(handler),
        rate_limiter=DomainRateLimiter(0),
    )
    with pytest.raises(SafeFetchError, match="globally routable"):
        run(fetcher.request("https://rebind.example/start"))
    assert request_count == 1
    assert resolution_count == 3


def test_safe_fetcher_caps_response_body_size() -> None:
    """Test safe fetcher caps response body size."""

    async def handler(request: httpx.Request) -> httpx.Response:
        """Return a controlled HTTP response for the mocked API request."""
        return httpx.Response(200, content=b"x" * 20, request=request)

    fetcher = SafeFetcher(
        resolver=fixture_resolver,
        transport_factory=lambda _target: httpx.MockTransport(handler),
        rate_limiter=DomainRateLimiter(0),
        max_body_bytes=10,
    )
    with pytest.raises(ResponseTooLarge):
        run(fetcher.request("https://static.fixture.test/large"))


def test_sitemap_index_is_followed_and_external_urls_are_ignored() -> None:
    """Test sitemap index is followed and external urls are ignored."""
    host = FIXTURE_HOSTS["static"]
    requests: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        """Return a controlled HTTP response for the mocked API request."""
        requests.append(request.url.path)
        if request.url.path == "/sitemap-index.xml":
            body = (
                "<sitemapindex><sitemap><loc>https://static.fixture.test/part.xml</loc></sitemap>"
                "<sitemap><loc>https://external.example.invalid/map.xml</loc></sitemap></sitemapindex>"
            )
        else:
            body = (
                "<urlset><url><loc>https://static.fixture.test/one</loc></url>"
                "<url><loc>https://external.example.invalid/skip</loc></url></urlset>"
            )
        return httpx.Response(
            200, text=body, headers={"content-type": "application/xml"}, request=request
        )

    fetcher = SafeFetcher(
        resolver=fixture_resolver,
        transport_factory=lambda _target: httpx.MockTransport(handler),
        rate_limiter=DomainRateLimiter(0),
    )
    parser = RobotFileParser(f"https://{host}/robots.txt")
    parser.parse([])
    policy = RobotsPolicy(
        parser=parser,
        crawl_delay_seconds=0,
        sitemaps=(f"https://{host}/sitemap-index.xml",),
    )
    urls = run(
        discover_sitemap_urls(
            f"https://{host}/",
            fetcher,
            policy,
            user_agent=USER_AGENT,
            max_urls=50,
        )
    )

    assert urls == [f"https://{host}/one"]
    assert requests == ["/sitemap-index.xml", "/part.xml"]


def test_extract_page_captures_contract_fields() -> None:
    """Test extract page captures contract fields."""
    html = """<!doctype html><html lang="pt-BR"><head><title>Loja</title>
    <meta name="description" content="Produtos"><link rel="canonical" href="/loja/">
    <meta name="generator" content="WordPress 6.8"></head><body><h1>Produtos</h1>
    <h2>Novidades</h2><a href="/produto">Produto</a><a href="https://outro.test/">Outro</a>
    <form action="/busca" method="get"><input name="q"></form><img src="/a.jpg"></body></html>"""
    page = extract_page(html, "https://example.test/loja", {"server": "nginx"})

    assert page.title == "Loja"
    assert page.canonical_url == "https://example.test/loja"
    assert page.language == "pt-BR"
    assert [heading.level for heading in page.headings] == [1, 2]
    assert page.links.internal == ["https://example.test/produto"]
    assert page.links.external == ["https://outro.test/"]
    assert page.forms[0].fields == ["q"]
    assert page.images[0].alt is None
    assert "WordPress 6.8" in page.detected_tech
    assert "nginx" in page.detected_tech


def test_extract_page_preserves_main_text_beyond_analysis_input_limit() -> None:
    """Test extract page preserves main text beyond analysis input limit."""
    page = extract_page(
        f"<html><body><main>{'content ' * 10000}</main></body></html>",
        "https://example.test/",
    )
    assert len(page.main_text.encode("utf-8")) > 6000
    assert page.main_text.count("content") == 10000


@pytest.mark.parametrize("kind", ["static", "wordpress", "js_heavy"])
def test_crawler_builds_page_records_from_local_site_snapshots(kind: str, tmp_path: Path) -> None:
    """Test crawler builds page records from local site snapshots."""
    site = FixtureSite(kind)
    renderer = FixtureRenderer()
    host = FIXTURE_HOSTS[kind]
    crawler = WebsiteCrawler(
        data_dir=tmp_path,
        blocked_domains=(),
        resolver=fixture_resolver,
        transport_factory=lambda _target: site.transport(),
        renderer=renderer,
        minimum_request_interval=0,
    )
    request = CrawlRequest(
        url=f"https://{host}/",
        max_pages=4,
        max_depth=3,
        render_js=kind == "js_heavy",
        authorization_confirmed=True,
    )
    result = run(crawler.crawl(request, run_id=f"fixture-{kind}"))

    assert len(result.pages) == 4
    assert all(isinstance(page, PageRecord) for page in result.pages)
    assert result.pages[0].url == f"https://{host}/"
    assert result.pages[0].canonical_url == f"https://{host}/"
    assert result.pages[0].language is not None
    assert f"https://{host}/missing" in result.pages[0].links.broken
    assert all("outside.example.invalid" not in url for _method, url in site.requests)
    assert (tmp_path / f"fixture-{kind}" / "pages" / "p_001.json").is_file()
    saved = json.loads(
        (tmp_path / f"fixture-{kind}" / "pages" / "p_001.json").read_text(encoding="utf-8")
    )
    assert PageRecord.model_validate(saved).page_id == "p_001"
    assert renderer.closed
    if kind == "wordpress":
        assert "WordPress 6.8" in result.pages[0].detected_tech
    if kind == "js_heavy":
        assert renderer.rendered_urls
        assert "Rendered JavaScript fixture" in result.pages[0].main_text


def test_crawler_deduplicates_urls_discovered_by_sitemap_and_page_links(tmp_path: Path) -> None:
    """Fetch a source page once even when sitemap and links both discover it."""
    site = FixtureSite("static")
    crawler = WebsiteCrawler(
        data_dir=tmp_path,
        blocked_domains=(),
        resolver=fixture_resolver,
        transport_factory=lambda _target: site.transport(),
        renderer=FixtureRenderer(),
        minimum_request_interval=0,
    )
    request = CrawlRequest(
        url=f"https://{site.hostname}/",
        max_pages=3,
        max_depth=2,
        render_js=False,
        authorization_confirmed=True,
    )

    result = run(crawler.crawl(request, run_id="duplicate-source-url"))

    duplicate_url = f"https://{site.hostname}/pages/page-01"
    get_requests = [url for method, url in site.requests if method == "GET"]
    assert len({page.url for page in result.pages}) == len(result.pages)
    assert get_requests.count(duplicate_url) == 1


def test_crawler_does_not_fetch_disallowed_pages(tmp_path: Path) -> None:
    """Test crawler does not fetch disallowed pages."""
    site = FixtureSite("static", robots_text="User-agent: *\nDisallow: /\n")
    crawler = WebsiteCrawler(
        data_dir=tmp_path,
        blocked_domains=(),
        resolver=fixture_resolver,
        transport_factory=lambda _target: site.transport(),
        renderer=FixtureRenderer(),
        minimum_request_interval=0,
    )
    request = CrawlRequest(
        url=f"https://{site.hostname}/",
        render_js=False,
        authorization_confirmed=True,
    )
    with pytest.raises(RobotsDeniedError):
        run(crawler.crawl(request, run_id="blocked"))
    assert [path for method, path in site.requests if method == "GET"] == [
        "https://static.fixture.test/robots.txt"
    ]


def test_crawler_applies_max_depth_to_sitemap_and_link_discovery(tmp_path: Path) -> None:
    """Test crawler applies max depth to sitemap and link discovery."""
    site = FixtureSite("static")
    crawler = WebsiteCrawler(
        data_dir=tmp_path,
        blocked_domains=(),
        resolver=fixture_resolver,
        transport_factory=lambda _target: site.transport(),
        renderer=FixtureRenderer(),
        minimum_request_interval=0,
    )
    request = CrawlRequest(
        url=f"https://{site.hostname}/",
        max_pages=10,
        max_depth=1,
        render_js=False,
        authorization_confirmed=True,
    )
    result = run(crawler.crawl(request, run_id="depth-limit"))
    assert [page.depth for page in result.pages] == [0, 1]


def test_crawler_falls_back_to_link_discovery_without_a_sitemap(tmp_path: Path) -> None:
    """Test crawler falls back to link discovery without a sitemap."""
    site = FixtureSite("static", sitemap_status=404)
    crawler = WebsiteCrawler(
        data_dir=tmp_path,
        blocked_domains=(),
        resolver=fixture_resolver,
        transport_factory=lambda _target: site.transport(),
        renderer=FixtureRenderer(),
        minimum_request_interval=0,
    )
    request = CrawlRequest(
        url=f"https://{site.hostname}/",
        max_pages=2,
        max_depth=1,
        render_js=False,
        authorization_confirmed=True,
    )
    result = run(crawler.crawl(request, run_id="link-discovery"))
    assert len(result.pages) == 2
    assert result.pages[1].url == f"https://{site.hostname}/pages/page-01"


def test_crawler_caps_broken_link_checks(tmp_path: Path) -> None:
    """Test crawler caps broken link checks."""
    site = FixtureSite("static")
    crawler = WebsiteCrawler(
        data_dir=tmp_path,
        blocked_domains=(),
        resolver=fixture_resolver,
        transport_factory=lambda _target: site.transport(),
        renderer=FixtureRenderer(),
        minimum_request_interval=0,
        max_broken_link_checks=0,
    )
    request = CrawlRequest(
        url=f"https://{site.hostname}/",
        max_pages=1,
        render_js=False,
        authorization_confirmed=True,
    )
    result = run(crawler.crawl(request, run_id="link-limit"))
    assert any("Broken-link check limit" in warning for warning in result.warnings)
    assert not any(method == "HEAD" for method, _url in site.requests)


def test_crawler_fails_closed_when_robots_cannot_be_fetched(tmp_path: Path) -> None:
    """Test crawler fails closed when robots cannot be fetched."""
    site = FixtureSite("static", robots_status=503)
    crawler = WebsiteCrawler(
        data_dir=tmp_path,
        blocked_domains=(),
        resolver=fixture_resolver,
        transport_factory=lambda _target: site.transport(),
        renderer=FixtureRenderer(),
        minimum_request_interval=0,
    )
    request = CrawlRequest(
        url=f"https://{site.hostname}/",
        render_js=False,
        authorization_confirmed=True,
    )
    with pytest.raises(RobotsDeniedError):
        run(crawler.crawl(request, run_id="robots-error"))
    assert len(site.requests) == 1


def test_crawler_requires_explicit_authorization(tmp_path: Path) -> None:
    """Test crawler requires explicit authorization."""
    crawler = WebsiteCrawler(data_dir=tmp_path, blocked_domains=())
    request = CrawlRequest.model_construct(
        url="https://static.fixture.test/",
        authorization_confirmed=False,
    )
    with pytest.raises(CrawlAuthorizationError):
        run(crawler.crawl(request))


@pytest.mark.parametrize(
    "url,expected_prefix",
    [
        ("https://example.test/calendar/2026/06", "calendar:calendar"),
        ("https://example.test/events/2026/06/01", "calendar:events"),
        ("https://example.test/search?page=12", "query:/search:page"),
    ],
)
def test_crawl_trap_patterns_are_classified(url: str, expected_prefix: str) -> None:
    """Test crawl trap patterns are classified."""
    assert (_crawl_trap_key(url) or "").startswith(expected_prefix)


def test_fixture_labels_have_twenty_hand_labeled_pages_per_site() -> None:
    """Test fixture labels have twenty hand labeled pages per site."""
    labels_path = Path(__file__).parents[1] / "eval" / "labels" / "fixture_sites.json"
    labels = json.loads(labels_path.read_text(encoding="utf-8"))
    assert set(labels) == {"static", "wordpress", "js_heavy"}
    assert all(len(site_pages) == 20 for site_pages in labels.values())
    assert all(
        page["page_type"] and "key_issues" in page
        for site_pages in labels.values()
        for page in site_pages
    )

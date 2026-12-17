"""In-process HTTP fixture sites that never make network requests."""

from __future__ import annotations

import re
from pathlib import Path

import httpx

FIXTURE_ROOT = Path(__file__).parent / "sites"
FIXTURE_HOSTS = {
    "static": "static.fixture.test",
    "wordpress": "wordpress.fixture.test",
    "js_heavy": "js-heavy.fixture.test",
}
PAGE_COUNT_INCLUDING_HOME = 20


class FixtureSite:
    def __init__(
        self,
        kind: str,
        *,
        robots_text: str | None = None,
        robots_status: int = 200,
        sitemap_status: int = 200,
    ) -> None:
        """Initialize FixtureSite with its fixture data."""
        if kind not in FIXTURE_HOSTS:
            raise ValueError("Unknown fixture site")
        self.kind = kind
        self.hostname = FIXTURE_HOSTS[kind]
        self.template = (FIXTURE_ROOT / f"{kind}.html").read_text(encoding="utf-8")
        self.requests: list[tuple[str, str]] = []
        self.robots_text = robots_text
        self.robots_status = robots_status
        self.sitemap_status = sitemap_status

    def transport(self) -> httpx.MockTransport:
        """Create a MockTransport that serves this fixture site's local responses."""
        return httpx.MockTransport(self.handle)

    async def handle(self, request: httpx.Request) -> httpx.Response:
        """Route a mock HTTP request to the matching fixture response."""
        host = request.url.host
        method = request.method.upper()
        path = request.url.path or "/"
        self.requests.append((method, str(request.url)))

        if host != self.hostname:
            return httpx.Response(421, request=request)
        if (
            request.headers.get("user-agent")
            != "RebuildPackGenerator/0.1 (authorized website documentation crawler)"
        ):
            return httpx.Response(400, request=request)

        if path == "/robots.txt":
            return self._response(
                request,
                self.robots_status,
                (
                    self.robots_text
                    if self.robots_text is not None
                    else f"User-agent: *\nAllow: /\nCrawl-delay: 0\nSitemap: https://{host}/sitemap.xml\n"
                ),
                "text/plain; charset=utf-8",
                method,
            )
        if path == "/sitemap.xml":
            if self.sitemap_status != 200:
                return self._response(
                    request,
                    self.sitemap_status,
                    "Not found",
                    "text/plain",
                    method,
                )
            locations = [f"https://{host}/"] + [
                f"https://{host}/pages/page-{number:02d}"
                for number in range(1, PAGE_COUNT_INCLUDING_HOME)
            ]
            xml = (
                "<?xml version='1.0'?><urlset xmlns='http://www.sitemaps.org/schemas/sitemap/0.9'>"
            )
            xml += "".join(f"<url><loc>{location}</loc></url>" for location in locations)
            xml += "</urlset>"
            return self._response(request, 200, xml, "application/xml", method)

        if path == "/missing":
            return self._response(request, 404, "Not found", "text/plain", method)
        if path in {"/", ""}:
            number = 0
            next_path = "/pages/page-01"
        else:
            match = re.fullmatch(r"/pages/page-(\d{2})", path)
            if not match or not 1 <= int(match.group(1)) < PAGE_COUNT_INCLUDING_HOME:
                return self._response(request, 404, "Not found", "text/plain", method)
            number = int(match.group(1))
            next_path = (
                f"/pages/page-{number + 1:02d}" if number + 1 < PAGE_COUNT_INCLUDING_HOME else "/"
            )

        site_label = self.kind.replace("_", " ").title()
        title = f"{site_label} fixture page {number:02d}"
        text = f"Visible local fixture content for {site_label} page {number:02d}."
        body = (
            self.template.replace("%TITLE%", title)
            .replace("%TEXT%", text)
            .replace("%CANONICAL%", f"https://{host}{path}")
            .replace("%NEXT%", next_path)
        )
        return self._response(request, 200, body, "text/html; charset=utf-8", method)

    @staticmethod
    def _response(
        request: httpx.Request,
        status_code: int,
        body: str,
        content_type: str,
        method: str,
    ) -> httpx.Response:
        """Construct an HTTP response with the selected fixture body and status."""
        content = b"" if method == "HEAD" else body.encode("utf-8")
        return httpx.Response(
            status_code,
            headers={
                "content-type": content_type,
                "content-length": str(len(body.encode("utf-8"))),
            },
            content=content,
            request=request,
        )


class FixtureRenderer:
    """Deterministic renderer test double for the JS-heavy local snapshot."""

    def __init__(self) -> None:
        """Initialize FixtureRenderer with its fixture data."""
        self.rendered_urls: list[str] = []
        self.closed = False

    async def render(self, html: str, base_url: str, resource_loader) -> str:
        """Return fixture HTML without opening an external browser."""
        self.rendered_urls.append(base_url)
        rendered = (
            '<main id="app"><h1>Rendered JavaScript fixture</h1>'
            "<p>Client rendered fixture text is visible.</p>"
            '<a href="/pages/page-02">Rendered next page</a></main>'
        )
        return html.replace('<main id="app"></main>', rendered)

    async def close(self) -> None:
        """Close the fixture renderer without external resource cleanup."""
        self.closed = True


async def fixture_resolver(hostname: str, _port: int) -> tuple[str, ...]:
    """Resolve fixture hostnames to the public test address used by the local crawler."""
    if hostname in FIXTURE_HOSTS.values():
        return ("93.184.216.34",)
    if hostname == "bad.fixture.test":
        return ("169.254.169.254",)
    raise OSError("Fixture resolver has no entry for this host")

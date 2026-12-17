"""Isolated HTML rendering through Playwright with network interception."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from playwright.async_api import Browser, Route, async_playwright
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from backend.crawler.network import FetchResponse
from backend.crawler.url_validation import is_same_site

ResourceLoader = Callable[[str, str], Awaitable[FetchResponse]]


class PlaywrightRenderer:
    """Render fetched HTML, never letting Chromium make an uncontrolled request."""

    def __init__(self, *, timeout_ms: int = 15_000, max_resources: int = 20) -> None:
        """Initialize PlaywrightRenderer with its dependencies and runtime state."""
        self.timeout_ms = timeout_ms
        self.max_resources = max_resources
        self._playwright = None
        self._browser: Browser | None = None

    async def _get_browser(self) -> Browser:
        """Start or reuse the isolated Playwright browser instance."""
        if self._browser is None:
            self._playwright = await async_playwright().start()
            self._browser = await self._playwright.chromium.launch(headless=True)
        return self._browser

    async def render(
        self,
        html: str,
        base_url: str,
        resource_loader: ResourceLoader,
    ) -> str:
        """Render a page with the optional browser renderer and return its page record."""
        browser = await self._get_browser()
        base_host = urlsplit(base_url).hostname or ""
        context = await browser.new_context(
            java_script_enabled=True,
            accept_downloads=False,
            service_workers="block",
        )
        page = await context.new_page()
        page.set_default_timeout(self.timeout_ms)
        resource_lock = asyncio.Lock()
        resource_count = 0

        soup = BeautifulSoup(html, "html.parser")
        if not soup.find("base", href=True):
            head = soup.head
            if head is None:
                head = soup.new_tag("head")
                if soup.html:
                    soup.html.insert(0, head)
                else:
                    soup.insert(0, head)
            base_tag = soup.new_tag("base", href=base_url)
            head.insert(0, base_tag)
        document_html = str(soup)

        async def intercept(route: Route) -> None:
            """Allow only approved resources through the rendered-page network route."""
            nonlocal resource_count
            request = route.request
            request_url = request.url
            parsed = urlsplit(request_url)
            if (
                request.method == "GET"
                and request.is_navigation_request()
                and request.frame == page.main_frame
                and request_url == base_url
            ):
                await route.fulfill(
                    status=200,
                    headers={"content-type": "text/html; charset=utf-8"},
                    body=document_html,
                )
                return
            if (
                request.method != "GET"
                or parsed.scheme not in {"http", "https"}
                or not is_same_site(request_url, base_host)
                or request.resource_type not in {"script", "xhr", "fetch"}
            ):
                await route.abort()
                return

            async with resource_lock:
                resource_count += 1
                if resource_count > self.max_resources:
                    await route.abort()
                    return

            try:
                result = await resource_loader(request_url, request.method)
                # Retain only response headers needed to interpret the rendered HTML safely.
                safe_headers = {
                    key: value
                    for key, value in result.headers.items()
                    if key.lower() in {"content-type", "cache-control", "content-encoding"}
                }
                await route.fulfill(
                    status=result.status_code,
                    headers=safe_headers,
                    body=result.body,
                )
            except Exception:
                await route.abort()

        try:
            await page.route("**/*", intercept)
            # Navigate at the real site origin while fulfilling the document with
            # the already-fetched HTML. set_content() uses an opaque about:blank
            # origin, which breaks origin-sensitive app hydration and fetch calls.
            await page.goto(base_url, wait_until="load", timeout=self.timeout_ms)
            try:
                await page.wait_for_load_state(
                    "networkidle",
                    timeout=min(self.timeout_ms, 6_000),
                )
            except PlaywrightTimeoutError:
                # Some sites keep requests open indefinitely. Bound the wait and
                # extract whatever content has rendered so far.
                pass
            return await page.content()
        except PlaywrightError as exc:
            raise RuntimeError("Page rendering failed") from exc
        finally:
            await context.close()

    async def close(self) -> None:
        """Release resources held by PlaywrightRenderer."""
        if self._browser is not None:
            await self._browser.close()
            self._browser = None
        if self._playwright is not None:
            await self._playwright.stop()
            self._playwright = None

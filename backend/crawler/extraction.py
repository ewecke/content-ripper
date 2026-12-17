"""Extract factual page fields from fetched HTML."""

from __future__ import annotations

import codecs
import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import trafilatura
from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from backend.crawler.url_validation import URLValidationError, is_same_site, normalize_url
from backend.schemas.page_record import Heading, PageForm, PageImage, PageLinks

# Elements whose contents do not represent visible page copy are omitted from extracted text.
_BLOCK_TEXT_TAGS = {
    "address",
    "article",
    "blockquote",
    "dd",
    "details",
    "div",
    "dl",
    "dt",
    "fieldset",
    "figcaption",
    "figure",
    "footer",
    "form",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "header",
    "li",
    "main",
    "ol",
    "p",
    "pre",
    "section",
    "table",
    "tbody",
    "td",
    "th",
    "thead",
    "tr",
    "ul",
}


@dataclass(frozen=True)
class ExtractedPage:
    title: str | None
    meta_description: str | None
    canonical_url: str | None
    language: str | None
    headings: list[Heading]
    main_text: str
    links: PageLinks
    forms: list[PageForm]
    images: list[PageImage]
    detected_tech: list[str]


def decode_html(body: bytes, content_type: str | None = None) -> str:
    """Decode HTML bytes using the declared charset with safe fallbacks."""
    charset = "utf-8"
    if content_type:
        for parameter in content_type.split(";")[1:]:
            name, separator, value = parameter.partition("=")
            if separator and name.strip().lower() == "charset":
                candidate = value.strip().strip("\"'")
                try:
                    charset = codecs.lookup(candidate).name
                except LookupError:
                    pass
                break
    return body.decode(charset, errors="replace")


def _absolute_http_url(raw_url: str, base_url: str) -> str | None:
    """Resolve a link against its page and retain only HTTP or HTTPS URLs."""
    try:
        absolute = urljoin(base_url, raw_url.strip())
        parts = urlsplit(absolute)
        if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
            return None
        return normalize_url(absolute)
    except (ValueError, UnicodeError, URLValidationError):
        return None


def _visible_text_with_lines(element: Tag) -> str:
    """Extract visible text while preserving paragraph and line boundaries."""
    # Collect text fragments in DOM order and insert separators around block elements.
    parts: list[str] = []

    def collect(node: Tag | NavigableString) -> None:
        """Collect visible text from this DOM node while preserving meaningful line breaks."""
        if isinstance(node, Comment):
            return
        if isinstance(node, NavigableString):
            parts.append(str(node))
            return
        if node.name in {"script", "style", "noscript"}:
            return

        is_block = node.name in _BLOCK_TEXT_TAGS
        if node.name == "br":
            parts.append("\n")
        elif is_block:
            parts.append("\n\n")
        for child in node.children:
            collect(child)
        if is_block:
            parts.append("\n\n")

    collect(element)
    return _normalize_main_text("".join(parts))


def _normalize_main_text(text: str) -> str:
    """Retain paragraph and line boundaries while cleaning layout whitespace."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # Normalize each line independently so paragraphs remain separated in exported text.
    lines: list[str] = []
    for line in text.split("\n"):
        normalized = re.sub(r"[\t\f\v ]+", " ", line).strip()
        if normalized:
            lines.append(normalized)
        elif lines and lines[-1] != "":
            lines.append("")
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines)


def _detect_technologies(soup: BeautifulSoup, headers: dict[str, str]) -> list[str]:
    """Identify technology hints from page markup and response metadata."""
    # Preserve first-seen order while a set handles case-insensitive de-duplication.
    technologies: list[str] = []
    seen: set[str] = set()

    def add(value: str | None) -> None:
        """Add a technology label once while preserving its first-seen order."""
        if value:
            clean = value.strip()
            if clean and clean.casefold() not in seen:
                seen.add(clean.casefold())
                technologies.append(clean)

    generator = soup.find(
        "meta", attrs={"name": lambda value: value and value.casefold() == "generator"}
    )
    if generator:
        add(generator.get("content"))

    for header_name in ("server", "x-powered-by"):
        add(headers.get(header_name) or headers.get(header_name.title()))

    # Script and stylesheet URLs provide lightweight technology fingerprints.
    asset_urls = [item.get("src", "") for item in soup.find_all("script")] + [
        item.get("href", "") for item in soup.find_all("link")
    ]
    asset_text = " ".join(asset_urls).casefold()
    if "wp-content" in asset_text or "wp-includes" in asset_text:
        add("WordPress")
    if "/_next/" in asset_text:
        add("Next.js")
    if "/_nuxt/" in asset_text:
        add("Nuxt")
    if "cdn.shopify.com" in asset_text:
        add("Shopify")
    if "webflow" in asset_text:
        add("Webflow")
    return technologies


def extract_page(html: str, url: str, headers: dict[str, str] | None = None) -> ExtractedPage:
    """Build a structured page record from the fetched HTML response."""
    headers = headers or {}
    soup = BeautifulSoup(html, "html.parser")
    base_tag = soup.find("base", href=True)
    base_url = urljoin(url, base_tag["href"]) if base_tag else url

    title_tag = soup.find("title")
    title = title_tag.get_text(" ", strip=True) if title_tag else None
    description_tag = soup.find(
        "meta", attrs={"name": lambda value: value and value.casefold() == "description"}
    )
    meta_description = description_tag.get("content", "").strip() if description_tag else None
    meta_description = meta_description or None

    canonical_tag = soup.find(
        "link",
        rel=lambda value: value
        and "canonical"
        in [part.casefold() for part in (value if isinstance(value, list) else value.split())],
    )
    canonical_url = (
        _absolute_http_url(canonical_tag.get("href", ""), base_url) if canonical_tag else None
    )
    html_tag = soup.find("html")
    language = html_tag.get("lang", "").strip() or None if html_tag else None

    # Keep headings and observed links, forms, and images in separate typed collections.
    headings = [
        Heading(level=int(tag.name[1]), text=tag.get_text(" ", strip=True))
        for tag in soup.find_all([f"h{level}" for level in range(1, 7)])
        if tag.get_text(" ", strip=True)
    ]

    # Keep same-site and external URLs separate so only internal links enter the crawl queue.
    internal_links: list[str] = []
    # Keep external destinations separate; only same-site URLs can enter the crawl queue.
    external_links: list[str] = []
    seen_internal: set[str] = set()
    seen_external: set[str] = set()
    for anchor in soup.find_all("a", href=True):
        target = _absolute_http_url(anchor["href"], base_url)
        if not target:
            continue
        host = urlsplit(target).hostname or ""
        if is_same_site(target, urlsplit(url).hostname or ""):
            if target not in seen_internal:
                internal_links.append(target)
                seen_internal.add(target)
        elif host and target not in seen_external:
            external_links.append(target)
            seen_external.add(target)

    # Preserve form fields and image alt text as observed metadata without submitting forms.
    # Preserve forms and image metadata as observations; never interact with form controls.
    forms = []
    for form in soup.find_all("form"):
        # Record named fields in DOM order for later page analysis.
        names: list[str] = []
        for field in form.find_all(["input", "select", "textarea", "button"]):
            name = field.get("name") or field.get("id")
            if name and name not in names:
                names.append(name)
        forms.append(
            PageForm(
                action=form.get("action", ""),
                method=form.get("method", "get").lower(),
                fields=names,
            )
        )

    images = [
        PageImage(src=image.get("src", ""), alt=image.get("alt"))
        for image in soup.find_all("img")
        if image.get("src")
    ]

    main_text = trafilatura.extract(
        html,
        url=url,
        include_comments=False,
        include_tables=True,
        output_format="txt",
    )
    semantic_main = soup.find("main") or soup.find(attrs={"role": "main"}) or soup.find("article")
    visible_main_text = _visible_text_with_lines(semantic_main) if semantic_main else ""
    if (
        visible_main_text
        and len(visible_main_text) >= 80
        and (not main_text or len(visible_main_text) >= len(main_text) * 0.3)
    ):
        # Trafilatura can mistake navigation for the whole article. Prefer a
        # substantive semantic main even when it is slightly shorter.
        main_text = visible_main_text
    elif not main_text:
        body = soup.body or soup
        main_text = _visible_text_with_lines(body)

    return ExtractedPage(
        title=title,
        meta_description=meta_description,
        canonical_url=canonical_url,
        language=language,
        headings=headings,
        main_text=_normalize_main_text(main_text or ""),
        links=PageLinks(internal=internal_links, external=external_links, broken=[]),
        forms=forms,
        images=images,
        detected_tech=_detect_technologies(soup, headers),
    )

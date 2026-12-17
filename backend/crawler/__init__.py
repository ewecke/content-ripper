"""Authorized, rate-limited website crawler."""

from backend.crawler.crawler import CrawlResult, WebsiteCrawler
from backend.crawler.url_validation import URLValidationError, ValidatedTarget, validate_url

# Export only the crawler result, public target contract, and safe URL entry point.
__all__ = ["CrawlResult", "URLValidationError", "ValidatedTarget", "WebsiteCrawler", "validate_url"]

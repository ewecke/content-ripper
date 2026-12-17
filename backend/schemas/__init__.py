"""Pydantic models for the pipeline's data contracts."""

from backend.schemas.crawl_request import CrawlRequest
from backend.schemas.page_analysis import PageAnalysis
from backend.schemas.page_record import PageRecord
from backend.schemas.site_synthesis import SiteSynthesis

# Expose only the four data contracts shared across pipeline stages.
__all__ = ["CrawlRequest", "PageAnalysis", "PageRecord", "SiteSynthesis"]

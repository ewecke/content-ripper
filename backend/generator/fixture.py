"""Local contract fixture used by the Stage 6 checkpoint command."""

from __future__ import annotations

from pathlib import Path

from backend.schemas import CrawlRequest, PageAnalysis, PageRecord, SiteSynthesis


def load_fixture_inputs() -> (
    tuple[list[PageRecord], list[PageAnalysis], SiteSynthesis, CrawlRequest]
):
    """Load validated pipeline data without crawling a site or calling a model."""
    fixture_dir = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "schemas"
    # Pair one valid source record and analysis with the matching site-level fixture.
    pages = [PageRecord.model_validate_json((fixture_dir / "page_record.valid.json").read_text())]
    analyses = [
        PageAnalysis.model_validate_json((fixture_dir / "page_analysis.valid.json").read_text())
    ]
    synthesis = SiteSynthesis.model_validate_json(
        (fixture_dir / "site_synthesis.valid.json").read_text()
    )
    request = CrawlRequest(
        url="https://example.com/products",
        max_pages=1,
        authorization_confirmed=True,
    )
    return pages, analyses, synthesis, request

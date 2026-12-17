"""Tests for deterministic site synthesis and its reference checks."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.agents.synthesis_validation import (
    SynthesisValidationError,
    compute_deterministic_issues,
    merge_improvements,
    validate_synthesis_references,
)
from backend.agents.synthesizer import SiteSynthesizer, SynthesisAuthorizationError
from backend.config import Settings
from backend.schemas import CrawlRequest, PageAnalysis, PageRecord, SiteSynthesis
from backend.schemas.site_synthesis import Improvement

ROOT = Path(__file__).parents[1]
VALID_PAGE_RECORD = ROOT / "tests" / "fixtures" / "schemas" / "page_record.valid.json"


def make_page(
    page_id: str = "p_001",
    *,
    path: str = "/products",
    title: str | None = "Products",
    text: str = "Product information for visitors. " * 30,
) -> PageRecord:
    """Build a valid page record with optional overrides."""
    value = json.loads(VALID_PAGE_RECORD.read_text(encoding="utf-8"))
    value.update(
        {
            "page_id": page_id,
            "url": f"https://example.com{path}",
            "title": title,
            "main_text": text,
        }
    )
    return PageRecord.model_validate(value)


def make_analysis(
    page_id: str = "p_001",
    *,
    page_type: str = "listing",
    purpose: str = "Shows available products.",
    components: list[str] | None = None,
    confidence: float = 0.8,
    issues: list[dict] | None = None,
) -> PageAnalysis:
    """Build a validated page analysis for deterministic synthesis tests."""
    return PageAnalysis.model_validate(
        {
            "page_id": page_id,
            "page_type": page_type,
            "purpose": purpose,
            "sections": [],
            "components": components or [],
            "functionality": [],
            "issues": issues or [],
            "confidence": confidence,
        }
    )


def make_request(**updates) -> CrawlRequest:
    """Build a valid authorized request with optional overrides."""
    values = {
        "url": "https://example.com",
        "max_pages": 50,
        "max_depth": 3,
        "render_js": False,
        "output_language": "en-GB",
        "authorization_confirmed": True,
    }
    values.update(updates)
    return CrawlRequest.model_validate(values)


def test_synthesis_is_deterministic_and_reports_zero_llm_calls(tmp_path: Path) -> None:
    """Build site structure and report with no LLM client or token usage."""
    pages = [
        make_page("p_home", path="/", title="Example home"),
        make_page("p_products", path="/products", title="Products"),
        make_page("p_item", path="/products/item", title="Item"),
    ]
    analyses = [
        make_analysis("p_home", page_type="home", purpose="Introduces the product company."),
        make_analysis("p_products", components=["Header", "Product card"]),
        make_analysis("p_item", page_type="detail", components=["header", "Product card"]),
    ]
    run_dir = tmp_path / "deterministic-run"
    run_dir.mkdir()
    (run_dir / "run-report.json").write_text(
        json.dumps({"crawl": {"pages_crawled": 3}, "analysis": {"pages_succeeded": 3}}),
        encoding="utf-8",
    )
    synthesizer = SiteSynthesizer(data_dir=tmp_path)

    result = synthesizer.synthesize(pages, analyses, make_request(), run_id="deterministic-run")

    assert result.status == "completed"
    assert result.synthesis is not None
    assert result.synthesis.site_purpose == "Introduces the product company."
    assert result.synthesis.audience == "Unknown"
    assert result.synthesis.information_architecture[0].path == "/"
    assert result.synthesis.information_architecture[0].children[0].path == "/products"
    assert result.synthesis.information_architecture[0].children[0].children[0].path == (
        "/products/item"
    )
    home_type = next(item for item in result.synthesis.content_types if item.name == "Home page")
    assert home_type.source_pages == ["p_home"]
    repeated_card = next(
        item for item in result.synthesis.reusable_components if item.name == "Product card"
    )
    assert repeated_card.used_in == ["p_products", "p_item"]
    assert result.synthesis.redirects == []
    assert "Which routes, if any, need redirects during migration?" in (
        result.synthesis.open_questions
    )

    saved = json.loads((run_dir / "site-synthesis.json").read_text(encoding="utf-8"))
    report = json.loads((run_dir / "run-report.json").read_text(encoding="utf-8"))
    assert SiteSynthesis.model_validate(saved) == result.synthesis
    assert report["crawl"]["pages_crawled"] == 3
    assert report["analysis"]["pages_succeeded"] == 3
    assert report["synthesis"]["method"] == "deterministic_rules"
    assert report["synthesis"]["llm_calls"] == 0
    assert "usage" not in report["synthesis"]
    assert "model" not in report["synthesis"]


def test_synthesis_does_not_require_an_openai_key(tmp_path: Path) -> None:
    """Configure and run the deterministic stage without model credentials."""
    settings = Settings(None, "gpt-6-luna", 20, tmp_path, ())
    synthesizer = SiteSynthesizer.from_settings(settings=settings)

    result = synthesizer.synthesize(
        [make_page()], [make_analysis()], make_request(), run_id="without-key"
    )

    assert result.status == "completed"
    assert result.synthesis is not None


def test_analysis_issues_are_mapped_and_merged_with_observed_issues(tmp_path: Path) -> None:
    """Preserve evidence-checked issue text and deterministic crawler findings."""
    page = make_page(text="short source")
    analysis = make_analysis(
        issues=[
            {
                "category": "content",
                "severity": "high",
                "description": "The product description is unclear.",
                "evidence": ["Product information for visitors."],
            }
        ]
    )

    result = SiteSynthesizer(data_dir=tmp_path).synthesize(
        [page], [analysis], make_request(), run_id="issues-run"
    )

    assert result.synthesis is not None
    content_issue = next(
        item
        for item in result.synthesis.improvements
        if item.issue == "The product description is unclear."
    )
    assert content_issue.priority == "high"
    assert content_issue.pages == [page.page_id]
    assert (
        content_issue.suggestion
        == "Review the affected content with the site owner before changing it."
    )
    assert any("thin extracted text" in item.issue for item in result.deterministic_issues)
    assert all(set(item.pages).issubset({page.page_id}) for item in result.synthesis.improvements)


def test_low_confidence_analysis_becomes_an_open_question(tmp_path: Path) -> None:
    """Keep the existing explicit follow-up for inconclusive page analyses."""
    result = SiteSynthesizer(data_dir=tmp_path).synthesize(
        [make_page()],
        [make_analysis(confidence=0.3)],
        make_request(),
        run_id="low-confidence",
    )

    assert result.synthesis is not None
    assert any(
        question.startswith("What is the intended purpose of page p_001?")
        for question in result.synthesis.open_questions
    )


def test_synthesis_rejects_unauthorized_requests(tmp_path: Path) -> None:
    """Require authorization before deterministic synthesis too."""
    request = CrawlRequest.model_construct(url="https://example.com", authorization_confirmed=False)
    synthesizer = SiteSynthesizer(data_dir=tmp_path)

    with pytest.raises(SynthesisAuthorizationError):
        synthesizer.synthesize([make_page()], [make_analysis()], request, run_id="unauthorized")


def test_deterministic_issue_checks_cover_observable_issue_types() -> None:
    """Detect broken links, missing metadata, duplicate content, and thin pages."""
    data = json.loads(VALID_PAGE_RECORD.read_text(encoding="utf-8"))
    data.update(
        {
            "page_id": "p_first",
            "url": "https://example.com/first",
            "title": "Shared title",
            "main_text": "Short duplicated source text.",
            "headings": [{"level": 1, "text": "First"}, {"level": 1, "text": "Another H1"}],
            "links": {"internal": [], "external": [], "broken": ["https://example.com/missing"]},
            "images": [{"src": "/hero.jpg", "alt": "  "}],
        }
    )
    second = dict(data)
    second.update(
        {
            "page_id": "p_second",
            "url": "https://example.com/second",
            "headings": [],
            "links": {"internal": [], "external": [], "broken": []},
            "images": [],
        }
    )
    missing_title = dict(data)
    missing_title.update(
        {
            "page_id": "p_missing_title",
            "url": "https://example.com/untitled",
            "title": None,
            "main_text": "Different short text.",
            "headings": [],
            "links": {"internal": [], "external": [], "broken": []},
            "images": [],
        }
    )
    issues = compute_deterministic_issues(
        [
            PageRecord.model_validate(data),
            PageRecord.model_validate(second),
            PageRecord.model_validate(missing_title),
        ]
    )
    descriptions = [issue.issue for issue in issues]

    assert any(issue.startswith("Broken internal link:") for issue in descriptions)
    assert "Image is missing alternative text." in descriptions
    assert "Page is missing a title." in descriptions
    assert "Multiple pages share the same title." in descriptions
    assert "Page contains multiple H1 headings." in descriptions
    assert any("thin extracted text" in issue for issue in descriptions)
    duplicate_content = next(issue for issue in issues if "identical extracted" in issue.issue)
    assert duplicate_content.pages == ["p_first", "p_second"]


def test_reference_validator_rejects_unknown_ids_and_redirect_chains() -> None:
    """Keep generator-side reference and redirect validation strict."""
    value = {
        "site_purpose": "Example site.",
        "audience": "Unknown",
        "information_architecture": [],
        "content_types": [{"name": "Listing page", "fields": [], "source_pages": ["p_unknown"]}],
        "reusable_components": [],
        "improvements": [],
        "redirects": [
            {"from": "/old", "to": "/current", "reason": "Observed route."},
            {"from": "/current", "to": "/final", "reason": "Observed route."},
            {"from": "/other", "to": "/final", "reason": "Observed route."},
        ],
        "open_questions": [],
    }

    with pytest.raises(SynthesisValidationError) as error:
        validate_synthesis_references(SiteSynthesis.model_validate(value), {"p_001"})

    assert "content_types.source_pages contains an unknown page_id" in error.value.errors
    assert "redirect targets must be unique" in error.value.errors
    assert "redirects must not contain loops or chains" in error.value.errors


def test_improvement_merge_deduplicates_and_sorts_by_priority() -> None:
    """Merge duplicate page-analysis and crawler issues consistently."""
    first = Improvement(
        priority="medium",
        issue="Review the page.",
        pages=["p_001"],
        suggestion="Review source content.",
        effort="low",
    )
    duplicate = first.model_copy(
        update={"priority": "high", "pages": ["p_002"], "effort": "medium"}
    )

    merged = merge_improvements([first], [duplicate])

    assert len(merged) == 1
    assert merged[0].priority == "high"
    assert merged[0].effort == "medium"
    assert merged[0].pages == ["p_001", "p_002"]

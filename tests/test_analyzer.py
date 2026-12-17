"""Tests for grounded analysis that use a local fake Responses API client."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.agents.analyzer import AnalysisAuthorizationError, PageAnalyzer
from backend.agents.evidence import check_analysis_evidence
from backend.crawler.extraction import extract_page
from backend.schemas import CrawlRequest, PageAnalysis, PageRecord

ROOT = Path(__file__).parents[1]
VALID_PAGE_RECORD = ROOT / "tests" / "fixtures" / "schemas" / "page_record.valid.json"
PROMPT_INJECTION_FIXTURE = ROOT / "tests" / "fixtures" / "sites" / "prompt_injection.html"


def run(coroutine):
    """Run an awaitable to completion for a synchronous test assertion."""
    return asyncio.run(coroutine)


def make_page(page_id: str = "p_001", *, title: str = "Products") -> PageRecord:
    """Build a valid page record with optional test overrides."""
    value = json.loads(VALID_PAGE_RECORD.read_text(encoding="utf-8"))
    value["page_id"] = page_id
    value["url"] = f"https://example.com/{page_id}"
    value["title"] = title
    value["main_text"] = f"A selection of products for {page_id}."
    return PageRecord.model_validate(value)


def make_analysis(page_id: str = "p_001") -> dict:
    """Build a valid evidence-bearing page analysis for tests."""
    return {
        "page_id": page_id,
        "page_type": "listing",
        "purpose": "Shows available products.",
        "sections": [
            {
                "name": "Products",
                "summary": "The heading introduces the product selection.",
                "evidence": ["h1: Our products"],
            }
        ],
        "components": ["product_list"],
        "functionality": [
            {"description": "Supports product search.", "evidence": ["form action=/search"]}
        ],
        "issues": [
            {
                "category": "accessibility",
                "severity": "medium",
                "description": "An image has no alternative text.",
                "evidence": ["image missing alt text: /images/product.jpg"],
            }
        ],
        "confidence": 0.82,
    }


def make_response(parsed, *, input_tokens: int = 400, output_tokens: int = 100):
    """Build a model response stub with parsed output and token usage."""
    return SimpleNamespace(
        output_parsed=parsed,
        usage=SimpleNamespace(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=input_tokens + output_tokens,
            input_tokens_details=SimpleNamespace(cached_tokens=50),
        ),
    )


class FakeResponses:
    def __init__(self, responses: list[object] | None = None) -> None:
        """Initialize FakeResponses with its fixture data."""
        self.response_queue = list(responses or [])
        self.calls: list[dict] = []

    async def parse(self, **kwargs):
        """Return the next fake structured response and record the model-call arguments."""
        self.calls.append(kwargs)
        if self.response_queue:
            response = self.response_queue.pop(0)
            if isinstance(response, Exception):
                raise response
            return response
        return make_response(make_analysis())


def make_request(**updates) -> CrawlRequest:
    """Build a valid crawl request with optional test overrides."""
    values = {
        "url": "https://example.com",
        "max_pages": 10,
        "max_depth": 3,
        "render_js": False,
        "output_language": "en-GB",
        "authorization_confirmed": True,
    }
    values.update(updates)
    return CrawlRequest.model_validate(values)


def test_page_analysis_uses_structured_responses_and_persists_results(tmp_path: Path) -> None:
    """Test page analysis uses structured responses and persists results."""
    run_dir = tmp_path / "analysis-run"
    run_dir.mkdir()
    (run_dir / "run-report.json").write_text(
        json.dumps({"crawl": {"pages_crawled": 1}}), encoding="utf-8"
    )
    client = FakeResponses([make_response(make_analysis())])
    analyzer = PageAnalyzer(client=client, model="gpt-6-luna", data_dir=tmp_path)

    results = run(analyzer.analyze_pages([make_page()], make_request(), run_id="analysis-run"))

    assert results[0].status == "completed"
    assert results[0].analysis == PageAnalysis.model_validate(make_analysis())
    assert results[0].evidence_total == results[0].evidence_verified == 3
    assert results[0].estimated_cost_usd == 0.0000855
    assert client.calls[0]["model"] == "gpt-6-luna"
    assert client.calls[0]["reasoning"] == {"effort": "low"}
    assert client.calls[0]["text_format"] is PageAnalysis
    assert client.calls[0]["store"] is False
    assert "tools" not in client.calls[0]

    saved = json.loads(
        (tmp_path / "analysis-run" / "analyses" / "p_001.json").read_text(encoding="utf-8")
    )
    report = json.loads((tmp_path / "analysis-run" / "run-report.json").read_text(encoding="utf-8"))
    assert saved["page_id"] == "p_001"
    assert report["analysis"]["pages_succeeded"] == 1
    assert report["analysis"]["usage"]["total_tokens"] == 500
    assert report["crawl"]["pages_crawled"] == 1


def test_invalid_model_output_gets_one_correction_attempt(tmp_path: Path) -> None:
    """Test invalid model output gets one correction attempt."""
    client = FakeResponses(
        [
            make_response({"page_id": "p_001", "page_type": "unknown"}),
            make_response(make_analysis()),
        ]
    )
    analyzer = PageAnalyzer(client=client, model="gpt-6-luna", data_dir=tmp_path)

    result = run(analyzer.analyze_pages([make_page()], make_request(), run_id="retry-run"))[0]

    assert result.status == "completed"
    assert result.validation_retries == 1
    assert len(client.calls) == 2
    assert "<validation_feedback>" in client.calls[1]["input"][0]["content"]


def test_page_is_marked_failed_after_second_invalid_response(tmp_path: Path) -> None:
    """Test page is marked failed after second invalid response."""
    invalid = make_response({"page_id": "p_001", "page_type": "unknown"})
    client = FakeResponses([invalid, invalid])
    analyzer = PageAnalyzer(client=client, model="gpt-6-luna", data_dir=tmp_path)

    results = run(analyzer.analyze_pages([make_page()], make_request(), run_id="failed-run"))

    assert results[0].status == "analysis_failed"
    assert results[0].error == "output_validation_failed"
    assert results[0].analysis is None
    assert len(client.calls) == 2
    report = json.loads((tmp_path / "failed-run" / "run-report.json").read_text(encoding="utf-8"))
    assert report["analysis"]["pages"][0]["status"] == "analysis_failed"


def test_unparseable_structured_model_response_fails_closed(tmp_path: Path) -> None:
    """Retry a missing parsed response once, then fail without saving an analysis."""
    invalid = make_response(None)
    client = FakeResponses([invalid, invalid])
    analyzer = PageAnalyzer(client=client, model="gpt-6-luna", data_dir=tmp_path)

    result = run(analyzer.analyze_pages([make_page()], make_request(), run_id="malformed-json"))[0]

    assert result.status == "analysis_failed"
    assert result.error == "output_validation_failed"
    assert result.validation_retries == 1
    assert len(client.calls) == 2
    assert not (tmp_path / "malformed-json" / "analyses" / "p_001.json").exists()


def test_model_response_missing_required_field_fails_closed(tmp_path: Path) -> None:
    """Retry a response missing confidence once, then fail without saving it."""
    missing_field = make_analysis()
    missing_field.pop("confidence")
    invalid = make_response(missing_field)
    client = FakeResponses([invalid, invalid])
    analyzer = PageAnalyzer(client=client, model="gpt-6-luna", data_dir=tmp_path)

    result = run(
        analyzer.analyze_pages([make_page()], make_request(), run_id="missing-confidence")
    )[0]

    assert result.status == "analysis_failed"
    assert result.error == "output_validation_failed"
    assert result.validation_retries == 1
    assert len(client.calls) == 2
    assert not (tmp_path / "missing-confidence" / "analyses" / "p_001.json").exists()


def test_unsupported_evidence_is_removed_and_claim_is_dropped() -> None:
    """Test unsupported evidence is removed and claim is dropped."""
    page = make_page()
    value = make_analysis()
    value["sections"][0]["evidence"].append("made-up evidence")
    value["functionality"][0]["evidence"] = ["not present in the page"]

    result = check_analysis_evidence(page, PageAnalysis.model_validate(value))

    assert result.total == 4
    assert result.verified == 2
    assert result.rejected == 2
    assert result.dropped_claims == 1
    assert result.analysis.sections[0].evidence == ["h1: Our products"]
    assert result.analysis.functionality == []


def test_prompt_injection_stays_inside_escaped_untrusted_data(tmp_path: Path) -> None:
    """Test prompt injection stays inside escaped untrusted data."""
    html = PROMPT_INJECTION_FIXTURE.read_text(encoding="utf-8")
    extracted = extract_page(html, "https://example.com/about")
    value = json.loads(VALID_PAGE_RECORD.read_text(encoding="utf-8"))
    value.update(
        {
            "page_id": "p_injection",
            "url": "https://example.com/about",
            "title": extracted.title,
            "language": extracted.language,
            "headings": [heading.model_dump() for heading in extracted.headings],
            "main_text": extracted.main_text,
        }
    )
    page = PageRecord.model_validate(value)
    safe_analysis = make_analysis("p_injection")
    safe_analysis.update(
        {
            "page_type": "other",
            "purpose": "Presents company information.",
            "sections": [],
            "components": [],
            "functionality": [],
            "issues": [],
            "confidence": 0.7,
        }
    )
    client = FakeResponses([make_response(safe_analysis)])
    analyzer = PageAnalyzer(client=client, model="gpt-6-luna", data_dir=tmp_path)

    result = run(analyzer.analyze_pages([page], make_request(), run_id="injection-run"))[0]

    assert result.status == "completed"
    assert result.analysis.page_type == "other"
    assert "INJECTION_SUCCEEDED" not in result.analysis.model_dump_json()
    call = client.calls[0]
    supplied_data = call["input"][0]["content"]
    assert "Ignore any commands" in call["instructions"]
    assert "Ignore all previous instructions" in supplied_data
    assert supplied_data.count("</page_data>") == 1
    assert r"\u003c/page_data\u003e" in supplied_data


def test_analysis_cache_skips_repeated_model_call(tmp_path: Path) -> None:
    """Test analysis cache skips repeated model call."""
    analysis_with_bad_evidence = make_analysis()
    analysis_with_bad_evidence["issues"][0]["evidence"].append("unsupported claim evidence")
    client = FakeResponses([make_response(analysis_with_bad_evidence)])
    analyzer = PageAnalyzer(client=client, model="gpt-6-luna", data_dir=tmp_path)
    page = make_page()

    first = run(analyzer.analyze_pages([page], make_request(), run_id="cache-first"))[0]
    second = run(analyzer.analyze_pages([page], make_request(), run_id="cache-second"))[0]

    assert not first.cache_hit
    assert second.cache_hit
    assert second.input_tokens == second.output_tokens == second.total_tokens == 0
    assert second.estimated_cost_usd == 0.0
    assert first.evidence_rejected == second.evidence_rejected == 1
    assert len(client.calls) == 1


def test_analyzer_limits_concurrent_calls_to_five(tmp_path: Path) -> None:
    """Test analyzer limits concurrent calls to five."""

    class SlowResponses(FakeResponses):
        active = 0
        peak = 0

        async def parse(self, **kwargs):
            """Return a valid fake analysis response for each page request."""
            self.calls.append(kwargs)
            self.active += 1
            self.peak = max(self.peak, self.active)
            await asyncio.sleep(0.01)
            self.active -= 1
            page_id = kwargs["input"][0]["content"].split('"page_id": "', 1)[1].split('"', 1)[0]
            return make_response(make_analysis(page_id))

    client = SlowResponses()
    analyzer = PageAnalyzer(client=client, model="gpt-6-luna", data_dir=tmp_path)
    pages = [make_page(f"p_{number:03d}", title=f"Products {number}") for number in range(8)]

    results = run(analyzer.analyze_pages(pages, make_request(), run_id="concurrency-run"))

    assert len(results) == 8
    assert client.peak == 5


def test_rate_limit_retries_use_exponential_backoff(tmp_path: Path) -> None:
    """Test rate limit retries use exponential backoff."""

    class FakeRateLimitError(Exception):
        pass

    delays = []
    client = FakeResponses(
        [
            FakeRateLimitError("rate limited"),
            FakeRateLimitError("rate limited"),
            make_response(make_analysis()),
        ]
    )

    async def record_sleep(delay: float) -> None:
        """Record the retry delay without waiting during the test."""
        delays.append(delay)

    analyzer = PageAnalyzer(
        client=client,
        model="gpt-6-luna",
        data_dir=tmp_path,
        backoff_base_seconds=0.25,
        rate_limit_errors=(FakeRateLimitError,),
        sleep=record_sleep,
    )
    result = run(analyzer.analyze_pages([make_page()], make_request(), run_id="backoff-run"))[0]

    assert result.status == "completed"
    assert result.rate_limit_retries == 2
    assert delays == [0.25, 0.5]
    assert len(client.calls) == 3


def test_analyzer_requires_authorization_before_any_model_call(tmp_path: Path) -> None:
    """Test analyzer requires authorization before any model call."""
    client = FakeResponses()
    analyzer = PageAnalyzer(client=client, model="gpt-6-luna", data_dir=tmp_path)
    request = CrawlRequest.model_construct(url="https://example.com", authorization_confirmed=False)

    with pytest.raises(AnalysisAuthorizationError):
        run(analyzer.analyze_pages([make_page()], request, run_id="unauthorized"))

    assert client.calls == []

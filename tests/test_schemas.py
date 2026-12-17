"""Contract tests for the four Stage 2 schemas."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.schemas import CrawlRequest, PageAnalysis, PageRecord, SiteSynthesis

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "schemas"
SCHEMA_MODELS = {
    "crawl_request": CrawlRequest,
    "page_record": PageRecord,
    "page_analysis": PageAnalysis,
    "site_synthesis": SiteSynthesis,
}


def load_sample(schema_name: str, validity: str) -> dict[str, object]:
    """Load a valid or invalid JSON fixture for the selected schema."""
    path = FIXTURE_DIR / f"{schema_name}.{validity}.json"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("schema_name,model", SCHEMA_MODELS.items())
def test_valid_sample_passes(schema_name: str, model: type) -> None:
    """Test valid sample passes."""
    parsed = model.model_validate(load_sample(schema_name, "valid"))
    assert isinstance(parsed, model)


@pytest.mark.parametrize("schema_name,model", SCHEMA_MODELS.items())
def test_invalid_sample_fails(schema_name: str, model: type) -> None:
    """Test invalid sample fails."""
    with pytest.raises(ValidationError):
        model.model_validate(load_sample(schema_name, "invalid"))


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost",
        "http://service.localhost",
        "http://127.0.0.1",
        "http://169.254.169.254",
        "http://10.0.0.8",
        "file:///etc/passwd",
        "https://user:password@example.com",
        "https://example.com:8443",
    ],
)
def test_crawl_request_rejects_disallowed_url_forms(url: str) -> None:
    """Test crawl request rejects disallowed url forms."""
    sample = load_sample("crawl_request", "valid")
    sample["url"] = url
    with pytest.raises(ValidationError):
        CrawlRequest.model_validate(sample)


@pytest.mark.parametrize(
    "language", ["en", "pt-BR", "zh-Hant-TW", "en-US-u-ca-gregory", "x-private"]
)
def test_crawl_request_accepts_bcp47_language_tags(language: str) -> None:
    """Test crawl request accepts bcp47 language tags."""
    sample = load_sample("crawl_request", "valid")
    sample["output_language"] = language
    assert CrawlRequest.model_validate(sample).output_language == language


@pytest.mark.parametrize("language", ["", "en--US", "not_a_tag", "en-u", "en-x"])
def test_crawl_request_rejects_malformed_language_tags(language: str) -> None:
    """Test crawl request rejects malformed language tags."""
    sample = load_sample("crawl_request", "valid")
    sample["output_language"] = language
    with pytest.raises(ValidationError):
        CrawlRequest.model_validate(sample)


def test_site_synthesis_serializes_redirect_key_as_from() -> None:
    """Test site synthesis serializes redirect key as from."""
    synthesis = SiteSynthesis.model_validate(load_sample("site_synthesis", "valid"))
    assert synthesis.model_dump(by_alias=True)["redirects"][0]["from"] == "/old-product"

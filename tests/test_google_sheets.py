"""Mocked contract tests for Google Sheets pack export."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest

from backend.api.google_sheets import (
    GoogleSheetsExportError,
    _split_source_text,
    create_spreadsheet,
)

ROOT = Path(__file__).resolve().parents[1]
CREATE_RESPONSE = json.loads(
    (ROOT / "tests/fixtures/google_sheets/spreadsheet-create-response.json").read_text(
        encoding="utf-8"
    )
)
MOCK_SPREADSHEET_URL = "https://docs.google.com/spreadsheets/d/mock-spreadsheet-id/edit"


def sample_payload() -> dict:
    """Build a representative Google Sheets export payload for tests."""
    return {
        "site_name": "Synthetic Sample",
        "source_url": "https://example.test/",
        "generated_at": "2026-12-17T12:00:00Z",
        "pages": [
            {
                "page_id": "p_001",
                "title": "Home",
                "url": "https://example.test/",
                "path": "/",
                "status": 200,
                "depth": 0,
                "page_type": "home",
                "purpose": "Introduces the synthetic site.",
                "confidence": 0.9,
                "sections": [{"name": "Welcome", "summary": "Synthetic paragraph."}],
                "functionality": ["A synthetic navigation link."],
            }
        ],
        "improvements": [],
        "content_types": [],
        "components": [],
        "redirects": [],
    }


def run(coroutine):
    """Run an awaitable to completion for a synchronous test assertion."""
    return asyncio.run(coroutine)


def test_google_export_writes_structured_tabs_and_chunked_source_text() -> None:
    """Test google export writes structured tabs and chunked source text."""
    calls: list[httpx.Request] = []
    source_text = "Welcome to the synthetic site.\n\nSecond paragraph."
    loaded_page_ids: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Return a controlled HTTP response for the mocked API request."""
        calls.append(request)
        if request.method == "POST" and request.url.path.endswith("/spreadsheets"):
            return httpx.Response(200, json=CREATE_RESPONSE)
        if request.method == "POST" and request.url.path.endswith(":batchUpdate"):
            return httpx.Response(200, json={"replies": []})
        if request.method == "POST" and request.url.path.endswith("/values:batchUpdate"):
            return httpx.Response(200, json={"totalUpdatedRows": 1})
        return httpx.Response(404)

    async def load_page_text(page_id: str) -> str:
        """Return fixture text for the requested page during export."""
        loaded_page_ids.append(page_id)
        return source_text

    result = run(
        create_spreadsheet(
            sample_payload(),
            "mock-access-token",
            page_text_loader=load_page_text,
            transport=httpx.MockTransport(handler),
        )
    )

    assert result == MOCK_SPREADSHEET_URL
    assert loaded_page_ids == ["p_001"]
    assert len(calls) == 4
    assert all(call.headers["authorization"] == "Bearer mock-access-token" for call in calls)
    value_writes = [
        json.loads(call.content) for call in calls if call.url.path.endswith("/values:batchUpdate")
    ]
    assert all(write["valueInputOption"] == "RAW" for write in value_writes)
    source_text_write = next(
        item
        for write in value_writes
        for item in write["data"]
        if item["range"] == "'Source Text'!A2"
    )
    assert source_text_write["values"] == [["Home", "https://example.test/", 1, source_text]]


def test_google_export_deletes_partial_spreadsheet_after_api_failure() -> None:
    """Test google export deletes partial spreadsheet after api failure."""
    methods: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        """Return a controlled HTTP response for the mocked API request."""
        methods.append(request.method)
        if request.method == "POST" and request.url.path.endswith("/spreadsheets"):
            return httpx.Response(200, json=CREATE_RESPONSE)
        if request.method == "DELETE":
            return httpx.Response(204)
        if request.url.path.endswith(":batchUpdate"):
            return httpx.Response(400, json={"error": "synthetic write failure"})
        return httpx.Response(404)

    async def load_page_text(_page_id: str) -> str:
        """Return fixture text for the requested page during export."""
        return "Synthetic source text."

    with pytest.raises(GoogleSheetsExportError) as error:
        run(
            create_spreadsheet(
                sample_payload(),
                "mock-access-token",
                page_text_loader=load_page_text,
                transport=httpx.MockTransport(handler),
            )
        )

    assert error.value.cleanup_failed is False
    assert methods == ["POST", "POST", "DELETE"]


def test_google_export_reports_when_partial_spreadsheet_cannot_be_deleted() -> None:
    """Test google export reports when partial spreadsheet cannot be deleted."""

    def handler(request: httpx.Request) -> httpx.Response:
        """Return a controlled HTTP response for the mocked API request."""
        if request.method == "POST" and request.url.path.endswith("/spreadsheets"):
            return httpx.Response(200, json=CREATE_RESPONSE)
        if request.method == "DELETE":
            return httpx.Response(500, json={"error": "synthetic cleanup failure"})
        if request.url.path.endswith(":batchUpdate"):
            return httpx.Response(400, json={"error": "synthetic write failure"})
        return httpx.Response(404)

    async def load_page_text(_page_id: str) -> str:
        """Return fixture text for the requested page during export."""
        return "Synthetic source text."

    with pytest.raises(GoogleSheetsExportError) as error:
        run(
            create_spreadsheet(
                sample_payload(),
                "mock-access-token",
                page_text_loader=load_page_text,
                transport=httpx.MockTransport(handler),
            )
        )

    assert error.value.cleanup_failed is True


def test_source_text_chunks_preserve_all_characters_and_stay_below_sheet_limit() -> None:
    """Test source text chunks preserve all characters and stay below sheet limit."""
    source_text = "First paragraph.\n\n" + ("x" * 40_010) + "\n\nLast paragraph."
    chunks = list(_split_source_text(source_text))

    assert len(chunks) > 1
    assert all(len(chunk) <= 40_000 for chunk in chunks)
    assert "".join(chunks) == source_text

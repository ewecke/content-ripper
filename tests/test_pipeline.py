"""Pipeline orchestration tests without an HTTP request or live model call."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.api import pipeline as pipeline_module
from backend.api.pipeline import PipelineRunner, RunFailure
from backend.config import Settings
from backend.crawler.crawler import CrawlResult
from backend.generator.fixture import load_fixture_inputs


def test_pipeline_runs_each_stage_and_forwards_progress(monkeypatch, tmp_path: Path) -> None:
    """Test pipeline runs each stage and forwards progress."""
    pages, analyses, synthesis, request = load_fixture_inputs()
    events: list[dict] = []

    class FixtureCrawler:
        def __init__(self, **_kwargs) -> None:
            """Initialize FixtureCrawler with its fixture data."""
            pass

        async def crawl(self, _request, *, run_id, progress_callback):
            """Return fixture pages and emit crawl progress to the pipeline runner."""
            progress_callback(1, 2)
            return CrawlResult(run_id=run_id, pages=pages, warnings=["Fixture crawl note."])

    class FixtureAnalyzer:
        async def __aenter__(self):
            """Return FixtureAnalyzer for use as an async context manager."""
            return self

        async def __aexit__(self, *_args) -> None:
            """Finish the FixtureAnalyzer async context without external side effects."""
            return None

        async def analyze_pages(self, _pages, _request, *, run_id, progress_callback):
            """Return fixture analyses and report their completion to the pipeline runner."""
            result = SimpleNamespace(status="completed", analysis=analyses[0])
            progress_callback(result, 1, 1)
            return [result]

    class FixtureSynthesizer:
        async def __aenter__(self):
            """Return FixtureSynthesizer for use as an async context manager."""
            return self

        async def __aexit__(self, *_args) -> None:
            """Finish the FixtureSynthesizer async context without external side effects."""
            return None

        async def synthesize(self, _pages, _analyses, _request, *, run_id):
            """Return the fixture site synthesis used by the pipeline test."""
            return SimpleNamespace(status="completed", synthesis=synthesis)

    class FixtureGenerator:
        def generate(self, _pages, _analyses, _synthesis, _request, *, run_id, warnings):
            """Record pack generation and return the configured fixture outcome."""
            assert run_id == "pipeline-test"
            assert warnings == ["Fixture crawl note."]
            return SimpleNamespace(files=["README.md", "content-map.html"])

    monkeypatch.setattr(pipeline_module, "WebsiteCrawler", FixtureCrawler)
    monkeypatch.setattr(
        pipeline_module,
        "PageAnalyzer",
        SimpleNamespace(from_settings=lambda **_kwargs: FixtureAnalyzer()),
    )
    monkeypatch.setattr(
        pipeline_module,
        "SiteSynthesizer",
        SimpleNamespace(from_settings=lambda **_kwargs: FixtureSynthesizer()),
    )
    monkeypatch.setattr(
        pipeline_module,
        "RebuildPackGenerator",
        SimpleNamespace(from_settings=lambda **_kwargs: FixtureGenerator()),
    )
    settings = Settings(None, "gpt-6-luna", 20, tmp_path, ())

    outcome = asyncio.run(
        PipelineRunner(settings).run(
            request,
            run_id="pipeline-test",
            progress=lambda **event: events.append(event),
        )
    )

    assert outcome.pages_crawled == 1
    assert outcome.pages_analyzed == 1
    assert [event["stage"] for event in events] == [
        "crawl",
        "crawl",
        "analyze",
        "analyze",
        "synthesize",
        "build",
    ]
    assert outcome.warnings == ["Fixture crawl note."]
    assert outcome.files == ["README.md", "content-map.html"]


def test_pipeline_classifies_empty_failed_crawl_as_unreachable(monkeypatch, tmp_path: Path) -> None:
    """Test pipeline classifies empty failed crawl as unreachable."""
    _pages, _analyses, _synthesis, request = load_fixture_inputs()

    class EmptyCrawler:
        def __init__(self, **_kwargs) -> None:
            """Initialize EmptyCrawler with its fixture data."""
            pass

        async def crawl(self, _request, *, run_id, progress_callback):
            """Return an empty crawl result to exercise unreachable-site handling."""
            return CrawlResult(
                run_id=run_id,
                warnings=["A page fetch failed or was blocked by URL safety checks."],
            )

    monkeypatch.setattr(pipeline_module, "WebsiteCrawler", EmptyCrawler)
    settings = Settings(None, "gpt-6-luna", 20, tmp_path, ())

    with pytest.raises(RunFailure) as error:
        asyncio.run(
            PipelineRunner(settings).run(
                request,
                run_id="empty-crawl",
                progress=lambda **_event: None,
            )
        )
    assert error.value.code == "unreachable"

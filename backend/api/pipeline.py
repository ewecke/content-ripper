"""Connect the crawl, analysis, synthesis, and generation stages for API runs."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from backend.agents.analyzer import AnalysisConfigurationError, PageAnalyzer
from backend.agents.synthesizer import SiteSynthesizer
from backend.config import Settings
from backend.crawler.crawler import CrawlerError, RobotsDeniedError, WebsiteCrawler
from backend.generator import RebuildPackGenerator
from backend.schemas import CrawlRequest
from backend.schemas.site_synthesis import Improvement

ProgressCallback = Callable[..., None]


class RunFailure(RuntimeError):
    """A user-safe, categorized failure while executing a run."""

    def __init__(self, code: str, message: str) -> None:
        """Initialize RunFailure with its dependencies and runtime state."""
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class PipelineOutcome:
    pages_crawled: int
    pages_analyzed: int
    warnings: list[str]
    improvements: list[Improvement]
    files: list[str]


class PipelineRunner:
    """Run all four pipeline stages without returning website data to the browser."""

    def __init__(self, settings: Settings) -> None:
        """Initialize PipelineRunner with its dependencies and runtime state."""
        self.settings = settings

    async def run(
        self,
        request: CrawlRequest,
        *,
        run_id: str,
        progress: ProgressCallback,
    ) -> PipelineOutcome:
        """Execute the crawl, analysis, synthesis, and generation pipeline in sequence."""
        progress(stage="crawl", pages_done=0, pages_total=request.max_pages)
        crawler = WebsiteCrawler(
            data_dir=self.settings.data_dir,
            blocked_domains=self.settings.blocked_domains,
        )
        try:
            crawl_result = await crawler.crawl(
                request,
                run_id=run_id,
                progress_callback=lambda done, total: progress(
                    stage="crawl", pages_done=done, pages_total=total
                ),
            )
        except RobotsDeniedError as exc:
            raise RunFailure(
                "blocked_by_robots",
                "The site's robots.txt does not allow this crawl.",
            ) from exc
        except CrawlerError as exc:
            raise RunFailure("unreachable", "The site could not be reached safely.") from exc

        pages = crawl_result.pages
        warnings = list(crawl_result.warnings)
        if not pages:
            code = (
                "unreachable"
                if any("page fetch failed" in warning for warning in warnings)
                else "no_pages_found"
            )
            message = (
                "The site could not be reached. Check the URL and try again."
                if code == "unreachable"
                else "The crawl finished without finding any readable pages."
            )
            raise RunFailure(code, message)

        progress(stage="analyze", pages_done=0, pages_total=len(pages), warnings=warnings)
        try:
            async with PageAnalyzer.from_settings(settings=self.settings) as analyzer:
                analysis_results = await analyzer.analyze_pages(
                    pages,
                    request,
                    run_id=run_id,
                    progress_callback=lambda _result, done, total: progress(
                        stage="analyze", pages_done=done, pages_total=total
                    ),
                )
        except Exception as exc:
            if isinstance(exc, AnalysisConfigurationError):
                raise RunFailure(
                    "configuration_error",
                    "The language model is not configured on this server.",
                ) from exc
            raise RunFailure("analysis_failed", "Page analysis could not be completed.") from exc

        analyses = [
            result.analysis
            for result in analysis_results
            if result.status == "completed" and result.analysis is not None
        ]
        failed_analyses = len(analysis_results) - len(analyses)
        if failed_analyses:
            warnings.append(f"Analysis failed for {failed_analyses} of {len(pages)} pages.")
        if not analyses:
            raise RunFailure("analysis_failed", "No page analyses passed validation.")

        progress(
            stage="synthesize",
            pages_done=len(analyses),
            pages_total=len(analyses),
            warnings=warnings,
        )
        try:
            async with SiteSynthesizer.from_settings(settings=self.settings) as synthesizer:
                synthesis_result = await synthesizer.synthesize(
                    pages,
                    analyses,
                    request,
                    run_id=run_id,
                )
        except Exception as exc:
            if isinstance(exc, AnalysisConfigurationError):
                raise RunFailure(
                    "configuration_error",
                    "The language model is not configured on this server.",
                ) from exc
            raise RunFailure("synthesis_failed", "Site synthesis could not be completed.") from exc

        if synthesis_result.synthesis is None or synthesis_result.status != "completed":
            raise RunFailure("synthesis_failed", "Site synthesis did not pass validation.")

        progress(stage="build", pages_done=0, pages_total=len(pages), warnings=warnings)
        try:
            generated = RebuildPackGenerator.from_settings(settings=self.settings).generate(
                pages,
                analyses,
                synthesis_result.synthesis,
                request,
                run_id=run_id,
                warnings=warnings,
            )
        except Exception as exc:
            raise RunFailure(
                "generation_failed", "The Rebuild Pack could not be generated."
            ) from exc

        return PipelineOutcome(
            pages_crawled=len(pages),
            pages_analyzed=len(analyses),
            warnings=warnings,
            improvements=synthesis_result.synthesis.improvements,
            files=generated.files,
        )

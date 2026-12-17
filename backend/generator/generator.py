"""Build an individually browsable Rebuild Pack from validated pipeline data."""

from __future__ import annotations

import csv
import io
import json
import re
import tempfile
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

from backend.agents.synthesis_validation import validate_synthesis_references
from backend.config import Settings, get_settings
from backend.generator.validators import PackValidationError, validate_rendered_pack
from backend.schemas import CrawlRequest, PageAnalysis, PageRecord, SiteSynthesis

_RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_PAGE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
# Query keys whose values must be removed before URLs are written to generated files.
_SENSITIVE_QUERY_KEYS = {
    "access_token",
    "api_key",
    "auth",
    "authorization",
    "code",
    "email",
    "key",
    "password",
    "secret",
    "session",
    "sessionid",
    "signature",
    "token",
}
Clock = Callable[[], datetime]


class PackGenerationError(RuntimeError):
    """Raised when the source data cannot produce a safe, complete pack."""


@dataclass(frozen=True)
class GenerationResult:
    run_id: str
    output_dir: Path
    files: list[str]
    generated_at: datetime
    generation_duration_seconds: float


class RebuildPackGenerator:
    """Render and validate the Stage 6 Rebuild Pack without any LLM calls."""

    def __init__(
        self,
        *,
        data_dir: Path,
        template_dir: Path | None = None,
        clock: Clock | None = None,
    ) -> None:
        """Initialize RebuildPackGenerator with its dependencies and runtime state."""
        self.data_dir = data_dir
        self.template_dir = template_dir or Path(__file__).resolve().parents[2] / "templates"
        self.clock = clock or (lambda: datetime.now(UTC))
        self.environment = Environment(
            loader=FileSystemLoader(self.template_dir),
            autoescape=select_autoescape(enabled_extensions=("html", "xml", "html.j2")),
            undefined=StrictUndefined,
            trim_blocks=True,
            lstrip_blocks=True,
            keep_trailing_newline=True,
        )
        self.environment.filters["md"] = _markdown_inline
        self.environment.filters["md_block"] = _markdown_block
        self.environment.filters["code"] = _markdown_code

    @classmethod
    def from_settings(
        cls,
        *,
        settings: Settings | None = None,
        template_dir: Path | None = None,
        clock: Clock | None = None,
    ) -> RebuildPackGenerator:
        """Create a pack generator using the configured storage and template locations."""
        configured = settings or get_settings()
        return cls(
            data_dir=configured.data_dir,
            template_dir=template_dir,
            clock=clock,
        )

    def generate(
        self,
        pages: Sequence[PageRecord],
        analyses: Sequence[PageAnalysis],
        synthesis: SiteSynthesis,
        request: CrawlRequest,
        *,
        run_id: str,
        warnings: Sequence[str] = (),
    ) -> GenerationResult:
        """Generate and validate the complete Rebuild Pack for one completed crawl."""
        if request.authorization_confirmed is not True:
            raise PackGenerationError("Authorization must be confirmed before pack generation")
        if not _RUN_ID_PATTERN.fullmatch(run_id):
            raise PackGenerationError("run_id contains invalid characters")
        if not pages:
            raise PackGenerationError("At least one crawled page is required")

        # Preserve crawl order while checking every downstream reference against stable page IDs.
        page_ids = [page.page_id for page in pages]
        if len(set(page_ids)) != len(page_ids):
            raise PackGenerationError("PageRecord page_id values must be unique")
        if any(not _PAGE_ID_PATTERN.fullmatch(page_id) for page_id in page_ids):
            raise PackGenerationError("page_id contains invalid characters")

        # Join validated analyses to page records by their shared stable identifier.
        analysis_by_id = {analysis.page_id: analysis for analysis in analyses}
        if len(analysis_by_id) != len(analyses):
            raise PackGenerationError("PageAnalysis page_id values must be unique")
        if any(page_id not in set(page_ids) for page_id in analysis_by_id):
            raise PackGenerationError("Every PageAnalysis must refer to a supplied PageRecord")
        validate_synthesis_references(synthesis, set(page_ids))

        generated_at = self.clock().astimezone(UTC)
        started = time.monotonic()
        page_contexts, page_files = self._prepare_pages(list(pages), analysis_by_id)
        source_url = _safe_site_origin(pages[0].url)
        site_name = _site_name(source_url)
        site_type = _infer_site_type(list(analyses))
        detected_tech = sorted({tech for page in pages for tech in page.detected_tech})
        languages = sorted({page.language for page in pages if page.language})
        page_word = "page" if len(pages) == 1 else "pages"
        analysis_word = "analysis" if len(analysis_by_id) == 1 else "analyses"
        improvement_word = "improvement" if len(synthesis.improvements) == 1 else "improvements"
        current_state_summary = (
            f"Crawled {len(pages)} {page_word}, completed "
            f"{len(analysis_by_id)} page {analysis_word}, "
            f"and recorded {len(synthesis.improvements)} prioritized {improvement_word}."
        )
        sitemap_outline = _sitemap_outline(synthesis.information_architecture)
        # These summary collections feed the brief and page templates.
        top_level_navigation = [node.label for node in synthesis.information_architecture]
        # Resolve page IDs to display titles for generated brief tables.
        page_labels = {page["page_id"]: page["display_name"] for page in page_contexts}
        # Include only pages with observed forms in the brief's form summary.
        forms = [
            {
                "page_id": page.page_id,
                "page_title": page_labels.get(page.page_id, page.page_id),
                "count": len(page.forms),
            }
            for page in pages
            if page.forms
        ]
        # The implementation stack remains unselected for the site owner to decide.
        stack_rows = [
            {
                "layer": layer,
                "suggestion": "Not selected [TO CONFIRM]",
                "rationale": "Choose this with the site owner and implementation team.",
            }
            for layer in ("Framework", "Content / CMS", "Styling", "Hosting")
        ]
        content_model_text = self.environment.get_template("content-model.md.j2").render(
            site_name=site_name,
            synthesis=synthesis,
            pages=page_contexts,
            page_labels=page_labels,
        )
        improvements_text = self.environment.get_template("improvements.md.j2").render(
            site_name=site_name,
            synthesis=synthesis,
            page_labels={page["page_id"]: page["display_name"] for page in page_contexts},
        )
        brief_text = self.environment.get_template("REBUILD_BRIEF.md.j2").render(
            site_name=site_name,
            source_url=source_url,
            date=generated_at.date().isoformat(),
            pages=page_contexts,
            pages_analyzed=len(analysis_by_id),
            pages_crawled=len(pages),
            synthesis=synthesis,
            site_type=site_type,
            languages=languages,
            detected_tech=detected_tech,
            current_state_summary=current_state_summary,
            stack_rows=stack_rows,
            sitemap_outline=sitemap_outline,
            top_level_navigation=top_level_navigation,
            forms=forms,
            content_model_text=content_model_text,
            page_labels=page_labels,
            page_count=len(pages),
            media_count=sum(len(page.images) for page in pages),
            redirects=[
                {
                    "from": _safe_url(redirect.from_),
                    "to": _safe_url(redirect.to),
                    "reason": redirect.reason,
                }
                for redirect in synthesis.redirects
            ],
        )
        readme_text = self.environment.get_template("README.md.j2").render(
            site_name=site_name,
            source_url=source_url,
            generated_at=generated_at.isoformat(),
            pages_crawled=len(pages),
            pages_analyzed=len(analysis_by_id),
            file_count=8 + len(page_files),
        )

        # Map each stable pack filename to its rendered contents before writing files.
        rendered: dict[str, str] = {
            "README.md": readme_text,
            "REBUILD_BRIEF.md": brief_text,
            "content-model.md": content_model_text,
            "improvements.md": improvements_text,
            "sitemap.json": _render_sitemap_json(
                site_name,
                source_url,
                generated_at,
                pages,
                analysis_by_id,
                synthesis,
            ),
            "redirects.csv": _render_redirects_csv(synthesis),
        }
        rendered.update(page_files)

        interim_report = self._build_run_report(
            run_id=run_id,
            pages=list(pages),
            analyses=analysis_by_id,
            prior_report=_read_prior_report(self.data_dir / run_id / "run-report.json"),
            synthesis=synthesis,
            warnings=list(warnings),
            generated_at=generated_at,
            generation_duration_seconds=max(0.0, time.monotonic() - started),
            output_files=sorted([*rendered.keys(), "content-map.html", "run-report.json"]),
        )
        rendered["run-report.json"] = json.dumps(
            interim_report,
            ensure_ascii=False,
            indent=2,
        )

        # The HTML is rendered after the data model is ready; it embeds only escaped JSON.
        map_payload = _build_content_map_payload(
            site_name=site_name,
            source_url=source_url,
            pages=list(pages),
            analyses=analysis_by_id,
            synthesis=synthesis,
            generated_at=generated_at,
        )
        content_map_template = self.environment.get_template("content-map.html.j2")
        rendered["content-map.html"] = content_map_template.render(
            site_name=site_name,
            source_url=source_url,
            page_count=len(pages),
            embedded_json=_script_safe_json(map_payload),
        )

        expected_page_files = set(page_files)
        validate_rendered_pack(rendered, expected_page_files)

        output_dir = self.data_dir / run_id / "output"
        self._write_outputs(output_dir, rendered)
        self._validate_written_pack(output_dir, rendered, expected_page_files)
        export_payload = _build_sheets_export_payload(
            site_name=site_name,
            source_url=source_url,
            pages=list(pages),
            analyses=analysis_by_id,
            synthesis=synthesis,
            generated_at=generated_at,
        )
        private_dir = self.data_dir / run_id / "private"
        run_dir = self.data_dir / run_id
        if run_dir.is_symlink() or not run_dir.resolve().is_relative_to(self.data_dir.resolve()):
            raise PackGenerationError("Run data path is invalid")
        if private_dir.is_symlink():
            raise PackGenerationError("Private export path is invalid")
        private_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not private_dir.resolve().is_relative_to(run_dir.resolve()):
            raise PackGenerationError("Private export path is invalid")
        private_export_path = private_dir / "sheets-export.json"
        if private_export_path.is_symlink():
            raise PackGenerationError("Private export file is invalid")
        private_dir.chmod(0o700)
        _atomic_write_text(
            private_export_path,
            json.dumps(export_payload, ensure_ascii=False, separators=(",", ":")),
        )
        private_export_path.chmod(0o600)
        return GenerationResult(
            run_id=run_id,
            output_dir=output_dir,
            files=sorted(rendered),
            generated_at=generated_at,
            generation_duration_seconds=max(0.0, time.monotonic() - started),
        )

    def _prepare_pages(
        self,
        pages: list[PageRecord],
        analyses: dict[str, PageAnalysis],
    ) -> tuple[list[dict[str, Any]], dict[str, str]]:
        """Prepare page records and analyses for consistent output generation."""
        # Keep template view models and page-file contents in parallel collections.
        page_contexts: list[dict[str, Any]] = []
        page_files: dict[str, str] = {}
        slug_counts: Counter[str] = Counter()

        for index, page in enumerate(pages, start=1):
            analysis = analyses.get(page.page_id)
            base_slug = _page_slug(page)
            slug_counts[base_slug] += 1
            slug = base_slug if slug_counts[base_slug] == 1 else f"{base_slug}-{page.page_id}"
            source_record = _safe_page_record(page)
            source_record["main_text"] = (
                "[See the Extracted page text section above for the complete text.]"
            )
            source_json, source_fence = _fenced_json(source_record)
            evidence_records = _analysis_evidence_records(analysis)
            evidence_json, evidence_fence = _fenced_json(evidence_records)
            display_name = (page.title or "").strip() or _safe_path(page.url) or page.page_id
            # This record is the shared view model for a page document and its evidence.
            page_context = {
                "index": index,
                "page_id": page.page_id,
                "display_name": display_name,
                "slug": slug,
                "path": _safe_path(page.url),
                "safe_url": _safe_url(page.url),
                "safe_title": page.title,
                "page_type": analysis.page_type if analysis else "other",
                "purpose": analysis.purpose if analysis else "No page analysis is available.",
                "confidence": analysis.confidence if analysis else None,
                "analysis": analysis,
                "source_text": page.main_text,
                "source_json": source_json,
                "source_fence_open": source_fence[0],
                "source_fence_close": source_fence[1],
                "evidence_json": evidence_json,
                "evidence_fence_open": evidence_fence[0],
                "evidence_fence_close": evidence_fence[1],
                "image_count": len(page.images),
                "form_count": len(page.forms),
            }
            page_contexts.append(page_context)
            page_files[f"pages/{slug}.md"] = self.environment.get_template(
                "pages/page.md.j2"
            ).render(page=page_context)

        return page_contexts, page_files

    def _build_run_report(
        self,
        *,
        run_id: str,
        pages: list[PageRecord],
        analyses: dict[str, PageAnalysis],
        prior_report: dict[str, Any],
        synthesis: SiteSynthesis,
        warnings: list[str],
        generated_at: datetime,
        generation_duration_seconds: float,
        output_files: list[str],
    ) -> dict[str, Any]:
        """Combine crawl, analysis, synthesis, and output details into the run report."""
        prior_analysis = prior_report.get("analysis", {})
        prior_synthesis = prior_report.get("synthesis", {})
        prior_crawl = prior_report.get("crawl", {})
        stage_warnings = _collect_warnings(prior_report)
        stage_warnings.extend(warnings)
        stage_warnings = list(dict.fromkeys(item for item in stage_warnings if item))

        analysis_usage = prior_analysis.get("usage", {})
        synthesis_usage = prior_synthesis.get("usage", {})
        # Aggregate token counts by type and retain stage costs for the run report.
        token_totals = {
            key: _safe_int(analysis_usage.get(key)) + _safe_int(synthesis_usage.get(key))
            for key in ("input_tokens", "output_tokens", "cached_input_tokens", "total_tokens")
        }
        # A total is reportable only when each model-backed stage exposes a cost estimate.
        stage_costs = [
            stage.get("estimated_cost_usd")
            for stage in (prior_analysis, prior_synthesis)
            if stage.get("model")
        ]
        total_cost = (
            round(sum(float(cost) for cost in stage_costs), 12)
            if stage_costs and all(cost is not None for cost in stage_costs)
            else None
        )
        failed_analysis = _safe_int(prior_analysis.get("pages_failed"))
        synthesis_failures = int(prior_synthesis.get("status") == "synthesis_failed")
        first_fetch = min((page.fetched_at for page in pages), default=generated_at)
        total_duration = max(0.0, (generated_at - first_fetch.astimezone(UTC)).total_seconds())

        return {
            **prior_report,
            "run_id": run_id,
            "generated_at": generated_at.isoformat(),
            "pages_found": _safe_int(prior_crawl.get("pages_found")) or len(pages),
            "pages_crawled": len(pages),
            "pages_analyzed": len(analyses),
            "failures": {
                "crawl": _safe_int(prior_crawl.get("pages_failed")),
                "analysis": failed_analysis,
                "synthesis": synthesis_failures,
                "generation": 0,
            },
            "tokens": token_totals,
            "estimated_cost_usd": total_cost,
            "duration_seconds": round(total_duration, 3),
            "generation": {
                "status": "completed",
                "duration_seconds": round(generation_duration_seconds, 3),
                "output_files": output_files,
                "warnings": [],
            },
            "warnings": stage_warnings,
        }

    def _write_outputs(self, output_dir: Path, files: dict[str, str]) -> None:
        """Write generated pack files beneath the run output directory."""
        output_dir.mkdir(parents=True, exist_ok=True)
        for relative_path, contents in files.items():
            destination = output_dir / relative_path
            if not destination.resolve().is_relative_to(output_dir.resolve()):
                raise PackGenerationError("Generated file path escapes the output directory")
            _atomic_write_text(destination, contents)

    def _validate_written_pack(
        self,
        output_dir: Path,
        rendered: dict[str, str],
        expected_page_files: set[str],
    ) -> None:
        """Validate the files that were written to the output directory."""
        # Track files as they are written so validation can inspect the exact output set.
        written: dict[str, str] = {}
        for relative_path in rendered:
            path = output_dir / relative_path
            try:
                written[relative_path] = path.read_text(encoding="utf-8")
            except OSError as exc:
                raise PackValidationError("A generated output file could not be read back") from exc
        validate_rendered_pack(written, expected_page_files)


def _safe_site_origin(url: str) -> str:
    """Return the sanitized origin used in generated documentation."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "[invalid source URL omitted]"
    if (
        parts.scheme not in {"http", "https"}
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
    ):
        return "[invalid source URL omitted]"
    return urlunsplit((parts.scheme, parts.netloc, "", "", ""))


def _site_name(source_url: str) -> str:
    """Derive a readable site name from the submitted source URL."""
    host = urlsplit(source_url).hostname or "Website"
    label = host.removeprefix("www.").split(".")[0]
    return " ".join(part.capitalize() for part in re.split(r"[-_]+", label) if part) or "Website"


def _infer_site_type(analyses: Sequence[PageAnalysis]) -> str:
    """Infer a broad site category from the analyzed pages."""
    if not analyses:
        return "Not determined [TO CONFIRM]"
    counts = Counter(analysis.page_type for analysis in analyses)
    if counts["listing"] and counts["detail"]:
        return "Catalog or commerce pattern (inferred; confirm)"
    if counts["article"] >= max(counts.values()):
        return "Publishing pattern (inferred; confirm)"
    if counts["form"] or counts["contact"]:
        return "Service or organization pattern (inferred; confirm)"
    return "Public information site (inferred; confirm)"


def _page_slug(page: PageRecord) -> str:
    """Create a stable, readable slug for a page output filename."""
    raw_path = urlsplit(page.url).path.strip("/")
    normalized = unicodedata.normalize("NFKD", raw_path).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", normalized).strip("-").lower() or "home"
    slug = slug[:48].rstrip("-") or "page"
    return f"{slug}-{page.page_id.lower()}"


def _safe_path(url: str) -> str:
    """Convert a URL path into a safe relative output path."""
    parts = urlsplit(_safe_url(url))
    path = parts.path or "/"
    return f"{path}?{parts.query}" if parts.query else path


def _safe_url(url: str) -> str:
    """Remove sensitive query values before a URL enters generated output."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "[invalid URL omitted]"
    if parts.scheme and parts.scheme not in {"http", "https"}:
        return "[non-HTTP URL omitted]"
    if parts.username or parts.password:
        return "[credential-bearing URL omitted]"
    # Retain only non-sensitive query parameters when rebuilding a safe URL.
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if not _is_sensitive_query_key(key)
    ]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


def _is_sensitive_query_key(key: str) -> bool:
    """Identify query parameter names that commonly carry secrets or personal data."""
    normalized = re.sub(r"[^a-z0-9]", "", key.casefold())
    return normalized in _SENSITIVE_QUERY_KEYS or normalized.endswith(
        (
            "token",
            "secret",
            "password",
            "session",
            "signature",
            "apikey",
            "authorization",
            "email",
        )
    )


def _safe_page_record(page: PageRecord) -> dict[str, Any]:
    """Serialize a page record after sanitizing its URLs and text fields."""
    # Copy the model to JSON-compatible data, then sanitize every nested URL collection.
    record = page.model_dump(mode="json")
    record["url"] = _safe_url(page.url)
    if page.canonical_url:
        record["canonical_url"] = _safe_url(page.canonical_url)
    record["links"]["internal"] = [_safe_url(item) for item in page.links.internal]
    record["links"]["external"] = [_safe_url(item) for item in page.links.external]
    record["links"]["broken"] = [_safe_url(item) for item in page.links.broken]
    record["forms"] = [
        {**form.model_dump(), "action": _safe_url(form.action)} for form in page.forms
    ]
    record["images"] = [
        {**image.model_dump(), "src": _safe_url(image.src)} for image in page.images
    ]
    return record


def _analysis_evidence_records(analysis: PageAnalysis | None) -> list[dict[str, str]]:
    """Collect the evidence attached to one page analysis."""
    if analysis is None:
        return []
    # Serialize each evidence-bearing claim as a compact page-level record.
    evidence = []
    for section in analysis.sections:
        evidence.extend({"claim": section.name, "excerpt": item} for item in section.evidence)
    for function in analysis.functionality:
        evidence.extend(
            {"claim": function.description, "excerpt": item} for item in function.evidence
        )
    for issue in analysis.issues:
        evidence.extend({"claim": issue.description, "excerpt": item} for item in issue.evidence)
    return evidence


def _fenced_json(value: Any) -> tuple[str, tuple[str, str]]:
    """Format JSON as a Markdown code fence with a safe fence length."""
    serialized = json.dumps(value, ensure_ascii=False, indent=2)
    longest_backticks = max(
        (len(match.group(0)) for match in re.finditer(r"`+", serialized)), default=0
    )
    longest_tildes = max(
        (len(match.group(0)) for match in re.finditer(r"~+", serialized)), default=0
    )
    fence_char = "`" if longest_backticks <= longest_tildes else "~"
    fence_length = max(4, (longest_backticks if fence_char == "`" else longest_tildes) + 1)
    fence = fence_char * fence_length
    return serialized, (f"{fence}source-data", fence)


def _markdown_inline(value: Any) -> str:
    """Escape untrusted text for use inside a Markdown paragraph."""
    text = str(value if value is not None else "")
    text = " ".join(text.replace("\r", "\n").split())
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    for character in (
        "\\",
        "`",
        "*",
        "_",
        "{",
        "}",
        "[",
        "]",
        "(",
        ")",
        "#",
        "+",
        "-",
        ".",
        "!",
        "|",
        ">",
    ):
        text = text.replace(character, f"\\{character}")
    return text


def _markdown_block(value: Any) -> str:
    """Escape source text line by line while retaining paragraph boundaries."""
    text = str(value if value is not None else "").replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(_markdown_inline(line) if line.strip() else "" for line in text.split("\n"))


def _markdown_code(value: Any) -> str:
    """Choose a safe Markdown fence for the supplied code text."""
    text = " ".join(str(value if value is not None else "").split())
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    longest_run = max((len(match.group(0)) for match in re.finditer(r"`+", text)), default=0)
    fence = "`" * (longest_run + 1)
    padding = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{padding}{text}{padding}{fence}"


def _sitemap_outline(nodes, depth: int = 0) -> str:
    """Render the site hierarchy as an indented Markdown outline."""
    # Accumulate hierarchy lines in traversal order before joining the Markdown outline.
    lines = []
    for node in nodes:
        lines.append(
            f"{'  ' * depth}- {_markdown_code(_safe_path(node.path))} — "
            f"{_markdown_inline(node.label)}"
        )
        lines.append(_sitemap_outline(node.children, depth + 1))
    return "\n".join(line for line in lines if line)


def _render_sitemap_json(
    site_name: str,
    source_url: str,
    generated_at: datetime,
    pages: Sequence[PageRecord],
    analyses: dict[str, PageAnalysis],
    synthesis: SiteSynthesis,
) -> str:
    """Serialize the validated site hierarchy as sitemap JSON."""
    # Map page IDs to human-readable titles for cross-tab export references.
    page_items = []
    for page in pages:
        analysis = analyses.get(page.page_id)
        page_items.append(
            {
                "page_id": page.page_id,
                "path": _safe_path(page.url),
                "url": _safe_url(page.url),
                "page_type": analysis.page_type if analysis else "other",
                "depth": page.depth,
            }
        )
    return json.dumps(
        {
            "site_name": site_name,
            "source_origin": source_url,
            "generated_at": generated_at.isoformat(),
            "tree": _safe_information_architecture(synthesis.information_architecture),
            "pages": page_items,
        },
        ensure_ascii=False,
        indent=2,
    )


def _render_redirects_csv(synthesis: SiteSynthesis) -> str:
    """Serialize recommended redirects as a CSV file."""
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["from", "to", "reason"])
    for redirect in synthesis.redirects:
        writer.writerow([_safe_url(redirect.from_), _safe_url(redirect.to), redirect.reason])
    return output.getvalue()


def _build_content_map_payload(
    *,
    site_name: str,
    source_url: str,
    pages: list[PageRecord],
    analyses: dict[str, PageAnalysis],
    synthesis: SiteSynthesis,
    generated_at: datetime,
) -> dict[str, Any]:
    """Build the page and navigation data embedded in the content map."""
    # Combine observed page data with validated interpretation and evidence for the map.
    map_pages = []
    for page in pages:
        analysis = analyses.get(page.page_id)
        map_pages.append(
            {
                "page_id": page.page_id,
                "path": _safe_path(page.url),
                "url": _safe_url(page.url),
                "title": page.title or page.page_id,
                "status": page.status,
                "depth": page.depth,
                "page_type": analysis.page_type if analysis else "other",
                "purpose": analysis.purpose if analysis else "No page analysis is available.",
                "confidence": analysis.confidence if analysis else None,
                "components": analysis.components if analysis else [],
                "functionality": (
                    [item.description for item in analysis.functionality] if analysis else []
                ),
                "sections": (
                    [
                        {"name": section.name, "summary": section.summary}
                        for section in analysis.sections
                    ]
                    if analysis
                    else []
                ),
                "issues": (
                    [
                        {
                            "category": issue.category,
                            "severity": issue.severity,
                            "description": issue.description,
                        }
                        for issue in analysis.issues
                    ]
                    if analysis
                    else []
                ),
                "source_data": {
                    "title": page.title,
                    "meta_description": page.meta_description,
                    "canonical_url": _safe_url(page.canonical_url) if page.canonical_url else None,
                    "language": page.language,
                    "headings": [heading.model_dump() for heading in page.headings],
                    "internal_links": [_safe_url(link) for link in page.links.internal[:20]],
                },
            }
        )

    tree = _build_map_tree(synthesis, map_pages)
    return {
        "site_name": site_name,
        "source_url": source_url,
        "generated_at": generated_at.isoformat(),
        "tree": tree,
        "pages": map_pages,
    }


def _build_sheets_export_payload(
    *,
    site_name: str,
    source_url: str,
    pages: list[PageRecord],
    analyses: dict[str, PageAnalysis],
    synthesis: SiteSynthesis,
    generated_at: datetime,
) -> dict[str, Any]:
    """Build structured rows for each Google Sheets export tab."""
    # Resolve page IDs to readable titles across all Google Sheets tabs.
    page_labels = {page.page_id: page.title or page.page_id for page in pages}
    # Build one export row per page while retaining the page ID to title mapping.
    page_items = []
    for page in pages:
        analysis = analyses.get(page.page_id)
        page_items.append(
            {
                "page_id": page.page_id,
                "title": page_labels[page.page_id],
                "url": _safe_url(page.url),
                "path": _safe_path(page.url),
                "status": page.status,
                "depth": page.depth,
                "page_type": analysis.page_type if analysis else "other",
                "purpose": analysis.purpose if analysis else "No page analysis is available.",
                "confidence": analysis.confidence if analysis else None,
                "sections": (
                    [
                        {"name": section.name, "summary": section.summary}
                        for section in analysis.sections
                    ]
                    if analysis
                    else []
                ),
                "functionality": (
                    [item.description for item in analysis.functionality] if analysis else []
                ),
            }
        )

    return {
        "site_name": site_name,
        "source_url": source_url,
        "generated_at": generated_at.isoformat(),
        "pages": page_items,
        "improvements": [
            {
                "priority": item.priority,
                "issue": item.issue,
                "pages": [page_labels.get(page_id, page_id) for page_id in item.pages],
                "suggestion": item.suggestion,
                "effort": item.effort,
            }
            for item in synthesis.improvements
        ],
        "content_types": [
            {
                "name": item.name,
                "fields": [field.model_dump() for field in item.fields],
                "source_pages": [
                    page_labels.get(page_id, page_id) for page_id in item.source_pages
                ],
            }
            for item in synthesis.content_types
        ],
        "components": [
            {
                "name": item.name,
                "used_in": [page_labels.get(page_id, page_id) for page_id in item.used_in],
            }
            for item in synthesis.reusable_components
        ],
        "redirects": [
            {
                "from": _safe_url(item.from_),
                "to": _safe_url(item.to),
                "reason": item.reason,
            }
            for item in synthesis.redirects
        ],
    }


def _build_map_tree(synthesis: SiteSynthesis, pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert the validated information architecture into the content-map tree."""
    # Index page records by path so navigation nodes can attach their page entries.
    page_by_path: dict[str, list[dict[str, Any]]] = {}
    for page in pages:
        path = urlsplit(page["path"]).path.rstrip("/") or "/"
        page_by_path.setdefault(path, []).append(page)

    attached: set[str] = set()

    def convert_node(node) -> dict[str, Any]:
        """Convert one navigation node and its children to the content-map format."""
        safe_node_path = _safe_path(node.path)
        path = urlsplit(safe_node_path).path.rstrip("/") or "/"
        matching = page_by_path.get(path, [])
        attached.update(page["page_id"] for page in matching)
        return {
            "kind": "section",
            "label": node.label,
            "path": safe_node_path,
            "pages": matching,
            "children": [convert_node(child) for child in node.children],
        }

    # Convert modeled navigation first, then keep unassigned pages at the root.
    tree = [convert_node(node) for node in synthesis.information_architecture]
    # Add valid pages omitted from the model hierarchy at the navigation root.
    remaining = [page for page in pages if page["page_id"] not in attached]
    if remaining:
        tree.append(
            {
                "kind": "section",
                "label": "Unmapped pages",
                "path": "",
                "pages": remaining,
                "children": [],
            }
        )
    return tree


def _safe_information_architecture(nodes) -> list[dict[str, Any]]:
    """Return navigation data with only valid page references."""
    return [
        {
            "path": _safe_path(node.path),
            "label": node.label,
            "children": _safe_information_architecture(node.children),
        }
        for node in nodes
    ]


def _script_safe_json(value: Any) -> str:
    """Encode JSON so embedded data cannot escape an HTML script element."""
    serialized = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return (
        serialized.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _safe_int(value: Any) -> int:
    """Convert a value to an integer while safely handling invalid input."""
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _read_prior_report(path: Path) -> dict[str, Any]:
    """Read the existing run report when it contains valid JSON."""
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PackGenerationError("Existing run report could not be read") from exc
    if not isinstance(value, dict):
        raise PackGenerationError("Existing run report must contain a JSON object")
    return value


def _collect_warnings(report: dict[str, Any]) -> list[str]:
    """Collect warning messages from nested run-report data."""
    # Collect warning messages from nested stage reports for the final run summary.
    warnings: list[str] = []

    def visit(value: Any) -> None:
        """Walk nested report values and collect warning messages."""
        if isinstance(value, dict):
            for key, item in value.items():
                if key == "warnings" and isinstance(item, list):
                    warnings.extend(str(warning) for warning in item if warning)
                else:
                    visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)

    visit(report)
    return warnings


def _atomic_write_text(path: Path, contents: str) -> None:
    """Write text through a temporary file and atomically replace the destination."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary.write(contents)
            temporary_path = Path(temporary.name)
        temporary_path.replace(path)
    finally:
        if temporary_path and temporary_path.exists():
            temporary_path.unlink()

"""Deterministic site synthesis from validated per-page analyses."""

from __future__ import annotations

import json
import re
import tempfile
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from backend.agents.synthesis_validation import (
    collect_open_questions,
    compute_deterministic_issues,
    merge_improvements,
    validate_synthesis_references,
)
from backend.config import Settings, get_settings
from backend.schemas import CrawlRequest, PageAnalysis, PageRecord, SiteSynthesis
from backend.schemas.site_synthesis import (
    ContentField,
    ContentType,
    Improvement,
    InformationArchitectureNode,
    ReusableComponent,
)

_RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_PAGE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

_PAGE_TYPE_LABELS = {
    "home": "Home page",
    "listing": "Listing page",
    "detail": "Detail page",
    "article": "Article page",
    "form": "Form page",
    "contact": "Contact page",
    "login": "Login page",
    "legal": "Legal page",
    "other": "Other page",
}

_ISSUE_SUGGESTIONS = {
    "seo": "Review the affected page metadata and search presentation.",
    "accessibility": "Review the affected element and correct its accessibility issue.",
    "content": "Review the affected content with the site owner before changing it.",
    "structure": "Review the affected page structure and heading hierarchy.",
    "links": "Review the affected link and confirm its destination.",
}


class SynthesisAuthorizationError(RuntimeError):
    """Raised when synthesis is requested without explicit authorization."""


@dataclass(frozen=True)
class SynthesisResult:
    status: str
    synthesis: SiteSynthesis | None
    deterministic_issues: list[Improvement]
    error: str | None = None


class SiteSynthesizer:
    """Build and validate a site model without network access or an LLM call."""

    def __init__(self, *, data_dir: Path) -> None:
        self.data_dir = data_dir

    @classmethod
    def from_settings(
        cls,
        *,
        settings: Settings | None = None,
        data_dir: Path | None = None,
    ) -> SiteSynthesizer:
        """Create a deterministic synthesizer using only the configured data directory."""
        configured = settings or get_settings()
        return cls(data_dir=data_dir or configured.data_dir)

    def synthesize(
        self,
        pages: Sequence[PageRecord],
        analyses: Sequence[PageAnalysis],
        request: CrawlRequest,
        *,
        run_id: str,
    ) -> SynthesisResult:
        """Build the site model from page records and already validated analyses."""
        if request.authorization_confirmed is not True:
            raise SynthesisAuthorizationError("Authorization must be confirmed before synthesis")
        if not _RUN_ID_PATTERN.fullmatch(run_id):
            raise ValueError("run_id contains invalid characters")

        page_by_id = {page.page_id: page for page in pages}
        if len(page_by_id) != len(pages):
            raise ValueError("PageRecord page_id values must be unique")
        if any(not _PAGE_ID_PATTERN.fullmatch(page_id) for page_id in page_by_id):
            raise ValueError("page_id contains invalid characters")

        analysis_by_id = {analysis.page_id: analysis for analysis in analyses}
        if len(analysis_by_id) != len(analyses):
            raise ValueError("PageAnalysis page_id values must be unique")
        if not analysis_by_id:
            raise ValueError("At least one valid page analysis is required")
        if any(page_id not in page_by_id for page_id in analysis_by_id):
            raise ValueError("Every PageAnalysis must refer to a supplied PageRecord")
        if any(not _PAGE_ID_PATTERN.fullmatch(page_id) for page_id in analysis_by_id):
            raise ValueError("page_id contains invalid characters")

        ordered_pages = [page for page in pages if page.page_id in analysis_by_id]
        ordered_analyses = [analysis_by_id[page.page_id] for page in ordered_pages]
        all_page_ids = set(page_by_id)
        deterministic_issues = compute_deterministic_issues(list(pages))
        page_analysis_issues = _analysis_improvements(ordered_analyses)
        synthesis = _build_site_synthesis(
            ordered_pages,
            ordered_analyses,
            page_analysis_issues,
            deterministic_issues,
        )
        validate_synthesis_references(synthesis, all_page_ids)

        result = SynthesisResult(
            status="completed",
            synthesis=synthesis,
            deterministic_issues=deterministic_issues,
        )
        self._write_run_outputs(result, run_id)
        return result

    def _write_run_outputs(self, result: SynthesisResult, run_id: str) -> None:
        """Persist the site model and identify this stage as deterministic in the run report."""
        run_dir = self.data_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        if result.status == "completed" and result.synthesis is not None:
            _atomic_write_json(
                run_dir / "site-synthesis.json",
                result.synthesis.model_dump(mode="json", by_alias=True),
            )

        report_path = run_dir / "run-report.json"
        report: dict[str, object] = {}
        if report_path.exists():
            try:
                loaded = json.loads(report_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise RuntimeError("Existing run report could not be read") from exc
            if not isinstance(loaded, dict):
                raise RuntimeError("Existing run report must contain a JSON object")
            report = loaded
        report["synthesis"] = _result_report(result)
        _atomic_write_json(report_path, report)


def _build_site_synthesis(
    pages: list[PageRecord],
    analyses: list[PageAnalysis],
    page_analysis_issues: list[Improvement],
    deterministic_issues: list[Improvement],
) -> SiteSynthesis:
    """Assemble a stable site model only from observed records and validated analyses."""
    purpose = _site_purpose(pages, analyses)
    audience = "Unknown"
    questions = collect_open_questions([], analyses)
    questions.append("What audience should the rebuilt site prioritize?")
    questions.append("Which observed content fields must be required in the rebuilt content model?")
    questions.append("Which routes, if any, need redirects during migration?")

    synthesis = SiteSynthesis(
        site_purpose=purpose,
        audience=audience,
        information_architecture=_information_architecture(pages, analyses),
        content_types=_content_types(pages, analyses),
        reusable_components=_reusable_components(analyses),
        improvements=merge_improvements(page_analysis_issues, deterministic_issues),
        # No redirect is proposed: crawl records do not establish migration intent.
        redirects=[],
        open_questions=list(dict.fromkeys(question for question in questions if question.strip())),
    )
    return SiteSynthesis.model_validate(synthesis.model_dump(mode="json", by_alias=True))


def _site_purpose(pages: list[PageRecord], analyses: list[PageAnalysis]) -> str:
    """Prefer the observed home-page purpose; otherwise combine distinct page purposes."""
    page_by_id = {page.page_id: page for page in pages}
    for analysis in analyses:
        page = page_by_id[analysis.page_id]
        path = _route_path(page.url)
        if (path == "/" or analysis.page_type == "home") and analysis.purpose.strip():
            return analysis.purpose.strip()

    purposes = list(
        dict.fromkeys(analysis.purpose.strip() for analysis in analyses if analysis.purpose.strip())
    )
    if len(purposes) == 1:
        return purposes[0]
    if purposes:
        return "Analyzed page purposes: " + "; ".join(purposes[:5])
    return "Not established by the analyzed pages."


def _information_architecture(
    pages: list[PageRecord], analyses: list[PageAnalysis]
) -> list[InformationArchitectureNode]:
    """Nest observed route paths, using crawled titles or path labels only."""
    page_by_path = {_route_path(page.url): page for page in pages}
    analysis_by_id = {analysis.page_id: analysis for analysis in analyses}
    analyzed_pages = [page for page in pages if page.page_id in analysis_by_id]
    has_root_route = any(_route_path(page.url) == "/" for page in analyzed_pages)

    root: dict[str, object] = {
        "path": "/",
        "label": _page_label(page_by_path.get("/"), "/"),
        "children": {},
    }
    roots: dict[str, dict[str, object]] = {}
    if has_root_route:
        roots["/"] = root

    for page in analyzed_pages:
        path = _route_path(page.url)
        if path == "/":
            continue
        segments = [segment for segment in path.split("/") if segment]
        parent_children = root["children"] if has_root_route else roots
        current_path = ""
        for index, segment in enumerate(segments):
            current_path += f"/{segment}"
            children = parent_children
            if current_path not in children:
                node = {
                    "path": current_path,
                    "label": _page_label(page_by_path.get(current_path), current_path),
                    "children": {},
                }
                children[current_path] = node
            node = children[current_path]
            if index == len(segments) - 1:
                node["label"] = _page_label(page, current_path)
            parent_children = node["children"]

    def freeze(node: dict[str, object]) -> InformationArchitectureNode:
        children = node["children"]
        assert isinstance(children, dict)
        return InformationArchitectureNode(
            path=str(node["path"]),
            label=str(node["label"]),
            children=[freeze(child) for child in children.values()],
        )

    if has_root_route:
        return [freeze(root)]
    return [freeze(node) for node in roots.values()]


def _content_types(pages: list[PageRecord], analyses: list[PageAnalysis]) -> list[ContentType]:
    """Group observed page-record fields by the validated page-type classification."""
    page_by_id = {page.page_id: page for page in pages}
    grouped: dict[str, list[tuple[PageRecord, PageAnalysis]]] = defaultdict(list)
    for analysis in analyses:
        grouped[analysis.page_type].append((page_by_id[analysis.page_id], analysis))

    result = []
    for page_type, members in sorted(grouped.items()):
        member_pages = [page for page, _analysis in members]
        fields = [
            # Presence in crawled pages does not prove a field is required by the CMS.
            ContentField(name="title", type="text", required=False),
            ContentField(name="main_text", type="text", required=False),
        ]
        observed_optional_fields = (
            ("meta_description", "text", any(page.meta_description for page in member_pages)),
            ("headings", "list[text]", any(page.headings for page in member_pages)),
            ("language", "language tag", any(page.language for page in member_pages)),
        )
        fields.extend(
            ContentField(name=name, type=field_type, required=False)
            for name, field_type, observed in observed_optional_fields
            if observed
        )
        result.append(
            ContentType(
                name=_PAGE_TYPE_LABELS.get(page_type, "Other page"),
                fields=fields,
                source_pages=[page.page_id for page in member_pages],
            )
        )
    return result


def _reusable_components(analyses: list[PageAnalysis]) -> list[ReusableComponent]:
    """Keep a component only when its label is observed on at least two pages."""
    observed: dict[str, tuple[str, list[str]]] = {}
    for analysis in analyses:
        for component in analysis.components:
            label = component.strip()
            if not label:
                continue
            key = _normalized(label)
            if key not in observed:
                observed[key] = (label, [])
            page_ids = observed[key][1]
            if analysis.page_id not in page_ids:
                page_ids.append(analysis.page_id)

    return [
        ReusableComponent(name=label, used_in=page_ids)
        for _key, (label, page_ids) in sorted(observed.items())
        if len(page_ids) >= 2
    ]


def _analysis_improvements(analyses: list[PageAnalysis]) -> list[Improvement]:
    """Turn evidence-checked page issues into consistent, traceable recommendations."""
    improvements = []
    for analysis in analyses:
        for issue in analysis.issues:
            improvements.append(
                Improvement(
                    priority=issue.severity,
                    issue=issue.description,
                    pages=[analysis.page_id],
                    suggestion=_ISSUE_SUGGESTIONS[issue.category],
                    effort="low" if issue.severity == "high" else "medium",
                )
            )
    return improvements


def _route_path(url: str) -> str:
    """Return a local route without query or trailing slash for stable grouping."""
    path = urlsplit(url).path or "/"
    return path.rstrip("/") or "/"


def _page_label(page: PageRecord | None, path: str) -> str:
    """Use an observed title, falling back to a readable route segment."""
    if page and page.title and page.title.strip():
        return page.title.strip()
    if path == "/":
        return "Home"
    return re.sub(r"[-_]+", " ", path.rsplit("/", 1)[-1]).strip().title() or path


def _normalized(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().casefold()


def _result_report(result: SynthesisResult) -> dict[str, object]:
    """Describe the synthesis output without claiming model use or token cost."""
    return {
        "status": result.status,
        "method": "deterministic_rules",
        "llm_calls": 0,
        "synthesis_succeeded": result.status == "completed",
        "deterministic_issues": len(result.deterministic_issues),
        "combined_improvements": len(result.synthesis.improvements) if result.synthesis else 0,
        "open_questions": len(result.synthesis.open_questions) if result.synthesis else 0,
        "error": result.error,
    }


def _atomic_write_json(path: Path, value: object) -> None:
    """Write JSON through a temporary file and atomically replace the destination."""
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
            temporary.write(json.dumps(value, ensure_ascii=False, indent=2))
            temporary_path = Path(temporary.name)
        temporary_path.replace(path)
    finally:
        if temporary_path and temporary_path.exists():
            temporary_path.unlink()

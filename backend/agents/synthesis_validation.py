"""Deterministic validation and issue generation for site synthesis."""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from urllib.parse import urlsplit

from backend.schemas.page_analysis import PageAnalysis
from backend.schemas.page_record import PageRecord
from backend.schemas.site_synthesis import Improvement, SiteSynthesis

THIN_CONTENT_WORD_LIMIT = 100
# Numeric ranks let recommendation sorting follow the documented priority order.
_PRIORITY_ORDER = {"high": 0, "medium": 1, "low": 2}
# Numeric ranks order effort labels from the smallest estimate to the largest.
_EFFORT_ORDER = {"low": 0, "medium": 1, "high": 2}


class SynthesisValidationError(ValueError):
    """Raised when page references or redirects do not resolve safely."""

    def __init__(self, errors: list[str]) -> None:
        """Initialize SynthesisValidationError with its dependencies and runtime state."""
        self.errors = errors
        super().__init__("; ".join(errors))


def validate_synthesis_references(
    synthesis: SiteSynthesis,
    known_page_ids: set[str],
) -> None:
    """Reject page and redirect references that do not exist in the crawl."""
    # Accumulate invalid references before raising one error for the complete synthesis.
    errors: list[str] = []

    for content_type in synthesis.content_types:
        if any(page_id not in known_page_ids for page_id in content_type.source_pages):
            errors.append("content_types.source_pages contains an unknown page_id")

    for component in synthesis.reusable_components:
        if any(page_id not in known_page_ids for page_id in component.used_in):
            errors.append("reusable_components.used_in contains an unknown page_id")

    for improvement in synthesis.improvements:
        if any(page_id not in known_page_ids for page_id in improvement.pages):
            errors.append("improvements.pages contains an unknown page_id")

    ia_paths: set[str] = set()

    def visit_nodes(nodes) -> None:
        """Walk nested navigation nodes and collect invalid page references."""
        for node in nodes:
            if node.path in ia_paths:
                errors.append("information_architecture contains a duplicate path")
            ia_paths.add(node.path)
            visit_nodes(node.children)

    visit_nodes(synthesis.information_architecture)

    redirect_sources: set[str] = set()
    redirect_targets: set[str] = set()
    for redirect in synthesis.redirects:
        source = _normalized_redirect_path(redirect.from_)
        target = _normalized_redirect_path(redirect.to)
        if source is None or target is None:
            errors.append("redirect paths must be local absolute paths without fragments")
            continue
        if source in redirect_sources:
            errors.append("redirect sources must be unique")
        if target in redirect_targets:
            errors.append("redirect targets must be unique")
        if source == target:
            errors.append("redirects must not point to themselves")
        redirect_sources.add(source)
        redirect_targets.add(target)

    if redirect_sources & redirect_targets:
        errors.append("redirects must not contain loops or chains")

    if errors:
        raise SynthesisValidationError(list(dict.fromkeys(errors)))


def compute_deterministic_issues(pages: list[PageRecord]) -> list[Improvement]:
    """Find observable site issues without relying on model interpretation."""
    # Collect observable issues independently of model-generated recommendations.
    issues: list[Improvement] = []
    titles: dict[str, list[str]] = defaultdict(list)
    content_hashes: dict[str, list[str]] = defaultdict(list)

    for page in pages:
        if page.title and page.title.strip():
            titles[_normalize(page.title)].append(page.page_id)
        else:
            issues.append(
                Improvement(
                    priority="high",
                    issue="Page is missing a title.",
                    pages=[page.page_id],
                    suggestion="Add a concise, page-specific title that describes the page.",
                    effort="low",
                )
            )

        for broken_link in page.links.broken:
            issues.append(
                Improvement(
                    priority="high",
                    issue=f"Broken internal link: {broken_link}",
                    pages=[page.page_id],
                    suggestion=(
                        "Repair the destination or remove the link if the page no longer exists."
                    ),
                    effort="low",
                )
            )

        for image in page.images:
            if image.alt is None or not image.alt.strip():
                issues.append(
                    Improvement(
                        priority="medium",
                        issue="Image is missing alternative text.",
                        pages=[page.page_id],
                        suggestion=(
                            "Add concise alt text when the image conveys information, or mark it "
                            "decorative when it does not."
                        ),
                        effort="low",
                    )
                )

        h1_count = sum(heading.level == 1 for heading in page.headings)
        if h1_count > 1:
            issues.append(
                Improvement(
                    priority="medium",
                    issue="Page contains multiple H1 headings.",
                    pages=[page.page_id],
                    suggestion=(
                        "Use one clear H1 for the main page heading and demote other headings."
                    ),
                    effort="low",
                )
            )

        word_count = len(re.findall(r"\b[\w'-]+\b", page.main_text, re.UNICODE))
        if word_count < THIN_CONTENT_WORD_LIMIT:
            issues.append(
                Improvement(
                    priority="low",
                    issue=f"Page has thin extracted text ({word_count} words).",
                    pages=[page.page_id],
                    suggestion=(
                        "Review whether the page needs more useful detail; add content only when "
                        "the source owner can verify it."
                    ),
                    effort="medium",
                )
            )

        normalized_content = _normalize(page.main_text)
        if normalized_content:
            content_hashes[hashlib.sha256(normalized_content.encode("utf-8")).hexdigest()].append(
                page.page_id
            )

    for duplicate_pages in titles.values():
        if len(duplicate_pages) > 1:
            issues.append(
                Improvement(
                    priority="medium",
                    issue="Multiple pages share the same title.",
                    pages=duplicate_pages,
                    suggestion="Give each page a distinct title that reflects its content.",
                    effort="low",
                )
            )

    for duplicate_pages in content_hashes.values():
        if len(duplicate_pages) > 1:
            issues.append(
                Improvement(
                    priority="medium",
                    issue="Pages have identical extracted main text.",
                    pages=duplicate_pages,
                    suggestion=(
                        "Confirm whether these pages should share content, or provide distinct "
                        "source-backed copy for each page."
                    ),
                    effort="medium",
                )
            )

    return issues


def merge_improvements(
    page_analysis_issues: list[Improvement],
    deterministic_issues: list[Improvement],
) -> list[Improvement]:
    """Merge duplicate recommendations and order them by priority."""
    # Preserve recommendation order while indexing duplicate issue text for merging.
    merged: list[Improvement] = []
    # Map normalized issue signatures to their position in the merged list.
    by_issue: dict[str, int] = {}

    for issue in (*page_analysis_issues, *deterministic_issues):
        key = _normalize(issue.issue)
        if key not in by_issue:
            by_issue[key] = len(merged)
            merged.append(issue)
            continue

        position = by_issue[key]
        existing = merged[position]
        pages = list(dict.fromkeys([*existing.pages, *issue.pages]))
        priority = min(
            (existing.priority, issue.priority),
            key=lambda value: _PRIORITY_ORDER[value],
        )
        effort = max(
            (existing.effort, issue.effort),
            key=lambda value: _EFFORT_ORDER[value],
        )
        merged[position] = existing.model_copy(
            update={"pages": pages, "priority": priority, "effort": effort}
        )

    return sorted(
        merged,
        key=lambda issue: (_PRIORITY_ORDER[issue.priority], _normalize(issue.issue)),
    )


def collect_open_questions(
    existing_questions: list[str],
    analyses: list[PageAnalysis],
) -> list[str]:
    """Collect unresolved site details that require human follow-up."""
    # Add follow-ups for low-confidence page analyses to caller-supplied questions.
    questions = [question.strip() for question in existing_questions if question.strip()]
    questions.extend(
        f"What is the intended purpose of page {analysis.page_id}? "
        "Its available content was inconclusive."
        for analysis in analyses
        if analysis.confidence < 0.5
    )
    return list(dict.fromkeys(questions))


def _normalize(value: str) -> str:
    """Normalize labels and paths before duplicate and consistency checks."""
    return re.sub(r"\s+", " ", value).strip().casefold()


def _normalized_redirect_path(value: str) -> str | None:
    """Normalize a redirect path before checking it for conflicts."""
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None
    if (
        not parsed.path.startswith("/")
        or parsed.path.startswith("//")
        or parsed.scheme
        or parsed.netloc
        or parsed.fragment
    ):
        return None
    path = parsed.path.rstrip("/") or "/"
    return f"{path}?{parsed.query}" if parsed.query else path

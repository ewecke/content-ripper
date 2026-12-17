"""Evidence validation for per-page model claims."""

from __future__ import annotations

import re
from dataclasses import dataclass

from backend.schemas.page_analysis import PageAnalysis
from backend.schemas.page_record import PageRecord


@dataclass(frozen=True)
class EvidenceCheck:
    analysis: PageAnalysis
    total: int
    verified: int
    rejected: int
    dropped_claims: int


def _normalize(value: str) -> str:
    """Normalize evidence text before comparing it with source-page content."""
    return re.sub(r"\s+", " ", value).strip().casefold()


def _evidence_sources(page: PageRecord) -> list[str]:
    """Build the set of source strings that may support analysis claims."""
    # Gather every source-record field that may legitimately support a model claim.
    sources = [
        page.url,
        page.title or "",
        page.meta_description or "",
        page.canonical_url or "",
        page.language or "",
        page.main_text,
        *page.detected_tech,
    ]

    for heading in page.headings:
        sources.extend((heading.text, f"h{heading.level}: {heading.text}"))

    for link_type, links in (
        ("internal link", page.links.internal),
        ("external link", page.links.external),
        ("broken link", page.links.broken),
    ):
        sources.extend(links)
        sources.extend(f"{link_type}: {link}" for link in links)

    for form in page.forms:
        sources.extend((form.action, form.method))
        sources.extend((f"form action={form.action}", f"form method={form.method}"))
        sources.extend(f"form field={field}" for field in form.fields)

    for image in page.images:
        sources.append(image.src)
        if image.alt:
            sources.extend((image.alt, f"image alt text: {image.alt}"))
        else:
            sources.append(f"image missing alt text: {image.src}")

    return [_normalize(source) for source in sources if source.strip()]


def check_analysis_evidence(page: PageRecord, analysis: PageAnalysis) -> EvidenceCheck:
    """Remove claims whose evidence is absent from the source page record."""
    sources = _evidence_sources(page)
    total = verified = rejected = dropped_claims = 0

    def filter_claims(claims):
        """Keep claims only when their evidence can be verified on the source page."""
        nonlocal total, verified, rejected, dropped_claims
        # A claim survives only when at least one evidence string matches source content.
        kept = []
        for claim in claims:
            # Track evidence matches separately for the verification-rate report.
            supported = []
            for evidence in claim.evidence:
                total += 1
                if any(_normalize(evidence) in source for source in sources):
                    supported.append(evidence)
                    verified += 1
                else:
                    rejected += 1
            if supported:
                kept.append(claim.model_copy(update={"evidence": supported}))
            else:
                dropped_claims += 1
        return kept

    filtered = analysis.model_copy(
        update={
            "sections": filter_claims(analysis.sections),
            "functionality": filter_claims(analysis.functionality),
            "issues": filter_claims(analysis.issues),
        }
    )
    validated = PageAnalysis.model_validate(filtered.model_dump())
    return EvidenceCheck(validated, total, verified, rejected, dropped_claims)

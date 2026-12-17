"""Analyzer output contract for one page."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

PageType = Literal[
    "home", "listing", "detail", "article", "form", "contact", "login", "legal", "other"
]
IssueCategory = Literal["seo", "accessibility", "content", "structure", "links"]
IssueSeverity = Literal["high", "medium", "low"]


class EvidenceItem(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    # Each claim must cite one or more strings copied from the source page record.
    evidence: list[str]


class PageSection(EvidenceItem):
    name: str
    summary: str


class PageFunctionality(EvidenceItem):
    description: str


class PageIssue(EvidenceItem):
    category: IssueCategory
    severity: IssueSeverity
    description: str


class PageAnalysis(BaseModel):
    """Validated, evidence-bearing interpretation of a single page record."""

    model_config = ConfigDict(extra="forbid", strict=True)

    page_id: str = Field(min_length=1)
    page_type: PageType
    purpose: str = Field(max_length=200)
    # These ordered collections describe the page's sections and visible interface elements.
    sections: list[PageSection] = Field(default_factory=list)
    # Component labels summarize recurring visible interface elements.
    components: list[str] = Field(default_factory=list)
    # Functional claims and detected issues carry their own evidence references.
    functionality: list[PageFunctionality] = Field(default_factory=list)
    # Issues are limited to the supported categories and severities above.
    issues: list[PageIssue] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)

"""Synthesizer output contract for a whole site."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class InformationArchitectureNode(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    path: str
    label: str
    # Child entries preserve the nested navigation hierarchy returned by synthesis.
    children: list["InformationArchitectureNode"] = Field(default_factory=list)


class ContentField(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: str
    type: str
    required: bool


class ContentType(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: str
    # Fields describe the content model; source_pages trace it to analyzed pages.
    fields: list[ContentField] = Field(default_factory=list)
    source_pages: list[str] = Field(default_factory=list)


class ReusableComponent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: str
    # Page IDs identify where the component was observed.
    used_in: list[str] = Field(default_factory=list)


class Improvement(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    priority: Literal["high", "medium", "low"]
    issue: str
    # Related page IDs keep each recommendation traceable to its source.
    pages: list[str] = Field(default_factory=list)
    suggestion: str
    effort: Literal["low", "medium", "high"]


class Redirect(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    from_: str = Field(alias="from")
    to: str
    reason: str


class SiteSynthesis(BaseModel):
    """Validated site-level model synthesized from page analyses."""

    model_config = ConfigDict(extra="forbid", strict=True, populate_by_name=True)

    site_purpose: str
    audience: str
    # These collections form the site-wide structure and recommendations.
    information_architecture: list[InformationArchitectureNode] = Field(default_factory=list)
    # Content types group observed fields and point back to the pages that support them.
    content_types: list[ContentType] = Field(default_factory=list)
    # Reusable components and recommendations retain their source page references.
    reusable_components: list[ReusableComponent] = Field(default_factory=list)
    improvements: list[Improvement] = Field(default_factory=list)
    # Redirects and open questions remain explicit output collections for owner review.
    redirects: list[Redirect] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)

"""Synthesizer output contract for a whole site."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class InformationArchitectureNode(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    path: str
    label: str
    children: list["InformationArchitectureNode"] = Field(default_factory=list)


class ContentField(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: str
    type: str
    required: bool


class ContentType(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: str
    fields: list[ContentField] = Field(default_factory=list)
    source_pages: list[str] = Field(default_factory=list)


class ReusableComponent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: str
    used_in: list[str] = Field(default_factory=list)


class Improvement(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    priority: Literal["high", "medium", "low"]
    issue: str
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
    information_architecture: list[InformationArchitectureNode] = Field(default_factory=list)
    content_types: list[ContentType] = Field(default_factory=list)
    reusable_components: list[ReusableComponent] = Field(default_factory=list)
    improvements: list[Improvement] = Field(default_factory=list)
    redirects: list[Redirect] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)

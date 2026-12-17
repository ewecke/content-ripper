"""Crawler output contract: extracted facts for one web page."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Heading(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    level: int = Field(ge=1, le=6)
    text: str


class PageLinks(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    internal: list[str] = Field(default_factory=list)
    external: list[str] = Field(default_factory=list)
    broken: list[str] = Field(default_factory=list)


class PageForm(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    action: str
    method: str
    fields: list[str] = Field(default_factory=list)


class PageImage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    src: str
    alt: str | None


class PageRecord(BaseModel):
    """A page record contains extracted data without interpretation."""

    model_config = ConfigDict(extra="forbid", strict=True)

    page_id: str = Field(min_length=1)
    url: str
    status: int = Field(ge=100, le=599)
    title: str | None
    meta_description: str | None
    canonical_url: str | None = None
    language: str | None = None
    headings: list[Heading] = Field(default_factory=list)
    main_text: str
    links: PageLinks
    forms: list[PageForm] = Field(default_factory=list)
    images: list[PageImage] = Field(default_factory=list)
    detected_tech: list[str] = Field(default_factory=list)
    depth: int = Field(ge=0)
    # JSON represents datetimes as strings, so this field permits Pydantic's ISO parsing
    # even though the rest of the model uses strict type validation.
    fetched_at: datetime = Field(strict=False)

    @field_validator("fetched_at")
    @classmethod
    def fetched_at_must_be_timezone_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("fetched_at must include a timezone")
        return value

"""User input contract for starting a crawl."""

from __future__ import annotations

import ipaddress
import re
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.config import get_settings

_LANGUAGE_SUBTAG = re.compile(r"^[A-Za-z0-9]{1,8}$")
# BCP-47 grandfathered tags remain accepted even when they do not follow the modern subtag form.
_GRANDFATHERED_TAGS = {
    "art-lojban",
    "cel-gaulish",
    "en-gb-oed",
    "i-ami",
    "i-bnn",
    "i-default",
    "i-enochian",
    "i-hak",
    "i-klingon",
    "i-lux",
    "i-mingo",
    "i-navajo",
    "i-pwn",
    "i-tao",
    "i-tay",
    "i-tsu",
    "no-bok",
    "no-nyn",
    "sgn-be-fr",
    "sgn-be-nl",
    "sgn-ch-de",
    "zh-guoyu",
    "zh-hakka",
    "zh-min",
    "zh-min-nan",
    "zh-xiang",
}


def _is_bcp47_language_tag(value: str) -> bool:
    """Validate the structural grammar of a BCP-47 language tag."""
    if len(value) > 255:
        return False

    if value.lower() in _GRANDFATHERED_TAGS:
        return True

    parts = value.split("-")
    if not parts or any(not part or not _LANGUAGE_SUBTAG.fullmatch(part) for part in parts):
        return False

    first = parts[0]
    index = 1
    if first.lower() == "x":
        return index < len(parts)

    if not first.isalpha() or not 2 <= len(first) <= 8:
        return False

    if len(first) in (2, 3):
        extlang_count = 0
        while (
            index < len(parts)
            and extlang_count < 3
            and len(parts[index]) == 3
            and parts[index].isalpha()
        ):
            index += 1
            extlang_count += 1
    elif len(first) != 4 and len(first) < 5:
        return False

    if index < len(parts) and len(parts[index]) == 4 and parts[index].isalpha():
        index += 1

    if index < len(parts) and (
        (len(parts[index]) == 2 and parts[index].isalpha())
        or (len(parts[index]) == 3 and parts[index].isdigit())
    ):
        index += 1

    variants: set[str] = set()
    while index < len(parts):
        part = parts[index]
        is_variant = (5 <= len(part) <= 8) or (len(part) == 4 and part[0].isdigit())
        if not is_variant:
            break
        if part.lower() in variants:
            return False
        variants.add(part.lower())
        index += 1

    singletons: set[str] = set()
    while index < len(parts) and len(parts[index]) == 1 and parts[index].lower() != "x":
        singleton = parts[index].lower()
        if singleton in singletons:
            return False
        singletons.add(singleton)
        index += 1
        extension_start = index
        while index < len(parts) and 2 <= len(parts[index]) <= 8:
            index += 1
        if index == extension_start:
            return False

    if index < len(parts) and parts[index].lower() == "x":
        index += 1
        private_start = index
        while index < len(parts) and 1 <= len(parts[index]) <= 8:
            index += 1
        if index == private_start:
            return False

    return index == len(parts)


class CrawlRequest(BaseModel):
    """Validated options supplied by a user before the crawler is started."""

    model_config = ConfigDict(extra="forbid", strict=True)

    url: str
    max_pages: int = Field(
        default_factory=lambda: get_settings().max_pages_default,
        ge=1,
        le=100,
    )
    max_depth: int = Field(default=3, ge=1, le=5)
    render_js: bool = True
    output_language: str | None = None
    authorization_confirmed: Literal[True]

    @field_validator("url")
    @classmethod
    def validate_url_shape(cls, value: str) -> str:
        """Reject malformed, credential-bearing, local, or non-HTTP crawl URLs."""
        if not value or value != value.strip() or any(char.isspace() for char in value):
            raise ValueError("url must be a non-empty URL without surrounding or embedded spaces")

        try:
            parsed = urlsplit(value)
            port = parsed.port
        except ValueError as exc:
            raise ValueError("url must be a valid HTTP or HTTPS URL") from exc

        if parsed.scheme.lower() not in {"http", "https"}:
            raise ValueError("url scheme must be http or https")
        if not parsed.hostname:
            raise ValueError("url must include a hostname")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("url must not include embedded credentials")
        if port is not None and port not in {80, 443}:
            raise ValueError("url port must be 80 or 443")

        hostname = parsed.hostname.rstrip(".").lower()
        if hostname == "localhost" or hostname.endswith(".localhost"):
            raise ValueError("localhost is not an allowed crawl target")

        try:
            address = ipaddress.ip_address(hostname)
        except ValueError:
            return value
        if not address.is_global:
            raise ValueError("url IP address must be globally routable")

        return value

    @field_validator("output_language")
    @classmethod
    def validate_output_language(cls, value: str | None) -> str | None:
        """Require a structurally valid BCP-47 tag for localized output."""
        if value is not None and not _is_bcp47_language_tag(value):
            raise ValueError("output_language must be a valid BCP-47 language tag")
        return value

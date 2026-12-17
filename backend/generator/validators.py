"""Output validation for generated Rebuild Packs."""

from __future__ import annotations

import csv
import io
import json
import re


class PackValidationError(ValueError):
    """Raised when a generated pack is incomplete or has invalid serialized files."""


# Canonical pack artifacts that every successful generation must include.
REQUIRED_FILES = {
    "README.md",
    "REBUILD_BRIEF.md",
    "content-map.html",
    "content-model.md",
    "improvements.md",
    "redirects.csv",
    "run-report.json",
    "sitemap.json",
}
_PLACEHOLDER_PATTERN = re.compile(r"(?<!\\)\{\{\s*[^{}]+\s*\}\}")
_BRIEF_SECTION_PATTERN = re.compile(r"^##\s+(\d{1,2})\.", re.MULTILINE)


def validate_rendered_pack(files: dict[str, str], expected_page_files: set[str]) -> None:
    """Check generated files for missing pages, unsafe paths, and unresolved template markers."""
    missing = REQUIRED_FILES - files.keys()
    if missing:
        raise PackValidationError(f"Generated pack is missing required files: {sorted(missing)}")
    if any(path.lower().endswith(".zip") for path in files):
        raise PackValidationError("Rebuild Packs must contain individual files, not ZIP archives")

    brief = files["REBUILD_BRIEF.md"]
    # Compare numbered brief sections with the required section set.
    section_numbers = {int(number) for number in _BRIEF_SECTION_PATTERN.findall(brief)}
    if section_numbers != set(range(13)):
        raise PackValidationError("REBUILD_BRIEF.md must contain sections 0 through 12")
    without_data_blocks = re.sub(
        r"(?m)^(`{3,}|~{3,})source-data\s*$.*?^\1\s*$",
        "",
        brief,
        flags=re.DOTALL,
    )
    without_code_spans = re.sub(r"(?<!`)`+[^`\n]*`+(?!`)", "", without_data_blocks)
    if _PLACEHOLDER_PATTERN.search(without_code_spans):
        raise PackValidationError("REBUILD_BRIEF.md contains an unfilled template placeholder")

    try:
        json.loads(files["sitemap.json"])
        json.loads(files["run-report.json"])
    except json.JSONDecodeError as exc:
        raise PackValidationError("Generated sitemap or run report is not valid JSON") from exc

    reader = csv.DictReader(io.StringIO(files["redirects.csv"]))
    if reader.fieldnames != ["from", "to", "reason"]:
        raise PackValidationError("redirects.csv must have from, to, and reason columns")
    if any(None in row or any(value is None for value in row.values()) for row in reader):
        raise PackValidationError("redirects.csv contains a malformed row")

    # Derive page Markdown paths from the generated file mapping for completeness checks.
    actual_page_files = {
        path for path in files if path.startswith("pages/") and path.endswith(".md")
    }
    if actual_page_files != expected_page_files:
        raise PackValidationError("Generated page files do not match the supplied page records")

    content_map = files["content-map.html"]
    embedded_data = re.search(
        r'<script type="application/json" id="site-data">(.*?)</script>',
        content_map,
        re.DOTALL,
    )
    if not embedded_data:
        raise PackValidationError("content-map.html is missing its embedded data payload")
    try:
        json.loads(embedded_data.group(1))
    except json.JSONDecodeError as exc:
        raise PackValidationError("content-map.html contains invalid embedded JSON") from exc
    if re.search(r"<(?:script|link|img)[^>]+(?:src|href)=['\"]https?://", content_map, re.I):
        raise PackValidationError("content-map.html must not load external resources")
    if re.search(r"url\(\s*['\"]?https?://", content_map, re.I):
        raise PackValidationError("content-map.html must not load external resources")

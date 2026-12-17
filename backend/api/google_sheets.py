"""Google Sheets OAuth helpers and structured Rebuild Pack export."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable, Iterator, Mapping
from typing import Any
from urllib.parse import quote

import httpx

GOOGLE_SCOPE = "https://www.googleapis.com/auth/drive.file"
SHEETS_API = "https://sheets.googleapis.com/v4"
DRIVE_API = "https://www.googleapis.com/drive/v3"
_SPREADSHEET_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,256}$")
_SOURCE_TEXT_CHUNK_CHARS = 40_000
_SOURCE_TEXT_BATCH_ROWS = 50


class GoogleSheetsExportError(RuntimeError):
    """A user-safe export error; cleanup_failed means an incomplete private sheet may remain."""

    def __init__(self, *, cleanup_failed: bool = False) -> None:
        """Initialize GoogleSheetsExportError with its dependencies and runtime state."""
        self.cleanup_failed = cleanup_failed
        super().__init__("Google Sheets export failed")


def build_tabs(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Convert the private normalized payload to literal cell values."""
    pages = _mapping_list(payload.get("pages"))
    improvements = _mapping_list(payload.get("improvements"))
    content_types = _mapping_list(payload.get("content_types"))
    components = _mapping_list(payload.get("components"))
    redirects = _mapping_list(payload.get("redirects"))

    # Each row collection follows the header and column order of its named spreadsheet tab.
    overview = [
        ["Field", "Value"],
        ["Site", _cell(payload.get("site_name"))],
        ["Source URL", _cell(payload.get("source_url"))],
        ["Generated at", _cell(payload.get("generated_at"))],
        ["Pages", len(pages)],
        ["Improvements", len(improvements)],
    ]
    # Keep page identity and analyzed properties together for row-level traceability.
    page_rows = [
        [
            "Page title",
            "URL",
            "Path",
            "Page type",
            "HTTP status",
            "Depth",
            "Purpose",
            "Confidence",
            "Page ID",
        ]
    ]
    # Accumulate each page's section summaries and functionality descriptions separately.
    sections = [["Page title", "Section", "Summary"]]
    functionality = [["Page title", "Description"]]
    for page in pages:
        title = _cell(page.get("title"))
        page_rows.append(
            [
                title,
                _cell(page.get("url")),
                _cell(page.get("path")),
                _cell(page.get("page_type")),
                page.get("status", ""),
                page.get("depth", ""),
                _cell(page.get("purpose")),
                page.get("confidence", ""),
                _cell(page.get("page_id")),
            ]
        )
        for section in _mapping_list(page.get("sections")):
            sections.append([title, _cell(section.get("name")), _cell(section.get("summary"))])
        for description in _cell_list(page.get("functionality")):
            functionality.append([title, description])

    # These separate tables preserve the normalized recommendation and content-model records.
    improvement_rows = [["Priority", "Issue", "Pages", "Suggestion", "Effort"]]
    for item in improvements:
        improvement_rows.append(
            [
                _cell(item.get("priority")),
                _cell(item.get("issue")),
                ", ".join(_cell_list(item.get("pages"))),
                _cell(item.get("suggestion")),
                _cell(item.get("effort")),
            ]
        )

    # Flatten nested content fields into readable cells while retaining source page IDs.
    type_rows = [["Content type", "Fields", "Source pages"]]
    for item in content_types:
        fields = []
        for field in _mapping_list(item.get("fields")):
            required = "required" if field.get("required") else "optional"
            fields.append(f"{_cell(field.get('name'))} ({_cell(field.get('type'))}, {required})")
        type_rows.append(
            [
                _cell(item.get("name")),
                "; ".join(fields),
                ", ".join(_cell_list(item.get("source_pages"))),
            ]
        )

    # The remaining tab rows retain component, redirect, and complete source-text data.
    component_rows = [["Component", "Used on pages"]]
    component_rows.extend(
        [
            _cell(item.get("name")),
            ", ".join(_cell_list(item.get("used_in"))),
        ]
        for item in components
    )
    # Redirects and complete source text use dedicated tabs with stable column order.
    redirect_rows = [["From", "To", "Reason"]]
    redirect_rows.extend(
        [_cell(item.get("from")), _cell(item.get("to")), _cell(item.get("reason"))]
        for item in redirects
    )
    source_text_rows = [["Page title", "URL", "Part", "Text"]]

    # Keep this tab order stable because it is part of the export contract and user workflow.
    return [
        {"title": "Overview", "values": overview},
        {"title": "Pages", "values": page_rows},
        {"title": "Sections", "values": sections},
        {"title": "Functionality", "values": functionality},
        {"title": "Improvements", "values": improvement_rows},
        {"title": "Content Types", "values": type_rows},
        {"title": "Components", "values": component_rows},
        {"title": "Redirects", "values": redirect_rows},
        {"title": "Source Text", "values": source_text_rows},
    ]


async def create_spreadsheet(
    payload: Mapping[str, Any],
    access_token: str,
    *,
    page_text_loader: Callable[[str], Awaitable[str]],
    transport: httpx.AsyncBaseTransport | None = None,
) -> str:
    """Create and populate a new private spreadsheet, rolling it back on write failure."""
    tabs = build_tabs(payload)
    # Google creates one sheet per tab and freezes its header row during spreadsheet creation.
    sheet_records = [
        {
            "properties": {
                "sheetId": index,
                "title": tab["title"],
                "gridProperties": {"frozenRowCount": 1},
            }
        }
        for index, tab in enumerate(tabs)
    ]
    # The bearer token stays in request headers and is never included in export data or logs.
    headers = {"Authorization": f"Bearer {access_token}"}
    spreadsheet_id: str | None = None

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(20.0, connect=5.0),
        transport=transport,
    ) as client:
        try:
            response = await client.post(
                f"{SHEETS_API}/spreadsheets",
                headers=headers,
                json={
                    "properties": {
                        "title": f"{_cell(payload.get('site_name')) or 'Website'} Rebuild Pack"
                    },
                    "sheets": sheet_records,
                },
            )
            response.raise_for_status()
            response_data = response.json()
            candidate_id = response_data.get("spreadsheetId")
            if not isinstance(candidate_id, str) or not _valid_spreadsheet_id(candidate_id):
                raise GoogleSheetsExportError()
            spreadsheet_id = candidate_id

            # Format tab headers and wide text columns for readable spreadsheet output.
            formatting = []
            for index, tab in enumerate(tabs):
                column_count = max((len(row) for row in tab["values"]), default=1)
                formatting.append(
                    {
                        "repeatCell": {
                            "range": {
                                "sheetId": index,
                                "startRowIndex": 0,
                                "endRowIndex": 1,
                            },
                            "cell": {
                                "userEnteredFormat": {
                                    "textFormat": {"bold": True},
                                    "backgroundColor": {
                                        "red": 0.91,
                                        "green": 0.95,
                                        "blue": 0.92,
                                    },
                                }
                            },
                            "fields": "userEnteredFormat(textFormat,backgroundColor)",
                        }
                    }
                )
                resize_end = 3 if tab["title"] == "Source Text" else column_count
                formatting.append(
                    {
                        "autoResizeDimensions": {
                            "dimensions": {
                                "sheetId": index,
                                "dimension": "COLUMNS",
                                "startIndex": 0,
                                "endIndex": resize_end,
                            }
                        }
                    }
                )
                if tab["title"] == "Source Text":
                    formatting.extend(
                        [
                            {
                                "updateDimensionProperties": {
                                    "range": {
                                        "sheetId": index,
                                        "dimension": "COLUMNS",
                                        "startIndex": 3,
                                        "endIndex": 4,
                                    },
                                    "properties": {"pixelSize": 620},
                                    "fields": "pixelSize",
                                }
                            },
                            {
                                "repeatCell": {
                                    "range": {
                                        "sheetId": index,
                                        "startRowIndex": 1,
                                        "startColumnIndex": 3,
                                        "endColumnIndex": 4,
                                    },
                                    "cell": {
                                        "userEnteredFormat": {
                                            "wrapStrategy": "WRAP",
                                            "verticalAlignment": "TOP",
                                        }
                                    },
                                    "fields": "userEnteredFormat(wrapStrategy,verticalAlignment)",
                                }
                            },
                        ]
                    )
            await _request_with_retry(
                client,
                "post",
                f"{SHEETS_API}/spreadsheets/{quote(spreadsheet_id, safe='')}:batchUpdate",
                headers=headers,
                json={"requests": formatting},
            )

            # Write structured table values as RAW cells to prevent formula interpretation.
            ranges = [
                {
                    "range": f"'{tab['title']}'!A1",
                    "majorDimension": "ROWS",
                    "values": tab["values"],
                }
                for tab in tabs
            ]
            await _request_with_retry(
                client,
                "post",
                f"{SHEETS_API}/spreadsheets/{quote(spreadsheet_id, safe='')}/values:batchUpdate",
                headers=headers,
                json={"valueInputOption": "RAW", "data": ranges},
            )
            await _write_source_text(
                client,
                spreadsheet_id,
                headers,
                _mapping_list(payload.get("pages")),
                page_text_loader,
            )
        except Exception as exc:
            if spreadsheet_id:
                try:
                    cleanup = await client.delete(
                        f"{DRIVE_API}/files/{quote(spreadsheet_id, safe='')}",
                        headers=headers,
                    )
                    if cleanup.status_code not in {200, 204, 404}:
                        raise GoogleSheetsExportError(cleanup_failed=True)
                except Exception as cleanup_exc:
                    raise GoogleSheetsExportError(cleanup_failed=True) from cleanup_exc
            if isinstance(exc, GoogleSheetsExportError):
                raise exc
            raise GoogleSheetsExportError() from exc

    return f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit"


async def _write_source_text(
    client: httpx.AsyncClient,
    spreadsheet_id: str,
    headers: Mapping[str, str],
    pages: list[Mapping[str, Any]],
    page_text_loader: Callable[[str], Awaitable[str]],
) -> None:
    """Write complete page text to ordered rows sized for Google Sheets cells."""
    row_start = 2
    # Buffer source text rows so each API request stays bounded and starts after the header.
    pending_rows: list[list[Any]] = []

    async def flush_rows() -> None:
        """Send buffered rows using the Sheets API batch-update endpoint."""
        nonlocal row_start, pending_rows
        if not pending_rows:
            return
        await _request_with_retry(
            client,
            "post",
            f"{SHEETS_API}/spreadsheets/{quote(spreadsheet_id, safe='')}/values:batchUpdate",
            headers=headers,
            json={
                "valueInputOption": "RAW",
                "data": [
                    {
                        "range": f"'Source Text'!A{row_start}",
                        "majorDimension": "ROWS",
                        "values": pending_rows,
                    }
                ],
            },
        )
        row_start += len(pending_rows)
        pending_rows = []

    for page in pages:
        page_id = _cell(page.get("page_id"))
        if not page_id:
            continue
        page_title = _cell(page.get("title"))
        page_url = _cell(page.get("url"))
        text = await page_text_loader(page_id)
        for part, chunk in enumerate(_split_source_text(text), start=1):
            pending_rows.append([page_title, page_url, part, chunk])
            if len(pending_rows) >= _SOURCE_TEXT_BATCH_ROWS:
                await flush_rows()
    await flush_rows()


def _split_source_text(text: str) -> Iterator[str]:
    """Split at paragraph boundaries where possible, without losing source characters."""
    start = 0
    while start < len(text):
        end = min(start + _SOURCE_TEXT_CHUNK_CHARS, len(text))
        if end < len(text):
            paragraph_break = text.rfind("\n\n", start, end)
            if paragraph_break > start and paragraph_break + 2 <= end:
                end = paragraph_break + 2
            else:
                line_break = text.rfind("\n", start, end)
                if line_break > start:
                    end = line_break + 1
        yield text[start:end]
        start = end


async def _request_with_retry(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    **kwargs: Any,
) -> httpx.Response:
    """Retry transient Google API failures with a bounded backoff."""
    for attempt in range(3):
        try:
            response = await client.request(method, url, **kwargs)
        except httpx.HTTPError:
            if attempt == 2:
                raise
            await asyncio.sleep(0.25 * (2**attempt))
            continue
        if response.status_code not in {429, 500, 502, 503, 504}:
            response.raise_for_status()
            return response
        if attempt == 2:
            response.raise_for_status()
        await asyncio.sleep(0.25 * (2**attempt))
    raise GoogleSheetsExportError()


def _valid_spreadsheet_id(value: str) -> bool:
    """Validate the spreadsheet identifier returned by Google."""
    return bool(_SPREADSHEET_ID_PATTERN.fullmatch(value))


def _mapping_list(value: Any) -> list[Mapping[str, Any]]:
    """Convert API row mappings into ordered value lists."""
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, Mapping)]


def _cell_list(value: Any) -> list[str]:
    """Convert a row into Google Sheets cell objects."""
    if not isinstance(value, list):
        return []
    return [_cell(item) for item in value if item is not None]


def _cell(value: Any) -> str:
    """Build one Google Sheets cell value with the requested format."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return str(value)

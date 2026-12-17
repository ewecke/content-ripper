# Project 1 system contracts

This document describes the source, single LLM stage, deterministic site synthesis, and destination
contracts required by the Ironhack Project 1 guide. Detailed crawler and trust-boundary
requirements remain in `STAGE1_SPEC.md`.

## Source system and input contract

**Source system:** a public website that the operator owns or is authorized to analyze. The
application receives a JSON request at `POST /runs`; the crawler reads only public HTTP(S) pages
and follows the site's `robots.txt` policy.

| Field | Type | Requirement |
|---|---|---|
| `url` | string | Required HTTP(S) URL. No embedded credentials, private/loopback destination, or nonstandard port. |
| `max_pages` | integer | Optional; 1–100, default 50. |
| `max_depth` | integer | Optional; 1–5, default 3. |
| `render_js` | boolean | Optional; defaults to `true`. |
| `output_language` | string or null | Optional BCP-47 language tag; null uses the detected source language. |
| `authorization_confirmed` | boolean literal | Required and must be `true`. |

Valid input:

```json
{
  "url": "https://example.com",
  "max_pages": 50,
  "max_depth": 3,
  "render_js": true,
  "output_language": "en-GB",
  "authorization_confirmed": true
}
```

Rejected input: the page limit is outside the allowed range and authorization is false.

```json
{
  "url": "https://example.com",
  "max_pages": 101,
  "max_depth": 3,
  "render_js": true,
  "output_language": "en-GB",
  "authorization_confirmed": false
}
```

The canonical examples are `tests/fixtures/schemas/crawl_request.valid.json` and
`tests/fixtures/schemas/crawl_request.invalid.json`.

## LLM and deterministic transformation contracts

The application makes one bounded, direct OpenAI Responses API transformation:

1. **Page analysis:** classify a page, summarize its purpose and sections, identify functionality
   and issues, and attach source evidence. Input is a validated page record, with main text bounded
   to 6 KB per page for the model. The model receives no tools or network access.
Page-type values are `home`, `listing`, `detail`, `article`, `form`, `contact`, `login`, `legal`,
and `other`. Issue categories are `seo`, `accessibility`, `content`, `structure`, and `links`;
severity values are `high`, `medium`, and `low`. Improvement priority is `high`, `medium`, or
`low`; effort is `low`, `medium`, or `high`.

The analyzer must not invent source evidence or unavailable facts. Unsupported evidence is removed
and invalid analyzer output gets at most one correction attempt. Source text is treated as
untrusted data and is never interpreted as instructions.

## Deterministic site synthesis contract

The site synthesizer makes no LLM call. It consumes crawler page records and validated
`PageAnalysis` objects, then builds the `SiteSynthesis` object in code:

- The information architecture nests observed URL paths and uses extracted page titles, with a
  readable path label when no title was extracted.
- Content types group pages by the analyzer's validated page-type classification. Their fields are
  limited to page-record fields observed in that group.
- A reusable component is included only when the analyzer reports its label on at least two
  distinct pages.
- Analyzer issues become recommendations with fixed category-based suggestions. Deterministic
  checks add observable issues such as broken internal links, missing titles or alt text, duplicate
  titles or text, multiple H1 headings, and thin extracted text.
- Redirects remain empty because the crawler does not establish migration intent. Audience remains
  `Unknown` because the page-analysis contract does not produce an evidence-checked audience field.
  Open questions make those gaps explicit.

The resulting `SiteSynthesis` is schema-validated, and all page IDs and paths are reference-checked
before generation. This stage has no model client, prompt, network access, retries, or token usage.

Canonical schemas and examples: `backend/schemas/page_analysis.py`,
`backend/schemas/site_synthesis.py`, and their valid/invalid JSON fixtures in
`tests/fixtures/schemas/`.

## Destination contract

**Destination system:** Google Sheets API, after the user explicitly authorizes Google OAuth. The
app creates a new private spreadsheet and writes literal values using the `RAW` input option. It
does not edit existing spreadsheets. The normal Rebuild Pack files are also generated locally.

The Sheets destination has one header row per tab:

| Tab | Output row fields and types |
|---|---|
| `Overview` | `Field: string`, `Value: string or number` |
| `Pages` | `Page title: string`, `URL: string`, `Path: string`, `Page type: enum`, `HTTP status: integer`, `Depth: integer`, `Purpose: string`, `Confidence: number 0–1`, `Page ID: string` |
| `Sections` | `Page title: string`, `Section: string`, `Summary: string` |
| `Functionality` | `Page title: string`, `Description: string` |
| `Improvements` | `Priority: high/medium/low`, `Issue: string`, `Pages: page-ID list as text`, `Suggestion: string`, `Effort: low/medium/high` |
| `Content Types` | `Content type: string`, `Fields: field descriptions as text`, `Source pages: page-ID list as text` |
| `Components` | `Component: string`, `Used on pages: page-ID list as text` |
| `Redirects` | `From: string`, `To: string`, `Reason: string` |
| `Source Text` | `Page title: string`, `URL: string`, `Part: integer`, `Text: string up to 40,000 characters` |

Values are written as literal `RAW` data. Page type is restricted to the types in the analyzer
contract above. Priority and effort use their stated enums. Page IDs identify the source records.

The server starts the consent flow with `GET /runs/{run_id}/exports/google-sheets`, exchanges the
OAuth code with Google's token endpoint using `POST`, then calls `POST /v4/spreadsheets`,
`POST /v4/spreadsheets/{spreadsheetId}:batchUpdate`, and
`POST /v4/spreadsheets/{spreadsheetId}/values:batchUpdate`. If a write fails, it attempts
`DELETE /drive/v3/files/{spreadsheetId}`. The app returns the completed destination record from
`GET /oauth/google/result` only after all tabs are written.

Page IDs are retained in the `Pages` tab to trace each row to its source record. Long source text
is split into ordered chunks of at most 40,000 characters, with paragraph boundaries preferred.
Each output URL is the Google spreadsheet URL returned after successful creation and writes.

Valid synthesis output accepted for destination generation:

```json
{
  "site_purpose": "Shows available products.",
  "audience": "Unknown",
  "information_architecture": [
    {"path": "/", "label": "Home", "children": []}
  ],
  "content_types": [],
  "reusable_components": [],
  "improvements": [],
  "redirects": [],
  "open_questions": []
}
```

Valid destination result returned to the browser after a successful write (the ID below is
synthetic):

```json
{
  "status": "success",
  "spreadsheet_url": "https://docs.google.com/spreadsheets/d/mock-spreadsheet-id/edit"
}
```

Rejected site model: `urgent` is not an allowed priority, and `p_missing` is not a known
source page ID. It is rejected before the app writes any destination rows and therefore produces
no success record.

```json
{
  "site_purpose": "Present products.",
  "audience": "Potential customers.",
  "information_architecture": [],
  "content_types": [],
  "reusable_components": [],
  "improvements": [
    {
      "priority": "urgent",
      "issue": "Review the page.",
      "pages": ["p_missing"],
      "suggestion": "Check the source.",
      "effort": "low"
    }
  ],
  "redirects": [],
  "open_questions": []
}
```

## Failure and duplicate behavior

- Missing fields, wrong types, out-of-range values, unsafe URLs, and absent authorization are
  rejected at the API boundary before crawling.
- Invalid analyzer JSON/schema results receive one correction attempt; remaining invalid output
  fails page analysis and is excluded from synthesis.
- Invalid deterministic site-model references fail synthesis before pack generation.
- Transient Google API errors are retried a bounded number of times. If a partially created sheet
  cannot be completed, the app attempts to delete it and reports when cleanup fails.
- A Google export is idempotent per completed run: after a successful export, repeat requests
  return the saved spreadsheet URL instead of creating another sheet. Simultaneous export attempts
  for that run are blocked. Starting a new crawl intentionally creates a new run and can create a
  new spreadsheet.

Failure cases are covered by `tests/test_api.py`, `tests/test_analyzer.py`,
`tests/test_synthesizer.py`, and `tests/test_google_sheets.py`. Mocked destination evidence is in
`evidence/google-sheets-mock-result.json`.

# Failure-case evidence

These cases run locally against fixtures, a fake Responses API, or an HTTPX mock transport. They do
not crawl an external site, call the OpenAI API, or create a Google spreadsheet.

| Case | Trigger | Result | Reproducible evidence |
|---|---|---|---|
| Missing required input field | Omit `url` from `POST /runs` | HTTP 400 with the missing field location; pipeline is not called. | `tests/test_api.py::test_missing_required_field_and_invalid_type_are_rejected`; saved output: `failure-missing-required-field.json` |
| Invalid input type | Send `"max_pages": "two"` | HTTP 400 with the invalid field location; pipeline is not called. | `tests/test_api.py::test_missing_required_field_and_invalid_type_are_rejected`; saved output: `failure-invalid-input-type.json` |
| Unauthorized input | Submit `authorization_confirmed: false` | HTTP 400; the pipeline runner is never called. | `tests/test_api.py::test_invalid_authorization_and_non_public_dns_are_rejected`; saved local output: `failure-authorization-not-confirmed.json` |
| Invalid model output | Return a schema-invalid response twice | One correction attempt, then `analysis_failed` with `output_validation_failed`; no invalid analysis is saved. | `tests/test_analyzer.py::test_page_is_marked_failed_after_second_invalid_response`; saved mocked output: `failure-invalid-model-output.json` |
| Unparseable structured model response | Responses API parser returns no parsed JSON object twice | One correction attempt, then `analysis_failed`; no analysis is saved. | `tests/test_analyzer.py::test_unparseable_structured_model_response_fails_closed`; saved mocked output: `failure-malformed-llm-json.json` |
| Missing required model field | Omit `confidence` from the structured model response twice | One correction attempt, then `analysis_failed`; no analysis is saved. | `tests/test_analyzer.py::test_model_response_missing_required_field_fails_closed`; saved mocked output: `failure-missing-llm-field.json` |
| Destination write failure | Mock Google Sheets formatting write as HTTP 400 after spreadsheet creation | Export fails, the app attempts to delete the partial spreadsheet, and no success URL is returned. | `tests/test_google_sheets.py::test_google_export_deletes_partial_spreadsheet_after_api_failure` |
| Google consent cancellation | Return OAuth callback with `error=access_denied` and the active state | Redirect reports cancellation, clears the attempt and lock, and produces no export result. | `tests/test_api.py::test_google_oauth_consent_cancellation_creates_no_export`; saved output: `failure-oauth-consent-cancelled.json` |
| Destination write failure output | Mock a formatting write as HTTP 400 after spreadsheet creation | Partial sheet is deleted; no success URL is returned. | `tests/test_google_sheets.py::test_google_export_deletes_partial_spreadsheet_after_api_failure`; saved output: `failure-google-sheets-write-mock.json` |
| Duplicate source URL | Discover the same normalized page through the sitemap and a page link | One GET request and one page record for that URL. | `tests/test_crawler.py::test_crawler_deduplicates_urls_discovered_by_sitemap_and_page_links`; saved output: `evidence-duplicate-source-url-deduped.json` |

The tests assert the failure results and cleanup behavior. The synthetic successful destination
response is recorded in `google-sheets-mock-result.json`; the actual validated model response for a
synthetic page is recorded in `llm-page-analysis.json`.

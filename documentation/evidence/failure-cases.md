# Failure-case evidence

These cases run locally against fixtures or an HTTPX mock transport. They do not crawl an external
site, call the OpenAI API, or create a Google spreadsheet.

| Case | Trigger | Expected result | Reproducible evidence |
|---|---|---|---|
| Unauthorized input | Submit `authorization_confirmed: false` | HTTP 400; the pipeline runner is never called. | `tests/test_api.py::test_invalid_authorization_and_non_public_dns_are_rejected` |
| Invalid model output | Return a schema-invalid response twice | One correction attempt, then `analysis_failed` with `output_validation_failed`; no invalid analysis is saved. | `tests/test_analyzer.py::test_page_is_marked_failed_after_second_invalid_response` |
| Destination write failure | Mock Google Sheets formatting write as HTTP 400 after spreadsheet creation | Export fails, the app attempts to delete the partial spreadsheet, and no success URL is returned. | `tests/test_google_sheets.py::test_google_export_deletes_partial_spreadsheet_after_api_failure` |

The tests assert the failure results and cleanup behavior. The synthetic successful destination
response is recorded in `google-sheets-mock-result.json`; the actual validated model response for a
synthetic page is recorded in `llm-page-analysis.json`.

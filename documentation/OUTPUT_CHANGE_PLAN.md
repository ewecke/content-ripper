# Output Change Plan

## Purpose

Plan the next improvements to how users review, download, and reuse a generated Rebuild Pack. The pack remains a set of individual files. ZIP download and Google Sheets export are delivery options; neither adds a ZIP or spreadsheet file to the generated pack itself.

## Current output baseline

- Human-facing page labels use the page title, with the stable `page_id` retained for traceability.
- The content map loads the selected page's complete extracted text on demand; page Markdown files render it as escaped paragraphs.
- Text extraction retains block and paragraph breaks up to the existing 5 MB HTTP response limit per page. The LLM analysis input remains bounded to 6 KB per page.
- The results page lists and downloads each generated file individually.
- Run routes are now scoped to a signed, HttpOnly browser-session cookie. The app still has no account identity, so keep the service on loopback or a trusted private network.

## Implementation status

- ZIP download is implemented as an on-demand response built from registered generated files; it does not alter the pack file list.
- Google Sheets export is implemented as an optional OAuth flow and writes structured tabs plus a chunked **Source Text** tab to a new private spreadsheet. Configure Google OAuth credentials and enable the Sheets and Drive APIs to use it. One spreadsheet is persisted per completed run; repeat requests reuse it.
- Complete extracted text remains in the generated page Markdown, is loaded by the sandboxed map through an authenticated parent bridge, and is fetched from the run's private page records for Sheets export.
- Mocked contract checks cover tab writes, source-text chunking, API failure cleanup, and repeated export reuse. A live Google account walkthrough remains to be completed.

## Plan A: Download the pack as a ZIP

### User experience

Add a primary **Download pack (.zip)** action to the completed-run results page. Keep individual file downloads available for users who only need selected files. Disable the ZIP action until the run is complete and the file list has loaded. Report a useful error if the run has expired or the archive cannot be prepared.

### Backend implementation

1. Add a run-scoped download route, such as `GET /runs/{run_id}/archive`, that returns `application/zip` with a safe attachment filename.
2. Build the archive from the run manager's registered generated-file allowlist. Reuse its run and file validation; never accept archive paths from the request.
3. Store files under their relative pack paths inside the archive (including `pages/`). Reject symlinks and paths that resolve outside the run's output directory.
4. Create the archive on demand in a bounded temporary or spooled file and remove it after the response. Do not persist it in `output/`, add it to `/files`, or relax the generator's no-ZIP validation rule.
5. Set a stable, sanitized filename and `Content-Disposition: attachment`; return the existing run/file not-found response for missing or expired runs.
6. Apply the same authentication and run-ownership checks as individual downloads before enabling this for a network-accessible deployment.

### Frontend implementation

1. Add the ZIP action alongside the “Pack files” heading, with text that makes clear it downloads all files.
2. Call the archive route for the current run and trigger a browser download. Keep file-by-file links unchanged.
3. Show loading and failure states, and do not expose a stale ZIP action after starting a new run.

### Acceptance criteria

- The downloaded archive opens successfully and contains exactly the files listed for that run, preserving their directory structure and bytes.
- It contains no files from another run, symlinks, private metadata, or an archive nested inside itself.
- Expired, unknown, and unauthorized run IDs cannot download an archive.
- The generated file list and pack snapshots remain unchanged; the ZIP is a delivery response only.
- Tests cover archive contents, relative paths, safe filename/headers, empty or expired runs, and run isolation.

## Plan B: Upload a structured pack export to Google Sheets

### Scope and spreadsheet layout

Create a **new private spreadsheet** owned by the user's Google account for each export. Do not edit an existing spreadsheet or change its sharing settings. Keep the Markdown, HTML, JSON, and CSV pack available through individual downloads and the ZIP action; Sheets provides structured summaries and a separate source-text tab.

Create these tabs with a header row and frozen header row:

| Tab | Row shape and key columns |
| --- | --- |
| Overview | One key/value row per site attribute: site name, source URL, generation time, page count, and improvement count. |
| Pages | One row per page: page title, URL, path, page type, HTTP status, depth, purpose, confidence, and stable page ID for traceability. |
| Sections | One row per observed page section: page title, section name, and summary. |
| Functionality | One row per observed function: page title and description. |
| Improvements | One row per recommendation: priority, issue, affected page titles, suggestion, and effort. |
| Content Types | One row per content type: name, fields, and source page titles. |
| Components | One row per reusable component: name and page titles where it appears. |
| Redirects | One row per redirect: from, to, and reason. |
| Source Text | One ordered row per page-text chunk: page title, URL, part number, and extracted text. Keep text cells below 40,000 characters and split at paragraph boundaries where possible. |

Use page titles as the human-facing page labels and retain page IDs only as traceability fields. Include the complete extracted main text in the private **Source Text** tab; do not export raw HTML.

### Authorization and API design

1. Require application authentication and per-run ownership before adding this feature to a deployed service. Bind the OAuth state and callback to the signed-in user and the specific completed run.
2. Add a **Send to Google Sheets** action. Start a Google OAuth authorization-code flow on the backend with anti-CSRF `state` and PKCE; return to a registered callback after the user grants consent.
3. Request only `https://www.googleapis.com/auth/drive.file`, which Google recommends for access to files created or explicitly used by the app. Do not request access to all spreadsheets or Drive files. Do not store refresh tokens in the first version; perform the export during the user-authorized action and discard short-lived credentials afterward.
4. Enable the Sheets API in the Google Cloud project and register the production and local callback URLs. Exchange the authorization code on the backend and call the Sheets API server-side. Keep OAuth client credentials in backend environment configuration or a deployment secret store, never in frontend code, URLs, or logs.
5. Create the spreadsheet with `spreadsheets.create`, create/format tabs with `spreadsheets.batchUpdate`, and write tabular values in batches with `spreadsheets.values.batchUpdate`. Use the returned spreadsheet ID to build the result link.
6. Use the API's `RAW` value input mode for every cell so text from a crawled site is treated as literal text, not interpreted as a formula. Write only validated, sanitized pack data.
7. Return the spreadsheet URL to the frontend only after all tabs and values have been written. Keep the document private under the user's Google Drive defaults; never make it public or share it automatically. If creation succeeds but a later write fails, attempt to delete the app-created spreadsheet with the authorized `drive.file` access; if cleanup also fails, report that clearly without presenting the export as successful.
8. Handle denied consent, revoked/expired credentials, Google API errors, and quota responses with a recoverable UI message. Retry transient rate-limit/server errors with bounded backoff; do not retry permission or validation failures.
9. Keep the normalized summary payload outside the public `output/` directory and `/files` listing. Load source text from the owner-scoped run records after OAuth consent rather than duplicating it in the export manifest. Apply the same run retention and deletion policy.

### Frontend implementation

1. Add **Send to Google Sheets** to completed-run actions, separate from the ZIP download.
2. Explain that Google authorization is required and that the action creates a new private spreadsheet. Begin the redirect only after an explicit click.
3. After the callback, show a success link to the new spreadsheet. Display distinct messages for user cancellation, missing authorization, expired run, and temporary Google API failure.
4. Preserve the existing pack download actions regardless of whether the user connects Google.

### Acceptance criteria

- A user can authorize the requested narrow scope, export one completed run, and open a new private spreadsheet with every tab and row mapped to the documented schema.
- No access token, authorization code, client secret, or refresh token is exposed to the browser or logs. The selected page's text is returned only to its owner-scoped content map; source text is included in generated page Markdown and, after consent, the private Google spreadsheet.
- Text beginning with formula characters remains literal cell content.
- OAuth state mismatch, cross-user run access, denied consent, and Google API errors do not create or expose a partial success link.
- Tests cover OAuth callback state/PKCE handling, scope, export mapping, empty optional sections, literal cell values, API failures, run ownership, and retention cleanup. Use mocked Google endpoints in automated tests and a dedicated test account for a manual end-to-end check.
- Before public release, complete the applicable Google OAuth consent configuration and verification requirements for the published app and requested scope.

## Suggested delivery order

1. For any network-accessible deployment, add account identity and durable session/run ownership; the current browser session is anonymous and in-process.
2. Complete automated checks and a browser walkthrough for ZIP download.
3. Configure the Google Cloud project, OAuth client, and registered callback URL; then complete the Google Sheets export walkthrough with a dedicated test account.
4. Complete security review and applicable Google consent verification before public deployment.

## References

- [Google Sheets API scopes](https://developers.google.com/workspace/sheets/api/scopes)
- [Create a spreadsheet](https://developers.google.com/workspace/sheets/api/reference/rest/v4/spreadsheets/create)
- [Batch update spreadsheet values](https://developers.google.com/workspace/sheets/api/reference/rest/v4/spreadsheets.values/batchUpdate)
- [Read and write cell values](https://developers.google.com/workspace/sheets/api/guides/values)
- [OAuth 2.0 for web server applications](https://developers.google.com/identity/protocols/oauth2/web-server)

# Stage 8 security review

Review date: 2026-12-17. Scope: the crawler, LLM boundary, run API, generated files, dependencies,
local container configuration, ZIP delivery, and Google Sheets export. This review uses the trust
boundaries in `STAGE1_SPEC.md`. The Google export has mocked contract coverage and a per-run saved
result. A user-provided screenshot documents a successful live spreadsheet export on 2026-12-17;
live consent-cancellation and Google API failure scenarios remain unverified.

## Findings and controls

| Boundary / asset | Finding | Current control and evidence | Remaining action |
|---|---|---|---|
| User URL → crawler | SSRF and DNS rebinding | HTTP(S)-only URLs, public DNS answers, IP-pinned requests, per-hop checks, redirect restrictions, body/time limits; covered by crawler/API tests. | Keep the crawler behind the app; review any new network path. |
| Target HTML → LLM | Prompt injection and unsupported claims | Site text is delimited as data; model has no tools; structured outputs are validated and evidence checked; prompt-injection fixture tests pass. | None for current scope. |
| LLM output → files/browser | HTML/script injection | Jinja autoescaping, script-safe JSON, no remote map assets, output validation; hostile-content tests pass. Content-map preview runs in a sandboxed iframe with a restrictive CSP. | Keep generated output as untrusted data. |
| Browser/API responses | Missing security headers | CSP, `nosniff`, same-origin framing, referrer policy, permissions policy, and CORP are added; API tests assert headers. HSTS is set when the application sees HTTPS. | Configure HSTS at the TLS proxy if TLS terminates before FastAPI. |
| API runs and files | **High for public deployment: browser sessions are anonymous bearer credentials, with no account identity or shared session store.** | Signed 7-day HttpOnly/SameSite=Lax cookies scope run status, SSE, file, archive, and deletion routes to the creating browser session; ownership mismatches return not-found. ZIP archives use only registered files and are size-limited. | Keep loopback/private-only. Before public deployment, add account authentication and shared durable run/session storage; review cookie forwarding, TLS, CSRF, and multi-worker behavior. |
| Google Sheets export | OAuth callback and complete extracted page text cross into the user's Google Drive after consent. | State and PKCE bind the callback to the browser session; only `drive.file` is requested; tokens stay server-side; values use `RAW`; the private summary manifest excludes page text; the exporter reads text from owner-scoped run records and writes ordered, bounded chunks to a new private spreadsheet. The spreadsheet URL is persisted under the run's private directory; repeat exports reuse it and active duplicates are blocked. Mock tests cover writes, chunking, failure cleanup, and per-run reuse. A screenshot shows a live exported workbook and its tabs in `evidence/google-sheets-export.png`. | Exercise consent cancellation and Google API write failure against a live test account if release evidence requires those cases. |
| Content map text loading | A sandboxed map requests a selected page's extracted text. | The parent accepts messages only from its map iframe, validates message shape and page ID, requests text through the owner-scoped API route, and returns it to that iframe. The map inserts the response as a text node; the iframe sandbox and restrictive CSP remain enabled. | Add browser-level checks for the message bridge, run ownership, unknown page IDs, and text rendering. |
| Rate limiter | Counters are in process memory and keyed by peer IP. | One-process local Compose deployment; global job queue/concurrency limits. | For multiple workers/instances, use a shared limiter. Behind a proxy, configure trusted client IP handling before relying on IP limits. |
| Run data | Public source content and generated records remain on disk for up to 7 days. | Explicit delete endpoint, scheduled cleanup, Docker named volume. | Protect and back up the volume according to the operator's retention needs. |
| Dependencies | pytest 8.4.2 was reported vulnerable by `uv audit`. | Updated the development constraint and lockfile to pytest 9.2.0. `uv audit` now reports no known issues. Frontend `npm audit` reports zero vulnerabilities; all 68 packages have verified registry signatures and 39 have attestations. `frontend/.npmrc` blocks dependency lifecycle scripts, and a clean offline install/build passed. | Re-run both native audits before each release. |
| Secrets | `.env` is ignored and excluded from the Docker build context. | No credential value is emitted by the API or stored in the frontend. | Repository history could not be scanned because this workspace has no accessible Git repository metadata. |

## Verification

- `uv audit`: no known vulnerabilities or adverse project statuses after updating pytest to 9.2.0.
- `npm audit --audit-level=high`: 0 known vulnerabilities.
- `npm audit signatures`: all 68 frontend packages have verified registry signatures; 39 have attestations.
- A temporary clean install using `npm ci --offline` honored `ignore-scripts=true` and built successfully.
- `pytest`: 111 tests pass, covering URL safety, authorization declaration, robots handling, rate limiting, prompt
  injection, generated HTML escaping, file scoping, path traversal, response headers, mocked Sheets export,
  failure cleanup, and per-run export reuse.
- `eval/run_eval.py`: local mock checks only; it makes no public site requests or model calls.
- Docker Compose binds to `127.0.0.1` by default. The runtime uses a custom Debian Bookworm image,
  installs Playwright's browser dependencies, runs as a non-root user, and has a read-only root
  filesystem, a writable data volume, and a temporary filesystem for browser files.
- A source scan found no OpenAI API-key-shaped strings. `.env*` files were excluded from the scan;
  the real `.env` is excluded from Docker context. Git history could not be inspected here.
- A single synthetic page was analyzed by the configured model; its validated response and token
  usage are recorded in `documentation/evidence/llm-page-analysis.json`. No actual website was
  crawled for this check.
- Google Sheets export has mocked API tests and a synthetic destination fixture. The user-provided
  screenshot at `evidence/google-sheets-export.png` documents a successful live export with the
  `Source Text` tab visible. Live consent cancellation and provider write failure have not been
  demonstrated.

## Deployment decision

The app is suitable for local use and review. The public deployment checkpoint remains blocked by
the lack of account authentication and durable run/session ownership, the absence of a selected
host, and remaining OAuth failure-path review. The current Compose file intentionally exposes only
loopback.

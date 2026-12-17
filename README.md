# Rebuild Pack Generator

The Rebuild Pack Generator turns an authorized public website URL into evidence-grounded
documentation for people and AI coding tools. Each output is an individual file. The product does
not access authenticated areas, analyze backend systems, or generate the rebuilt website's code.

## Architecture

```mermaid
flowchart LR
    U[URL and authorization] --> API[FastAPI validation and run manager]
    API --> C[Crawler: robots, DNS pinning, extraction]
    C --> P[Page records]
    P --> A[GPT-6 Luna page analyzer]
    A --> V[Schema and evidence validation]
    V --> S[Deterministic site synthesis]
    S --> G[Deterministic pack generator]
    G --> F[Brief, page docs, map, model, recommendations]
    F --> UI[React progress and downloads]
    UI -->|files or ZIP| D[Download to browser]
    UI -->|user authorizes export| O[Google OAuth]
    O -->|authorization code| API
    API -->|create spreadsheet and write tabs| SH[Google Sheets API]
    API -. cleanup on failed export .-> DR[Google Drive API]
    SH -->|spreadsheet link| UI
```

## How a run works

1. The form requires a public HTTP(S) URL and confirms that the operator is authorized to crawl it.
2. The API rejects unsafe destinations and puts the run into a bounded background queue.
3. The crawler follows `robots.txt`, limits request speed, pins public DNS results, and records
   observable page data.
4. GPT-6 Luna analyzes each page. The backend validates structured output and checks claims
   against page evidence. Deterministic code then groups the validated analyses into a site model;
   it makes no LLM call.
5. Deterministic templates generate individual Markdown/JSON/CSV files and an interactive HTML
   content map. The map loads the selected page's full text through the app; page Markdown files
   include the extracted text for offline reading. The browser can download files individually or
   as a ZIP, and can authorize a structured export to a new private Google spreadsheet.

## System contracts at a glance

- **Input:** `POST /runs` accepts JSON with `url`, `max_pages` (1–100), `max_depth` (1–5),
  `render_js`, optional BCP-47 `output_language`, and required `authorization_confirmed: true`.
  Unsafe URLs and invalid types or ranges are rejected before crawling.
- **LLM:** the page analyzer returns a constrained page type, purpose, sections, functionality,
  issues and confidence. Claims require evidence from the source. This is the app's only LLM stage.
  Deterministic site synthesis combines validated analyses and page records into the information
  architecture and recommendations, then validates every page reference before generation.
- **Destination:** generated Rebuild Pack files are available locally. After explicit Google
  consent, the Sheets API creates a private spreadsheet with `Overview`, `Pages`, `Sections`,
  `Functionality`, `Improvements`, `Content Types`, `Components`, `Redirects`, and `Source Text`
  tabs. Repeating an export for the same run returns its saved spreadsheet instead of creating a
  duplicate.
- **Traceability:** page IDs connect analysis and exported page rows to source page records.
  Complete extracted text is retained for outputs (up to the existing 5 MB HTTP response limit per
  page); the LLM receives at most 6 KB per page.

Full field schemas, allowed values, valid/rejected examples, API row types, and failure behavior
are in [the system contracts](documentation/contracts.md).

## Local development

Requirements: Python 3.12, [uv](https://docs.astral.sh/uv/), Node.js 20 or newer, npm, and Chromium
for JavaScript-rendered pages.

```bash
uv sync --locked
uv run playwright install chromium
cp .env.example .env
```

Set `OPENAI_API_KEY` in `.env` to use model-backed runs. The default model is `gpt-6-luna`; set
`OPENAI_MODEL` to override it. Keep the key in the backend environment. Never commit `.env`.
Set `SESSION_SECRET` to a unique random value of at least 32 bytes to keep a stable cookie signing
key; a blank value generates a temporary secret. Runs are scoped to the browser session that
created them. The current in-memory run registry still means a process restart makes existing runs
unavailable.

To enable Google Sheets export, enable the Sheets API and Drive API in a Google Cloud project and
configure an OAuth client with application type **Web application**. For local development and
Docker, register this exact authorized redirect URI:
`http://localhost:8000/oauth/google/callback`. It must match `GOOGLE_OAUTH_REDIRECT_URI`. Set up
the OAuth consent screen and add the Google account used for local testing as a test user while the
app is in testing mode. Then set
`GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET`, and `GOOGLE_OAUTH_REDIRECT_URI` in `.env`.
The integration requests the `drive.file` scope and creates a new private spreadsheet; it does not
read or edit existing spreadsheets. Keep the client secret in the backend environment. The export
includes structured page, section, functionality, recommendation, content type, component, and
redirect tabs, plus a **Source Text** tab containing the complete extracted main text. Text is
uploaded only after the user authorizes the export; long source text is split into ordered blocks.
Each completed run is exported at most once; repeating the export reuses its saved private
spreadsheet URL.
Generated page Markdown files and the content map display the extracted text in readable paragraphs.
The analyzer still receives at most 6 KB of main text per page.

Google Sheets is optional. A Google Cloud project and OAuth client are not required to run the
application or download the Rebuild Pack.

Run the API and React interface in two terminals:

```bash
uv run uvicorn backend.api.app:app --reload
cd frontend && npm ci && npm run dev
```

The interface is at `http://localhost:5173`. Vite proxies requests to the API at
`http://localhost:8000`. For a production build, `cd frontend && npm run build`; FastAPI serves
`frontend/dist/` when it exists.

On Linux, if Playwright reports missing Chromium system libraries, install them with
`uv run playwright install --with-deps chromium` (this may require administrator permissions).

### First run

1. Start both development commands above, or start the Docker Compose service below.
2. Open `http://localhost:5173` for development or `http://localhost:8000` for Docker.
3. Enter a public URL for a site you own or are authorized to analyze, leave the authorization box
   checked, and submit the crawl.
4. Wait for the completed status. Download individual files or choose **Download pack (.zip)**.
   To use Sheets, choose **Send to Google Sheets** and approve the Google consent screen.

The project uses synthetic local fixtures for offline checks. Run `uv run pytest` for the Python
suite, `uv run ruff check backend tests` and `uv run black --check backend tests` for Python style,
and `cd frontend && npm ci && npm run build` for the interface build. These commands do not crawl a
public website or call the OpenAI or Google APIs.

## Docker Compose

Copy `.env.example` to `.env`, add the model key, then run:

```bash
docker compose up --build
```

The local container is available at `http://localhost:8000`. It binds to loopback, runs as a
non-root user, uses a read-only root filesystem, and stores run data in a named volume. The volume
retains data across container restarts; the application deletes expired runs after 7 days.

## Evaluation

Run the offline evaluator against the three checked-in, locally mocked sites:

```bash
uv run python -m eval.run_eval --output eval/results.json
```

It does not call the model or the public internet. To score completed, authorized runs, pass one
run directory per labeled site:

```bash
uv run python -m eval.run_eval \
  --run static=data/<static-run-id> \
  --run wordpress=data/<wordpress-run-id> \
  --run js_heavy=data/<js-run-id> \
  --reviews eval/reviews.csv \
  --output eval/results.json
```

For the human score, collect independent 1–5 ratings from three reviewers using
`eval/reviews.template.csv`. The evaluator leaves metrics without supporting run artifacts or
reviewer data as `not_evaluated`.

### Current results

The local mock results below verify the crawler and generator contracts. Mock transports skip real
network delays, and no model calls were made for this offline evaluation; these figures do not
establish production throughput, LLM accuracy, or cost.

| Success measure | Stage 1 target | Current result |
|---|---:|---|
| Crawl coverage | ≥ 90% | 100% on each 20-page local fixture |
| LLM JSON schema validity | 100% | One synthetic page response recorded; a full-run rate has not been measured |
| Page type accuracy | ≥ 85% | Not evaluated; no labeled model-backed site run supplied |
| Verifiable evidence | ≥ 95% | One synthetic response is documented; the full-run metric has not been scored |
| Broken-link recall | ≥ 90% | 100% on the labeled `/missing` fixture links |
| Time for 50 pages | ≤ 5 minutes | Not evaluated; mocks omit network delay and model latency |
| Estimated LLM cost for 50 pages | ≤ US$1.00 | Not evaluated; one synthetic call estimated at US$0.0003151 |
| Complete validated Rebuild Pack | 100% | Passed for the checked-in generator fixture (9 files) |
| Human rating from 3 reviewers | Average ≥ 4.0/5 | Awaiting independent reviews |
| `robots.txt` and rate-limit compliance | 100% | 100% across local compliance checks |

The saved offline report is [eval/results.json](eval/results.json). Its crawl and generator results
come from local fixtures and it contains no completed model-backed site runs. Separately, one
synthetic page analysis was sent to the model; its response, source fixture, and estimated token cost
are recorded in [the model evidence](documentation/evidence/llm-page-analysis.json). That single
sample does not establish site-level accuracy, coverage, or cost for a 50-page run. The evaluation
methodology and score inputs are in [run_eval.py](eval/run_eval.py) and `eval/labels/`.

## Project map and contracts

- `backend/api/`: FastAPI routes, local run ownership, Google OAuth and Sheets export.
- `backend/crawler/`: URL validation, robots policy, safe fetching, extraction and rendering.
- `backend/agents/`: the page analyzer's LLM call, evidence checks, deterministic site synthesis,
  and reference validation.
- `backend/schemas/`: typed request, page, analysis and synthesis contracts.
- `prompts/`: versioned analyzer instructions.
- `templates/`: generated Rebuild Pack files and the content map.
- `frontend/`: React interface and API client.
- `tests/`: local fixtures and contract/integration tests.
- `eval/`: labeled fixture inputs and offline evaluation.
- `documentation/TECH_STACK.md`: frontend, backend, development, and Docker technology inventory.
- `documentation/contracts.md`: course-facing source, LLM, destination, examples and failure rules.
- `documentation/evidence/`: synthetic model output, failure cases, mock Sheets output, a screenshot
  of a successful live spreadsheet export, and the latest local verification record.
- `documentation/STAGE1_SPEC.md`: product scope, crawler contracts and trust boundaries.
- `AGENTS.md`: implementation instructions, repository map and coding-agent rules.

## Limitations and responsible use

- Crawl only sites you own or have permission to analyze. The authorization checkbox records this
  declaration; it does not grant permission on the user's behalf.
- The crawler obeys `robots.txt`, uses an identified User-Agent, limits its page count and request
  rate, and does not submit forms or sign in.
- The output describes only externally visible pages. It cannot infer server behavior, databases,
  business rules, or pages it could not reach.
- Model analysis can still be incomplete or mistaken. Review the evidence and brief before handing
  generated material to a coding tool.
- Runs are scoped to a signed, HttpOnly browser-session cookie, but the app has no account login or
  persistent user identity. Keep it on loopback or a trusted private network; do not expose the
  current service publicly. See [the security review](documentation/SECURITY_REVIEW.md).

## Project status

Stages 1–7 are implemented. Stage 8's local evaluation, security review, container configuration,
and release evidence are in progress. ZIP and Google Sheets flows have local mocked contract tests;
a successful live Sheets export screenshot is saved in `documentation/evidence/`; live OAuth
failure-path checks remain pending. One synthetic page has a saved real model response, but
model-backed site benchmarks and the three-person review remain unevaluated. The recorded demo and
final submission remain release tasks. Public deployment is out of scope for this local MVP. See
`documentation/IMPLEMENTATION_PLAN.md` and `documentation/contracts.md` for current project details.

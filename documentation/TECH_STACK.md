# Project Stack and Components

This document inventories the main technologies used by the Rebuild Pack Generator across its
frontend, backend, evaluation tooling, and Docker setup. Exact direct dependency versions come from
`frontend/package-lock.json` and `uv.lock` at this repository revision. Those lockfiles also pin the
transitive dependencies.

## Application overview

The browser submits an authorized public URL to the FastAPI service. The backend validates the URL,
crawls pages, analyzes them with the configured language model, validates the results, and generates
the Rebuild Pack. The React interface shows progress and provides file, ZIP, and optional Google
Sheets exports.

## Frontend

| Technology | Locked version | Use in this project |
|---|---:|---|
| React | 19.3.1 | Builds the interactive form, progress view, generated-file list, and result panels. |
| React DOM | 19.3.1 | Mounts the React application in the page. |
| TypeScript | 5.9.3 | Adds static types to UI state, API responses, and event handlers. |
| Vite | 7.3.8 | Runs the development server and builds the production frontend bundle. |
| `@vitejs/plugin-react` | 4.7.0 | Enables React support in the Vite development and build pipeline. |
| `@types/react`, `@types/react-dom` | 19.3.4, 19.3.0 | Provide TypeScript declarations for React and React DOM. |
| CSS | Project stylesheets | Styles the application directly; no CSS framework or component library is included. |

The interface uses React hooks for state and lifecycle handling. Browser `fetch` calls the API,
`EventSource` receives run-progress events, and `postMessage` lets the sandboxed content map request
page text from the parent app. Vite proxies `/runs`, `/oauth`, and `/health` to FastAPI during local
development. `npm ci` installs the lockfile versions; `npm run build` runs TypeScript project checks
and creates `frontend/dist/`.

## Backend

### Runtime and API

The backend runs on Python 3.12 and uses these direct runtime dependencies:

| Package | Locked version | Use in this project |
|---|---:|---|
| FastAPI | 0.168.1 | Defines the HTTP API, request handling, middleware, and OpenAPI documentation. |
| Uvicorn with standard extras | 0.57.0 | Runs the FastAPI ASGI application. |
| Pydantic | 2.14.4 | Defines and validates crawl requests, page records, analyses, synthesis, and API responses. |
| HTTPX | 0.29.0 | Sends asynchronous crawler and Google API requests. |
| HTTPcore | 1.0.9 | Provides the HTTP transport layer used for pinned-address network connections. |
| `python-dotenv` | 1.2.4 | Loads local configuration from `.env` without committing secrets. |
| Jinja2 | 3.1.6 | Renders Markdown, JSON, CSV, and HTML Rebuild Pack files from templates. |

### Crawling and content extraction

| Package | Locked version | Use in this project |
|---|---:|---|
| Playwright | 1.66.0 | Renders JavaScript pages in Chromium when JavaScript rendering is enabled. |
| Beautiful Soup 4 | 4.15.0 | Parses HTML and extracts page structure and metadata. |
| Trafilatura | 2.4.0 | Extracts readable main page text. |
| `defusedxml` | 0.7.1 | Parses sitemap XML with protections against unsafe XML features. |

The crawler also uses Python's standard library for URL and IP validation, DNS resolution, robots
policy handling, ZIP creation, cryptographic session signatures, asynchronous task coordination,
and atomic file operations. It applies request limits, checks `robots.txt`, validates public DNS
addresses, pins approved addresses for fetching, and restricts discovery to the source site.

### Model analysis and Google export

The OpenAI Python SDK (2.54.0) sends structured Responses API requests. The default model name is
`gpt-6-luna`, configurable with `OPENAI_MODEL`. Prompts are versioned in `prompts/`; backend
validation checks model schemas and source evidence before generating output.

Google export uses the user's OAuth 2.0 authorization and direct HTTP requests through HTTPX; the
project does not include a Google client SDK. It creates a new private spreadsheet with the Google
Sheets API, writes structured tabs and complete source text, and uses the Google Drive API to clean
up a partially created spreadsheet if export fails. The requested OAuth scope is `drive.file`.
Google export is optional and is not needed to run the app or download a pack.

### Pipeline modules

- `backend/crawler/` validates URLs, follows the allowed crawl policy, fetches pages, and extracts
  page records.
- `backend/agents/` uses the LLM for per-page analysis, then builds the site model with
  deterministic code. It also validates model claims against the recorded source evidence.
- `backend/schemas/` defines the typed contracts passed between the pipeline stages.
- `backend/generator/` renders and validates the deterministic pack files.
- `backend/api/` exposes the API, manages local runs and sessions, streams progress, creates ZIP
  archives, and handles Google OAuth and Sheets exports.

Run records and queue state are held in application memory. Generated run files are stored under the
configured data directory, which Docker Compose mounts as a named volume.

## Development and evaluation tools

| Tool | Locked version | Use |
|---|---:|---|
| pytest | 9.2.0 | Runs the Python unit, API, crawler, and contract test suite. |
| Ruff | 0.17.7 | Checks Python lint and import rules. |
| Black | 26.12.0 | Checks and formats Python source. |
| GitHub Actions | Workflow uses `checkout@v4`, `setup-python@v5`, `setup-uv@v5`, and `setup-node@v4` | Runs Python lint, formatting, tests, and the frontend build on pushes and pull requests. |

The offline evaluator in `eval/` uses local labeled fixtures. It does not require an external site,
Google account, or model call for its fixture checks.

## Docker and local container

`Dockerfile` builds the frontend and backend in a multi-stage image:

1. **Frontend build stage:** `node:22-bookworm-slim` installs the npm lockfile with `npm ci` and
   creates the static React bundle with `npm run build`.
2. **Application stage:** `python:3.12-bookworm` installs Astral `uv` 0.13.15, installs locked
   production Python dependencies with `uv sync --locked --no-dev`, installs Playwright Chromium
   and its system dependencies, then copies in the static frontend bundle.
3. **Application process:** Uvicorn serves the API and the built frontend on container port 8000.
   The image runs as the unprivileged `app` user with UID 10001. `libatomic1` is installed as a
   runtime library, and the `passwd` package provides the `useradd` command used to create that
   account.

`compose.yaml` runs the image as a local MVP service with these settings:

- Binds port 8000 to `127.0.0.1`, keeping the service on the local machine.
- Reads local secrets from `.env` and stores generated runs in the `rebuild-pack-data` volume at
  `/app/data`.
- Uses a read-only container root filesystem and a temporary `/tmp` filesystem for writable
  runtime files.
- Enables `no-new-privileges`, sets a 2 GiB memory limit, a two-CPU limit, and a 256-process limit.
- Restarts unless stopped and checks `GET /health` every 30 seconds.

Start the container with `docker compose up --build`. The service is designed for local or trusted
private use; the current application does not provide account login for public multi-user hosting.

## Source files of record

- Frontend dependencies and scripts: `frontend/package.json`, pinned by `frontend/package-lock.json`.
- Python runtime and development dependencies: `pyproject.toml`, pinned by `uv.lock`.
- Container build: `Dockerfile`.
- Local container runtime settings: `compose.yaml`.
- CI checks: `.github/workflows/`.

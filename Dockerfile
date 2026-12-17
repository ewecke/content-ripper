# Build the React bundle separately so Node and frontend tooling stay out of the runtime image.
FROM node:22-bookworm-slim AS frontend-build

WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json frontend/.npmrc ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# The runtime image contains only the Python service, browser runtime, and built frontend assets.
FROM python:3.12-bookworm AS app

COPY --from=ghcr.io/astral-sh/uv:0.13.15 /uv /uvx /bin/

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    HOME=/tmp \
    XDG_CACHE_HOME=/tmp/.cache \
    XDG_CONFIG_HOME=/tmp/.config \
    PATH="/app/.venv/bin:${PATH}"

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY backend/ ./backend/
COPY prompts/ ./prompts/
COPY templates/ ./templates/

RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 passwd

# Install exactly the locked production dependencies before adding the browser engine.
RUN uv sync --locked --no-dev

RUN uv run --no-dev playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*

COPY --from=frontend-build /app/frontend/dist ./frontend/dist

# Run with an unprivileged account and grant it access only to the required data directories.
RUN useradd --create-home --uid 10001 app \
    && mkdir -p /app/data \
    && chown -R app:app /app /ms-playwright

USER app
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=30s --retries=3 \
    CMD python -c "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/health', timeout=2)" || exit 1

CMD ["uvicorn", "backend.api.app:app", "--host", "0.0.0.0", "--port", "8000"]

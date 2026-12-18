"""FastAPI application exposing authorized rebuild runs and their individual files."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import mimetypes
import os
import re
import secrets
import tempfile
import time
import zipfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode

import httpx
from fastapi import FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from backend.api.google_sheets import (
    GOOGLE_SCOPE,
    GoogleSheetsExportError,
    create_spreadsheet,
)
from backend.api.manager import (
    RunLimitError,
    RunManager,
    RunNotFoundError,
    RunStorageError,
)
from backend.api.models import GeneratedFile, RunAccepted, RunProgress
from backend.api.pipeline import PipelineRunner
from backend.api.session import (
    SESSION_COOKIE_NAME,
    SESSION_MAX_AGE,
    issue_session,
    read_session,
    refresh_session,
)
from backend.config import Settings, get_settings
from backend.crawler.url_validation import Resolver, URLValidationError, resolve_host, validate_url
from backend.schemas import CrawlRequest

_RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
_GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
_OAUTH_ATTEMPT_TTL_SECONDS = 600
_MAX_OAUTH_ATTEMPTS = 256
_MAX_ARCHIVE_BYTES = 64 * 1024 * 1024


@dataclass(frozen=True)
class _GoogleOAuthAttempt:
    owner_id: str
    run_id: str
    verifier: str
    expires_at: float


def create_app(
    *,
    settings: Settings | None = None,
    manager: RunManager | None = None,
    resolver: Resolver = resolve_host,
    frontend_dist: Path | None = None,
) -> FastAPI:
    """Configure the FastAPI service, middleware, lifecycle hooks, and API routes."""
    configured = settings or get_settings()
    run_manager = manager or RunManager(
        data_dir=configured.data_dir,
        pipeline_runner=PipelineRunner(configured),
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        """Start background cleanup tasks and close service resources during shutdown."""
        cleanup_task = asyncio.create_task(run_manager.cleanup_loop())
        try:
            yield
        finally:
            cleanup_task.cancel()
            await asyncio.gather(cleanup_task, return_exceptions=True)
            await run_manager.close()

    application = FastAPI(
        title="Rebuild Pack Generator API",
        version="0.1.0",
        lifespan=lifespan,
    )
    application.state.run_manager = run_manager
    # These maps scope OAuth state, saved results, and one active export to an owner/run pair.
    application.state.google_oauth_attempts = {}
    application.state.google_export_results = {}
    application.state.google_export_run_locks = {}

    # Restrict cross-origin calls to the configured local frontend development origins.
    origins = [
        origin.strip()
        for origin in os.getenv(
            "FRONTEND_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
        ).split(",")
        if origin.strip()
    ]
    application.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Last-Event-ID"],
    )

    @application.middleware("http")
    async def add_security_headers(request: Request, call_next) -> Response:
        """Add the service security headers to each HTTP response."""
        if request.url.path == "/oauth/google/callback":
            callback_query = request.scope.get("query_string", b"")
            if len(callback_query) > 8192:
                callback_query = b""
            request.state.google_callback_query = callback_query.decode(
                "ascii",
                errors="ignore",
            )
            request.scope["query_string"] = b""
        owner_id = read_session(request.cookies.get(SESSION_COOKIE_NAME), configured.session_secret)
        session_cookie = None
        if owner_id is None:
            owner_id, session_cookie = issue_session(configured.session_secret)
        else:
            session_cookie = refresh_session(owner_id, configured.session_secret)
        request.state.owner_id = owner_id

        response = await call_next(request)
        if session_cookie:
            response.set_cookie(
                SESSION_COOKIE_NAME,
                session_cookie,
                max_age=SESSION_MAX_AGE,
                httponly=True,
                secure=request.url.scheme == "https",
                samesite="lax",
                path="/",
            )
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'self'; "
            "form-action 'self'; frame-src 'self'; img-src 'self' data:; "
            "font-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'",
        )
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy", "camera=(), geolocation=(), microphone=()"
        )
        response.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        if request.url.scheme == "https":
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response

    @application.exception_handler(RequestValidationError)
    async def request_validation_error(
        _request: Request,
        exc: RequestValidationError,
    ) -> Response:
        """Return a bounded validation error without echoing unsafe input."""
        # Return only bounded field locations and messages; never echo submitted values.
        details = [
            {
                "loc": error.get("loc", []),
                "msg": error.get("msg", "Invalid request"),
                "type": error.get("type", "value_error"),
            }
            for error in exc.errors()
        ]
        return Response(
            content=json.dumps({"detail": details}),
            status_code=400,
            media_type="application/json",
        )

    @application.get("/health")
    async def health() -> dict[str, str]:
        """Report that the local API process is responding."""
        return {"status": "ok"}

    @application.post("/runs", response_model=RunAccepted, status_code=202)
    async def create_run(payload: CrawlRequest, request: Request) -> RunAccepted:
        """Validate and enqueue a new crawl for the current browser session."""
        try:
            await validate_url(
                payload.url,
                resolver=resolver,
                blocked_domains=configured.blocked_domains,
            )
        except URLValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        client_id = request.client.host if request.client else "unknown"
        try:
            progress = await run_manager.start(
                payload,
                client_id=client_id,
                owner_id=request.state.owner_id,
            )
        except RunLimitError as exc:
            raise HTTPException(
                status_code=429,
                detail=str(exc),
                headers={"Retry-After": "60"},
            ) from exc
        return RunAccepted(run_id=progress.run_id, status=progress.status)

    @application.get("/runs/{run_id}", response_model=RunProgress)
    async def get_run(run_id: str, request: Request) -> RunProgress:
        """Return progress for a run owned by the current browser session."""
        try:
            return run_manager.get(run_id, owner_id=request.state.owner_id)
        except RunNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Run not found") from exc

    @application.get("/runs/{run_id}/events")
    async def run_events(
        run_id: str,
        request: Request,
        last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
        after: int | None = Query(default=None, ge=0),
    ) -> StreamingResponse:
        """Stream progress events for a run owned by the current session."""
        try:
            run_manager.get(run_id, owner_id=request.state.owner_id)
        except RunNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Run not found") from exc
        try:
            event_offset = after if after is not None else int(last_event_id or "0")
        except ValueError:
            event_offset = 0
        return StreamingResponse(
            run_manager.events(
                run_id,
                after_event_id=max(0, event_offset),
                owner_id=request.state.owner_id,
            ),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @application.get("/runs/{run_id}/files", response_model=list[GeneratedFile])
    async def list_run_files(run_id: str, request: Request) -> list[GeneratedFile]:
        """List generated files for an owned run."""
        try:
            return run_manager.list_files(run_id, owner_id=request.state.owner_id)
        except RunNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Run not found") from exc
        except RunStorageError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.get("/runs/{run_id}/pages/{page_id}/text")
    async def get_page_text(run_id: str, page_id: str, request: Request) -> Response:
        """Return extracted text for a page in an owned run."""
        try:
            text = await asyncio.to_thread(
                run_manager.get_page_text,
                run_id,
                page_id,
                owner_id=request.state.owner_id,
            )
        except (RunNotFoundError, RunStorageError) as exc:
            raise HTTPException(status_code=404, detail="Page text not found") from exc
        return Response(
            content=text,
            media_type="text/plain; charset=utf-8",
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @application.get("/runs/{run_id}/files/{file_id}")
    async def get_run_file(
        run_id: str,
        file_id: str,
        request: Request,
        inline: bool = Query(default=False),
    ) -> Response:
        """Serve one generated file after validating run and file ownership."""
        try:
            path, filename = run_manager.resolve_file(
                run_id,
                file_id,
                owner_id=request.state.owner_id,
            )
        except RunNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Run not found") from exc
        except RunStorageError as exc:
            raise HTTPException(status_code=404, detail="File not found") from exc
        media_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        disposition = "inline" if inline else "attachment"
        # Keep download headers explicit so browsers receive a safe filename and media type.
        headers = {
            "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(filename)}",
            "X-Content-Type-Options": "nosniff",
        }
        if inline and filename == "content-map.html":
            # The generated map needs its fixed inline script; the iframe sandbox and this
            # restrictive policy keep it isolated from the main app and the network.
            headers["Content-Security-Policy"] = (
                "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                "img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'self'; "
                "sandbox allow-scripts"
            )
        try:
            contents = path.read_bytes()
        except OSError as exc:
            raise HTTPException(status_code=404, detail="File not found") from exc
        return Response(
            content=contents,
            media_type=media_type,
            headers=headers,
        )

    @application.get("/runs/{run_id}/archive")
    async def download_archive(run_id: str, request: Request) -> StreamingResponse:
        """Build a ZIP download from the files in an owned completed run."""
        owner_id = request.state.owner_id
        try:
            progress = run_manager.get(run_id, owner_id=owner_id)
            if progress.status != "completed":
                raise HTTPException(status_code=409, detail="The pack is not ready to download.")
            files = run_manager.list_files(run_id, owner_id=owner_id)
            if not files:
                raise HTTPException(status_code=404, detail="Pack files are not available.")
            if sum(item.size_bytes for item in files) > _MAX_ARCHIVE_BYTES:
                raise HTTPException(status_code=413, detail="The pack is too large to archive.")

            archive = tempfile.SpooledTemporaryFile(max_size=4 * 1024 * 1024, mode="w+b")
            try:
                with zipfile.ZipFile(archive, mode="w", compression=zipfile.ZIP_DEFLATED) as bundle:
                    for item in files:
                        path, _ = run_manager.resolve_file(
                            run_id,
                            item.id,
                            owner_id=owner_id,
                        )
                        bundle.write(path, arcname=item.path)
                size = archive.tell()
                archive.seek(0)
            except Exception:
                archive.close()
                raise
        except RunNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Run not found") from exc
        except RunStorageError as exc:
            raise HTTPException(status_code=404, detail="Pack file not found") from exc

        async def archive_stream() -> AsyncIterator[bytes]:
            """Yield ZIP archive bytes incrementally to the HTTP client."""
            try:
                while chunk := archive.read(64 * 1024):
                    yield chunk
            finally:
                archive.close()

        return StreamingResponse(
            archive_stream(),
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="rebuild-pack-{run_id[:8]}.zip"',
                "Content-Length": str(size),
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )

    @application.get("/runs/{run_id}/exports/google-sheets")
    async def start_google_export(run_id: str, request: Request) -> RedirectResponse:
        """Begin Google OAuth before creating a private spreadsheet for this run."""
        try:
            progress = run_manager.get(run_id, owner_id=request.state.owner_id)
            if progress.status != "completed":
                return _frontend_export_redirect(
                    configured.frontend_url, "not_ready", run_id=run_id
                )
            run_manager.resolve_private_export(run_id, owner_id=request.state.owner_id)
            existing_url = run_manager.get_google_export_result(
                run_id,
                owner_id=request.state.owner_id,
            )
        except (RunNotFoundError, RunStorageError):
            return _frontend_export_redirect(
                configured.frontend_url, "run_unavailable", run_id=run_id
            )
        if existing_url:
            _store_google_export_result(
                application.state.google_export_results,
                request.state.owner_id,
                {
                    "status": "success",
                    "spreadsheet_url": existing_url,
                    "run_id": run_id,
                },
            )
            return _frontend_export_redirect(
                configured.frontend_url, "success", run_id=run_id
            )
        if not configured.google_oauth_client_id or not configured.google_oauth_client_secret:
            return _frontend_export_redirect(
                configured.frontend_url, "unavailable", run_id=run_id
            )

        now = time.monotonic()
        attempts = application.state.google_oauth_attempts
        for state, attempt in list(attempts.items()):
            if attempt.expires_at <= now:
                attempts.pop(state, None)
                application.state.google_export_run_locks.pop(
                    (attempt.owner_id, attempt.run_id),
                    None,
                )
        if len(attempts) >= _MAX_OAUTH_ATTEMPTS:
            raise HTTPException(
                status_code=429,
                detail="Too many Google export attempts. Try again.",
            )
        lock_key = (request.state.owner_id, run_id)
        if lock_key in application.state.google_export_run_locks:
            return _frontend_export_redirect(
                configured.frontend_url, "in_progress", run_id=run_id
            )

        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        challenge = challenge.decode("ascii").rstrip("=")
        attempts[state] = _GoogleOAuthAttempt(
            owner_id=request.state.owner_id,
            run_id=run_id,
            verifier=verifier,
            expires_at=now + _OAUTH_ATTEMPT_TTL_SECONDS,
        )
        application.state.google_export_run_locks[lock_key] = state
        authorization_url = (
            _GOOGLE_AUTH_URL
            + "?"
            + urlencode(
                {
                    # PKCE binds the authorization response to the verifier stored for this attempt.
                    "client_id": configured.google_oauth_client_id,
                    "redirect_uri": configured.google_redirect_uri,
                    "response_type": "code",
                    "scope": GOOGLE_SCOPE,
                    "state": state,
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                    "access_type": "online",
                    "include_granted_scopes": "true",
                }
            )
        )
        return RedirectResponse(
            authorization_url,
            status_code=302,
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )

    @application.get("/oauth/google/callback")
    async def google_oauth_callback(request: Request) -> RedirectResponse:
        """Validate the OAuth callback, exchange its code, and write the spreadsheet."""
        owner_id = request.state.owner_id
        try:
            query = parse_qs(
                request.state.google_callback_query,
                keep_blank_values=True,
                max_num_fields=8,
            )
        except ValueError:
            return _frontend_export_redirect(configured.frontend_url, "failed")
        state = query.get("state", [""])[0]
        attempts = application.state.google_oauth_attempts
        attempt = attempts.get(state)
        if not attempt or attempt.owner_id != owner_id or attempt.expires_at <= time.monotonic():
            return _frontend_export_redirect(configured.frontend_url, "failed")
        attempts.pop(state, None)
        lock_key = (attempt.owner_id, attempt.run_id)
        try:
            provider_error = query.get("error", [""])[0]
            if provider_error:
                return _frontend_export_redirect(
                    configured.frontend_url,
                    "cancelled" if provider_error == "access_denied" else "failed",
                    run_id=attempt.run_id,
                )
            code = query.get("code", [""])[0]
            if not code or len(code) > 4096:
                return _frontend_export_redirect(
                    configured.frontend_url, "failed", run_id=attempt.run_id
                )

            async with httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=5.0)) as client:
                token_response = await client.post(
                    _GOOGLE_TOKEN_URL,
                    # Exchange the one-time authorization code without exposing the secret in a URL.
                    data={
                        "code": code,
                        "client_id": configured.google_oauth_client_id,
                        "client_secret": configured.google_oauth_client_secret,
                        "redirect_uri": configured.google_redirect_uri,
                        "grant_type": "authorization_code",
                        "code_verifier": attempt.verifier,
                    },
                )
                token_response.raise_for_status()
                token_data = token_response.json()
            access_token = token_data.get("access_token")
            if not isinstance(access_token, str) or not access_token:
                raise ValueError("Google did not return an access token")
            export_path = run_manager.resolve_private_export(attempt.run_id, owner_id=owner_id)
            export_payload = json.loads(await asyncio.to_thread(export_path.read_text, "utf-8"))

            async def page_text_loader(page_id: str) -> str:
                """Load the complete extracted text for a page during Sheets export."""
                return await asyncio.to_thread(
                    run_manager.get_page_text,
                    attempt.run_id,
                    page_id,
                    owner_id=owner_id,
                )

            spreadsheet_url = await create_spreadsheet(
                export_payload,
                access_token,
                page_text_loader=page_text_loader,
            )
            spreadsheet_url = run_manager.save_google_export_result(
                attempt.run_id,
                spreadsheet_url,
                owner_id=owner_id,
            )
            _store_google_export_result(
                application.state.google_export_results,
                owner_id,
                {
                    "status": "success",
                    "spreadsheet_url": spreadsheet_url,
                    "run_id": attempt.run_id,
                },
            )
            result_status = "success"
        except GoogleSheetsExportError as exc:
            result_status = "cleanup_failed" if exc.cleanup_failed else "failed"
        except Exception:
            result_status = "failed"
        finally:
            application.state.google_export_run_locks.pop(lock_key, None)
        return _frontend_export_redirect(
            configured.frontend_url, result_status, run_id=attempt.run_id
        )

    @application.get("/oauth/google/result")
    async def google_export_result(request: Request) -> dict[str, str | None]:
        """Return the saved Google spreadsheet result for the current session."""
        result = application.state.google_export_results.pop(request.state.owner_id, None)
        if result is None:
            raise HTTPException(status_code=404, detail="No Google export result is available.")
        public_result = {
            key: result.get(key)
            for key in ("status", "spreadsheet_url")
        }
        if request.query_params.get("restore_context") == "1":
            run_id = result.get("run_id")
            if isinstance(run_id, str):
                public_result["run_id"] = run_id
                try:
                    public_result["source_url"] = run_manager.get_source_url(
                        run_id,
                        owner_id=request.state.owner_id,
                    )
                except RunNotFoundError:
                    public_result["source_url"] = None
        return public_result

    @application.delete("/runs/{run_id}", status_code=204)
    async def delete_run(run_id: str, request: Request) -> Response:
        """Delete a run owned by the current session."""
        if not _RUN_ID_PATTERN.fullmatch(run_id) or not await run_manager.delete(
            run_id,
            owner_id=request.state.owner_id,
        ):
            raise HTTPException(status_code=404, detail="Run not found")
        return Response(status_code=204)

    static_dir = frontend_dist or Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if (static_dir / "index.html").is_file():
        application.mount("/", StaticFiles(directory=static_dir, html=True), name="frontend")

    return application


app = create_app()


def _frontend_export_redirect(
    frontend_url: str,
    result: str,
    *,
    run_id: str | None = None,
) -> RedirectResponse:
    """Build the frontend redirect that reports a Google export outcome."""
    destination = f"{frontend_url}/?google_export={quote(result, safe='')}"
    if run_id:
        destination += f"&run_id={quote(run_id, safe='')}"
    return RedirectResponse(
        destination,
        status_code=303,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


def _store_google_export_result(
    results: dict[str, dict[str, str | None]],
    owner_id: str,
    result: dict[str, str | None],
) -> None:
    """Save the completed spreadsheet URL and reject duplicate export completion."""
    if owner_id not in results and len(results) >= _MAX_OAUTH_ATTEMPTS:
        results.pop(next(iter(results)))
    results[owner_id] = result

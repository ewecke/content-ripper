"""In-process job registry, concurrency limits, SSE events, and run file access."""

from __future__ import annotations

import asyncio
import base64
import json
import mimetypes
import re
import shutil
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import uuid4

from backend.api.models import GeneratedFile, RunProgress
from backend.api.pipeline import PipelineOutcome, RunFailure
from backend.schemas import CrawlRequest

_RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_PAGE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_FILE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,512}$")
_GOOGLE_SHEET_URL_PATTERN = re.compile(
    r"^https://docs\.google\.com/spreadsheets/d/[A-Za-z0-9_-]{1,256}/edit$"
)
_MAX_EVENT_HISTORY = 200


class RunNotFoundError(LookupError):
    """A run id is unknown to the current application process."""


class RunLimitError(RuntimeError):
    """The per-client rate limit or global queue capacity has been reached."""


class RunStorageError(RuntimeError):
    """A file id does not identify an output file from the requested run."""


Pipeline = Callable[..., Any]


@dataclass
class _RunRecord:
    progress: RunProgress
    owner_id: str | None = None
    source_url: str = ""
    task: asyncio.Task[None] | None = None
    generated_files: set[str] = field(default_factory=set)
    sequence: int = 0
    history: deque[tuple[int, dict[str, Any]]] = field(default_factory=deque)
    subscribers: set[asyncio.Queue[tuple[int, dict[str, Any]] | None]] = field(default_factory=set)


class RunManager:
    """Manage background runs with bounded work and output scoped to each run."""

    def __init__(
        self,
        *,
        data_dir: Path,
        pipeline_runner: Pipeline,
        max_concurrent: int = 2,
        max_queued: int = 10,
        starts_per_window: int = 3,
        rate_window_seconds: int = 600,
        retention_days: int = 7,
        monotonic: Callable[[], float] = time.monotonic,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Initialize RunManager with its dependencies and runtime state."""
        if max_concurrent < 1 or max_queued < 0 or starts_per_window < 1:
            raise ValueError("Run limits must be positive")
        self.data_dir = data_dir.resolve()
        self.pipeline_runner = pipeline_runner
        self.max_concurrent = max_concurrent
        self.max_queued = max_queued
        self.starts_per_window = starts_per_window
        self.rate_window_seconds = rate_window_seconds
        self.retention_days = retention_days
        self.monotonic = monotonic
        self.clock = clock
        self._semaphore = asyncio.Semaphore(max_concurrent)
        # Keep live runs and per-client start timestamps in process memory for this local MVP.
        self._records: dict[str, _RunRecord] = {}
        self._client_starts: dict[str, deque[float]] = {}
        self._lock = asyncio.Lock()

    async def start(
        self,
        request: CrawlRequest,
        *,
        client_id: str,
        owner_id: str | None = None,
    ) -> RunProgress:
        """Create a session-owned run record and schedule its pipeline task."""
        async with self._lock:
            now = self.monotonic()
            starts = self._client_starts.setdefault(client_id, deque())
            while starts and now - starts[0] >= self.rate_window_seconds:
                starts.popleft()
            if len(starts) >= self.starts_per_window:
                raise RunLimitError("Run start rate limit reached")

            active_count = sum(
                record.progress.status in {"queued", "running"} for record in self._records.values()
            )
            # Queued plus running jobs are bounded independently of current semaphore usage.
            capacity = self.max_queued + self.max_concurrent
            if active_count >= capacity:
                raise RunLimitError("The server has reached its active run limit")

            starts.append(now)
            run_id = uuid4().hex
            timestamp = self.clock().astimezone(UTC)
            progress = RunProgress(
                run_id=run_id,
                status="queued",
                stage=None,
                pages_done=0,
                pages_total=request.max_pages,
                pages_crawled=0,
                pages_analyzed=0,
                warnings=[],
                error_code=None,
                error_message=None,
                improvements=[],
                created_at=timestamp,
                updated_at=timestamp,
            )
            record = _RunRecord(
                progress=progress,
                owner_id=owner_id,
                source_url=str(request.url),
                history=deque(maxlen=_MAX_EVENT_HISTORY),
            )
            self._records[run_id] = record
            self._publish(record)
            record.task = asyncio.create_task(self._execute(record, request))
            return progress

    async def _execute(self, record: _RunRecord, request: CrawlRequest) -> None:
        """Run the pipeline and publish progress, completion, or failure state."""
        async with self._semaphore:
            self._update(record, status="running", stage="crawl")
            try:
                outcome: PipelineOutcome = await self.pipeline_runner.run(
                    request,
                    run_id=record.progress.run_id,
                    progress=lambda **updates: self._update(record, **updates),
                )
            except RunFailure as exc:
                self._update(
                    record,
                    status="failed",
                    error_code=exc.code,
                    error_message=str(exc),
                )
            except asyncio.CancelledError:
                self._update(record, status="cancelled")
                raise
            except Exception:
                self._update(
                    record,
                    status="failed",
                    error_code="pipeline_failed",
                    error_message="The run could not be completed. Try again later.",
                )
            else:
                record.generated_files = set(outcome.files)
                self._update(
                    record,
                    status="completed",
                    stage="build",
                    pages_done=outcome.pages_crawled,
                    pages_total=outcome.pages_crawled,
                    pages_crawled=outcome.pages_crawled,
                    pages_analyzed=outcome.pages_analyzed,
                    warnings=outcome.warnings,
                    improvements=outcome.improvements,
                )

    def _update(self, record: _RunRecord, **updates: Any) -> None:
        """Apply state changes and refresh the run update timestamp."""
        warnings = list(record.progress.warnings)
        new_warnings = updates.pop("warnings", None)
        if new_warnings:
            warnings.extend(str(item) for item in new_warnings if item)
        updates["warnings"] = list(dict.fromkeys(warnings))
        updates["updated_at"] = self.clock().astimezone(UTC)
        record.progress = record.progress.model_copy(update=updates)
        self._publish(record)

    def _publish(self, record: _RunRecord) -> None:
        """Notify active event streams that the run state changed."""
        record.sequence += 1
        event = record.progress.model_dump(mode="json")
        record.history.append((record.sequence, event))
        for subscriber in tuple(record.subscribers):
            if subscriber.full():
                try:
                    subscriber.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            subscriber.put_nowait((record.sequence, event))

    def get(self, run_id: str, *, owner_id: str | None = None) -> RunProgress:
        """Return progress for a run after checking its owner."""
        return self._require_record(run_id, owner_id=owner_id).progress

    def get_source_url(self, run_id: str, *, owner_id: str | None = None) -> str:
        """Return the submitted source URL after checking the run owner."""
        return self._require_record(run_id, owner_id=owner_id).source_url

    def exists(self, run_id: str) -> bool:
        """Check whether a run record is present."""
        return run_id in self._records

    async def events(
        self,
        run_id: str,
        *,
        after_event_id: int = 0,
        heartbeat_seconds: float = 15.0,
        owner_id: str | None = None,
    ) -> AsyncIterator[str]:
        """Stream run updates until completion or client disconnection."""
        record = self._require_record(run_id, owner_id=owner_id)
        queue: asyncio.Queue[tuple[int, dict[str, Any]] | None] = asyncio.Queue(maxsize=50)
        record.subscribers.add(queue)
        try:
            for event_id, payload in tuple(record.history):
                if event_id > after_event_id:
                    yield _format_sse(event_id, payload)
            if record.progress.status in {"completed", "failed", "cancelled"}:
                return

            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=heartbeat_seconds)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                if event is None:
                    return
                event_id, payload = event
                yield _format_sse(event_id, payload)
                if payload.get("status") in {"completed", "failed", "cancelled"}:
                    return
        finally:
            record.subscribers.discard(queue)

    def list_files(self, run_id: str, *, owner_id: str | None = None) -> list[GeneratedFile]:
        """List generated files that belong to the requested run."""
        self._require_record(run_id, owner_id=owner_id)
        output_dir = self._output_dir(run_id)
        if not output_dir.is_dir():
            return []
        # Return only regular files contained in the run output directory.
        files: list[GeneratedFile] = []
        for path in sorted(output_dir.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            resolved = path.resolve()
            if not resolved.is_relative_to(output_dir.resolve()):
                continue
            relative = path.relative_to(output_dir).as_posix()
            record = self._require_record(run_id, owner_id=owner_id)
            if relative not in record.generated_files:
                continue
            files.append(
                GeneratedFile(
                    id=_encode_file_id(relative),
                    path=relative,
                    size_bytes=path.stat().st_size,
                    media_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream",
                )
            )
        return files

    def resolve_file(
        self,
        run_id: str,
        file_id: str,
        *,
        owner_id: str | None = None,
    ) -> tuple[Path, str]:
        """Resolve an opaque file ID to a safe generated-file path."""
        self._require_record(run_id, owner_id=owner_id)
        relative = _decode_file_id(file_id)
        if relative not in self._require_record(run_id, owner_id=owner_id).generated_files:
            raise RunStorageError("File was not generated for this run")
        pure_path = PurePosixPath(relative)
        if pure_path.is_absolute() or ".." in pure_path.parts or not pure_path.parts:
            raise RunStorageError("File id is invalid")
        output_dir = self._output_dir(run_id).resolve()
        path = output_dir.joinpath(*pure_path.parts)
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(output_dir):
            raise RunStorageError("File was not generated for this run")
        return path, pure_path.name

    async def delete(self, run_id: str, *, owner_id: str | None = None) -> bool:
        """Delete a run and its files after checking ownership."""
        if not _RUN_ID_PATTERN.fullmatch(run_id):
            return False
        record = self._records.get(run_id)
        if record is not None and owner_id is not None and record.owner_id != owner_id:
            return False
        if record is None and owner_id is not None:
            return False
        run_dir = self._run_dir(run_id)
        if record is None and not run_dir.exists():
            return False
        if record and record.task and not record.task.done():
            record.task.cancel()
            try:
                await record.task
            except asyncio.CancelledError:
                pass
        if run_dir.is_symlink():
            run_dir.unlink()
        elif run_dir.exists() and run_dir.resolve().is_relative_to(self.data_dir):
            shutil.rmtree(run_dir)
        if record:
            for subscriber in tuple(record.subscribers):
                if not subscriber.full():
                    subscriber.put_nowait(None)
            self._records.pop(run_id, None)
        return True

    async def cleanup_expired(self) -> int:
        """Delete expired runs and their associated data."""
        if not self.data_dir.is_dir():
            return 0
        cutoff = self.clock().astimezone(UTC) - timedelta(days=self.retention_days)
        removed = 0
        for run_dir in self.data_dir.iterdir():
            if not _RUN_ID_PATTERN.fullmatch(run_dir.name):
                continue
            record = self._records.get(run_dir.name)
            if record and record.progress.status in {"queued", "running"}:
                continue
            try:
                modified_at = datetime.fromtimestamp(run_dir.stat().st_mtime, tz=UTC)
            except OSError:
                continue
            age_reference = record.progress.created_at if record else modified_at
            if age_reference >= cutoff:
                continue
            if await self.delete(run_dir.name):
                removed += 1
        return removed

    async def cleanup_loop(self, interval_seconds: float = 3600.0) -> None:
        """Periodically remove expired runs until the service shuts down."""
        while True:
            await self.cleanup_expired()
            await asyncio.sleep(interval_seconds)

    async def close(self) -> None:
        """Release resources held by RunManager."""
        # Gather live tasks before cancelling them during application shutdown.
        tasks = [record.task for record in self._records.values() if record.task]
        for task in tasks:
            if task and not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def _require_record(self, run_id: str, *, owner_id: str | None = None) -> _RunRecord:
        """Return an existing run record after enforcing optional ownership."""
        if not _RUN_ID_PATTERN.fullmatch(run_id) or run_id not in self._records:
            raise RunNotFoundError(run_id)
        record = self._records[run_id]
        if owner_id is not None and record.owner_id != owner_id:
            raise RunNotFoundError(run_id)
        return record

    def resolve_private_export(self, run_id: str, *, owner_id: str) -> Path:
        """Resolve the private export directory for an owned run."""
        self._require_record(run_id, owner_id=owner_id)
        private_dir = self._private_dir(run_id, owner_id=owner_id)
        export_path = private_dir / "sheets-export.json"
        if (
            export_path.is_symlink()
            or not export_path.is_file()
            or not export_path.resolve().is_relative_to(private_dir.resolve())
        ):
            raise RunStorageError("Private export data is not available")
        return export_path

    def get_google_export_result(self, run_id: str, *, owner_id: str) -> str | None:
        """Return the private spreadsheet URL already created for this run, if any."""
        result_path = self._private_dir(run_id, owner_id=owner_id) / "google-sheets-result.json"
        if result_path.is_symlink():
            raise RunStorageError("Private export result is invalid")
        if not result_path.exists():
            return None
        if not result_path.is_file() or not result_path.resolve().is_relative_to(
            result_path.parent.resolve()
        ):
            raise RunStorageError("Private export result is invalid")
        try:
            result = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RunStorageError("Private export result is invalid") from exc
        spreadsheet_url = result.get("spreadsheet_url") if isinstance(result, dict) else None
        if (
            not isinstance(result, dict)
            or result.get("run_id") != run_id
            or not isinstance(spreadsheet_url, str)
            or not _GOOGLE_SHEET_URL_PATTERN.fullmatch(spreadsheet_url)
        ):
            raise RunStorageError("Private export result is invalid")
        return spreadsheet_url

    def save_google_export_result(
        self,
        run_id: str,
        spreadsheet_url: str,
        *,
        owner_id: str,
    ) -> str:
        """Persist one owner-scoped export result and return the canonical URL."""
        if not _GOOGLE_SHEET_URL_PATTERN.fullmatch(spreadsheet_url):
            raise RunStorageError("Private export result is invalid")
        private_dir = self._private_dir(run_id, owner_id=owner_id)
        existing_url = self.get_google_export_result(run_id, owner_id=owner_id)
        if existing_url:
            return existing_url

        result_path = private_dir / "google-sheets-result.json"
        temporary_path = private_dir / f".google-sheets-result-{uuid4().hex}.tmp"
        payload = json.dumps(
            {"run_id": run_id, "spreadsheet_url": spreadsheet_url},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        try:
            with temporary_path.open("x", encoding="utf-8") as result_file:
                result_file.write(payload)
            temporary_path.chmod(0o600)
            temporary_path.replace(result_path)
            result_path.chmod(0o600)
        except OSError as exc:
            temporary_path.unlink(missing_ok=True)
            raise RunStorageError("Private export result could not be saved") from exc
        return spreadsheet_url

    def _private_dir(self, run_id: str, *, owner_id: str) -> Path:
        """Resolve the per-session private data directory."""
        self._require_record(run_id, owner_id=owner_id)
        raw_run_dir = self._run_dir(run_id)
        if raw_run_dir.is_symlink():
            raise RunStorageError("Run data path is invalid")
        run_dir = raw_run_dir.resolve()
        private_dir = raw_run_dir / "private"
        if (
            not run_dir.is_relative_to(self.data_dir)
            or private_dir.is_symlink()
            or not private_dir.is_dir()
            or not private_dir.resolve().is_relative_to(run_dir)
        ):
            raise RunStorageError("Private export data is not available")
        return private_dir

    def get_page_text(self, run_id: str, page_id: str, *, owner_id: str) -> str:
        """Read one completed run's extracted text without exposing its data directory."""
        record = self._require_record(run_id, owner_id=owner_id)
        if record.progress.status != "completed":
            raise RunStorageError("Page text is not available")
        if not _PAGE_ID_PATTERN.fullmatch(page_id):
            raise RunStorageError("Page id is invalid")

        raw_run_dir = self._run_dir(run_id)
        if raw_run_dir.is_symlink():
            raise RunStorageError("Run data path is invalid")
        run_dir = raw_run_dir.resolve()
        pages_dir = run_dir / "pages"
        page_path = pages_dir / f"{page_id}.json"
        if (
            not run_dir.is_relative_to(self.data_dir)
            or pages_dir.is_symlink()
            or not pages_dir.resolve().is_relative_to(run_dir)
            or page_path.is_symlink()
            or not page_path.is_file()
            or not page_path.resolve().is_relative_to(pages_dir.resolve())
        ):
            raise RunStorageError("Page text is not available")
        try:
            page_data = json.loads(page_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RunStorageError("Page text is not available") from exc
        if (
            not isinstance(page_data, dict)
            or page_data.get("page_id") != page_id
            or not isinstance(page_data.get("main_text"), str)
        ):
            raise RunStorageError("Page text is not available")
        return page_data["main_text"]

    def _run_dir(self, run_id: str) -> Path:
        """Resolve the storage directory for a run ID."""
        if not _RUN_ID_PATTERN.fullmatch(run_id):
            raise RunStorageError("Run id is invalid")
        return self.data_dir / run_id

    def _output_dir(self, run_id: str) -> Path:
        """Resolve the generated-output directory for a run."""
        run_dir = self._run_dir(run_id)
        output_dir = run_dir / "output"
        if not output_dir.resolve().is_relative_to(self.data_dir):
            raise RunStorageError("Run output path is invalid")
        return output_dir


def _encode_file_id(relative_path: str) -> str:
    """Encode a relative output path as an opaque API file identifier."""
    return base64.urlsafe_b64encode(relative_path.encode("utf-8")).decode("ascii").rstrip("=")


def _decode_file_id(file_id: str) -> str:
    """Decode and validate an opaque API file identifier."""
    if not _FILE_ID_PATTERN.fullmatch(file_id):
        raise RunStorageError("File id is invalid")
    try:
        padded = file_id + "=" * (-len(file_id) % 4)
        return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
    except (ValueError, UnicodeDecodeError) as exc:
        raise RunStorageError("File id is invalid") from exc


def _format_sse(event_id: int, payload: dict[str, Any]) -> str:
    """Format a run update as a Server-Sent Events message."""
    return f"id: {event_id}\nevent: progress\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"

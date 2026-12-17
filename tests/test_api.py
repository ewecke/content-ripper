"""API integration tests with local DNS and a deterministic pipeline runner."""

from __future__ import annotations

import asyncio
import base64
import time
from dataclasses import replace
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from httpx import ASGITransport, AsyncClient

from backend.api.app import create_app
from backend.api.manager import RunManager, RunNotFoundError
from backend.api.pipeline import PipelineOutcome, RunFailure
from backend.config import Settings
from backend.schemas.site_synthesis import Improvement
from tests.fixtures.site_server import fixture_resolver


class FakePipelineRunner:
    def __init__(self, data_dir: Path, *, failure: RunFailure | None = None) -> None:
        """Initialize FakePipelineRunner with its fixture data."""
        self.data_dir = data_dir
        self.failure = failure
        self.calls = 0

    async def run(self, request, *, run_id: str, progress) -> PipelineOutcome:
        """Run an awaitable to completion for a synchronous test assertion."""
        self.calls += 1
        progress(stage="crawl", pages_done=1, pages_total=1)
        progress(stage="analyze", pages_done=1, pages_total=1)
        if self.failure:
            raise self.failure
        output_dir = self.data_dir / run_id / "output"
        output_dir.mkdir(parents=True)
        (output_dir / "README.md").write_text("fixture pack", encoding="utf-8")
        (output_dir / "content-map.html").write_text("<p>fixture map</p>", encoding="utf-8")
        return PipelineOutcome(
            pages_crawled=1,
            pages_analyzed=1,
            warnings=[],
            improvements=[
                Improvement(
                    priority="high",
                    issue="Add alternative text.",
                    pages=["p_001"],
                    suggestion="Describe the image.",
                    effort="low",
                )
            ],
            files=["README.md", "content-map.html"],
        )


def _settings(tmp_path: Path) -> Settings:
    """Build isolated application settings for a test directory."""
    return Settings(
        openai_api_key=None,
        openai_model="gpt-6-luna",
        max_pages_default=20,
        data_dir=tmp_path,
        blocked_domains=(),
    )


def _manager(tmp_path: Path, pipeline: FakePipelineRunner, **limits) -> RunManager:
    """Build a run manager using the supplied fake pipeline."""
    return RunManager(data_dir=tmp_path, pipeline_runner=pipeline, **limits)


def _payload(**updates) -> dict:
    """Build a valid API request body with optional field overrides."""
    return {
        "url": "https://static.fixture.test/",
        "max_pages": 2,
        "max_depth": 2,
        "render_js": False,
        "output_language": "pt-BR",
        "authorization_confirmed": True,
        **updates,
    }


async def _wait_for_status(client: AsyncClient, run_id: str, status: str) -> dict:
    """Poll the API until a run reaches the expected status."""
    end = time.monotonic() + 2
    while time.monotonic() < end:
        result = await client.get(f"/runs/{run_id}")
        assert result.status_code == 200
        payload = result.json()
        if payload["status"] == status:
            return payload
        await asyncio.sleep(0.01)
    raise AssertionError(f"Run did not reach {status}")


def test_create_run_stream_status_list_download_and_delete(tmp_path: Path) -> None:
    """Test create run stream status list download and delete."""
    settings = _settings(tmp_path)
    pipeline = FakePipelineRunner(tmp_path)
    manager = _manager(tmp_path, pipeline)
    app = create_app(settings=settings, manager=manager, resolver=fixture_resolver)

    async def exercise() -> None:
        """Run the asynchronous API scenario used by this test."""
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            health = await client.get("/health")
            assert health.headers["x-content-type-options"] == "nosniff"
            assert "default-src 'self'" in health.headers["content-security-policy"]

            response = await client.post("/runs", json=_payload())
            assert response.status_code == 202
            accepted = response.json()
            run_id = accepted["run_id"]
            assert accepted["status"] == "queued"

            progress = await _wait_for_status(client, run_id, "completed")
            assert progress["stage"] == "build"
            assert progress["pages_crawled"] == 1
            assert progress["pages_analyzed"] == 1
            assert progress["improvements"][0]["priority"] == "high"

            events = await client.get(f"/runs/{run_id}/events")
            assert events.status_code == 200
            assert events.headers["content-type"].startswith("text/event-stream")
            assert "event: progress" in events.text
            assert '"status": "completed"' in events.text

            files = (await client.get(f"/runs/{run_id}/files")).json()
            assert [item["path"] for item in files] == ["README.md", "content-map.html"]
            file_id = next(item["id"] for item in files if item["path"] == "content-map.html")
            preview = await client.get(f"/runs/{run_id}/files/{file_id}?inline=true")
            assert preview.status_code == 200
            assert preview.headers["content-disposition"].startswith("inline;")
            assert "sandbox allow-scripts" in preview.headers["content-security-policy"]
            assert preview.text == "<p>fixture map</p>"
            download = await client.get(f"/runs/{run_id}/files/{files[0]['id']}")
            assert download.headers["content-disposition"].startswith("attachment;")

            outside_file = tmp_path / "outside.txt"
            outside_file.write_text("outside data", encoding="utf-8")
            map_path = tmp_path / run_id / "output" / "content-map.html"
            map_path.unlink()
            map_path.symlink_to(outside_file)
            hidden_files = (await client.get(f"/runs/{run_id}/files")).json()
            assert all(item["path"] != "content-map.html" for item in hidden_files)
            assert (await client.get(f"/runs/{run_id}/files/{file_id}")).status_code == 404

            traversal = base64.urlsafe_b64encode(b"../../outside").decode().rstrip("=")
            assert (await client.get(f"/runs/{run_id}/files/{traversal}")).status_code == 404
            assert (await client.delete(f"/runs/{run_id}")).status_code == 204
            assert not (tmp_path / run_id).exists()
            assert outside_file.read_text(encoding="utf-8") == "outside data"
            assert (await client.get(f"/runs/{run_id}")).status_code == 404
        await manager.close()

    asyncio.run(exercise())


def test_invalid_authorization_and_non_public_dns_are_rejected(tmp_path: Path) -> None:
    """Test invalid authorization and non public dns are rejected."""
    settings = _settings(tmp_path)
    pipeline = FakePipelineRunner(tmp_path)
    manager = _manager(tmp_path, pipeline)
    app = create_app(
        settings=settings,
        manager=manager,
        resolver=fixture_resolver,
    )

    async def exercise() -> None:
        """Run the asynchronous API scenario used by this test."""
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            denied = await client.post("/runs", json=_payload(authorization_confirmed=False))
            assert denied.status_code == 400
            private_dns = await client.post("/runs", json=_payload(url="https://bad.fixture.test/"))
            assert private_dns.status_code == 400
            assert pipeline.calls == 0
        await manager.close()

    asyncio.run(exercise())


def test_missing_required_field_and_invalid_type_are_rejected(tmp_path: Path) -> None:
    """Reject missing fields and invalid JSON field types before starting a run."""
    settings = _settings(tmp_path)
    pipeline = FakePipelineRunner(tmp_path)
    manager = _manager(tmp_path, pipeline)
    app = create_app(settings=settings, manager=manager, resolver=fixture_resolver)

    async def exercise() -> None:
        """Exercise both request-contract failures through the HTTP API."""
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            missing_url = _payload()
            missing_url.pop("url")
            missing = await client.post("/runs", json=missing_url)
            wrong_type = await client.post("/runs", json=_payload(max_pages="two"))

            assert missing.status_code == 400
            assert missing.json()["detail"][0]["loc"] == ["body", "url"]
            assert wrong_type.status_code == 400
            assert wrong_type.json()["detail"][0]["loc"] == ["body", "max_pages"]
            assert pipeline.calls == 0
        await manager.close()

    asyncio.run(exercise())


def test_robots_failure_has_a_recoverable_status(tmp_path: Path) -> None:
    """Test robots failure has a recoverable status."""
    settings = _settings(tmp_path)
    pipeline = FakePipelineRunner(
        tmp_path,
        failure=RunFailure("blocked_by_robots", "robots.txt disallows this crawl."),
    )
    manager = _manager(tmp_path, pipeline)
    app = create_app(
        settings=settings,
        manager=manager,
        resolver=fixture_resolver,
    )

    async def exercise() -> None:
        """Run the asynchronous API scenario used by this test."""
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            accepted = (await client.post("/runs", json=_payload())).json()
            failed = await _wait_for_status(client, accepted["run_id"], "failed")
            assert failed["error_code"] == "blocked_by_robots"
            events = await client.get(f"/runs/{accepted['run_id']}/events")
            assert '"error_code": "blocked_by_robots"' in events.text
        await manager.close()

    asyncio.run(exercise())


def test_rate_limit_and_run_capacity_return_429(tmp_path: Path) -> None:
    """Test rate limit and run capacity return 429."""
    settings = _settings(tmp_path)
    pipeline = FakePipelineRunner(tmp_path)
    manager = _manager(
        tmp_path,
        pipeline,
        starts_per_window=1,
        max_concurrent=1,
        max_queued=0,
    )
    app = create_app(settings=settings, manager=manager, resolver=fixture_resolver)

    async def exercise() -> None:
        """Run the asynchronous API scenario used by this test."""
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            accepted = await client.post("/runs", json=_payload())
            assert accepted.status_code == 202
            await _wait_for_status(client, accepted.json()["run_id"], "completed")
            limited = await client.post("/runs", json=_payload())
            assert limited.status_code == 429
            assert limited.headers["retry-after"] == "60"
        await manager.close()

    asyncio.run(exercise())


def test_google_sheet_result_is_persisted_and_reused_for_the_same_run(tmp_path: Path) -> None:
    """Test google sheet result is persisted and reused for the same run."""
    settings = replace(
        _settings(tmp_path),
        google_oauth_client_id="synthetic-client-id",
        google_oauth_client_secret="synthetic-client-secret",
    )
    pipeline = FakePipelineRunner(tmp_path)
    manager = _manager(tmp_path, pipeline)
    app = create_app(settings=settings, manager=manager, resolver=fixture_resolver)
    spreadsheet_url = "https://docs.google.com/spreadsheets/d/mock-spreadsheet-id/edit"

    async def exercise() -> None:
        """Run the asynchronous API scenario used by this test."""
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            accepted = (await client.post("/runs", json=_payload())).json()
            run_id = accepted["run_id"]
            await _wait_for_status(client, run_id, "completed")

            private_dir = tmp_path / run_id / "private"
            private_dir.mkdir()
            (private_dir / "sheets-export.json").write_text("{}", encoding="utf-8")
            owner_id = manager._records[run_id].owner_id
            assert owner_id is not None
            saved_url = manager.save_google_export_result(
                run_id,
                spreadsheet_url,
                owner_id=owner_id,
            )
            assert saved_url == spreadsheet_url
            assert manager.get_google_export_result(run_id, owner_id=owner_id) == spreadsheet_url
            with pytest.raises(RunNotFoundError):
                manager.get_google_export_result(run_id, owner_id="another-session")

            first_start = await client.get(
                f"/runs/{run_id}/exports/google-sheets",
                follow_redirects=False,
            )
            assert first_start.status_code == 303
            assert "google_export=success" in first_start.headers["location"]
            first_result = await client.get("/oauth/google/result")
            assert first_result.json() == {
                "status": "success",
                "spreadsheet_url": spreadsheet_url,
            }

            second_start = await client.get(
                f"/runs/{run_id}/exports/google-sheets",
                follow_redirects=False,
            )
            assert "google_export=success" in second_start.headers["location"]
            second_result = await client.get("/oauth/google/result")
            assert second_result.json()["spreadsheet_url"] == spreadsheet_url
            assert app.state.google_oauth_attempts == {}
        await manager.close()

    asyncio.run(exercise())


def test_google_sheet_export_blocks_a_second_active_attempt_for_the_run(tmp_path: Path) -> None:
    """Test google sheet export blocks a second active attempt for the run."""
    settings = replace(
        _settings(tmp_path),
        google_oauth_client_id="synthetic-client-id",
        google_oauth_client_secret="synthetic-client-secret",
    )
    pipeline = FakePipelineRunner(tmp_path)
    manager = _manager(tmp_path, pipeline)
    app = create_app(settings=settings, manager=manager, resolver=fixture_resolver)

    async def exercise() -> None:
        """Run the asynchronous API scenario used by this test."""
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            accepted = (await client.post("/runs", json=_payload())).json()
            run_id = accepted["run_id"]
            await _wait_for_status(client, run_id, "completed")
            private_dir = tmp_path / run_id / "private"
            private_dir.mkdir()
            (private_dir / "sheets-export.json").write_text("{}", encoding="utf-8")

            first = await client.get(
                f"/runs/{run_id}/exports/google-sheets",
                follow_redirects=False,
            )
            assert first.status_code == 302
            assert "accounts.google.com" in first.headers["location"]

            second = await client.get(
                f"/runs/{run_id}/exports/google-sheets",
                follow_redirects=False,
            )
            assert second.status_code == 303
            assert "google_export=in_progress" in second.headers["location"]
            assert len(app.state.google_oauth_attempts) == 1
            assert len(app.state.google_export_run_locks) == 1
        await manager.close()

    asyncio.run(exercise())


def test_google_oauth_consent_cancellation_creates_no_export(tmp_path: Path) -> None:
    """Cancel OAuth consent and confirm no destination result is recorded."""
    settings = replace(
        _settings(tmp_path),
        google_oauth_client_id="synthetic-client-id",
        google_oauth_client_secret="synthetic-client-secret",
    )
    pipeline = FakePipelineRunner(tmp_path)
    manager = _manager(tmp_path, pipeline)
    app = create_app(settings=settings, manager=manager, resolver=fixture_resolver)

    async def exercise() -> None:
        """Run the OAuth cancellation path with synthetic credentials only."""
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            accepted = (await client.post("/runs", json=_payload())).json()
            run_id = accepted["run_id"]
            await _wait_for_status(client, run_id, "completed")
            private_dir = tmp_path / run_id / "private"
            private_dir.mkdir()
            (private_dir / "sheets-export.json").write_text("{}", encoding="utf-8")

            start = await client.get(
                f"/runs/{run_id}/exports/google-sheets", follow_redirects=False
            )
            state = parse_qs(urlsplit(start.headers["location"]).query)["state"][0]
            callback = await client.get(
                "/oauth/google/callback", params={"error": "access_denied", "state": state}
            )

            assert start.status_code == 302
            assert callback.status_code == 303
            assert "google_export=cancelled" in callback.headers["location"]
            assert app.state.google_oauth_attempts == {}
            assert app.state.google_export_run_locks == {}
            assert (await client.get("/oauth/google/result")).status_code == 404
        await manager.close()

    asyncio.run(exercise())

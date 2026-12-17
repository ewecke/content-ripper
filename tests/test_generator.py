"""Stage 6 output snapshots and safety checks."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from backend.generator import PackGenerationError, RebuildPackGenerator
from backend.generator.fixture import load_fixture_inputs
from backend.generator.validators import PackValidationError, validate_rendered_pack

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT_DIR = PROJECT_ROOT / "tests" / "snapshots" / "rebuild-pack"
FIXED_NOW = datetime(2026, 12, 15, 10, 30, tzinfo=UTC)


def _generate(tmp_path: Path, *, page_overrides: dict | None = None):
    """Generate a fixture Rebuild Pack for the test case."""
    pages, analyses, synthesis, request = load_fixture_inputs()
    if page_overrides:
        pages[0] = pages[0].model_copy(update=page_overrides)
    generator = RebuildPackGenerator(data_dir=tmp_path, clock=lambda: FIXED_NOW)
    result = generator.generate(
        pages,
        analyses,
        synthesis,
        request,
        run_id="snapshot",
        warnings=["Fixture warning."],
    )
    return result


def _normalized_run_report(text: str) -> str:
    """Normalize generated report text for deterministic comparisons."""
    report = json.loads(text)
    report["duration_seconds"] = 0.0
    report["generation"]["duration_seconds"] = 0.0
    return json.dumps(report, ensure_ascii=False, indent=2) + "\n"


def test_fixture_pack_matches_approved_snapshots(tmp_path: Path) -> None:
    """Test fixture pack matches approved snapshots."""
    result = _generate(tmp_path)
    output = result.output_dir
    actual_paths = {
        path.relative_to(output).as_posix() for path in output.rglob("*") if path.is_file()
    }
    expected_paths = {
        path.relative_to(SNAPSHOT_DIR).as_posix()
        for path in SNAPSHOT_DIR.rglob("*")
        if path.is_file()
    }
    assert actual_paths == expected_paths

    for relative_path in sorted(expected_paths):
        actual = (output / relative_path).read_text(encoding="utf-8")
        if relative_path == "run-report.json":
            actual = _normalized_run_report(actual)
        expected = (SNAPSHOT_DIR / relative_path).read_text(encoding="utf-8")
        assert actual == expected, f"Snapshot differs: {relative_path}"


def test_content_map_keeps_hostile_source_text_inert(tmp_path: Path) -> None:
    """Test content map keeps hostile source text inert."""
    hostile = "</script><script>alert('source')</script> {{untrusted}}"
    result = _generate(tmp_path, page_overrides={"title": hostile, "main_text": hostile})
    html = (result.output_dir / "content-map.html").read_text(encoding="utf-8")

    assert "<script>alert('source')</script>" not in html
    assert "\\u003c/script\\u003e\\u003cscript\\u003e" in html
    assert "innerHTML" not in html
    assert "textContent" in html


def test_generated_files_redact_sensitive_url_query_values(tmp_path: Path) -> None:
    """Test generated files redact sensitive url query values."""
    pages, analyses, synthesis, request = load_fixture_inputs()
    secret = "fixture-secret-value"
    pages[0] = pages[0].model_copy(
        update={
            "url": f"https://example.com/products?sessionToken={secret}&view=grid",
            "canonical_url": f"https://example.com/products?api_key={secret}",
            "links": pages[0].links.model_copy(
                update={"internal": [f"https://example.com/private?access_token={secret}"]}
            ),
        }
    )
    synthesis = synthesis.model_copy(
        update={
            "information_architecture": [
                synthesis.information_architecture[0].model_copy(
                    update={"path": f"/products?access_token={secret}"}
                )
            ],
            "redirects": [
                synthesis.redirects[0].model_copy(update={"from_": f"/old?api_key={secret}"})
            ],
        }
    )
    result = RebuildPackGenerator(data_dir=tmp_path, clock=lambda: FIXED_NOW).generate(
        pages,
        analyses,
        synthesis,
        request,
        run_id="redaction",
    )

    generated_text = "\n".join(
        path.read_text(encoding="utf-8") for path in result.output_dir.rglob("*") if path.is_file()
    )
    assert secret not in generated_text
    assert "view=grid" in generated_text


def test_run_report_combines_pipeline_usage_costs_failures_and_warnings(tmp_path: Path) -> None:
    """Test run report combines pipeline usage costs failures and warnings."""
    pages, analyses, synthesis, request = load_fixture_inputs()
    run_dir = tmp_path / "reported"
    run_dir.mkdir()
    (run_dir / "run-report.json").write_text(
        json.dumps(
            {
                "crawl": {"pages_found": 3, "pages_failed": 1},
                "analysis": {
                    "model": "gpt-6-luna",
                    "pages_failed": 2,
                    "usage": {
                        "input_tokens": 10,
                        "output_tokens": 5,
                        "cached_input_tokens": 2,
                        "total_tokens": 15,
                    },
                    "estimated_cost_usd": 0.1,
                    "warnings": ["Analysis warning."],
                },
                "synthesis": {
                    "model": "gpt-6-luna",
                    "status": "synthesis_failed",
                    "usage": {
                        "input_tokens": 20,
                        "output_tokens": 7,
                        "cached_input_tokens": 3,
                        "total_tokens": 27,
                    },
                    "estimated_cost_usd": 0.03,
                },
                "warnings": ["Pipeline warning."],
            }
        ),
        encoding="utf-8",
    )

    result = RebuildPackGenerator(data_dir=tmp_path, clock=lambda: FIXED_NOW).generate(
        pages,
        analyses,
        synthesis,
        request,
        run_id="reported",
        warnings=["Pipeline warning.", "Generator warning."],
    )
    report = json.loads((result.output_dir / "run-report.json").read_text(encoding="utf-8"))

    assert report["pages_found"] == 3
    assert report["failures"] == {
        "crawl": 1,
        "analysis": 2,
        "synthesis": 1,
        "generation": 0,
    }
    assert report["tokens"] == {
        "input_tokens": 30,
        "output_tokens": 12,
        "cached_input_tokens": 5,
        "total_tokens": 42,
    }
    assert report["estimated_cost_usd"] == 0.13
    assert report["duration_seconds"] == 1800.0
    assert report["warnings"] == ["Analysis warning.", "Pipeline warning.", "Generator warning."]


def test_generator_rejects_path_traversal_run_id(tmp_path: Path) -> None:
    """Test generator rejects path traversal run id."""
    pages, analyses, synthesis, request = load_fixture_inputs()
    generator = RebuildPackGenerator(data_dir=tmp_path, clock=lambda: FIXED_NOW)

    with pytest.raises(PackGenerationError, match="run_id"):
        generator.generate(pages, analyses, synthesis, request, run_id="../outside")


def test_pack_validator_rejects_unresolved_template_placeholder() -> None:
    """Test pack validator rejects unresolved template placeholder."""
    files = {
        "README.md": "",
        "REBUILD_BRIEF.md": "\n".join(f"## {number}. Section" for number in range(13))
        + "\n{{unresolved}}",
        "content-map.html": '<script type="application/json" id="site-data">{}</script>',
        "content-model.md": "",
        "improvements.md": "",
        "redirects.csv": "from,to,reason\n",
        "run-report.json": "{}",
        "sitemap.json": "{}",
    }

    with pytest.raises(PackValidationError, match="placeholder"):
        validate_rendered_pack(files, set())

"""Stage 8 evaluation checks over the local mock websites only."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from backend.generator.fixture import load_fixture_inputs
from backend.generator.generator import RebuildPackGenerator
from eval.run_eval import _evaluate_reviews, _evaluate_run, evaluate


def test_evaluation_uses_fixture_sites_without_model_metrics() -> None:
    """Test evaluation uses fixture sites without model metrics."""
    report = asyncio.run(evaluate())

    assert report["evaluation_scope"].startswith("local fixture crawl only")
    assert all(
        result["crawl_coverage_percent"] == 100
        for result in report["fixture_crawl_checks"].values()
    )
    assert all(
        result["broken_link_recall_percent"] == 100
        for result in report["fixture_crawl_checks"].values()
    )
    assert report["fixture_compliance"]["passed"] is True
    assert report["generator_contract_check"]["validated"] is True
    assert report["runs"] == {}
    assert report["human_rating"]["status"] == "not_evaluated"


def test_saved_run_metrics_validate_analysis_pack_and_reviewer_scores(tmp_path: Path) -> None:
    """Test saved run metrics validate analysis pack and reviewer scores."""
    pages, analyses, synthesis, request = load_fixture_inputs()
    run_dir = tmp_path / "scored-run"
    (run_dir / "pages").mkdir(parents=True)
    (run_dir / "analyses").mkdir()
    (run_dir / "pages" / f"{pages[0].page_id}.json").write_text(
        pages[0].model_dump_json(), encoding="utf-8"
    )
    (run_dir / "analyses" / f"{analyses[0].page_id}.json").write_text(
        analyses[0].model_dump_json(), encoding="utf-8"
    )
    (run_dir / "run-report.json").write_text(
        json.dumps(
            {
                "analysis": {"pages_total": 1},
                "duration_seconds": 10,
                "estimated_cost_usd": 0.02,
            }
        ),
        encoding="utf-8",
    )
    RebuildPackGenerator(data_dir=tmp_path).generate(
        pages,
        analyses,
        synthesis,
        request,
        run_id=run_dir.name,
    )

    result = _evaluate_run(
        "static",
        run_dir,
        [{"path": "/products", "page_type": analyses[0].page_type}],
        set(),
    )
    assert result["metrics"]["crawl_coverage"]["status"] == "pass"
    assert result["metrics"]["schema_valid_llm_json"]["status"] == "pass"
    assert result["metrics"]["page_type_accuracy"]["status"] == "pass"
    assert result["metrics"]["complete_valid_pack"]["value"] == 100
    assert result["metrics"]["projected_seconds_for_50_pages"]["status"] == ("insufficient_sample")

    reviews = tmp_path / "reviews.csv"
    reviews.write_text("reviewer_id,rating\nr1,5\nr2,4\nr3,4\n", encoding="utf-8")
    assert _evaluate_reviews(reviews)["value"] == 4.33

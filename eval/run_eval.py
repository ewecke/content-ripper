"""Evaluate saved Rebuild Pack runs against the checked-in fixture labels.

The default run uses only local mocked HTTP sites. It never calls the language model or the
public internet. Pass ``--run KIND=PATH`` for each real, authorized run to score model metrics.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import tempfile
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from backend.agents.evidence import check_analysis_evidence
from backend.crawler.crawler import RobotsDeniedError, WebsiteCrawler
from backend.crawler.network import DomainRateLimiter
from backend.generator.fixture import load_fixture_inputs
from backend.generator.generator import RebuildPackGenerator
from backend.generator.validators import PackValidationError, validate_rendered_pack
from backend.schemas import CrawlRequest, PageAnalysis, PageRecord
from tests.fixtures.site_server import FIXTURE_HOSTS, FixtureRenderer, FixtureSite, fixture_resolver

ROOT = Path(__file__).resolve().parents[1]
LABELS_PATH = ROOT / "eval" / "labels" / "fixture_sites.json"
BROKEN_LINK_LABELS_PATH = ROOT / "eval" / "labels" / "broken_links.json"
SITE_KINDS = tuple(FIXTURE_HOSTS)


def _load_json(path: Path) -> Any:
    """Load and parse a JSON file used by the offline evaluator."""
    return json.loads(path.read_text(encoding="utf-8"))


def _read_labels(path: Path) -> dict[str, Any]:
    """Read expected page and crawl labels for the selected fixture site."""
    labels = _load_json(path)
    if not isinstance(labels, dict):
        raise ValueError("The labels file must contain a JSON object")
    missing = set(SITE_KINDS) - labels.keys()
    if missing:
        raise ValueError(f"The labels file is missing site groups: {sorted(missing)}")
    for kind in SITE_KINDS:
        if not isinstance(labels[kind], list):
            raise ValueError(f"The labels for {kind} must be a list")
    return labels


def _read_broken_link_labels(path: Path) -> set[str]:
    """Read the manually labeled broken-link URL set."""
    labels = _load_json(path)
    if not isinstance(labels, dict) or not isinstance(labels.get("paths"), list):
        raise ValueError("The broken-link labels file must contain a paths list")
    return {str(value) for value in labels["paths"]}


def _parse_runs(values: Sequence[str]) -> dict[str, Path]:
    """Parse run arguments and map each site label to its data directory."""
    runs: dict[str, Path] = {}
    for value in values:
        kind, separator, raw_path = value.partition("=")
        if not separator or kind not in SITE_KINDS or not raw_path:
            raise ValueError(f"Invalid run mapping {value!r}; use KIND=PATH")
        if kind in runs:
            raise ValueError(f"Only one run may be supplied for {kind}")
        runs[kind] = Path(raw_path).expanduser().resolve()
    return runs


async def _crawl_local_fixture(kind: str, data_dir: Path) -> tuple[list[PageRecord], list[str]]:
    """Run the crawler against a local fixture server and collect its pages."""
    site = FixtureSite(kind)
    request = CrawlRequest(
        url=f"https://{site.hostname}/",
        max_pages=20,
        max_depth=3,
        render_js=kind == "js_heavy",
        authorization_confirmed=True,
    )
    crawler = WebsiteCrawler(
        data_dir=data_dir,
        resolver=fixture_resolver,
        transport_factory=lambda _target: site.transport(),
        renderer=FixtureRenderer(),
        minimum_request_interval=0,
        blocked_domains=(),
    )
    result = await crawler.crawl(request, run_id=f"eval-{kind}")
    return result.pages, result.warnings


async def _check_compliance(data_dir: Path) -> dict[str, Any]:
    """Measure robots and request-rate behavior on the local fixture."""
    # Record each compliance assertion separately so the report exposes failed controls.
    checks: dict[str, bool] = {}

    async def fake_sleep(seconds: float) -> None:
        """Yield without real delay so fixture rate-limit checks remain deterministic."""
        now[0] += seconds
        sleeps.append(seconds)

    # Replace real time with mutable fixture state so rate checks remain deterministic.
    now = [0.0]
    sleeps: list[float] = []
    limiter = DomainRateLimiter(clock=lambda: now[0], sleeper=fake_sleep)
    await limiter.wait("fixture.test")
    await limiter.wait("fixture.test")
    checks["minimum_one_second_interval"] = bool(sleeps and sleeps[0] >= 1.0)

    try:
        pages, _warnings = await _crawl_local_fixture("static", data_dir)
        checks["identified_user_agent_and_allowed_robots"] = len(pages) == 20
    except Exception:
        checks["identified_user_agent_and_allowed_robots"] = False

    denied_site = FixtureSite("static", robots_text="User-agent: *\nDisallow: /\n")
    request = CrawlRequest(
        url=f"https://{denied_site.hostname}/",
        max_pages=1,
        max_depth=1,
        render_js=False,
        authorization_confirmed=True,
    )
    denied_crawler = WebsiteCrawler(
        data_dir=data_dir,
        resolver=fixture_resolver,
        transport_factory=lambda _target: denied_site.transport(),
        minimum_request_interval=0,
        blocked_domains=(),
    )
    try:
        await denied_crawler.crawl(request, run_id="eval-robots-denied")
    except RobotsDeniedError:
        checks["robots_disallow_stops_crawl"] = True
    except Exception:
        checks["robots_disallow_stops_crawl"] = False
    else:
        checks["robots_disallow_stops_crawl"] = False

    return {
        "checks": checks,
        "value": round(sum(checks.values()) / len(checks) * 100, 2),
        "passed": all(checks.values()),
    }


def _metric(
    value: float | int | None,
    target: str,
    *,
    status: str | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """Build a metric result with a value, target, and evaluation status."""
    return {
        "value": value,
        "target": target,
        "status": status or ("not_evaluated" if value is None else "measured"),
        **({"reason": reason} if reason else {}),
    }


def _evaluate_run(
    kind: str,
    run_dir: Path,
    labels: list[dict[str, Any]],
    expected_broken_paths: set[str],
) -> dict[str, Any]:
    """Score a completed model-backed run against its labeled site data."""
    pages_dir = run_dir / "pages"
    analyses_dir = run_dir / "analyses"
    output_dir = run_dir / "output"
    # Index valid page records by URL path so labels and generated output can be compared.
    page_records: dict[str, PageRecord] = {}
    for path in pages_dir.glob("*.json") if pages_dir.is_dir() else ():
        try:
            page = PageRecord.model_validate_json(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        page_records[urlsplit(page.url).path or "/"] = page

    # Keep only analyses that satisfy the same Pydantic contract used by the application.
    valid_analyses: dict[str, PageAnalysis] = {}
    analysis_files = list(analyses_dir.glob("*.json")) if analyses_dir.is_dir() else []
    valid_count = 0
    for path in analysis_files:
        try:
            analysis = PageAnalysis.model_validate_json(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        valid_count += 1
        page = next(
            (item for item in page_records.values() if item.page_id == analysis.page_id), None
        )
        if page:
            valid_analyses[urlsplit(page.url).path or "/"] = analysis

    # Compare manual expectations with paths from valid page records and analyses.
    expected_paths = {item["path"] for item in labels}
    found_paths = expected_paths & page_records.keys()
    # Score page types only where a manual label and valid model analysis both exist.
    type_samples = [
        item for item in labels if item["path"] in valid_analyses and "page_type" in item
    ]
    correct_types = sum(
        valid_analyses[item["path"]].page_type == item["page_type"] for item in type_samples
    )

    evidence_total = evidence_verified = 0
    for path, analysis in valid_analyses.items():
        page = page_records.get(path)
        if page:
            checked = check_analysis_evidence(page, analysis)
            evidence_total += checked.total
            evidence_verified += checked.verified

    broken_total = broken_found = 0
    for path in expected_paths & page_records.keys():
        for expected in expected_broken_paths:
            broken_total += 1
            record = page_records[path]
            broken_found += any(urlsplit(link).path == expected for link in record.links.broken)

    # Load the saved pipeline report when available for timing and cost metrics.
    report = {}
    report_path = run_dir / "run-report.json"
    if report_path.is_file():
        try:
            report = _load_json(report_path)
        except (OSError, json.JSONDecodeError):
            pass
    analysis_report = report.get("analysis", {}) if isinstance(report, dict) else {}
    pages_analyzed = int(analysis_report.get("pages_total", len(valid_analyses)) or 0)
    seconds = report.get("duration_seconds") if isinstance(report, dict) else None
    cost = report.get("estimated_cost_usd") if isinstance(report, dict) else None
    runtime_per_50 = (
        float(seconds) / pages_analyzed * 50 if seconds is not None and pages_analyzed else None
    )
    cost_per_50 = float(cost) / pages_analyzed * 50 if cost is not None and pages_analyzed else None

    pack_status: bool | None = None
    if output_dir.is_dir():
        try:
            # Build a path-to-content view for deterministic pack validation.
            files = {
                path.relative_to(output_dir).as_posix(): path.read_text(encoding="utf-8")
                for path in output_dir.rglob("*")
                if path.is_file() and not path.is_symlink()
            }
            # Require one page document for each generated page path in the pack.
            expected_page_files = {
                path for path in files if path.startswith("pages/") and path.endswith(".md")
            }
            validate_rendered_pack(files, expected_page_files)
            pack_status = True
        except (OSError, UnicodeDecodeError, PackValidationError):
            pack_status = False

    return {
        "site": kind,
        "run_dir": str(run_dir),
        "labeled_pages": len(expected_paths),
        "crawled_pages": len(found_paths),
        "analysis_files": len(analysis_files),
        "valid_analysis_files": valid_count,
        "metrics": {
            "crawl_coverage": _metric(
                round(len(found_paths) / len(expected_paths) * 100, 2) if expected_paths else None,
                ">= 90%",
                status=(
                    "not_evaluated"
                    if not expected_paths
                    else "pass" if len(found_paths) / len(expected_paths) >= 0.9 else "fail"
                ),
            ),
            "schema_valid_llm_json": _metric(
                round(valid_count / len(analysis_files) * 100, 2) if analysis_files else None,
                "100%",
                status=(
                    "not_evaluated"
                    if not analysis_files
                    else "pass" if valid_count == len(analysis_files) else "fail"
                ),
            ),
            "page_type_accuracy": _metric(
                round(correct_types / len(type_samples) * 100, 2) if type_samples else None,
                ">= 85%",
                status=(
                    "not_evaluated"
                    if not type_samples
                    else "pass" if correct_types / len(type_samples) >= 0.85 else "fail"
                ),
            ),
            "evidence_verifiability": _metric(
                round(evidence_verified / evidence_total * 100, 2) if evidence_total else None,
                ">= 95%",
                status=(
                    "not_evaluated"
                    if not evidence_total
                    else "pass" if evidence_verified / evidence_total >= 0.95 else "fail"
                ),
            ),
            "broken_link_recall": _metric(
                round(broken_found / broken_total * 100, 2) if broken_total else None,
                ">= 90%",
                status=(
                    "not_evaluated"
                    if not broken_total
                    else "pass" if broken_found / broken_total >= 0.9 else "fail"
                ),
                reason=None if broken_total else "No labeled broken-link examples are configured.",
            ),
            "projected_seconds_for_50_pages": _metric(
                round(runtime_per_50, 2) if runtime_per_50 is not None else None,
                "<= 300 seconds",
                status=(
                    "not_evaluated"
                    if runtime_per_50 is None
                    else (
                        "insufficient_sample"
                        if pages_analyzed < 50
                        else "pass" if runtime_per_50 <= 300 else "fail"
                    )
                ),
                reason=(
                    ("Linear projection from this run; use a 50-page run for a direct measurement.")
                    if runtime_per_50 is not None and pages_analyzed < 50
                    else None
                ),
            ),
            "projected_cost_usd_for_50_pages": _metric(
                round(cost_per_50, 6) if cost_per_50 is not None else None,
                "<= $1.00",
                status=(
                    "not_evaluated"
                    if cost_per_50 is None
                    else (
                        "insufficient_sample"
                        if pages_analyzed < 50
                        else "pass" if cost_per_50 <= 1.0 else "fail"
                    )
                ),
                reason=(
                    ("Linear projection from this run; cost is an estimate from model token usage.")
                    if cost_per_50 is not None and pages_analyzed < 50
                    else None
                ),
            ),
            "complete_valid_pack": _metric(
                100 if pack_status is True else 0 if pack_status is False else None,
                "100%",
                status=(
                    "not_evaluated" if pack_status is None else "pass" if pack_status else "fail"
                ),
                reason=(
                    "No output directory was found for this run." if pack_status is None else None
                ),
            ),
        },
    }


def _evaluate_reviews(path: Path | None) -> dict[str, Any]:
    """Calculate reviewer scores when a valid review CSV is supplied."""
    if path is None or not path.is_file():
        return _metric(None, "average >= 4.0 from 3 reviewers", reason="Provide a reviewer CSV.")
    with path.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    ratings: list[int] = []
    reviewers: set[str] = set()
    for row in rows:
        reviewer = row.get("reviewer_id", "").strip()
        try:
            rating = int(row.get("rating", ""))
        except ValueError:
            continue
        if reviewer and reviewer not in reviewers and 1 <= rating <= 5:
            reviewers.add(reviewer)
            ratings.append(rating)
    if len(ratings) < 3:
        return _metric(
            sum(ratings) / len(ratings) if ratings else None,
            "average >= 4.0 from 3 reviewers",
            reason=f"Only {len(ratings)} valid independent reviewer ratings were found.",
        )
    average = round(sum(ratings) / len(ratings), 2)
    return {
        "value": average,
        "target": "average >= 4.0 from 3 reviewers",
        "status": "measured",
        "reviewers": len(ratings),
    }


def _evaluate_pack_fixture(data_dir: Path) -> dict[str, Any]:
    """Check the generated pack against its deterministic fixture contract."""
    pages, analyses, synthesis, request = load_fixture_inputs()
    result = RebuildPackGenerator(data_dir=data_dir).generate(
        pages,
        analyses,
        synthesis,
        request,
        run_id="eval-pack-check",
    )
    return {
        "validated": True,
        "files": len(result.files),
        "fixture_pages": len(pages),
    }


async def evaluate(
    *,
    labels_path: Path = LABELS_PATH,
    broken_link_labels_path: Path = BROKEN_LINK_LABELS_PATH,
    runs: dict[str, Path] | None = None,
    reviews_path: Path | None = None,
) -> dict[str, Any]:
    """Run fixture checks and any supplied model-backed evaluations, then build the report."""
    labels = _read_labels(labels_path)
    expected_broken_paths = _read_broken_link_labels(broken_link_labels_path)
    runs = runs or {}
    with tempfile.TemporaryDirectory(prefix="rebuild-pack-eval-") as temporary:
        data_dir = Path(temporary)
        # Store separate metric summaries for each local fixture site.
        fixture_results: dict[str, Any] = {}
        for kind in SITE_KINDS:
            started = time.monotonic()
            pages, warnings = await _crawl_local_fixture(kind, data_dir)
            elapsed = time.monotonic() - started
            expected_paths = {item["path"] for item in labels[kind]}
            found_paths = {urlsplit(page.url).path or "/" for page in pages}
            expected_broken = expected_broken_paths
            # Restrict broken-link scoring to pages that have manual path labels.
            labeled_pages = [
                page for page in pages if (urlsplit(page.url).path or "/") in expected_paths
            ]
            broken_expected = len(labeled_pages) * len(expected_broken)
            broken_found = sum(
                urlsplit(link).path in expected_broken
                for page in labeled_pages
                for link in page.links.broken
            )
            # Each fixture result compares observed pages and broken links with manual labels.
            fixture_results[kind] = {
                "crawl_coverage_percent": round(
                    len(expected_paths & found_paths) / max(1, len(expected_paths)) * 100, 2
                ),
                "broken_link_recall_percent": (
                    round(broken_found / broken_expected * 100, 2) if broken_expected else None
                ),
                "pages_crawled": len(pages),
                "duration_seconds": round(elapsed, 3),
                "warnings": warnings,
            }
        compliance = await _check_compliance(data_dir)
        with tempfile.TemporaryDirectory(prefix="rebuild-pack-pack-check-") as pack_tmp:
            pack_fixture = _evaluate_pack_fixture(Path(pack_tmp))

        # Score only completed runs explicitly supplied by the evaluator caller.
        per_run = {
            kind: _evaluate_run(kind, run_dir, labels[kind], expected_broken_paths)
            for kind, run_dir in runs.items()
        }
        # Keep report sections separate so fixture checks cannot be mistaken for model metrics.
        results = {
            "generated_at": datetime.now(UTC).isoformat(),
            "evaluation_scope": (
                "local fixture crawl only; no model requests or public site fetches"
            ),
            "fixture_crawl_checks": fixture_results,
            "fixture_compliance": compliance,
            "generator_contract_check": pack_fixture,
            "runs": per_run,
            "human_rating": _evaluate_reviews(reviews_path),
            "notes": [
                "LLM metrics require completed run directories passed with --run KIND=PATH.",
                "Human rating requires three independent scores in a reviewer CSV.",
                "Broken-link recall uses the manually declared fixture path labels.",
            ],
        }
    return results


def main() -> None:
    """Parse command-line options and run the selected local fixture generation."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--labels", type=Path, default=LABELS_PATH)
    parser.add_argument("--broken-link-labels", type=Path, default=BROKEN_LINK_LABELS_PATH)
    parser.add_argument(
        "--run",
        action="append",
        default=[],
        metavar="KIND=PATH",
        help="completed run directory; repeat for static, wordpress, and js_heavy",
    )
    parser.add_argument("--reviews", type=Path, help="CSV with reviewer_id,rating columns")
    parser.add_argument("--output", type=Path, help="write the report to this path")
    args = parser.parse_args()
    try:
        report = asyncio.run(
            evaluate(
                labels_path=args.labels,
                broken_link_labels_path=args.broken_link_labels,
                runs=_parse_runs(args.run),
                reviews_path=args.reviews,
            )
        )
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        parser.error(str(exc))
    serialized = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(serialized, encoding="utf-8")
    print(serialized, end="")


if __name__ == "__main__":
    main()

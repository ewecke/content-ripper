"""Run a fully local Stage 6 generator checkpoint from the checked-in fixture."""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
from pathlib import Path

from backend.config import get_settings
from backend.generator import RebuildPackGenerator
from backend.generator.fixture import load_fixture_inputs


def main() -> None:
    """Parse command-line options and run the selected local fixture generation."""
    parser = argparse.ArgumentParser(description="Generate a local fixture Rebuild Pack.")
    parser.add_argument(
        "--fixture",
        action="store_true",
        required=True,
        help="Use the checked-in schema fixture; this command never crawls or calls an LLM.",
    )
    parser.add_argument("--run-id", default="stage6-fixture")
    parser.add_argument("--data-dir", type=Path, default=None)
    args = parser.parse_args()

    pages, analyses, synthesis, request = load_fixture_inputs()
    pages[0] = pages[0].model_copy(update={"fetched_at": datetime.now(UTC)})
    settings = get_settings()
    generator = RebuildPackGenerator(data_dir=args.data_dir or settings.data_dir)
    result = generator.generate(
        pages,
        analyses,
        synthesis,
        request,
        run_id=args.run_id,
        warnings=["Generated from the checked-in contract fixture; no crawl or model call ran."],
    )
    print(f"Generated {len(result.files)} files in {result.output_dir}")


if __name__ == "__main__":
    main()

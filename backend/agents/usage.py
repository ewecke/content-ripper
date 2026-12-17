"""Token usage parsing and standard GPT-6 Luna cost estimates."""

from __future__ import annotations

from typing import Any

_GPT_6_LUNA_INPUT_PRICE_PER_MILLION = 0.10
_GPT_6_LUNA_CACHED_INPUT_PRICE_PER_MILLION = 0.01
_GPT_6_LUNA_OUTPUT_PRICE_PER_MILLION = 0.50


def read_token_usage(usage: Any) -> dict[str, int]:
    """Normalize token counts returned by a model API response."""
    if usage is None:
        return {
            "input_tokens": 0,
            "output_tokens": 0,
            "cached_input_tokens": 0,
            "total_tokens": 0,
        }
    input_tokens = nonnegative_int(getattr(usage, "input_tokens", 0))
    output_tokens = nonnegative_int(getattr(usage, "output_tokens", 0))
    input_details = getattr(usage, "input_tokens_details", None)
    cached_input_tokens = min(
        input_tokens,
        nonnegative_int(getattr(input_details, "cached_tokens", 0)),
    )
    total_tokens = nonnegative_int(getattr(usage, "total_tokens", input_tokens + output_tokens))
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cached_input_tokens": cached_input_tokens,
        "total_tokens": total_tokens,
    }


def nonnegative_int(value: Any) -> int:
    """Convert a usage value to a nonnegative integer, defaulting invalid input to zero."""
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def estimate_cost_usd(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cached_input_tokens: int = 0,
) -> float | None:
    """Estimate standard text-token cost for gpt-6-luna; unknown models return None."""
    if model.casefold() != "gpt-6-luna":
        return None
    uncached_tokens = max(0, input_tokens - cached_input_tokens)
    cost = (
        uncached_tokens * _GPT_6_LUNA_INPUT_PRICE_PER_MILLION
        + cached_input_tokens * _GPT_6_LUNA_CACHED_INPUT_PRICE_PER_MILLION
        + output_tokens * _GPT_6_LUNA_OUTPUT_PRICE_PER_MILLION
    ) / 1_000_000
    return round(cost, 12)

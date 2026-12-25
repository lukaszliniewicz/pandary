from decimal import Decimal

from pandary.ai.usage import (
    TOKEN_PRICING_SCHEMA,
    estimate_cost,
    metered_usage,
    normalize_usage,
)


def test_normalizes_vertex_reasoning_and_modalities() -> None:
    usage = normalize_usage(
        {
            "promptTokenCount": 1190,
            "candidatesTokenCount": 150,
            "thoughtsTokenCount": 476,
            "totalTokenCount": 1816,
            "promptTokensDetails": [
                {"modality": "IMAGE", "tokenCount": 1100},
                {"modality": "TEXT", "tokenCount": 90},
            ],
        }
    )

    assert usage.input_tokens == 1190
    assert usage.visible_output_tokens == 150
    assert usage.reasoning_output_tokens == 476
    assert usage.output_tokens == 626
    assert usage.total_tokens == 1816
    assert usage.input_by_modality == {"image": 1100, "text": 90}


def test_prices_real_gemini_36_flash_probe() -> None:
    usage = normalize_usage(
        {
            "promptTokenCount": 1190,
            "candidatesTokenCount": 150,
            "thoughtsTokenCount": 476,
            "totalTokenCount": 1816,
        }
    )
    estimate = estimate_cost(
        usage,
        {
            "schema": TOKEN_PRICING_SCHEMA,
            "currency": "USD",
            "unit_tokens": 1_000_000,
            "input": 1.5,
            "cached_input": 0.15,
            "output": 7.5,
        },
    )

    assert estimate.status == "estimated"
    assert estimate.amount == Decimal("0.006480")


def test_openai_reasoning_is_not_double_counted() -> None:
    usage = normalize_usage(
        {
            "prompt_tokens": 1000,
            "completion_tokens": 600,
            "total_tokens": 1600,
            "prompt_tokens_details": {"cached_tokens": 400},
            "completion_tokens_details": {"reasoning_tokens": 450},
        }
    )
    estimate = estimate_cost(
        usage,
        {
            "schema": TOKEN_PRICING_SCHEMA,
            "currency": "USD",
            "unit_tokens": 1_000_000,
            "input": 2,
            "cached_input": 1,
            "output": 10,
        },
    )

    assert usage.output_tokens == 600
    assert usage.visible_output_tokens == 150
    assert usage.reasoning_output_tokens == 450
    assert estimate.amount == Decimal("0.007600")


def test_anthropic_cache_categories_are_added_to_total_input() -> None:
    usage = normalize_usage(
        {
            "input_tokens": 100,
            "cache_creation_input_tokens": 300,
            "cache_read_input_tokens": 600,
            "output_tokens": 50,
        }
    )
    estimate = estimate_cost(
        usage,
        {
            "schema": TOKEN_PRICING_SCHEMA,
            "currency": "USD",
            "input": 3,
            "cached_input": 0.3,
            "cache_write_input": 3.75,
            "output": 15,
        },
    )

    assert usage.input_tokens == 1000
    assert usage.cached_input_tokens == 600
    assert usage.cache_write_input_tokens == 300
    assert estimate.amount == Decimal("0.002355")


def test_total_only_usage_is_retained_but_not_invented_for_cost() -> None:
    report, amount = metered_usage(
        {"total_tokens": 42},
        {
            "schema": TOKEN_PRICING_SCHEMA,
            "currency": "USD",
            "input": 1,
            "cached_input": 0.1,
            "output": 2,
        },
    )

    assert report["total_tokens"] == 42
    assert report["_pandary"]["cost"]["status"] == "unavailable"  # type: ignore[index]
    assert amount is None


def test_modality_specific_input_rates_apply_when_breakdown_is_complete() -> None:
    usage = normalize_usage(
        {
            "promptTokenCount": 1500,
            "candidatesTokenCount": 100,
            "promptTokensDetails": [
                {"modality": "AUDIO", "tokenCount": 1000},
                {"modality": "TEXT", "tokenCount": 500},
            ],
        }
    )
    estimate = estimate_cost(
        usage,
        {
            "schema": TOKEN_PRICING_SCHEMA,
            "currency": "USD",
            "input": 0.3,
            "cached_input": 0.03,
            "output": 2.5,
            "input_by_modality": {"audio": 1.0},
        },
    )

    assert estimate.amount == Decimal("0.001400")


def test_zero_modality_rate_is_free_rather_than_charged_at_the_input_rate() -> None:
    usage = normalize_usage(
        {
            "promptTokenCount": 1500,
            "candidatesTokenCount": 100,
            "promptTokensDetails": [
                {"modality": "IMAGE", "tokenCount": 1000},
                {"modality": "TEXT", "tokenCount": 500},
            ],
        }
    )
    estimate = estimate_cost(
        usage,
        {
            "schema": TOKEN_PRICING_SCHEMA,
            "input": 0.3,
            "output": 2.5,
            "input_by_modality": {"image": 0},
        },
    )

    assert estimate.amount == Decimal("0.000400")

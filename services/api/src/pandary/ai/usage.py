"""Provider-neutral token metering and immutable cost estimates."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from pandary.db.base import JsonObject

USAGE_SCHEMA = "pandary.model-usage.v1"
TOKEN_PRICING_SCHEMA = "pandary.token-pricing.v1"
MILLION_TOKENS = 1_000_000


@dataclass(frozen=True, slots=True)
class NormalizedUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    visible_output_tokens: int | None = None
    reasoning_output_tokens: int = 0
    cached_input_tokens: int = 0
    cache_write_input_tokens: int = 0
    total_tokens: int | None = None
    input_by_modality: dict[str, int] = field(default_factory=dict)
    cached_input_by_modality: dict[str, int] = field(default_factory=dict)
    provider_reported_total: int | None = None

    @property
    def complete_for_token_cost(self) -> bool:
        return self.input_tokens is not None and self.output_tokens is not None

    def as_json(self) -> JsonObject:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "visible_output_tokens": self.visible_output_tokens,
            "reasoning_output_tokens": self.reasoning_output_tokens,
            "cached_input_tokens": self.cached_input_tokens,
            "cache_write_input_tokens": self.cache_write_input_tokens,
            "total_tokens": self.total_tokens,
            "input_by_modality": self.input_by_modality,
            "cached_input_by_modality": self.cached_input_by_modality,
            "provider_reported_total": self.provider_reported_total,
            "complete_for_token_cost": self.complete_for_token_cost,
        }


@dataclass(frozen=True, slots=True)
class CostEstimate:
    amount: Decimal | None
    currency: str
    status: str
    detail: JsonObject

    def as_json(self) -> JsonObject:
        return {
            "status": self.status,
            "currency": self.currency,
            "amount": format(self.amount, "f") if self.amount is not None else None,
            **self.detail,
        }


def _count(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _nested_count(source: dict[str, Any], object_key: str, count_key: str) -> int:
    nested = source.get(object_key)
    if not isinstance(nested, dict):
        return 0
    return _count(nested.get(count_key)) or 0


def _modality(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    normalized = value.strip().lower().replace("/", "_").replace("-", "_")
    aliases = {
        "document": "pdf",
        "application_pdf": "pdf",
    }
    return aliases.get(normalized, normalized)


def _modality_counts(value: object) -> dict[str, int]:
    if not isinstance(value, list):
        return {}
    counts: dict[str, int] = {}
    for item in value:
        if not isinstance(item, dict):
            continue
        modality = _modality(item.get("modality"))
        count = _count(item.get("tokenCount"))
        if modality is not None and count is not None:
            counts[modality] = counts.get(modality, 0) + count
    return counts


def normalize_usage(usage: dict[str, Any]) -> NormalizedUsage:
    """Normalize Vertex, OpenAI-compatible, and Anthropic token counters.

    Output tokens always include reasoning tokens when the provider bills reasoning as
    output. ``visible_output_tokens`` retains the user-visible portion when the
    provider reports the split.
    """

    if "promptTokenCount" in usage or "candidatesTokenCount" in usage:
        prompt = _count(usage.get("promptTokenCount"))
        tool_prompt = _count(usage.get("toolUsePromptTokenCount")) or 0
        candidates = _count(usage.get("candidatesTokenCount"))
        thoughts = _count(usage.get("thoughtsTokenCount")) or 0
        input_tokens = prompt + tool_prompt if prompt is not None else None
        output_tokens = candidates + thoughts if candidates is not None else None
        input_by_modality = _modality_counts(usage.get("promptTokensDetails"))
        tool_modalities = _modality_counts(usage.get("toolUsePromptTokensDetails"))
        for modality, count in tool_modalities.items():
            input_by_modality[modality] = input_by_modality.get(modality, 0) + count
        cached_by_modality = _modality_counts(usage.get("cacheTokensDetails"))
        provider_total = _count(usage.get("totalTokenCount"))
        calculated_total = (
            input_tokens + output_tokens
            if input_tokens is not None and output_tokens is not None
            else None
        )
        return NormalizedUsage(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            visible_output_tokens=candidates,
            reasoning_output_tokens=thoughts,
            cached_input_tokens=_count(usage.get("cachedContentTokenCount")) or 0,
            total_tokens=provider_total or calculated_total,
            input_by_modality=input_by_modality,
            cached_input_by_modality=cached_by_modality,
            provider_reported_total=provider_total,
        )

    input_tokens = _count(usage.get("input_tokens"))
    output_tokens = _count(usage.get("output_tokens"))
    if input_tokens is None:
        input_tokens = _count(usage.get("prompt_tokens"))
    if output_tokens is None:
        output_tokens = _count(usage.get("completion_tokens"))
    provider_total = _count(usage.get("total_tokens"))

    input_details_key = (
        "input_tokens_details" if isinstance(usage.get("input_tokens_details"), dict) else None
    )
    if input_details_key is None and isinstance(usage.get("prompt_tokens_details"), dict):
        input_details_key = "prompt_tokens_details"
    output_details_key = (
        "output_tokens_details" if isinstance(usage.get("output_tokens_details"), dict) else None
    )
    if output_details_key is None and isinstance(usage.get("completion_tokens_details"), dict):
        output_details_key = "completion_tokens_details"

    cached = _nested_count(usage, input_details_key, "cached_tokens") if input_details_key else 0
    reasoning = (
        _nested_count(usage, output_details_key, "reasoning_tokens") if output_details_key else 0
    )
    openai_input_by_modality: dict[str, int] = {}
    if input_tokens is not None:
        audio = _nested_count(usage, input_details_key, "audio_tokens") if input_details_key else 0
        if audio:
            openai_input_by_modality["audio"] = audio
            if input_tokens >= audio:
                openai_input_by_modality["text"] = input_tokens - audio

    cache_read = _count(usage.get("cache_read_input_tokens")) or cached
    cache_write = _count(usage.get("cache_creation_input_tokens")) or 0
    if "cache_read_input_tokens" in usage or "cache_creation_input_tokens" in usage:
        base_input = input_tokens or 0
        input_tokens = base_input + cache_read + cache_write

    calculated_total = (
        input_tokens + output_tokens
        if input_tokens is not None and output_tokens is not None
        else None
    )
    return NormalizedUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        visible_output_tokens=(output_tokens - reasoning if output_tokens is not None else None),
        reasoning_output_tokens=reasoning,
        cached_input_tokens=cache_read,
        cache_write_input_tokens=cache_write,
        total_tokens=provider_total or calculated_total,
        input_by_modality=openai_input_by_modality,
        provider_reported_total=provider_total,
    )


def _decimal(value: object) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        parsed = Decimal(str(value))
    except InvalidOperation, ValueError:
        return None
    return parsed if parsed.is_finite() and parsed >= 0 else None


def _recognized_pricing_snapshot(pricing: dict[str, object]) -> JsonObject:
    allowed = {
        "schema",
        "currency",
        "unit_tokens",
        "service_tier",
        "input",
        "cached_input",
        "cache_write_input",
        "output",
        "input_by_modality",
        "long_context",
        "source_url",
        "effective_date",
        "notes",
    }
    return {key: value for key, value in pricing.items() if key in allowed}


def _rate(source: dict[str, object], key: str) -> Decimal | None:
    return _decimal(source.get(key))


def estimate_cost(usage: NormalizedUsage, pricing: dict[str, object]) -> CostEstimate:
    currency_value = pricing.get("currency", "USD")
    currency = currency_value if isinstance(currency_value, str) else "USD"
    snapshot = _recognized_pricing_snapshot(pricing)
    if pricing.get("schema") != TOKEN_PRICING_SCHEMA:
        return CostEstimate(
            amount=None,
            currency=currency,
            status="unavailable",
            detail={
                "reason": "No supported immutable token-pricing snapshot is configured.",
                "pricing_snapshot": snapshot,
            },
        )
    if not usage.complete_for_token_cost:
        return CostEstimate(
            amount=None,
            currency=currency,
            status="unavailable",
            detail={
                "reason": "The provider did not report separate input and output token counts.",
                "pricing_snapshot": snapshot,
            },
        )

    assert usage.input_tokens is not None
    assert usage.output_tokens is not None
    rates = pricing
    long_context = pricing.get("long_context")
    long_context_applied = False
    if isinstance(long_context, dict):
        threshold = _count(long_context.get("threshold_input_tokens"))
        if threshold is not None and usage.input_tokens > threshold:
            rates = long_context
            long_context_applied = True

    unit_tokens = _count(pricing.get("unit_tokens")) or MILLION_TOKENS
    input_rate = _rate(rates, "input")
    cached_rate = _rate(rates, "cached_input")
    cache_write_rate = _rate(rates, "cache_write_input")
    output_rate = _rate(rates, "output")
    if input_rate is None or output_rate is None:
        return CostEstimate(
            amount=None,
            currency=currency,
            status="unavailable",
            detail={
                "reason": "The pricing snapshot has no usable input or output rate.",
                "pricing_snapshot": snapshot,
            },
        )
    if usage.cached_input_tokens and cached_rate is None:
        return CostEstimate(
            amount=None,
            currency=currency,
            status="unavailable",
            detail={
                "reason": "Cached input was reported but its rate is not configured.",
                "pricing_snapshot": snapshot,
            },
        )
    if usage.cache_write_input_tokens and cache_write_rate is None:
        return CostEstimate(
            amount=None,
            currency=currency,
            status="unavailable",
            detail={
                "reason": "Cache-write input was reported but its rate is not configured.",
                "pricing_snapshot": snapshot,
            },
        )

    cached = min(usage.cached_input_tokens, usage.input_tokens)
    cache_write = min(usage.cache_write_input_tokens, usage.input_tokens - cached)
    regular_input = usage.input_tokens - cached - cache_write
    components: list[JsonObject] = []
    input_cost = Decimal(0)
    modality_rates = rates.get("input_by_modality")
    if (
        isinstance(modality_rates, dict)
        and usage.input_by_modality
        and not cached
        and not cache_write
    ):
        classified = 0
        for modality, tokens in sorted(usage.input_by_modality.items()):
            bounded_tokens = min(tokens, max(regular_input - classified, 0))
            if not bounded_tokens:
                continue
            modality_rate = _decimal(modality_rates.get(modality))
            if modality_rate is None:
                modality_rate = input_rate
            amount = Decimal(bounded_tokens) * modality_rate / Decimal(unit_tokens)
            input_cost += amount
            classified += bounded_tokens
            components.append(
                {
                    "category": f"input.{modality}",
                    "tokens": bounded_tokens,
                    "rate": format(modality_rate, "f"),
                    "amount": format(amount, "f"),
                }
            )
        regular_input -= classified
    if regular_input:
        amount = Decimal(regular_input) * input_rate / Decimal(unit_tokens)
        input_cost += amount
        components.append(
            {
                "category": "input",
                "tokens": regular_input,
                "rate": format(input_rate, "f"),
                "amount": format(amount, "f"),
            }
        )
    if cached:
        assert cached_rate is not None
        amount = Decimal(cached) * cached_rate / Decimal(unit_tokens)
        input_cost += amount
        components.append(
            {
                "category": "cached_input",
                "tokens": cached,
                "rate": format(cached_rate, "f"),
                "amount": format(amount, "f"),
            }
        )
    if cache_write:
        assert cache_write_rate is not None
        amount = Decimal(cache_write) * cache_write_rate / Decimal(unit_tokens)
        input_cost += amount
        components.append(
            {
                "category": "cache_write_input",
                "tokens": cache_write,
                "rate": format(cache_write_rate, "f"),
                "amount": format(amount, "f"),
            }
        )
    output_cost = Decimal(usage.output_tokens) * output_rate / Decimal(unit_tokens)
    components.append(
        {
            "category": "output",
            "tokens": usage.output_tokens,
            "rate": format(output_rate, "f"),
            "amount": format(output_cost, "f"),
        }
    )
    amount = input_cost + output_cost
    return CostEstimate(
        amount=amount,
        currency=currency,
        status="estimated",
        detail={
            "unit_tokens": unit_tokens,
            "long_context_applied": long_context_applied,
            "components": components,
            "pricing_snapshot": snapshot,
        },
    )


def metered_usage(
    provider_usage: dict[str, Any], pricing: dict[str, object]
) -> tuple[JsonObject, Decimal | None]:
    normalized = normalize_usage(provider_usage)
    estimate = estimate_cost(normalized, pricing)
    report: JsonObject = {
        **provider_usage,
        "_pandary": {
            "schema": USAGE_SCHEMA,
            "normalized": normalized.as_json(),
            "cost": estimate.as_json(),
        },
    }
    return report, estimate.amount

from decimal import Decimal

import httpx
import pytest
from pydantic import ValidationError

from pandary.ai.budgets import (
    EndpointRateLimits,
    ProviderBudgetExceeded,
    ProviderBudgetPolicy,
    estimate_token_reservation,
    safe_provider_failure,
)
from pandary.net.guarded import BlockedOutgoingAddress


def test_reservation_accounts_for_text_media_and_generation_output() -> None:
    reservation = estimate_token_reservation(
        policy=ProviderBudgetPolicy(
            default_output_token_reservation=512,
            media_token_reservation=256,
        ),
        rate_limits=EndpointRateLimits(token_reservation_per_request=1_000),
        text_characters=400,
        media_byte_sizes=[10_240, 512_000],
        generation=True,
    )

    assert reservation.output_tokens == 512
    assert reservation.input_tokens == 856
    assert reservation.total_tokens == 1_368


def test_explicit_probe_output_bound_avoids_default_generation_reservation() -> None:
    reservation = estimate_token_reservation(
        policy=ProviderBudgetPolicy(default_output_token_reservation=4_096),
        rate_limits=EndpointRateLimits(),
        text_characters=32,
        media_byte_sizes=[],
        generation=True,
        output_token_reservation=8,
    )

    assert reservation.input_tokens == 8
    assert reservation.output_tokens == 8
    assert reservation.total_tokens == 16


def test_daily_cap_cannot_exceed_monthly_cap() -> None:
    with pytest.raises(ValidationError, match="daily spend limit"):
        ProviderBudgetPolicy(
            daily_spend_limit_usd=Decimal("11"),
            monthly_spend_limit_usd=Decimal("10"),
        )


def test_reservation_has_a_hard_safety_bound() -> None:
    with pytest.raises(ProviderBudgetExceeded) as captured:
        estimate_token_reservation(
            policy=ProviderBudgetPolicy(media_token_reservation=1_000_000),
            rate_limits=EndpointRateLimits(),
            text_characters=0,
            media_byte_sizes=[1] * 101,
            generation=False,
        )

    assert captured.value.code == "provider_token_reservation_too_large"


def test_provider_failure_detail_never_contains_response_or_transport_secrets() -> None:
    request = httpx.Request("POST", "https://provider.invalid/v1", headers={"X-Key": "secret"})
    response = httpx.Response(429, request=request, text="credential=should-not-escape")
    error = httpx.HTTPStatusError("raw secret", request=request, response=response)

    state, code, detail = safe_provider_failure(error)

    assert state == "failed"
    assert code == "provider_http_429"
    assert detail == "The provider returned HTTP 429."
    assert "secret" not in detail


def test_transport_failure_is_conservatively_marked_unknown() -> None:
    state, code, detail = safe_provider_failure(httpx.ReadTimeout("token=private"))

    assert state == "outcome_unknown"
    assert code == "provider_transport_outcome_unknown"
    assert detail == "The provider call ended without a confirmed billing or response outcome."


def test_a_blocked_address_is_a_certain_failure_that_says_what_to_do() -> None:
    state, code, detail = safe_provider_failure(BlockedOutgoingAddress("resolves to 10.0.0.1"))

    assert (state, code) == ("failed", "provider_private_address")
    assert "Allow private networks" in detail
    assert "10.0.0.1" not in detail

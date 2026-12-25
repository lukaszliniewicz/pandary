from datetime import UTC, datetime, timedelta

import httpx

from pandary.ai.invoke import ModelOutputError, UnsupportedMediaError
from pandary.net.guarded import BlockedOutgoingAddress
from pandary.processing.control import retry_decision


def _status_error(status_code: int, headers: dict[str, str] | None = None) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "https://provider.example/v1/generate")
    response = httpx.Response(status_code, headers=headers, request=request)
    return httpx.HTTPStatusError("provider failure", request=request, response=response)


def test_retry_decision_honours_bounded_retry_after() -> None:
    decision = retry_decision(
        _status_error(429, {"Retry-After": "17"}),
        attempt_offset=0,
    )
    bounded = retry_decision(
        _status_error(503, {"Retry-After": "9999"}),
        attempt_offset=0,
    )

    assert decision.retryable is True
    assert decision.delay_seconds == 17
    assert decision.failure_code == "provider_http_429"
    assert bounded.delay_seconds == 300


def test_retry_decision_understands_http_date() -> None:
    now = datetime.now(UTC)
    future = now + timedelta(seconds=20)
    request = httpx.Request("POST", "https://provider.example/v1/generate")
    response = httpx.Response(
        429,
        headers={"Retry-After": future.strftime("%a, %d %b %Y %H:%M:%S GMT")},
        request=request,
    )
    decision = retry_decision(
        httpx.HTTPStatusError("provider failure", request=request, response=response),
        attempt_offset=0,
    )

    assert decision.retryable is True
    assert 18 <= decision.delay_seconds <= 20


def test_retry_decision_understands_typed_google_retry_info() -> None:
    request = httpx.Request("POST", "https://provider.example/v1/generate")
    response = httpx.Response(
        429,
        request=request,
        json={
            "error": {
                "status": "RESOURCE_EXHAUSTED",
                "details": [
                    {
                        "@type": "type.googleapis.com/google.rpc.RetryInfo",
                        "retryDelay": "1.250000000s",
                    }
                ],
            }
        },
    )

    decision = retry_decision(
        httpx.HTTPStatusError("provider failure", request=request, response=response),
        attempt_offset=0,
    )

    assert decision.retryable is True
    assert decision.delay_seconds == 1.25


def test_retry_decision_jitters_fallback_within_bounded_range() -> None:
    low = retry_decision(
        httpx.ConnectError("offline"),
        attempt_offset=2,
        jitter=lambda lower, _upper: lower,
    )
    high = retry_decision(
        TimeoutError(),
        attempt_offset=2,
        jitter=lambda _lower, upper: upper,
    )

    assert low.delay_seconds == 3
    assert high.delay_seconds == 5


def test_retry_decision_separates_transient_and_permanent_errors() -> None:
    assert retry_decision(httpx.ConnectError("offline"), attempt_offset=1).retryable is True
    assert 3 <= retry_decision(TimeoutError(), attempt_offset=2).delay_seconds <= 5
    assert retry_decision(ModelOutputError("invalid JSON"), attempt_offset=0).retryable is True
    permanent = retry_decision(_status_error(400), attempt_offset=0)
    assert permanent.retryable is False
    assert permanent.detail == "The provider returned HTTP 400."


def test_retry_decision_keeps_unsupported_media_permanent_with_a_stable_code() -> None:
    decision = retry_decision(
        UnsupportedMediaError(
            "openai_chat does not support inline application/pdf evidence",
            dialect="openai_chat",
            mime_types=("application/pdf",),
        ),
        attempt_offset=0,
    )
    assert decision.retryable is False
    assert decision.delay_seconds == 0
    assert decision.failure_code == "unsupported_media_type"


def test_a_blocked_address_is_not_tried_again() -> None:
    decision = retry_decision(BlockedOutgoingAddress("blocked"), attempt_offset=0)

    assert decision.retryable is False
    assert decision.failure_code == "provider_private_address"

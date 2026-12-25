import asyncio
from dataclasses import dataclass
from datetime import timedelta
from typing import Literal

import httpx
from sqlalchemy.exc import SQLAlchemyError

CLAIM_SECONDS = 60
WORK_SECONDS = 300
HEARTBEAT_SECONDS = 60
MAX_ATTEMPTS = 10

FailurePhase = Literal["publish", "handle"]


@dataclass(frozen=True, slots=True)
class SafeDeliveryFailure:
    code: str
    detail: str


class OutboxDeliveryError(RuntimeError):
    """A redacted task failure safe for broker and application logs."""


def retry_delay(attempt_number: int) -> timedelta:
    return timedelta(seconds=min(300, 2 ** min(max(attempt_number, 1), 8)))


def safe_delivery_failure(
    error: BaseException,
    *,
    phase: FailurePhase,
) -> SafeDeliveryFailure:
    """Classify failures without persisting URLs, payloads, or credential-bearing text."""

    if phase == "publish":
        return SafeDeliveryFailure(
            code="broker_publish_failed",
            detail="The queue broker did not confirm publication; delivery will be retried.",
        )
    if isinstance(error, asyncio.CancelledError):
        return SafeDeliveryFailure(
            code="worker_interrupted",
            detail="The worker stopped before it confirmed the delivery outcome.",
        )
    if isinstance(error, httpx.TimeoutException):
        return SafeDeliveryFailure(
            code="downstream_timeout",
            detail="A downstream service timed out while processing this work item.",
        )
    if isinstance(error, httpx.HTTPStatusError):
        return SafeDeliveryFailure(
            code="downstream_http_error",
            detail=(
                "A downstream service rejected this work item "
                f"with HTTP {error.response.status_code}."
            ),
        )
    if isinstance(error, httpx.RequestError):
        return SafeDeliveryFailure(
            code="downstream_unavailable",
            detail="A downstream service could not be reached while processing this work item.",
        )
    if isinstance(error, SQLAlchemyError):
        return SafeDeliveryFailure(
            code="database_operation_failed",
            detail="A database operation failed while processing this work item.",
        )
    if isinstance(error, ValueError):
        return SafeDeliveryFailure(
            code="invalid_work_item",
            detail="The worker rejected an invalid or unsupported work item.",
        )
    return SafeDeliveryFailure(
        code="outbox_handler_failed",
        detail="The worker could not complete this work item.",
    )

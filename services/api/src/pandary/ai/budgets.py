from __future__ import annotations

import math
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from pandary.ai.invoke import ModelOutputError, UnsupportedMediaError
from pandary.ai.usage import NormalizedUsage, estimate_cost, metered_usage, normalize_usage
from pandary.db.base import JsonObject
from pandary.db.locks import LockCapacityExhausted, advisory_slot
from pandary.db.models import ModelEndpoint, ProviderConnection, ProviderInvocation
from pandary.net.guarded import BlockedOutgoingAddress

MAX_RATE_LIMIT = 100_000_000
MAX_TOKEN_RESERVATION = 100_000_000
MIN_RESERVATION_TTL_SECONDS = 60
MAX_RESERVATION_TTL_SECONDS = 1_800


class ProviderBudgetPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enforcement_mode: Literal["observe", "enforce"] = "observe"
    requests_per_minute: int | None = Field(default=None, ge=1, le=1_000_000)
    tokens_per_minute: int | None = Field(default=None, ge=1, le=MAX_RATE_LIMIT)
    daily_spend_limit_usd: Decimal | None = Field(default=None, ge=0, le=1_000_000)
    monthly_spend_limit_usd: Decimal | None = Field(default=None, ge=0, le=10_000_000)
    minimum_cost_reservation_usd: Decimal = Field(default=Decimal(0), ge=0, le=100_000)
    default_output_token_reservation: int = Field(default=4_096, ge=0, le=1_000_000)
    media_token_reservation: int = Field(default=1_024, ge=0, le=1_000_000)
    deny_unpriced_when_capped: bool = True

    @model_validator(mode="after")
    def validate_spend_limits(self) -> ProviderBudgetPolicy:
        if (
            self.daily_spend_limit_usd is not None
            and self.monthly_spend_limit_usd is not None
            and self.daily_spend_limit_usd > self.monthly_spend_limit_usd
        ):
            raise ValueError("The daily spend limit cannot exceed the monthly spend limit")
        return self

    def as_json(self) -> JsonObject:
        return self.model_dump(mode="json", exclude_none=True)


class EndpointRateLimits(BaseModel):
    model_config = ConfigDict(extra="allow")

    requests_per_minute: int | None = Field(default=None, ge=1, le=1_000_000)
    tokens_per_minute: int | None = Field(default=None, ge=1, le=MAX_RATE_LIMIT)
    input_token_reservation: int | None = Field(default=None, ge=0, le=MAX_TOKEN_RESERVATION)
    output_token_reservation: int | None = Field(default=None, ge=0, le=MAX_TOKEN_RESERVATION)
    token_reservation_per_request: int | None = Field(default=None, ge=1, le=MAX_TOKEN_RESERVATION)


@dataclass(frozen=True, slots=True)
class TokenReservation:
    input_tokens: int
    output_tokens: int
    total_tokens: int


@dataclass(frozen=True, slots=True)
class InvocationReservation:
    invocation_id: uuid.UUID
    warnings: tuple[JsonObject, ...]


class ProviderGuardrailError(ValueError):
    def __init__(self, code: str, detail: str, *, retry_after_seconds: float | None = None) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.retry_after_seconds = retry_after_seconds


class ProviderRateLimitExceeded(ProviderGuardrailError):
    pass


class ProviderBudgetExceeded(ProviderGuardrailError):
    pass


def normalized_budget_policy(value: dict[str, object]) -> ProviderBudgetPolicy:
    return ProviderBudgetPolicy.model_validate(value)


def normalized_endpoint_rate_limits(value: dict[str, object]) -> EndpointRateLimits:
    return EndpointRateLimits.model_validate(value)


def estimate_token_reservation(
    *,
    policy: ProviderBudgetPolicy,
    rate_limits: EndpointRateLimits,
    text_characters: int,
    media_byte_sizes: list[int],
    generation: bool,
    output_token_reservation: int | None = None,
) -> TokenReservation:
    text_tokens = math.ceil(max(text_characters, 0) / 4)
    media_tokens = sum(
        max(policy.media_token_reservation, math.ceil(max(byte_size, 0) / 1_024))
        for byte_size in media_byte_sizes
    )
    input_tokens = max(text_tokens + media_tokens, rate_limits.input_token_reservation or 0)
    output_tokens = (
        (
            output_token_reservation
            if output_token_reservation is not None
            else max(
                rate_limits.output_token_reservation or 0,
                policy.default_output_token_reservation,
            )
        )
        if generation
        else (rate_limits.output_token_reservation or 0)
    )
    total_tokens = input_tokens + output_tokens
    if (
        rate_limits.token_reservation_per_request is not None
        and total_tokens < rate_limits.token_reservation_per_request
    ):
        input_tokens += rate_limits.token_reservation_per_request - total_tokens
        total_tokens = rate_limits.token_reservation_per_request
    if total_tokens > MAX_TOKEN_RESERVATION:
        raise ProviderBudgetExceeded(
            "provider_token_reservation_too_large",
            "The estimated provider call is larger than Pandary's reservation safety bound.",
        )
    return TokenReservation(input_tokens, output_tokens, total_tokens)


def _reservation_cost(
    *,
    policy: ProviderBudgetPolicy,
    pricing: dict[str, object],
    reservation: TokenReservation,
) -> tuple[Decimal | None, str | None, JsonObject]:
    estimate = estimate_cost(
        NormalizedUsage(
            input_tokens=reservation.input_tokens,
            output_tokens=reservation.output_tokens,
            visible_output_tokens=reservation.output_tokens,
            total_tokens=reservation.total_tokens,
        ),
        pricing,
    )
    amount = estimate.amount
    currency = estimate.currency.upper() if estimate.currency else None
    if amount is not None and currency == "USD":
        amount = max(amount, policy.minimum_cost_reservation_usd)
    elif policy.minimum_cost_reservation_usd > 0:
        amount = policy.minimum_cost_reservation_usd
        currency = "USD"
    else:
        amount = None
    return amount, currency, estimate.as_json()


def _effective_tokens(invocation: ProviderInvocation) -> int:
    return invocation.actual_total_tokens or invocation.reserved_total_tokens


def _capacity_delay(
    rows: list[ProviderInvocation],
    *,
    requested: int,
    limit: int,
    now: datetime,
    tokens: bool,
) -> float:
    current = sum(_effective_tokens(row) if tokens else 1 for row in rows)
    reset_at = now + timedelta(minutes=1)
    for row in sorted(rows, key=lambda item: item.reserved_at):
        if current + requested <= limit:
            break
        current -= _effective_tokens(row) if tokens else 1
        reset_at = row.reserved_at + timedelta(minutes=1)
    return max((reset_at - now).total_seconds(), 0.05)


def _month_start(now: datetime) -> datetime:
    return datetime(now.year, now.month, 1, tzinfo=UTC)


def _next_month(now: datetime) -> datetime:
    return (
        datetime(now.year + 1, 1, 1, tzinfo=UTC)
        if now.month == 12
        else datetime(now.year, now.month + 1, 1, tzinfo=UTC)
    )


async def _spend_since(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    since: datetime,
) -> Decimal:
    value = await session.scalar(
        select(func.coalesce(func.sum(ProviderInvocation.accounted_cost), 0)).where(
            ProviderInvocation.workspace_id == workspace_id,
            ProviderInvocation.connection_id == connection_id,
            ProviderInvocation.state.not_in({"denied", "expired"}),
            (
                (ProviderInvocation.state != "reserved")
                | (ProviderInvocation.expires_at > func.now())
            ),
            ProviderInvocation.accounted_currency == "USD",
            ProviderInvocation.reserved_at >= since,
        )
    )
    return Decimal(value or 0)


def _denied_invocation(
    *,
    workspace_id: uuid.UUID,
    connection: ProviderConnection,
    endpoint: ModelEndpoint,
    stage_run_id: uuid.UUID | None,
    purpose: str,
    idempotency_key: str | None,
    reservation: TokenReservation,
    reserved_cost: Decimal | None,
    currency: str | None,
    policy_snapshot: JsonObject,
    decision: JsonObject,
    now: datetime,
) -> ProviderInvocation:
    return ProviderInvocation(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        connection_id=connection.id,
        endpoint_id=endpoint.id,
        stage_run_id=stage_run_id,
        purpose=purpose[:80],
        idempotency_key=idempotency_key[:500] if idempotency_key else None,
        state="denied",
        reserved_input_tokens=reservation.input_tokens,
        reserved_output_tokens=reservation.output_tokens,
        reserved_total_tokens=reservation.total_tokens,
        reserved_cost=reserved_cost,
        accounted_cost=None,
        reserved_currency=currency,
        policy_snapshot=policy_snapshot,
        policy_decision=decision,
        failure_code=str(decision["code"]),
        failure_detail=str(decision["detail"]),
        reserved_at=now,
        expires_at=now,
        completed_at=now,
    )


async def _reconcile_expired_invocations(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    now: datetime,
) -> None:
    await session.execute(
        update(ProviderInvocation)
        .where(
            ProviderInvocation.workspace_id == workspace_id,
            ProviderInvocation.connection_id == connection_id,
            ProviderInvocation.state == "reserved",
            ProviderInvocation.expires_at <= now,
        )
        .values(
            state="expired",
            accounted_cost=None,
            accounted_currency=None,
            failure_code="provider_reservation_expired_before_send",
            failure_detail="The provider reservation expired before external I/O began.",
            completed_at=now,
        )
    )
    await session.execute(
        update(ProviderInvocation)
        .where(
            ProviderInvocation.workspace_id == workspace_id,
            ProviderInvocation.connection_id == connection_id,
            ProviderInvocation.state == "running",
            ProviderInvocation.expires_at <= now,
        )
        .values(
            state="outcome_unknown",
            failure_code="provider_invocation_expired_outcome_unknown",
            failure_detail=(
                "The provider call outlived its durable reservation; billing outcome is unknown."
            ),
            completed_at=now,
        )
    )


async def reserve_provider_invocation(
    factory: async_sessionmaker[AsyncSession],
    *,
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    endpoint_id: uuid.UUID,
    stage_run_id: uuid.UUID | None,
    purpose: str,
    idempotency_key: str | None,
    text_characters: int,
    media_byte_sizes: list[int],
    generation: bool,
    reservation_ttl_seconds: int,
    output_token_reservation: int | None = None,
) -> InvocationReservation:
    now = datetime.now(UTC)
    async with factory() as session:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 6))"),
            {"key": f"provider-budget:{workspace_id}:{connection_id}"},
        )
        row = (
            await session.execute(
                select(ProviderConnection, ModelEndpoint)
                .join(
                    ModelEndpoint,
                    ModelEndpoint.connection_id == ProviderConnection.id,
                )
                .where(
                    ProviderConnection.id == connection_id,
                    ProviderConnection.workspace_id == workspace_id,
                    ModelEndpoint.id == endpoint_id,
                    ModelEndpoint.workspace_id == workspace_id,
                )
            )
        ).one_or_none()
        if row is None:
            raise ProviderBudgetExceeded(
                "provider_configuration_missing",
                "The configured provider or model endpoint is unavailable.",
            )
        connection, endpoint = row
        await _reconcile_expired_invocations(
            session,
            workspace_id=workspace_id,
            connection_id=connection.id,
            now=now,
        )
        policy = normalized_budget_policy(connection.budget_policy)
        endpoint_limits = normalized_endpoint_rate_limits(endpoint.rate_limits)
        reservation = estimate_token_reservation(
            policy=policy,
            rate_limits=endpoint_limits,
            text_characters=text_characters,
            media_byte_sizes=media_byte_sizes,
            generation=generation,
            output_token_reservation=output_token_reservation,
        )
        reserved_cost, currency, pricing_estimate = _reservation_cost(
            policy=policy,
            pricing=endpoint.pricing,
            reservation=reservation,
        )
        policy_snapshot: JsonObject = {
            "provider": policy.as_json(),
            "endpoint_rate_limits": endpoint_limits.model_dump(mode="json", exclude_none=True),
            "pricing_estimate": pricing_estimate,
        }
        minute_rows = list(
            (
                await session.scalars(
                    select(ProviderInvocation).where(
                        ProviderInvocation.workspace_id == workspace_id,
                        ProviderInvocation.connection_id == connection.id,
                        ProviderInvocation.state.not_in({"denied", "expired"}),
                        (
                            (ProviderInvocation.state != "reserved")
                            | (ProviderInvocation.expires_at > now)
                        ),
                        ProviderInvocation.reserved_at > now - timedelta(minutes=1),
                    )
                )
            ).all()
        )
        endpoint_rows = [item for item in minute_rows if item.endpoint_id == endpoint.id]
        breaches: list[JsonObject] = []

        def rate_breaches(
            *,
            scope: str,
            rows: list[ProviderInvocation],
            requests_per_minute: int | None,
            tokens_per_minute: int | None,
        ) -> None:
            if requests_per_minute is not None and len(rows) + 1 > requests_per_minute:
                breaches.append(
                    {
                        "code": "provider_requests_per_minute_exceeded",
                        "detail": f"The configured {scope} request rate is temporarily full.",
                        "retry_after_seconds": _capacity_delay(
                            rows,
                            requested=1,
                            limit=requests_per_minute,
                            now=now,
                            tokens=False,
                        ),
                    }
                )
            if tokens_per_minute is not None:
                if reservation.total_tokens > tokens_per_minute:
                    breaches.append(
                        {
                            "code": "provider_token_reservation_exceeds_limit",
                            "detail": (
                                f"This call's token reservation exceeds the configured {scope} "
                                "per-minute limit."
                            ),
                        }
                    )
                elif sum(_effective_tokens(item) for item in rows) + reservation.total_tokens > (
                    tokens_per_minute
                ):
                    breaches.append(
                        {
                            "code": "provider_tokens_per_minute_exceeded",
                            "detail": f"The configured {scope} token rate is temporarily full.",
                            "retry_after_seconds": _capacity_delay(
                                rows,
                                requested=reservation.total_tokens,
                                limit=tokens_per_minute,
                                now=now,
                                tokens=True,
                            ),
                        }
                    )

        rate_breaches(
            scope="provider",
            rows=minute_rows,
            requests_per_minute=policy.requests_per_minute,
            tokens_per_minute=policy.tokens_per_minute,
        )
        rate_breaches(
            scope="model endpoint",
            rows=endpoint_rows,
            requests_per_minute=endpoint_limits.requests_per_minute,
            tokens_per_minute=endpoint_limits.tokens_per_minute,
        )

        has_spend_cap = (
            policy.daily_spend_limit_usd is not None or policy.monthly_spend_limit_usd is not None
        )
        if has_spend_cap and reserved_cost is None and policy.deny_unpriced_when_capped:
            breaches.append(
                {
                    "code": "provider_unpriced_call_denied",
                    "detail": ("Spend caps require USD pricing or a minimum USD cost reservation."),
                }
            )
        if reserved_cost is not None:
            spent_today = await _spend_since(
                session,
                workspace_id=workspace_id,
                connection_id=connection.id,
                since=datetime(now.year, now.month, now.day, tzinfo=UTC),
            )
            spent_month = await _spend_since(
                session,
                workspace_id=workspace_id,
                connection_id=connection.id,
                since=_month_start(now),
            )
            if (
                policy.daily_spend_limit_usd is not None
                and spent_today + reserved_cost > policy.daily_spend_limit_usd
            ):
                breaches.append(
                    {
                        "code": "provider_daily_spend_exceeded",
                        "detail": "The provider's UTC daily spend limit has been reached.",
                        "retry_after_seconds": (
                            datetime(now.year, now.month, now.day, tzinfo=UTC)
                            + timedelta(days=1)
                            - now
                        ).total_seconds(),
                    }
                )
            if (
                policy.monthly_spend_limit_usd is not None
                and spent_month + reserved_cost > policy.monthly_spend_limit_usd
            ):
                breaches.append(
                    {
                        "code": "provider_monthly_spend_exceeded",
                        "detail": "The provider's UTC calendar-month spend limit has been reached.",
                        "retry_after_seconds": (_next_month(now) - now).total_seconds(),
                    }
                )

        if breaches and policy.enforcement_mode == "enforce":
            breach = breaches[0]
            decision: JsonObject = {"status": "denied", **breach, "breaches": breaches}
            session.add(
                _denied_invocation(
                    workspace_id=workspace_id,
                    connection=connection,
                    endpoint=endpoint,
                    stage_run_id=stage_run_id,
                    purpose=purpose,
                    idempotency_key=idempotency_key,
                    reservation=reservation,
                    reserved_cost=reserved_cost,
                    currency=currency,
                    policy_snapshot=policy_snapshot,
                    decision=decision,
                    now=now,
                )
            )
            await session.commit()
            retry_after_value = breach.get("retry_after_seconds")
            retry_after = (
                float(retry_after_value) if isinstance(retry_after_value, int | float) else None
            )
            error_type = (
                ProviderRateLimitExceeded
                if breach["code"]
                in {
                    "provider_requests_per_minute_exceeded",
                    "provider_tokens_per_minute_exceeded",
                }
                else ProviderBudgetExceeded
            )
            raise error_type(
                str(breach["code"]),
                str(breach["detail"]),
                retry_after_seconds=retry_after,
            )

        invocation_id = uuid.uuid7()
        decision = {
            "status": "allowed_with_warnings" if breaches else "allowed",
            "breaches": breaches,
        }
        session.add(
            ProviderInvocation(
                id=invocation_id,
                workspace_id=workspace_id,
                connection_id=connection.id,
                endpoint_id=endpoint.id,
                stage_run_id=stage_run_id,
                purpose=purpose[:80],
                idempotency_key=idempotency_key[:500] if idempotency_key else None,
                state="reserved",
                reserved_input_tokens=reservation.input_tokens,
                reserved_output_tokens=reservation.output_tokens,
                reserved_total_tokens=reservation.total_tokens,
                reserved_cost=reserved_cost,
                accounted_cost=reserved_cost,
                reserved_currency=currency,
                accounted_currency=currency,
                policy_snapshot=policy_snapshot,
                policy_decision=decision,
                reserved_at=now,
                expires_at=now
                + timedelta(
                    seconds=min(
                        max(reservation_ttl_seconds, MIN_RESERVATION_TTL_SECONDS),
                        MAX_RESERVATION_TTL_SECONDS,
                    )
                ),
            )
        )
        await session.commit()
        return InvocationReservation(invocation_id, tuple(breaches))


async def mark_provider_invocation_sent(
    factory: async_sessionmaker[AsyncSession], invocation_id: uuid.UUID
) -> None:
    now = datetime.now(UTC)
    async with factory() as session:
        result = await session.execute(
            update(ProviderInvocation)
            .where(
                ProviderInvocation.id == invocation_id,
                ProviderInvocation.state == "reserved",
                ProviderInvocation.expires_at > now,
            )
            .values(state="running", sent_at=now)
            .returning(ProviderInvocation.id)
        )
        if result.scalar_one_or_none() is None:
            raise ProviderBudgetExceeded(
                "provider_reservation_expired",
                "The provider capacity reservation expired before the call could start.",
            )
        await session.commit()


@asynccontextmanager
async def provider_capacity_slot(
    engine: AsyncEngine,
    *,
    workspace_id: uuid.UUID,
    provider_id: uuid.UUID,
    concurrency_limit: int,
) -> AsyncIterator[int]:
    """Acquire one provider slot without making interactive requests wait behind a queue."""
    if concurrency_limit < 1:
        raise ValueError("Provider concurrency limit must be positive")
    try:
        async with advisory_slot(
            engine,
            key_prefix=f"pandary-provider:{workspace_id}:{provider_id}",
            slots=concurrency_limit,
            busy=lambda: ProviderRateLimitExceeded(
                "provider_concurrency_full",
                "The provider is currently at its configured concurrency limit.",
                retry_after_seconds=0.5,
            ),
        ) as slot:
            yield slot
    except LockCapacityExhausted:
        # The server is out of lock connections, which says nothing about the provider.
        raise ProviderRateLimitExceeded(
            LockCapacityExhausted.code,
            LockCapacityExhausted.message,
            retry_after_seconds=1.0,
        ) from None


def safe_provider_failure(error: BaseException) -> tuple[str, str, str]:
    if isinstance(error, httpx.HTTPStatusError):
        status_code = error.response.status_code
        return (
            "failed",
            f"provider_http_{status_code}",
            f"The provider returned HTTP {status_code}.",
        )
    if isinstance(error, BlockedOutgoingAddress):
        return ("failed", error.code, error.detail)
    if isinstance(error, (httpx.TransportError, TimeoutError)):
        return (
            "outcome_unknown",
            "provider_transport_outcome_unknown",
            "The provider call ended without a confirmed billing or response outcome.",
        )
    if isinstance(error, UnsupportedMediaError):
        return ("failed", error.code, str(error)[:500])
    if isinstance(error, ModelOutputError):
        return (
            "failed",
            "provider_output_invalid",
            "The provider responded, but its structured output was invalid.",
        )
    return (
        "outcome_unknown",
        "provider_call_outcome_unknown",
        "The provider call ended without a confirmed billing outcome.",
    )


async def finalize_provider_invocation(
    factory: async_sessionmaker[AsyncSession],
    *,
    invocation_id: uuid.UUID,
    provider_usage: dict[str, Any],
    pricing: dict[str, object],
    failure: BaseException | None,
) -> tuple[JsonObject, Decimal | None]:
    usage_report, actual_cost = metered_usage(provider_usage, pricing)
    normalized = normalize_usage(provider_usage)
    currency_value = usage_report.get("_pandary")
    cost_value = currency_value.get("cost") if isinstance(currency_value, dict) else None
    currency = cost_value.get("currency") if isinstance(cost_value, dict) else None
    currency = currency.upper() if isinstance(currency, str) else None
    now = datetime.now(UTC)
    async with factory() as session:
        invocation = await session.get(ProviderInvocation, invocation_id, with_for_update=True)
        if invocation is None:
            raise RuntimeError("The durable provider invocation reservation disappeared")
        if invocation.state in {"succeeded", "failed", "outcome_unknown"}:
            return invocation.usage, invocation.actual_cost
        if failure is None:
            state, failure_code, failure_detail = "succeeded", None, None
        else:
            state, failure_code, failure_detail = safe_provider_failure(failure)
        invocation.state = state
        invocation.actual_input_tokens = normalized.input_tokens
        invocation.actual_output_tokens = normalized.output_tokens
        invocation.actual_total_tokens = normalized.total_tokens
        invocation.actual_cost = actual_cost
        invocation.actual_currency = currency
        if (
            actual_cost is not None
            and currency is not None
            and (
                invocation.reserved_cost is None
                or invocation.reserved_currency is None
                or currency == invocation.reserved_currency
            )
        ):
            invocation.accounted_cost = actual_cost
            invocation.accounted_currency = currency
        elif isinstance(failure, BlockedOutgoingAddress):
            # Nothing was sent, so nothing can have been charged.
            invocation.accounted_cost = Decimal(0)
            invocation.accounted_currency = invocation.reserved_currency
        else:
            invocation.accounted_cost = invocation.reserved_cost
            invocation.accounted_currency = invocation.reserved_currency
        invocation.usage = usage_report
        invocation.failure_code = failure_code
        invocation.failure_detail = failure_detail
        invocation.completed_at = now
        await session.commit()
    return usage_report, actual_cost


async def provider_budget_summary(
    session: AsyncSession,
    *,
    connection: ProviderConnection,
) -> JsonObject:
    now = datetime.now(UTC)
    policy = normalized_budget_policy(connection.budget_policy)
    minute_rows = list(
        (
            await session.scalars(
                select(ProviderInvocation).where(
                    ProviderInvocation.workspace_id == connection.workspace_id,
                    ProviderInvocation.connection_id == connection.id,
                    ProviderInvocation.state.not_in({"denied", "expired"}),
                    (
                        (ProviderInvocation.state != "reserved")
                        | (ProviderInvocation.expires_at > now)
                    ),
                    ProviderInvocation.reserved_at > now - timedelta(minutes=1),
                )
            )
        ).all()
    )
    spent_today = await _spend_since(
        session,
        workspace_id=connection.workspace_id,
        connection_id=connection.id,
        since=datetime(now.year, now.month, now.day, tzinfo=UTC),
    )
    spent_month = await _spend_since(
        session,
        workspace_id=connection.workspace_id,
        connection_id=connection.id,
        since=_month_start(now),
    )
    active_reservations = int(
        await session.scalar(
            select(func.count(ProviderInvocation.id)).where(
                ProviderInvocation.workspace_id == connection.workspace_id,
                ProviderInvocation.connection_id == connection.id,
                ProviderInvocation.state.in_({"reserved", "running"}),
                ProviderInvocation.expires_at > now,
            )
        )
        or 0
    )
    denied_today = int(
        await session.scalar(
            select(func.count(ProviderInvocation.id)).where(
                ProviderInvocation.workspace_id == connection.workspace_id,
                ProviderInvocation.connection_id == connection.id,
                ProviderInvocation.state == "denied",
                ProviderInvocation.reserved_at
                >= datetime(now.year, now.month, now.day, tzinfo=UTC),
            )
        )
        or 0
    )
    recent_denials = list(
        (
            await session.scalars(
                select(ProviderInvocation)
                .where(
                    ProviderInvocation.workspace_id == connection.workspace_id,
                    ProviderInvocation.connection_id == connection.id,
                    ProviderInvocation.state == "denied",
                )
                .order_by(ProviderInvocation.reserved_at.desc())
                .limit(10)
            )
        ).all()
    )

    def remaining(limit: Decimal | None, spent: Decimal) -> str | None:
        return format(max(limit - spent, Decimal(0)), "f") if limit is not None else None

    return {
        "requests_last_minute": len(minute_rows),
        "tokens_last_minute": sum(_effective_tokens(row) for row in minute_rows),
        "spent_today_usd": format(spent_today, "f"),
        "spent_month_usd": format(spent_month, "f"),
        "remaining_today_usd": remaining(policy.daily_spend_limit_usd, spent_today),
        "remaining_month_usd": remaining(policy.monthly_spend_limit_usd, spent_month),
        "active_reservations": active_reservations,
        "denied_today": denied_today,
        "daily_resets_at": (
            datetime(now.year, now.month, now.day, tzinfo=UTC) + timedelta(days=1)
        ).isoformat(),
        "monthly_resets_at": _next_month(now).isoformat(),
        "recent_denials": [
            {
                "id": str(item.id),
                "purpose": item.purpose,
                "failure_code": item.failure_code,
                "failure_detail": item.failure_detail,
                "reserved_at": item.reserved_at.isoformat(),
            }
            for item in recent_denials
        ],
    }

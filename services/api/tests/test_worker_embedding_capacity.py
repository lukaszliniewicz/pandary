import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

import pytest

from pandary import worker
from pandary.ai.budgets import ProviderBudgetExceeded, ProviderRateLimitExceeded


class _FakeSession:
    def __init__(self) -> None:
        self.rolled_back = False

    async def rollback(self) -> None:
        self.rolled_back = True


def _embedding_event() -> SimpleNamespace:
    return SimpleNamespace(
        topic="embedding.index",
        workspace_id=uuid.uuid4(),
        retry_generation=0,
        payload={
            "node_id": str(uuid.uuid4()),
            "source_version": 1,
            "model_revision_id": str(uuid.uuid4()),
            "index_generation": 1,
            "projection_build_id": str(uuid.uuid4()),
        },
    )


def test_capacity_retry_backs_off_with_each_deferral_and_is_spread() -> None:
    now = datetime(2026, 12, 20, tzinfo=UTC)

    def window(deferrals: int) -> set[datetime]:
        return {
            worker.embedding_capacity_retry_at(0.5, deferrals=deferrals, now=now) for _ in range(50)
        }

    first = window(0)
    assert all(now + timedelta(seconds=1) <= at <= now + timedelta(seconds=2) for at in first)
    assert len(first) > 1
    third = window(2)
    assert all(now + timedelta(seconds=4) <= at <= now + timedelta(seconds=8) for at in third)
    capped = window(40)
    assert all(now + timedelta(seconds=30) <= at <= now + timedelta(seconds=60) for at in capped)
    provider_hint = worker.embedding_capacity_retry_at(90.0, deferrals=0, now=now)
    assert provider_hint == now + timedelta(seconds=90)


async def test_busy_provider_defers_the_embedding_instead_of_failing_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def provider_full(*_args: object, **_kwargs: object) -> None:
        raise ProviderRateLimitExceeded(
            "provider_concurrency_full",
            "The provider is currently at its configured concurrency limit.",
            retry_after_seconds=0.5,
        )

    monkeypatch.setattr(worker, "index_node_embeddings", provider_full)
    session = _FakeSession()
    before = datetime.now(UTC)

    retry_at = await worker._handle_event(  # pyright: ignore[reportPrivateUsage]
        cast(Any, session),
        cast(Any, _embedding_event()),
        client=cast(Any, object()),
        runtime_settings=cast(Any, SimpleNamespace()),
    )

    assert session.rolled_back
    assert retry_at is not None
    assert retry_at >= before + timedelta(seconds=1)


async def test_a_spend_cap_still_fails_the_embedding(monkeypatch: pytest.MonkeyPatch) -> None:
    async def over_budget(*_args: object, **_kwargs: object) -> None:
        raise ProviderBudgetExceeded("provider_daily_budget", "The daily spend limit is reached.")

    monkeypatch.setattr(worker, "index_node_embeddings", over_budget)

    with pytest.raises(ProviderBudgetExceeded):
        await worker._handle_event(  # pyright: ignore[reportPrivateUsage]
            cast(Any, _FakeSession()),
            cast(Any, _embedding_event()),
            client=cast(Any, object()),
            runtime_settings=cast(Any, SimpleNamespace()),
        )

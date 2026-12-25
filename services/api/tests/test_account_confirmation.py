from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from pandary.api import account_confirmation


@pytest.mark.asyncio
async def test_sensitive_action_locks_network_before_account_pair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[object] = []

    async def fake_network(*_args: object, **_kwargs: object) -> None:
        calls.append("network")

    async def fake_pair(_session: object, account_ids: object) -> None:
        calls.append(("pair", frozenset(account_ids)))  # type: ignore[call-overload]

    monkeypatch.setattr(account_confirmation, "lock_management_network", fake_network)
    monkeypatch.setattr(account_confirmation, "lock_account_advisories", fake_pair)
    first, second = uuid.uuid7(), uuid.uuid7()
    await account_confirmation.lock_sensitive_action(
        None,  # type: ignore[arg-type]
        client=SimpleNamespace(),  # type: ignore[arg-type]
        settings=None,  # type: ignore[arg-type]
        now=datetime.now(UTC),
        account_ids={first, second},
    )
    assert calls == ["network", ("pair", frozenset({first, second}))]

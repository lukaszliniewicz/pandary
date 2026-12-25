from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from pandary import outbox_dispatcher


@pytest.mark.asyncio
async def test_dispatcher_stops_cleanly_and_releases_runtime_resources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stopped = asyncio.Event()
    factory = object()
    engine = SimpleNamespace(dispose=AsyncMock())
    startup = AsyncMock()
    shutdown = AsyncMock()

    async def dispatch_once_then_stop(candidate: object) -> int:
        assert candidate is factory
        stopped.set()
        return 0

    monkeypatch.setattr(outbox_dispatcher, "get_settings", lambda: object())
    monkeypatch.setattr(outbox_dispatcher, "create_engine", lambda settings: engine)
    monkeypatch.setattr(outbox_dispatcher, "create_session_factory", lambda candidate: factory)
    monkeypatch.setattr(outbox_dispatcher, "dispatch_once", dispatch_once_then_stop)
    monkeypatch.setattr(outbox_dispatcher.broker, "startup", startup)
    monkeypatch.setattr(outbox_dispatcher.broker, "shutdown", shutdown)

    await outbox_dispatcher.run_forever(stop_requested=stopped)

    startup.assert_awaited_once_with()
    shutdown.assert_awaited_once_with()
    engine.dispose.assert_awaited_once_with()

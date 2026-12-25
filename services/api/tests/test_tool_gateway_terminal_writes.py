import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

import pandary.tools.gateway as tool_gateway


@pytest.mark.asyncio
async def test_terminal_tool_write_refuses_a_tombstone_cancelled_attempt_after_external_work(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stale remote result must not replace the tombstone's cancelled ToolRun."""

    target_lock = AsyncMock()
    monkeypatch.setattr(tool_gateway, "_lock_active_stage_target", target_lock)
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=SimpleNamespace(state="cancelled")),
        add=Mock(),
    )

    with pytest.raises(tool_gateway.ToolExecutionCancelled, match="cancelled before completion"):
        await tool_gateway._lock_terminal_tool_run(
            session,  # type: ignore[arg-type]
            workspace_id=uuid.uuid7(),
            tool_run_id=uuid.uuid7(),
            stage_run_id=uuid.uuid7(),
        )

    target_lock.assert_awaited_once()
    session.add.assert_not_called()

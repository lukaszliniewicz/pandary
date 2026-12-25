from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.exc import OperationalError

from pandary.db.locks import LockConnection


@pytest.mark.asyncio
async def test_a_failed_unlock_is_logged_and_the_connection_discarded_not_raised() -> None:
    connection = MagicMock()
    connection.scalar = AsyncMock(
        side_effect=[True, OperationalError("unlock", {}, Exception("gone"))]
    )
    connection.invalidate = AsyncMock()
    connection.close = AsyncMock()
    locks = LockConnection(connection)
    assert await locks.try_slots("prefix", 1) == 0
    await locks.unlock_slot("prefix", 0)
    connection.invalidate.assert_awaited_once()
    await locks.release()
    connection.close.assert_awaited_once()

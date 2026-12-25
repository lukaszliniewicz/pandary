import asyncio
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from pandary.domain.operations import begin_idempotent_operation


def _begin(existing: object, *, path: str, method: str = "PUT"):
    session = SimpleNamespace(execute=AsyncMock(), scalar=AsyncMock(return_value=existing))
    return begin_idempotent_operation(
        session,  # pyright: ignore[reportArgumentType]
        workspace_id=uuid.uuid7(),
        scope_key="workspace:category-properties",
        idempotency_key="operation",
        http_method=method,
        request_path=path,
        digest=b"same body",
    )


def _completed(path: str) -> SimpleNamespace:
    return SimpleNamespace(
        request_hash=b"same body",
        http_method="PUT",
        request_path=path,
        state="completed",
        response_body={"category_id": "first"},
    )


def test_same_key_and_body_on_another_resource_does_not_replay() -> None:
    existing = _completed("/api/v1/metadata/categories/first/properties")

    with pytest.raises(HTTPException) as error:
        asyncio.run(_begin(existing, path="/api/v1/metadata/categories/second/properties"))

    assert error.value.status_code == 409


def test_same_key_body_and_resource_replays() -> None:
    path = "/api/v1/metadata/categories/first/properties"

    attempt = asyncio.run(_begin(_completed(path), path=path))

    assert attempt.replay_body == {"category_id": "first"}

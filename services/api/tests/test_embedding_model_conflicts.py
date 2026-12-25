import uuid
from collections.abc import AsyncIterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import Response
from sqlalchemy.exc import IntegrityError

from pandary.config import Settings
from pandary.dependencies import Principal, database_session, require_principal
from pandary.main import create_app


class _PostgresError(Exception):
    def __init__(self, *, sqlstate: str, constraint_name: str) -> None:
        super().__init__(constraint_name)
        self.sqlstate = sqlstate
        self.diag = SimpleNamespace(constraint_name=constraint_name)


def _conflict_app(
    error: IntegrityError,
) -> tuple[FastAPI, SimpleNamespace, list[HTTPException], uuid.UUID]:
    workspace_id = uuid.uuid7()
    endpoint_id = uuid.uuid7()
    endpoint = SimpleNamespace(
        id=endpoint_id,
        workspace_id=workspace_id,
        lifecycle_state="active",
        api_dialect="openai_embeddings",
        provider_model_id="unit-test-embedding",
    )
    declaration = SimpleNamespace(capability_key="embedding.text", effective_value=True)
    session = SimpleNamespace(
        scalar=AsyncMock(side_effect=[endpoint, None]),
        scalars=AsyncMock(return_value=SimpleNamespace(all=lambda: [declaration])),
        add=MagicMock(),
        commit=AsyncMock(side_effect=error),
        rollback=AsyncMock(),
        refresh=AsyncMock(),
    )
    principal = Principal(
        account_id=uuid.uuid7(),
        workspace_id=workspace_id,
        session_id=uuid.uuid7(),
        device_id=None,
        role="owner",
        client_kind="web",
        must_change_password=False,
        authentication_method="bearer",
    )
    app = create_app(Settings(environment="development"))
    app.dependency_overrides[require_principal] = lambda: principal

    async def override_session() -> AsyncIterator[SimpleNamespace]:
        yield session

    app.dependency_overrides[database_session] = override_session
    raised_http_exceptions: list[HTTPException] = []

    @app.exception_handler(HTTPException)
    async def capture_http_exception(request: Request, exc: HTTPException) -> Response:
        raised_http_exceptions.append(exc)
        return await http_exception_handler(request, exc)

    return app, session, raised_http_exceptions, endpoint_id


def _integrity_error(*, sqlstate: str, constraint_name: str) -> IntegrityError:
    original = _PostgresError(sqlstate=sqlstate, constraint_name=constraint_name)
    return IntegrityError("INSERT embedding_model_revisions", {}, original)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "constraint_name",
    [
        "pk_embedding_model_revisions",
        "uq_embedding_model_revisions_workspace_id_id",
        "uq_embedding_model_revisions_workspace_id_stable_key_revision",
    ],
)
async def test_recognized_revision_unique_conflict_rolls_back_as_409(
    constraint_name: str,
) -> None:
    error = _integrity_error(sqlstate="23505", constraint_name=constraint_name)
    app, session, captured, endpoint_id = _conflict_app(error)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/embedding-models",
            json={
                "id": str(uuid.uuid7()),
                "stable_key": "unit-conflict-model",
                "revision": 1,
                "endpoint_id": str(endpoint_id),
                "modality": "text",
                "dimensions": 3,
            },
        )

    assert response.status_code == 409
    assert response.json()["detail"] == "That embedding model revision already exists"
    session.commit.assert_awaited_once()
    session.rollback.assert_awaited_once()
    assert captured[0].__cause__ is error


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("sqlstate", "constraint_name", "code"),
    [
        ("23505", "uq_unrelated_table_key", "duplicate"),
        ("23503", "fk_embedding_model_revisions_endpoint", "reference_conflict"),
    ],
)
async def test_unrecognized_database_integrity_errors_reach_the_application_handler(
    sqlstate: str,
    constraint_name: str,
    code: str,
) -> None:
    """The route maps only its own revision clash; the application handler answers the rest."""
    error = _integrity_error(sqlstate=sqlstate, constraint_name=constraint_name)
    app, session, captured, endpoint_id = _conflict_app(error)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v1/embedding-models",
            json={
                "id": str(uuid.uuid7()),
                "stable_key": "unit-conflict-model",
                "revision": 1,
                "endpoint_id": str(endpoint_id),
                "modality": "text",
                "dimensions": 3,
            },
        )

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == code
    assert detail["constraint"] == constraint_name
    assert captured == []
    session.commit.assert_awaited_once()
    session.rollback.assert_not_awaited()

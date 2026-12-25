"""Who may preview and start permanent deletion."""

from __future__ import annotations

import uuid
from dataclasses import replace

import pytest
from fastapi import HTTPException

from pandary.api.trash import require_erasure_principal
from pandary.dependencies import Principal


def _principal(**changes: object) -> Principal:
    base = Principal(
        account_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        device_id=uuid.uuid4(),
        role="admin",
        client_kind="web",
        must_change_password=False,
        authentication_method="cookie",
    )
    return replace(base, **changes)  # type: ignore[arg-type]


async def test_a_web_cookie_administrator_may_erase() -> None:
    principal = _principal()

    assert await require_erasure_principal(principal) is principal


@pytest.mark.parametrize(
    "changes",
    [
        {"client_kind": "mobile"},
        {"client_kind": "integration"},
        {"authentication_method": "bearer"},
        {"role": "member"},
        {"must_change_password": True},
    ],
)
async def test_other_clients_roles_and_password_state_are_refused(
    changes: dict[str, object],
) -> None:
    with pytest.raises(HTTPException) as refused:
        await require_erasure_principal(_principal(**changes))

    assert refused.value.status_code == 403

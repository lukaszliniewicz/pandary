from typing import Literal, cast
from uuid import uuid7

import pytest

from pandary.identity.members import assert_can_manage
from pandary.identity.models import (
    IdentityManagementError,
    WorkspaceAdministrator,
    normalize_email,
    validate_password,
)


def test_normalize_email_preserves_api_normalization_and_message() -> None:
    assert normalize_email("  User@Example.TEST ") == "user@example.test"
    with pytest.raises(ValueError, match=r"^Enter a valid email address$"):
        normalize_email("not an email")


def test_validate_password_enforces_bounds_without_echoing_password() -> None:
    validate_password("1234567890")
    validate_password("x" * 1024)
    sentinel = "q38-PASSWORD-SHOULD-NEVER-LEAK" + "x" * 1024
    with pytest.raises(IdentityManagementError) as error:
        validate_password(sentinel)
    assert error.value.code == "invalid"
    assert sentinel not in str(error.value)
    assert sentinel not in repr(error.value)


@pytest.mark.parametrize(
    ("actor_role", "target_role", "requested_role", "message"),
    [
        ("owner", "owner", None, "Owner is immutable"),
        ("admin", "admin", None, "Only the owner can manage administrators"),
        ("admin", "member", "admin", "Only the owner can manage administrators"),
    ],
)
def test_workspace_management_guard_preserves_existing_restrictions(
    actor_role: str,
    target_role: str,
    requested_role: str | None,
    message: str,
) -> None:
    authority = WorkspaceAdministrator(
        account_id=uuid7(),
        workspace_id=uuid7(),
        role=cast(Literal["owner", "admin"], actor_role),
    )
    with pytest.raises(IdentityManagementError) as error:
        assert_can_manage(authority, target_role, requested_role)
    assert error.value.code == "forbidden"
    assert str(error.value) == message


def test_owner_can_manage_non_owner_members() -> None:
    authority = WorkspaceAdministrator(
        account_id=uuid7(),
        workspace_id=uuid7(),
        role="owner",
    )
    assert_can_manage(authority, "admin", "member")
    assert_can_manage(authority, "member", "admin")

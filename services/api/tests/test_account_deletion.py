from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from pandary.identity.deletion import (
    DELETED_ACCOUNT_LABEL,
    account_email_label,
    account_is_deleted,
    account_name_label,
)


def _account(*, deleted: bool) -> SimpleNamespace:
    return SimpleNamespace(
        deleted_at=datetime.now(UTC) if deleted else None,
        email="Old.Person@Example.Test",
        display_name="Old Person",
    )


def test_deleted_account_keeps_only_a_label() -> None:
    deleted = _account(deleted=True)
    assert account_is_deleted(deleted)
    assert account_email_label(deleted) == DELETED_ACCOUNT_LABEL
    assert account_name_label(deleted) is None
    active = _account(deleted=False)
    assert not account_is_deleted(active)
    assert account_email_label(active) == "Old.Person@Example.Test"
    assert account_name_label(active) == "Old Person"

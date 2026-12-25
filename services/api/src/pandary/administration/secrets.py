"""Transactional secret lifecycle operations for the local administration CLI."""

import argparse
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.config import LEGACY_VAULT_KEY_ID, Settings
from pandary.db.models import (
    AccountSecondFactor,
    AuditEvent,
    AuthenticationThrottle,
    AuthSession,
    NotificationChannel,
    ProviderConnection,
    RetiredRefreshToken,
    ToolConnection,
)
from pandary.secret_vault import (
    LEGACY_KEY_VERSION,
    NIL_WORKSPACE_ID,
    CredentialRecordType,
    credential_envelope_version,
    decrypt_connection_credentials,
    encrypt_credentials,
)
from pandary.upload_staging_retention import expire_upload_staging

_ROTATION_ADVISORY_LOCK = 0x50414E4441525953  # "PANDARYS", stable and non-secret.


class SecretRotationError(RuntimeError):
    """An operationally safe, non-secret rotation failure."""


async def _rotation_lock(session: AsyncSession) -> None:
    acquired = await session.scalar(
        text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": _ROTATION_ADVISORY_LOCK}
    )
    if acquired is not True:
        raise SecretRotationError("Another Pandary secret lifecycle operation is already running")


VaultRecord = ProviderConnection | ToolConnection | NotificationChannel | AccountSecondFactor
_WORKSPACE_KINDS = ("provider_connections", "tool_connections", "notification_channels")
_RECORD_KINDS = (*_WORKSPACE_KINDS, "account_second_factors")


def _record_type(row: VaultRecord) -> CredentialRecordType:
    if isinstance(row, ProviderConnection):
        return "provider_connection"
    if isinstance(row, ToolConnection):
        return "tool_connection"
    if isinstance(row, NotificationChannel):
        return "notification_channel"
    return "account_second_factor"


def _record_key_id(row: VaultRecord) -> str:
    if credential_envelope_version(row) == LEGACY_KEY_VERSION:
        return row.credential_key_id or LEGACY_VAULT_KEY_ID
    if row.credential_key_id is None:
        raise SecretRotationError("A credential row has no V2 key identity")
    return row.credential_key_id


def _record_identity(row: VaultRecord) -> tuple[uuid.UUID, uuid.UUID]:
    if isinstance(row, AccountSecondFactor):
        return NIL_WORKSPACE_ID, row.account_id
    return row.workspace_id, row.id


def _record_kind(row: VaultRecord) -> str:
    return f"{_record_type(row)}s"


async def _encrypted_records(
    session: AsyncSession, *, for_update: bool = False
) -> list[VaultRecord]:
    records: list[VaultRecord] = []
    for query in (
        select(ProviderConnection)
        .where(ProviderConnection.credential_ciphertext.is_not(None))
        .order_by(ProviderConnection.id),
        select(ToolConnection)
        .where(ToolConnection.credential_ciphertext.is_not(None))
        .order_by(ToolConnection.id),
        select(NotificationChannel)
        .where(NotificationChannel.credential_ciphertext.is_not(None))
        .order_by(NotificationChannel.id),
        select(AccountSecondFactor)
        .where(AccountSecondFactor.credential_ciphertext.is_not(None))
        .order_by(AccountSecondFactor.account_id),
    ):
        records.extend(await session.scalars(query.with_for_update() if for_update else query))
    return records


async def audit_vault(session: AsyncSession, *, settings: Settings) -> dict[str, object]:
    """Authenticate every encrypted row and return only aggregate, non-secret metadata."""
    counts_by_kind: dict[str, dict[str, int]] = {kind: {} for kind in _RECORD_KINDS}
    for record in await _encrypted_records(session):
        assert record.credential_ciphertext is not None
        # Do not retain or report this value: successful return proves authentication only.
        workspace_id, record_id = _record_identity(record)
        decrypt_connection_credentials(
            record.credential_ciphertext,
            settings=settings,
            workspace_id=workspace_id,
            record_id=record_id,
            record_type=_record_type(record),
            envelope_version=credential_envelope_version(record),
            key_id=record.credential_key_id,
        )
        label = f"{_record_key_id(record)}:v{credential_envelope_version(record)}"
        counts = counts_by_kind[_record_kind(record)]
        counts[label] = counts.get(label, 0) + 1
    return dict(counts_by_kind)


async def retire_vault_key(
    session: AsyncSession, *, settings: Settings, key_id: str
) -> dict[str, object]:
    """Verify a key has no live references before an operator removes it from the keyring file."""
    await _rotation_lock(session)
    audit = await audit_vault(session, settings=settings)
    references = sum(
        count
        for entries in audit.values()
        if isinstance(entries, dict)
        for label, count in entries.items()
        if label.startswith(f"{key_id}:v") and isinstance(count, int)
    )
    if references:
        raise SecretRotationError("Vault key still has encrypted credential references")
    return {"key_id": key_id, "references": 0, "remaining_credentials_authenticated": True}


async def rotate_vault(
    session: AsyncSession,
    *,
    settings: Settings,
    from_key_id: str,
    to_key_id: str,
) -> dict[str, int]:
    """Atomically authenticate every selected credential then migrate it to a V2 key."""
    if from_key_id == to_key_id:
        raise SecretRotationError("Source and destination vault key IDs must differ")
    if settings.effective_vault_active_key_id != to_key_id or settings.vault_active_key is None:
        raise SecretRotationError("Destination vault key is not the configured active key")
    await _rotation_lock(session)
    records = await _encrypted_records(session, for_update=True)
    # Authenticate every row before mutating ORM state. A corrupt final row or an
    # unavailable unrelated key leaves no partial work and exposes no false "healthy" state.
    decoded: list[tuple[VaultRecord, dict[str, Any]]] = []
    for record in records:
        assert record.credential_ciphertext is not None
        workspace_id, record_id = _record_identity(record)
        credentials = decrypt_connection_credentials(
            record.credential_ciphertext,
            settings=settings,
            workspace_id=workspace_id,
            record_id=record_id,
            record_type=_record_type(record),
            envelope_version=credential_envelope_version(record),
            key_id=record.credential_key_id,
        )
        if _record_key_id(record) == from_key_id:
            decoded.append((record, credentials))
    counts: dict[str, int] = dict.fromkeys(_RECORD_KINDS, 0)
    workspace_counts: dict[uuid.UUID, dict[str, int]] = {}
    for record, credentials in decoded:
        assert settings.vault_active_key is not None
        workspace_id, record_id = _record_identity(record)
        record.credential_ciphertext = encrypt_credentials(
            credentials,
            workspace_id=workspace_id,
            record_id=record_id,
            keyring=settings.vault_keyring,
            key_id=to_key_id,
            record_type=_record_type(record),
        )
        record.credential_key_id = to_key_id
        record.credential_envelope_version = 2
        record.credential_key_version = 2
        kind = _record_kind(record)
        if isinstance(record, ProviderConnection):
            record.version += 1
        counts[kind] += 1
        if not isinstance(record, AccountSecondFactor):
            per_workspace = workspace_counts.setdefault(
                record.workspace_id, dict.fromkeys(_WORKSPACE_KINDS, 0)
            )
            per_workspace[kind] += 1
    rotation_id = uuid.uuid7()
    now = datetime.now(UTC)
    for workspace_id, counts_for_workspace in workspace_counts.items():
        session.add(
            AuditEvent(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                action="system.vault_rotated",
                subject_type="credential_vault",
                subject_id=None,
                operation_id=rotation_id,
                detail={
                    "from_key_id": from_key_id,
                    "to_key_id": to_key_id,
                    "counts": counts_for_workspace,
                },
                occurred_at=now,
            )
        )
    return counts


async def rotate_authentication(
    session: AsyncSession,
    *,
    settings: Settings,
    to_key_id: str,
    revoke_all_sessions: bool,
) -> dict[str, int]:
    """Deliberately invalidate all hash-only auth state before an auth-key cut-over."""
    if not revoke_all_sessions:
        raise SecretRotationError("Authentication rotation requires --revoke-all-sessions")
    if settings.auth_active_key_id != to_key_id or not settings.auth_keyring.get(to_key_id):
        raise SecretRotationError("Destination authentication key is not the configured active key")
    await _rotation_lock(session)
    active_sessions = list(
        (
            await session.scalars(
                select(AuthSession).where(AuthSession.revoked_at.is_(None)).with_for_update()
            )
        ).all()
    )
    now = datetime.now(UTC)
    for auth_session in active_sessions:
        auth_session.revoked_at = now
    retired_count = await session.scalar(select(func.count()).select_from(RetiredRefreshToken))
    throttle_count = await session.scalar(select(func.count()).select_from(AuthenticationThrottle))
    await session.execute(delete(RetiredRefreshToken))
    await session.execute(delete(AuthenticationThrottle))
    rotation_id = uuid.uuid7()
    workspaces = {auth_session.workspace_id for auth_session in active_sessions}
    for workspace_id in workspaces:
        session.add(
            AuditEvent(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                action="system.authentication_rotated",
                subject_type="authentication",
                subject_id=None,
                operation_id=rotation_id,
                detail={
                    "to_key_id": to_key_id,
                    "sessions_revoked": sum(
                        item.workspace_id == workspace_id for item in active_sessions
                    ),
                },
                occurred_at=now,
            )
        )
    return {
        "sessions_revoked": len(active_sessions),
        "retired_refresh_tokens_deleted": int(retired_count or 0),
        "authentication_throttles_deleted": int(throttle_count or 0),
    }


async def execute_secret_command(
    session: AsyncSession, arguments: argparse.Namespace, settings: Settings
) -> dict[str, object]:
    if arguments.command == "audit":
        return dict(await audit_vault(session, settings=settings))
    if arguments.command == "rotate-vault":
        return dict(
            await rotate_vault(
                session,
                settings=settings,
                from_key_id=arguments.from_key_id,
                to_key_id=arguments.to_key_id,
            )
        )
    if arguments.command == "rotate-auth":
        return dict(
            await rotate_authentication(
                session,
                settings=settings,
                to_key_id=arguments.to_key_id,
                revoke_all_sessions=arguments.revoke_all_sessions,
            )
        )
    if arguments.command == "retire-vault-key":
        return await retire_vault_key(session, settings=settings, key_id=arguments.key_id)
    if arguments.command == "expire-upload-staging":
        result = await expire_upload_staging(
            session, media_root=settings.media_root, limit=arguments.limit
        )
        return dict[str, object](result.as_dict())
    raise AssertionError("unreachable")

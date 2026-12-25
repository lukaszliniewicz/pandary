import asyncio
import hashlib
import hmac
import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Header, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.api.account_confirmation import (
    DUMMY_PASSWORD_HASH,
    PASSWORD_CHANGE_COUNTER_KIND,
    ClientScope,
    audit_identity,
    authenticate_current_password,
    client_scope,
    confirm_current_credentials,
    consume_recovery_code,
    ensure_second_factor_access,
    lock_management_network,
    locked_second_factor,
    locked_second_factor_counter,
    password_change_throttle_digest,
    record_network_failure,
    second_factor_block_started,
    second_factor_blocked_http_error,
    second_factor_code_kind,
    second_factor_error,
    too_many_attempts,
    verify_management_code,
)
from pandary.config import (
    HumanVerificationConfig,
    HumanVerificationProvider,
    KeyringConfigurationError,
    Settings,
)
from pandary.db.models import (
    Account,
    AccountRecoveryCode,
    AccountSecondFactor,
    AuthSession,
    BootstrapCapability,
    Device,
    PairingGrant,
    PasswordResetToken,
    RetiredRefreshToken,
    Workspace,
    WorkspaceMember,
)
from pandary.dependencies import (
    CsrfPrincipal,
    DatabaseSession,
    RawCsrfPrincipal,
    RawPrincipalDependency,
    SettingsDependency,
)
from pandary.domain.bootstrap import seed_workspace_defaults
from pandary.domain.pairing import (
    lock_pairing_account,
    pairing_grant_digest,
    pairing_redeem_throttle_digest,
)
from pandary.identity.deletion import (
    AccountDeletionBlocked,
    DeletionAuthority,
    account_deletion_preview,
    account_email_label,
    account_is_deleted,
    account_name_label,
    delete_account,
)
from pandary.identity.human_verification import (
    TURNSTILE_ACTION,
    VerificationResult,
    verify_human,
)
from pandary.identity.models import IdentityManagementError
from pandary.identity.second_factor import (
    RECOVERY_CODE_COUNT,
    SECOND_FACTOR_ATTEMPT_LIMIT,
    SECOND_FACTOR_CHALLENGE_LIFETIME_SECONDS,
    SECOND_FACTOR_LOCKOUT_SECONDS,
    SECOND_FACTOR_SETUP_LIFETIME,
    encrypt_second_factor_secret,
    generate_recovery_codes,
    issue_second_factor_challenge,
    matching_second_factor_step,
    normalize_recovery_code,
    parse_second_factor_challenge,
    recovery_code_digest,
    second_factor_challenge_matches,
)
from pandary.identity.sessions import lock_account, lock_active_session
from pandary.identity.sign_in_guard import (
    KNOWN_DEVICE_COOKIE_PATH,
    KNOWN_DEVICE_LIFETIME,
    NETWORK_COUNTER_KIND,
    FailureCounter,
    add_failure,
    clear_counter,
    has_known_device_cookie,
    is_known_device,
    issue_known_device_token,
    known_device_cookie_name,
    lock_counter,
    peek_counter,
)
from pandary.identity.totp import authenticator_uri, encode_secret, generate_secret
from pandary.security import (
    hash_password,
    new_csrf_token,
    new_refresh_token,
    new_session_token,
    token_digest,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["authentication"])
WorkspaceRole = Literal["owner", "admin", "member"]


def _normalize_email(value: str) -> str:
    normalized = value.strip().casefold()
    if len(normalized) > 320 or normalized.count("@") != 1:
        raise ValueError("Enter a valid email address")
    local, domain = normalized.split("@", 1)
    if not local or "." not in domain or domain.startswith(".") or domain.endswith("."):
        raise ValueError("Enter a valid email address")
    return normalized


def _workspace_slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.strip().casefold()).strip("-")
    return slug[:60] or "pandary"


def _workspace_role(value: str) -> WorkspaceRole:
    if value not in {"owner", "admin", "member"}:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid membership")
    return cast(WorkspaceRole, value)


def _login_throttle_digest(normalized_email: str, settings: Settings) -> bytes:
    return token_digest(
        f"login:{normalized_email}",
        settings.auth_active_key,
    )


def _device_hint_lock_key(
    *,
    account_id: uuid.UUID,
    workspace_id: uuid.UUID,
    installation_hint: uuid.UUID,
) -> int:
    digest = hashlib.sha256(
        f"device-hint:{account_id}:{workspace_id}:{installation_hint}".encode("ascii")
    ).digest()
    return int.from_bytes(digest[:8], byteorder="big", signed=True)


async def _lock_device_hint(
    session: AsyncSession,
    *,
    account_id: uuid.UUID,
    workspace_id: uuid.UUID,
    installation_hint: uuid.UUID,
) -> None:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(:key)"),
        {
            "key": _device_hint_lock_key(
                account_id=account_id,
                workspace_id=workspace_id,
                installation_hint=installation_hint,
            )
        },
    )


async def _open_network_counter(
    session: AsyncSession,
    *,
    client: ClientScope,
    settings: Settings,
    now: datetime,
) -> FailureCounter:
    """Hold this network's lock for the request and refuse it if it failed too often.

    Taking the lock before the password hash serialises one network's attempts,
    so concurrent requests cannot all slip under the verification threshold or
    past the block, and one address never hashes more than one password at once.
    """
    counter = await lock_counter(
        session,
        kind=NETWORK_COUNTER_KIND,
        scope_key=client.network_key,
        window_seconds=settings.auth_network_window_seconds,
        now=now,
    )
    retry_after = counter.blocked_seconds(now)
    if retry_after is not None:
        raise too_many_attempts(
            "Too many failed attempts from this network. Try again later.",
            retry_after,
        )
    return counter


def _verification_error(
    code: Literal["verification_required", "verification_failed"],
    config: HumanVerificationConfig,
) -> HTTPException:
    message = (
        "Confirm that you are a person to continue signing in."
        if code == "verification_required"
        else "The check did not succeed. Try it again."
    )
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={"code": code, "message": message, "provider": config.provider},
    )


async def _require_human_verification(
    session: AsyncSession,
    *,
    token: str | None,
    config: HumanVerificationConfig,
    client: ClientScope,
    http_request: Request,
    settings: Settings,
    now: datetime,
) -> None:
    if token is None:
        raise _verification_error("verification_required", config)
    result = await verify_human(
        token,
        config=config,
        settings=settings,
        client=http_request.app.state.external_http,
        client_address=client.address,
        session=session,
        now=now,
    )
    if result == VerificationResult.UNAVAILABLE:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "verification_unavailable",
                "message": "Pandary cannot check this sign-in right now. Try again shortly.",
                "provider": config.provider,
            },
        )
    if result == VerificationResult.FAILED:
        await record_network_failure(session, client=client, settings=settings, now=now)
        await session.commit()
        raise _verification_error("verification_failed", config)


def _authentication_keys(settings: Settings) -> tuple[str | bytes, ...]:
    """The active key first, then any retired key still kept for rollback."""
    active = settings.auth_active_key
    return (active, *(key for key in settings.auth_keyring.values() if key != active))


def _set_known_device_cookie(
    response: Response,
    settings: Settings,
    account: Account,
    now: datetime,
) -> None:
    response.set_cookie(
        known_device_cookie_name(account.id),
        issue_known_device_token(account, auth_key=settings.auth_active_key, now=now),
        max_age=int(KNOWN_DEVICE_LIFETIME.total_seconds()),
        httponly=True,
        secure=settings.secure_cookies,
        samesite="strict",
        path=KNOWN_DEVICE_COOKIE_PATH,
    )


class DeviceInput(BaseModel):
    id: uuid.UUID
    display_name: str = Field(min_length=1, max_length=160)
    platform: Literal["android", "web", "other"]
    app_version: str | None = Field(default=None, max_length=64)
    api_version: str | None = Field(default=None, max_length=32)


class BootstrapRequest(BaseModel):
    email: str
    password: str = Field(min_length=10, max_length=1024)
    display_name: str | None = Field(default=None, max_length=160)
    workspace_name: str = Field(min_length=1, max_length=160)
    client_kind: Literal["web", "mobile"] = "web"
    device: DeviceInput | None = None

    _validate_email = field_validator("email")(_normalize_email)


class LoginRequest(BaseModel):
    email: str
    password: str = Field(min_length=1, max_length=1024)
    workspace_slug: str | None = Field(default=None, max_length=80)
    client_kind: Literal["web", "mobile"] = "web"
    device: DeviceInput | None = None
    verification: str | None = Field(
        default=None,
        min_length=1,
        max_length=2048,
        description="A human-verification token, such as a Turnstile response, when asked for.",
    )

    _validate_email = field_validator("email")(_normalize_email)


class SecondFactorLoginRequest(BaseModel):
    challenge: str = Field(min_length=1, max_length=1024)
    code: str = Field(min_length=1, max_length=128)
    client_kind: Literal["web", "mobile"] = "web"
    workspace_slug: str | None = Field(default=None, max_length=80)
    device: DeviceInput | None = None


class SecondFactorSetupRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)


class SecondFactorConfirmRequest(BaseModel):
    code: str = Field(min_length=1, max_length=128)


class SecondFactorRecoveryCodesRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    code: str = Field(min_length=1, max_length=128)


class SecondFactorDisableRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    code: str = Field(min_length=1, max_length=128)


class SecondFactorStatusView(BaseModel):
    enabled: bool
    confirmed_at: datetime | None
    recovery_codes_left: int


class SecondFactorSetupView(BaseModel):
    secret: str
    otpauth_uri: str


class SecondFactorRecoveryCodesView(BaseModel):
    recovery_codes: list[str]


class DeleteAccountRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    code: str | None = Field(default=None, min_length=1, max_length=128)
    confirm_email: str = Field(min_length=1, max_length=320)


class DeleteAccountWorkspaceView(BaseModel):
    id: uuid.UUID
    name: str
    administrators: int


class DeleteAccountPreviewView(BaseModel):
    owned_workspaces: list[DeleteAccountWorkspaceView]
    workspaces: list[str]
    app_passwords: int
    devices: int


class AccountView(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str | None
    must_change_password: bool
    deleted: bool = False


class WorkspaceView(BaseModel):
    id: uuid.UUID
    name: str
    slug: str


class AuthResponse(BaseModel):
    account: AccountView
    workspace: WorkspaceView
    device_id: uuid.UUID | None = None
    expires_at: datetime
    refresh_expires_at: datetime | None = None
    role: Literal["owner", "admin", "member"]
    csrf_token: str | None = None
    access_token: str | None = None
    refresh_token: str | None = None
    token_type: Literal["bearer"] | None = None


class SessionView(BaseModel):
    account_id: uuid.UUID
    workspace_id: uuid.UUID
    session_id: uuid.UUID
    device_id: uuid.UUID | None
    role: Literal["owner", "admin", "member"]
    client_kind: Literal["web", "mobile", "integration"]
    expires_at: datetime
    account: AccountView
    workspace: WorkspaceView


class AuthStatus(BaseModel):
    bootstrapped: bool
    bootstrap_token_required: bool
    bootstrap_available: bool
    bootstrap_state: Literal[
        "bootstrapped", "available", "expired", "consumed", "revoked", "unavailable"
    ]
    expires_at: datetime | None
    installation_id: uuid.UUID | None
    canonical_origin: str | None
    password_reset_available: bool


class SignInVerificationView(BaseModel):
    """How this server checks that a sign-in comes from a person, if at all."""

    provider: HumanVerificationProvider | None
    required: bool = Field(
        description="Whether this client must verify before its next sign-in attempt."
    )
    turnstile_site_key: str | None = None
    turnstile_action: str | None = None


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=32, max_length=512)


class WorkspaceSwitchRequest(BaseModel):
    workspace_id: uuid.UUID


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=10, max_length=1024)


class PairingGrantIssueRequest(BaseModel):
    """Optional assertion used by the browser to detect a stale server QR."""

    installation_id: uuid.UUID | None = None


class PairingGrantIssueResponse(BaseModel):
    id: uuid.UUID
    grant: str
    issued_at: datetime
    expires_at: datetime
    installation_id: uuid.UUID
    canonical_origin: str
    account: AccountView
    workspace: WorkspaceView


class PairingGrantRedeemRequest(BaseModel):
    grant: str = Field(min_length=40, max_length=256, pattern=r"^[A-Za-z0-9_-]+$")
    installation_id: uuid.UUID
    device: DeviceInput


class PairingGrantRevokeRequest(BaseModel):
    grant_id: uuid.UUID


_BOOTSTRAP_CAPABILITY_DIGEST_DOMAIN = b"pandary/bootstrap-capability/v1\x00"
_PAIRING_GRANT_LIFETIME_SECONDS = 90
_PAIRING_REDEEM_WINDOW_SECONDS = 60
_PAIRING_REDEEM_ATTEMPT_LIMIT = 8
BootstrapCapabilityState = Literal["available", "expired", "consumed", "revoked", "unavailable"]


def _bootstrap_capability_digest(token: str) -> bytes:
    """Hash only bootstrap material, independently from authentication key rotation."""
    return hashlib.sha256(_BOOTSTRAP_CAPABILITY_DIGEST_DOMAIN + token.encode("utf-8")).digest()


def _pairing_grant_digest(grant: str) -> bytes:
    return pairing_grant_digest(grant)


def _pairing_redeem_throttle_digest(grant: str, settings: Settings) -> bytes:
    return pairing_redeem_throttle_digest(grant, settings.auth_active_key)


async def _pairing_redeem_throttle(
    session: AsyncSession,
    *,
    grant: str,
    settings: Settings,
    now: datetime,
) -> FailureCounter:
    """Bound abuse of one stored grant on top of the per-network counter."""
    counter = await lock_counter(
        session,
        kind="pairing_redeem",
        scope_key=_pairing_redeem_throttle_digest(grant, settings),
        window_seconds=_PAIRING_REDEEM_WINDOW_SECONDS,
        now=now,
    )
    retry_after = counter.blocked_seconds(now)
    if retry_after is not None:
        raise too_many_attempts("Too many pairing attempts. Try again later.", retry_after)
    return counter


async def _record_pairing_redeem_failure(
    session: AsyncSession,
    *,
    counter: FailureCounter,
    client: ClientScope,
    settings: Settings,
    now: datetime,
) -> None:
    await add_failure(
        session,
        counter,
        limit=_PAIRING_REDEEM_ATTEMPT_LIMIT,
        hold_seconds=_PAIRING_REDEEM_WINDOW_SECONDS,
        now=now,
    )
    await record_network_failure(session, client=client, settings=settings, now=now)
    await session.commit()


async def _revoke_outstanding_pairing_grants(
    session: AsyncSession,
    *,
    account_id: uuid.UUID,
    now: datetime,
    workspace_id: uuid.UUID | None = None,
    issuer_session_id: uuid.UUID | None = None,
) -> int:
    statement = select(PairingGrant).where(
        PairingGrant.account_id == account_id,
        PairingGrant.consumed_at.is_(None),
        PairingGrant.revoked_at.is_(None),
    )
    if workspace_id is not None:
        statement = statement.where(PairingGrant.workspace_id == workspace_id)
    if issuer_session_id is not None:
        statement = statement.where(PairingGrant.issuer_session_id == issuer_session_id)
    grants = list(await session.scalars(statement.with_for_update()))
    for grant in grants:
        grant.revoked_at = now
    return len(grants)


def _canonical_origin(settings: Settings) -> str:
    return str(settings.web_origin).rstrip("/")


def _request_instance_id(request: Request) -> uuid.UUID | None:
    instance_id = getattr(request.app.state, "instance_id", None)
    return instance_id if isinstance(instance_id, uuid.UUID) else None


async def _lock_bootstrap_capability(session: AsyncSession) -> None:
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtext('pandary-bootstrap'))"))


def _bootstrap_capability_state(
    capability: BootstrapCapability,
    *,
    now: datetime,
) -> BootstrapCapabilityState:
    if capability.revoked_at is not None:
        return "revoked"
    if capability.consumed_at is not None:
        return "consumed"
    if capability.expires_at <= now:
        return "expired"
    return "available"


async def _reconcile_bootstrap_capability(
    session: AsyncSession,
    *,
    settings: Settings,
    installation_id: uuid.UUID | None,
) -> tuple[BootstrapCapability | None, bool]:
    """Return the configured capability, retaining terminal history instead of reissuing it."""
    if installation_id is None:
        return None, False

    try:
        material = settings.bootstrap_capability_material
    except KeyringConfigurationError:
        return None, False
    configured_token = material.token if material is not None else None
    token_required = configured_token is not None
    digest = _bootstrap_capability_digest(configured_token or "")
    canonical_origin = _canonical_origin(settings)
    descriptor_material = material if material is not None and not material.is_legacy else None
    if descriptor_material is not None and (
        descriptor_material.installation_id != installation_id
        or descriptor_material.canonical_origin != canonical_origin
    ):
        return None, False
    existing = await session.scalar(
        select(BootstrapCapability)
        .where(BootstrapCapability.token_digest == digest)
        .with_for_update()
    )
    if existing is not None:
        if (
            existing.installation_id != installation_id
            or existing.canonical_origin != canonical_origin
        ):
            return None, False
        if descriptor_material is not None:
            if (
                descriptor_material.issued_at is None
                or descriptor_material.expires_at is None
                or descriptor_material.installation_id is None
                or descriptor_material.canonical_origin is None
                or not existing.token_required
                or existing.issued_at != descriptor_material.issued_at
                or existing.expires_at != descriptor_material.expires_at
                or existing.installation_id != descriptor_material.installation_id
                or existing.canonical_origin != descriptor_material.canonical_origin
            ):
                return None, False
            if descriptor_material.revoked_at is not None:
                if existing.consumed_at is not None:
                    return existing, False
                if existing.revoked_at is None:
                    existing.revoked_at = descriptor_material.revoked_at
                    return existing, True
                if existing.revoked_at != descriptor_material.revoked_at:
                    return None, False
        return existing, False

    now = datetime.now(UTC)
    active_capabilities = await session.scalars(
        select(BootstrapCapability)
        .where(
            BootstrapCapability.consumed_at.is_(None),
            BootstrapCapability.revoked_at.is_(None),
            BootstrapCapability.expires_at > now,
        )
        .with_for_update()
    )
    for active_capability in active_capabilities:
        active_capability.revoked_at = now

    if descriptor_material is not None:
        if (
            descriptor_material.issued_at is None
            or descriptor_material.expires_at is None
            or descriptor_material.installation_id is None
            or descriptor_material.canonical_origin is None
        ):
            return None, False
        issued_at = descriptor_material.issued_at
        expires_at = descriptor_material.expires_at
        revoked_at = descriptor_material.revoked_at
    else:
        issued_at = now
        expires_at = now + timedelta(seconds=settings.bootstrap_capability_lifetime_seconds)
        revoked_at = None

    capability = BootstrapCapability(
        id=uuid.uuid7(),
        token_digest=digest,
        token_required=token_required,
        issued_at=issued_at,
        expires_at=expires_at,
        installation_id=installation_id,
        canonical_origin=canonical_origin,
        revoked_at=revoked_at,
    )
    session.add(capability)
    await session.flush()
    return capability, True


def _account_view(account: Account) -> AccountView:
    return AccountView(
        id=account.id,
        email=account_email_label(account),
        display_name=account_name_label(account),
        must_change_password=account.must_change_password,
        deleted=account_is_deleted(account),
    )


def _set_browser_cookies(
    response: Response,
    settings: Settings,
    raw_token: str,
    csrf_token: str,
) -> None:
    max_age = settings.session_lifetime_hours * 60 * 60
    response.set_cookie(
        settings.session_cookie_name,
        raw_token,
        max_age=max_age,
        httponly=True,
        secure=settings.secure_cookies,
        samesite="lax",
        path="/api",
    )
    response.set_cookie(
        settings.csrf_cookie_name,
        csrf_token,
        max_age=max_age,
        httponly=False,
        secure=settings.secure_cookies,
        samesite="lax",
        path="/",
    )


async def _create_session(
    session: AsyncSession,
    *,
    account: Account,
    workspace: Workspace,
    client_kind: Literal["web", "mobile"],
    device_input: DeviceInput | None,
    settings: Settings,
) -> tuple[AuthSession, str, str, str | None]:
    device_id: uuid.UUID | None = None
    if client_kind == "mobile" and device_input is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A mobile login requires device identity",
        )
    if device_input is not None:
        await _lock_device_hint(
            session,
            account_id=account.id,
            workspace_id=workspace.id,
            installation_hint=device_input.id,
        )
        device = await session.scalar(
            select(Device)
            .where(
                Device.workspace_id == workspace.id,
                Device.account_id == account.id,
                Device.installation_hint == device_input.id,
            )
            .with_for_update()
        )
        hinted_device_id: uuid.UUID | None = None
        conflict_scope: str | None = None
        canonical_device_id = device_input.id
        if device is None:
            submitted_device = await session.scalar(
                select(Device).where(Device.id == device_input.id).with_for_update()
            )
            if submitted_device is not None:
                if (
                    submitted_device.workspace_id != workspace.id
                    or submitted_device.account_id != account.id
                ):
                    # The identifier is an installation hint rather than an authority to
                    # transfer an existing device between accounts or workspaces.  Keep
                    # the original row (and its session/audit history) intact, while
                    # issuing the signing-in scope a canonical device identity instead.
                    hinted_device_id = device_input.id
                    conflict_scope = (
                        "account" if submitted_device.account_id != account.id else "workspace"
                    )
                    canonical_device_id = uuid.uuid7()
                else:
                    # Current clients persist the server-returned canonical ID.  Treat
                    # that replay as the same device, while preserving its original
                    # immutable installation hint for future collision resolution.
                    device = submitted_device
        if device is None:
            device = Device(
                id=canonical_device_id,
                workspace_id=workspace.id,
                account_id=account.id,
                installation_hint=device_input.id,
                display_name=device_input.display_name,
                platform=device_input.platform,
                app_version=device_input.app_version,
                api_version=device_input.api_version,
            )
            session.add(device)
        else:
            if device.revoked_at is not None:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Device revoked")
            device.display_name = device_input.display_name
            device.platform = device_input.platform
            device.app_version = device_input.app_version
            device.api_version = device_input.api_version
            device.last_seen_at = datetime.now(UTC)
        device_id = device.id
        await session.flush()
        if hinted_device_id is not None:
            audit_identity(
                session,
                workspace_id=workspace.id,
                actor_account_id=account.id,
                device_id=device_id,
                action="identity.device_hint_rotated",
                subject_type="device",
                subject_id=device_id,
                detail={
                    "hinted_device_id": str(hinted_device_id),
                    "conflict_scope": conflict_scope,
                },
            )

    raw_token = new_session_token()
    csrf_token = new_csrf_token()
    now = datetime.now(UTC)
    if client_kind == "mobile":
        expires_at = now + timedelta(minutes=settings.mobile_access_lifetime_minutes)
        refresh_expires_at = now + timedelta(days=settings.mobile_refresh_lifetime_days)
        raw_refresh_token: str | None = new_refresh_token()
    else:
        expires_at = now + timedelta(hours=settings.session_lifetime_hours)
        refresh_expires_at = None
        raw_refresh_token = None
    auth_session = AuthSession(
        id=uuid.uuid7(),
        workspace_id=workspace.id,
        account_id=account.id,
        device_id=device_id,
        token_hash=token_digest(raw_token, settings.auth_active_key),
        refresh_token_hash=(
            token_digest(raw_refresh_token, settings.auth_active_key)
            if raw_refresh_token is not None
            else None
        ),
        client_kind=client_kind,
        expires_at=expires_at,
        refresh_expires_at=refresh_expires_at,
    )
    session.add(auth_session)
    return auth_session, raw_token, csrf_token, raw_refresh_token


def _auth_response(
    account: Account,
    workspace: Workspace,
    auth_session: AuthSession,
    raw_token: str,
    csrf_token: str,
    raw_refresh_token: str | None,
    role: WorkspaceRole,
    client_kind: Literal["web", "mobile"],
) -> AuthResponse:
    return AuthResponse(
        account=_account_view(account),
        workspace=WorkspaceView(id=workspace.id, name=workspace.name, slug=workspace.slug),
        device_id=auth_session.device_id,
        expires_at=auth_session.expires_at,
        refresh_expires_at=auth_session.refresh_expires_at,
        role=role,
        csrf_token=csrf_token if client_kind == "web" else None,
        access_token=raw_token if client_kind == "mobile" else None,
        refresh_token=raw_refresh_token if client_kind == "mobile" else None,
        token_type="bearer" if client_kind == "mobile" else None,
    )


async def _complete_login(
    session: AsyncSession,
    *,
    account: Account,
    workspace_slug: str | None,
    client_kind: Literal["web", "mobile"],
    device_input: DeviceInput | None,
    settings: Settings,
    response: Response,
    now: datetime,
    recovery_code_used: bool = False,
) -> AuthResponse:
    workspace_query = (
        select(Workspace)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(
            WorkspaceMember.account_id == account.id,
            WorkspaceMember.revoked_at.is_(None),
            Workspace.is_active,
        )
        .order_by(Workspace.created_at)
    )
    if workspace_slug is not None:
        workspace_query = workspace_query.where(Workspace.slug == workspace_slug)
    workspace_result = await session.execute(workspace_query.add_columns(WorkspaceMember).limit(1))
    workspace_row = workspace_result.one_or_none()
    if workspace_row is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Workspace unavailable")
    workspace, membership = workspace_row

    auth_session, raw_token, csrf_token, raw_refresh_token = await _create_session(
        session,
        account=account,
        workspace=workspace,
        client_kind=client_kind,
        device_input=device_input,
        settings=settings,
    )
    account.last_login_at = now
    audit_identity(
        session,
        workspace_id=workspace.id,
        actor_account_id=account.id,
        device_id=auth_session.device_id,
        action="identity.login",
        subject_type="auth_session",
        subject_id=auth_session.id,
        detail={"client_kind": client_kind},
    )
    if recovery_code_used:
        audit_identity(
            session,
            workspace_id=workspace.id,
            actor_account_id=account.id,
            device_id=auth_session.device_id,
            action="identity.second_factor_recovery_code_used",
            subject_type="account",
            subject_id=account.id,
            detail={"client_kind": client_kind},
        )
    await session.commit()
    if client_kind == "web":
        _set_browser_cookies(response, settings, raw_token, csrf_token)
        _set_known_device_cookie(response, settings, account, now)
    return _auth_response(
        account,
        workspace,
        auth_session,
        raw_token,
        csrf_token,
        raw_refresh_token,
        _workspace_role(membership.role),
        client_kind,
    )


@router.post("/bootstrap", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
async def bootstrap(
    request: BootstrapRequest,
    response: Response,
    http_request: Request,
    session: DatabaseSession,
    settings: SettingsDependency,
    bootstrap_token: Annotated[str | None, Header(alias="X-Pandary-Bootstrap-Token")] = None,
) -> AuthResponse:
    now = datetime.now(UTC)
    client = client_scope(http_request, settings)
    await _open_network_counter(session, client=client, settings=settings, now=now)
    await _lock_bootstrap_capability(session)
    if (await session.scalar(select(func.count(Account.id)))) != 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Pandary is already set up"
        )
    capability, changed = await _reconcile_bootstrap_capability(
        session,
        settings=settings,
        installation_id=_request_instance_id(http_request),
    )
    if capability is None:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Bootstrap capability unavailable",
        )
    capability_state = _bootstrap_capability_state(capability, now=datetime.now(UTC))
    if capability_state != "available":
        if changed:
            await session.commit()
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Bootstrap capability is no longer available",
        )
    supplied_digest = _bootstrap_capability_digest(bootstrap_token or "")
    if capability.token_required and (
        bootstrap_token is None or not hmac.compare_digest(supplied_digest, capability.token_digest)
    ):
        await record_network_failure(session, client=client, settings=settings, now=now)
        await session.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bootstrap authorization failed",
        )

    try:
        account = Account(
            id=uuid.uuid7(),
            email=request.email.strip(),
            normalized_email=_normalize_email(request.email),
            display_name=request.display_name,
            password_hash=await asyncio.to_thread(hash_password, request.password),
        )
        workspace = Workspace(
            id=uuid.uuid7(),
            owner_account_id=account.id,
            name=request.workspace_name.strip(),
            slug=_workspace_slug(request.workspace_name),
        )
        session.add(account)
        await session.flush()
        session.add(workspace)
        await session.flush()
        session.add(
            WorkspaceMember(
                id=uuid.uuid7(),
                workspace_id=workspace.id,
                account_id=account.id,
                role="owner",
            )
        )
        await session.flush()
        await seed_workspace_defaults(session, workspace.id)
        auth_session, raw_token, csrf_token, raw_refresh_token = await _create_session(
            session,
            account=account,
            workspace=workspace,
            client_kind=request.client_kind,
            device_input=request.device,
            settings=settings,
        )
        audit_identity(
            session,
            workspace_id=workspace.id,
            actor_account_id=account.id,
            device_id=auth_session.device_id,
            action="identity.bootstrap",
            subject_type="auth_session",
            subject_id=auth_session.id,
            detail={"client_kind": request.client_kind},
        )
        capability.consumed_at = datetime.now(UTC)
        capability.consumed_by_account_id = account.id
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    if request.client_kind == "web":
        _set_browser_cookies(response, settings, raw_token, csrf_token)
        _set_known_device_cookie(response, settings, account, now)
    return _auth_response(
        account,
        workspace,
        auth_session,
        raw_token,
        csrf_token,
        raw_refresh_token,
        "owner",
        request.client_kind,
    )


@router.post("/switch-workspace", response_model=AuthResponse)
async def switch_workspace(
    request: WorkspaceSwitchRequest,
    response: Response,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> AuthResponse:
    if request.workspace_id == principal.workspace_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This session already uses that workspace",
        )
    try:
        account, current_session, _ = await lock_active_session(
            session,
            account_id=principal.account_id,
            workspace_id=principal.workspace_id,
            session_id=principal.session_id,
        )
    except IdentityManagementError as error:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid session"
        ) from error
    target_row = (
        await session.execute(
            select(Workspace, WorkspaceMember)
            .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
            .where(
                Workspace.id == request.workspace_id,
                Workspace.is_active,
                WorkspaceMember.account_id == principal.account_id,
                WorkspaceMember.revoked_at.is_(None),
            )
            .with_for_update()
        )
    ).one_or_none()
    if target_row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace unavailable")
    target_workspace, target_membership = target_row
    if current_session.client_kind not in {"web", "mobile"}:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session unavailable")
    client_kind = cast(Literal["web", "mobile"], current_session.client_kind)
    current_device = (
        await session.get(Device, current_session.device_id)
        if current_session.device_id is not None
        else None
    )
    if client_kind == "mobile" and current_device is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Device unavailable")
    target_device = (
        DeviceInput(
            id=uuid.uuid7(),
            display_name=current_device.display_name,
            platform=cast(
                Literal["android", "web", "other"],
                current_device.platform
                if current_device.platform in {"android", "web", "other"}
                else "other",
            ),
            app_version=current_device.app_version,
            api_version=current_device.api_version,
        )
        if current_device is not None
        else None
    )
    next_session, raw_token, csrf_token, raw_refresh_token = await _create_session(
        session,
        account=account,
        workspace=target_workspace,
        client_kind=client_kind,
        device_input=target_device,
        settings=settings,
    )
    now = datetime.now(UTC)
    current_session.revoked_at = now
    audit_identity(
        session,
        workspace_id=principal.workspace_id,
        actor_account_id=principal.account_id,
        device_id=principal.device_id,
        action="identity.workspace_switched_out",
        subject_type="auth_session",
        subject_id=current_session.id,
        detail={"target_workspace_id": str(target_workspace.id)},
    )
    audit_identity(
        session,
        workspace_id=target_workspace.id,
        actor_account_id=principal.account_id,
        device_id=next_session.device_id,
        action="identity.workspace_switched_in",
        subject_type="auth_session",
        subject_id=next_session.id,
        detail={"source_workspace_id": str(principal.workspace_id)},
    )
    await session.commit()
    if client_kind == "web":
        _set_browser_cookies(response, settings, raw_token, csrf_token)
    return _auth_response(
        account,
        target_workspace,
        next_session,
        raw_token,
        csrf_token,
        raw_refresh_token,
        _workspace_role(target_membership.role),
        client_kind,
    )


_SIGN_IN_ERROR_RESPONSES: dict[int | str, dict[str, object]] = {
    status.HTTP_403_FORBIDDEN: {
        "description": (
            "The workspace is unavailable, or human verification is required or failed "
            "(detail.code is verification_required or verification_failed)."
        )
    },
    status.HTTP_429_TOO_MANY_REQUESTS: {
        "description": "Too many failures for this network or account; see Retry-After."
    },
    status.HTTP_503_SERVICE_UNAVAILABLE: {
        "description": "The configured verification service could not be reached."
    },
}


@router.get("/verification", response_model=SignInVerificationView)
async def sign_in_verification(
    http_request: Request,
    response: Response,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> SignInVerificationView:
    """Say whether the next sign-in from this client should carry a verification."""
    response.headers["Cache-Control"] = "no-store"
    config = settings.human_verification_config
    if config.provider is None:
        return SignInVerificationView(provider=None, required=False)
    now = datetime.now(UTC)
    client = client_scope(http_request, settings)
    network = await peek_counter(
        session,
        kind=NETWORK_COUNTER_KIND,
        scope_key=client.network_key,
        window_seconds=settings.auth_network_window_seconds,
        now=now,
    )
    # A browser that has signed in before is asked only if the server insists.
    required = not has_known_device_cookie(http_request.cookies) and (
        config.policy == "always" or network.failures >= settings.auth_network_verification_after
    )
    return SignInVerificationView(
        provider=config.provider,
        required=required,
        turnstile_site_key=config.turnstile_site_key,
        turnstile_action=TURNSTILE_ACTION if config.provider == "turnstile" else None,
    )


@router.post("/login", response_model=AuthResponse, responses=_SIGN_IN_ERROR_RESPONSES)
async def login(
    request: LoginRequest,
    http_request: Request,
    response: Response,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> AuthResponse:
    now = datetime.now(UTC)
    normalized_email = _normalize_email(request.email)
    client = client_scope(http_request, settings)
    network = await _open_network_counter(session, client=client, settings=settings, now=now)
    account_counter = await lock_counter(
        session,
        kind="login",
        scope_key=_login_throttle_digest(normalized_email, settings),
        window_seconds=settings.auth_login_window_seconds,
        now=now,
    )
    account = await session.scalar(
        select(Account).where(Account.normalized_email == normalized_email)
    )
    if account is not None:
        # Refresh after the shared lock: an operator may have reset or disabled
        # this account since the email lookup. Hold it through session publication.
        account = await lock_account(session, account.id)
        row = account_counter.row
        if row is not None and row.window_started_at < account.password_changed_at:
            # Guesses at a password that has since been changed protect nothing.
            await clear_counter(session, account_counter)

    # After repeated failures an account is protected rather than locked: a
    # browser that has signed in to it before is let through, and anyone else
    # must pass human verification or, without a provider, wait.
    known_device = (
        request.client_kind == "web"
        and account is not None
        and is_known_device(
            http_request.cookies.get(known_device_cookie_name(account.id)),
            account,
            auth_keys=_authentication_keys(settings),
            now=now,
        )
    )
    protected_for = None if known_device else account_counter.blocked_seconds(now)
    verification = settings.human_verification_config
    if verification.provider is None:
        if protected_for is not None:
            raise too_many_attempts(
                "Too many failed sign-ins for this account. Try again later, "
                "or sign in from a browser you have used with it before.",
                protected_for,
            )
    elif not known_device and (
        verification.policy == "always"
        or protected_for is not None
        or network.failures >= settings.auth_network_verification_after
    ):
        await _require_human_verification(
            session,
            token=request.verification,
            config=verification,
            client=client,
            http_request=http_request,
            settings=settings,
            now=now,
        )

    valid_password = await asyncio.to_thread(
        verify_password,
        request.password,
        account.password_hash if account is not None else DUMMY_PASSWORD_HASH,
    )
    if account is None or not valid_password or not account.is_active:
        await add_failure(
            session,
            account_counter,
            limit=settings.auth_login_attempt_limit,
            hold_seconds=settings.auth_login_lockout_seconds,
            now=now,
        )
        await record_network_failure(session, client=client, settings=settings, now=now)
        await session.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    if account_counter.blocked_seconds(now) is None:
        await clear_counter(session, account_counter)
    # Otherwise a known browser got through a protected account. The protection
    # stays until it expires, so that sign-in does not reopen the account to guesses.

    factor = await session.scalar(
        select(AccountSecondFactor).where(
            AccountSecondFactor.account_id == account.id,
            AccountSecondFactor.confirmed_at.is_not(None),
        )
    )
    if factor is not None:
        await session.commit()
        challenge = issue_second_factor_challenge(
            account,
            factor,
            client_kind=request.client_kind,
            auth_key=settings.auth_active_key,
            now=now,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "second_factor_required",
                "message": (
                    "This account asks for a code from an authenticator app; "
                    "update the app or pair it from a signed-in browser."
                ),
                "challenge": challenge,
                "expires_in": SECOND_FACTOR_CHALLENGE_LIFETIME_SECONDS,
            },
        )

    return await _complete_login(
        session,
        account=account,
        workspace_slug=request.workspace_slug,
        client_kind=request.client_kind,
        device_input=request.device,
        settings=settings,
        response=response,
        now=now,
    )


async def _audit_second_factor_block_for_login(
    session: AsyncSession,
    *,
    account_id: uuid.UUID,
    workspace_slug: str | None,
    client_kind: Literal["web", "mobile"],
) -> None:
    workspace_id: uuid.UUID | None = None
    for slug in (workspace_slug, None) if workspace_slug is not None else (None,):
        statement = (
            select(Workspace.id)
            .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
            .where(
                WorkspaceMember.account_id == account_id,
                WorkspaceMember.revoked_at.is_(None),
                Workspace.is_active,
            )
            .order_by(Workspace.created_at)
            .limit(1)
        )
        if slug is not None:
            statement = statement.where(Workspace.slug == slug)
        workspace_id = await session.scalar(statement)
        if workspace_id is not None:
            break
    if workspace_id is None:
        return
    audit_identity(
        session,
        workspace_id=workspace_id,
        actor_account_id=account_id,
        device_id=None,
        action="identity.second_factor_blocked",
        subject_type="account",
        subject_id=account_id,
        detail={"client_kind": client_kind},
    )


async def _replace_recovery_codes(
    session: AsyncSession,
    *,
    account_id: uuid.UUID,
    now: datetime,
) -> list[str]:
    codes = generate_recovery_codes()
    await session.execute(
        delete(AccountRecoveryCode).where(AccountRecoveryCode.account_id == account_id)
    )
    for code in codes:
        compact = normalize_recovery_code(code)
        assert compact is not None
        session.add(
            AccountRecoveryCode(
                id=uuid.uuid7(),
                account_id=account_id,
                code_digest=recovery_code_digest(account_id, compact),
                created_at=now,
            )
        )
    await session.flush()
    return codes


@router.post("/login/second-factor", response_model=AuthResponse)
async def login_second_factor(
    request: SecondFactorLoginRequest,
    http_request: Request,
    response: Response,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> AuthResponse:
    now = datetime.now(UTC)
    client = client_scope(http_request, settings)
    network = await lock_counter(
        session,
        kind=NETWORK_COUNTER_KIND,
        scope_key=client.network_key,
        window_seconds=settings.auth_network_window_seconds,
        now=now,
    )
    retry_after = network.blocked_seconds(now)
    if retry_after is not None:
        raise second_factor_error(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "second_factor_blocked",
            "Too many failed attempts. Try again later.",
            headers={"Retry-After": str(retry_after)},
        )
    auth_keys = _authentication_keys(settings)
    challenge = parse_second_factor_challenge(request.challenge, auth_keys=auth_keys, now=now)
    if challenge is None or challenge.client_kind != request.client_kind:
        raise second_factor_error(
            status.HTTP_401_UNAUTHORIZED,
            "second_factor_expired",
            "This sign-in attempt has expired. Sign in again.",
        )
    try:
        account = await lock_account(session, challenge.account_id)
    except IdentityManagementError as error:
        raise second_factor_error(
            status.HTTP_401_UNAUTHORIZED,
            "second_factor_expired",
            "This sign-in attempt has expired. Sign in again.",
        ) from error
    factor = await locked_second_factor(session, account_id=account.id, confirmed_only=True)
    if (
        not account.is_active
        or factor is None
        or not second_factor_challenge_matches(
            challenge,
            client_kind=request.client_kind,
            account=account,
            factor=factor,
        )
    ):
        raise second_factor_error(
            status.HTTP_401_UNAUTHORIZED,
            "second_factor_expired",
            "This sign-in attempt has expired. Sign in again.",
        )

    attempts = await locked_second_factor_counter(
        session, factor=factor, settings=settings, now=now
    )
    kind, normalized = second_factor_code_kind(request.code)
    if kind != "recovery":
        blocked_for = attempts.blocked_seconds(now)
        if blocked_for is not None:
            raise second_factor_blocked_http_error(blocked_for)
        step = (
            matching_second_factor_step(factor, normalized, settings=settings, now=now)
            if kind == "totp" and normalized is not None
            else None
        )
        if step is None:
            await add_failure(
                session,
                attempts,
                limit=SECOND_FACTOR_ATTEMPT_LIMIT,
                hold_seconds=SECOND_FACTOR_LOCKOUT_SECONDS,
                now=now,
            )
            if second_factor_block_started(attempts, now=now):
                await _audit_second_factor_block_for_login(
                    session,
                    account_id=account.id,
                    workspace_slug=request.workspace_slug,
                    client_kind=request.client_kind,
                )
            await record_network_failure(session, client=client, settings=settings, now=now)
            await session.commit()
            raise second_factor_error(
                status.HTTP_401_UNAUTHORIZED, "second_factor_wrong", "The code is not valid."
            )
        factor.last_used_step = step
        await clear_counter(session, attempts)
        recovery_used = False
    else:
        used = (
            await consume_recovery_code(
                session,
                account_id=account.id,
                compact_code=normalized,
                now=now,
            )
            if normalized is not None
            else False
        )
        if not used:
            await record_network_failure(session, client=client, settings=settings, now=now)
            await session.commit()
            raise second_factor_error(
                status.HTTP_401_UNAUTHORIZED, "second_factor_wrong", "The code is not valid."
            )
        await clear_counter(session, attempts)
        recovery_used = True
    return await _complete_login(
        session,
        account=account,
        workspace_slug=request.workspace_slug,
        client_kind=request.client_kind,
        device_input=request.device,
        settings=settings,
        response=response,
        now=now,
        recovery_code_used=recovery_used,
    )


@router.get("/second-factor", response_model=SecondFactorStatusView)
async def second_factor_status(
    response: Response,
    principal: RawPrincipalDependency,
    session: DatabaseSession,
) -> SecondFactorStatusView:
    response.headers["Cache-Control"] = "no-store"
    ensure_second_factor_access(principal)
    factor = await session.scalar(
        select(AccountSecondFactor).where(AccountSecondFactor.account_id == principal.account_id)
    )
    remaining = int(
        await session.scalar(
            select(func.count(AccountRecoveryCode.id)).where(
                AccountRecoveryCode.account_id == principal.account_id,
                AccountRecoveryCode.used_at.is_(None),
            )
        )
        or 0
    )
    if factor is None:
        return SecondFactorStatusView(enabled=False, confirmed_at=None, recovery_codes_left=0)
    return SecondFactorStatusView(
        enabled=factor.confirmed_at is not None,
        confirmed_at=factor.confirmed_at,
        recovery_codes_left=remaining,
    )


@router.post("/second-factor/setup", response_model=SecondFactorSetupView)
async def second_factor_setup(
    request: SecondFactorSetupRequest,
    response: Response,
    principal: RawCsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> SecondFactorSetupView:
    response.headers["Cache-Control"] = "no-store"
    ensure_second_factor_access(principal)
    now = datetime.now(UTC)
    account = await authenticate_current_password(
        session,
        account_id=principal.account_id,
        current_password=request.current_password,
        settings=settings,
        now=now,
    )
    factor = await locked_second_factor(session, account_id=account.id)
    if factor is not None and factor.confirmed_at is not None:
        raise second_factor_error(
            status.HTTP_409_CONFLICT,
            "second_factor_enabled",
            "This account already has a second factor.",
        )
    secret = generate_secret()
    ciphertext, key_id, envelope_version = encrypt_second_factor_secret(
        secret, settings=settings, account_id=account.id
    )
    if factor is None:
        session.add(
            AccountSecondFactor(
                account_id=account.id,
                credential_ciphertext=ciphertext,
                credential_key_id=key_id,
                credential_key_version=envelope_version,
                credential_envelope_version=envelope_version,
                confirmed_at=None,
                last_used_step=None,
                created_at=now,
                updated_at=now,
            )
        )
    else:
        factor.credential_ciphertext = ciphertext
        factor.credential_key_id = key_id
        factor.credential_key_version = envelope_version
        factor.credential_envelope_version = envelope_version
        factor.confirmed_at = None
        factor.last_used_step = None
        factor.created_at = now
        factor.updated_at = now
        await session.execute(
            delete(AccountRecoveryCode).where(AccountRecoveryCode.account_id == account.id)
        )
    await session.commit()
    return SecondFactorSetupView(
        secret=encode_secret(secret),
        otpauth_uri=authenticator_uri(secret, account.email),
    )


@router.post("/second-factor/confirm", response_model=SecondFactorRecoveryCodesView)
async def second_factor_confirm(
    request: SecondFactorConfirmRequest,
    http_request: Request,
    response: Response,
    principal: RawCsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> SecondFactorRecoveryCodesView:
    response.headers["Cache-Control"] = "no-store"
    ensure_second_factor_access(principal)
    now = datetime.now(UTC)
    client = client_scope(http_request, settings)
    await lock_management_network(session, client=client, settings=settings, now=now)
    await lock_pairing_account(session, principal.account_id)
    account = await session.scalar(
        select(Account)
        .where(Account.id == principal.account_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if account is None or not account.is_active:
        raise second_factor_error(
            status.HTTP_401_UNAUTHORIZED, "invalid_session", "Session unavailable"
        )
    factor = await locked_second_factor(session, account_id=account.id)
    if factor is None:
        raise second_factor_error(
            status.HTTP_409_CONFLICT,
            "second_factor_setup_missing",
            "Start setting up a second factor first.",
        )
    if factor.confirmed_at is not None:
        raise second_factor_error(
            status.HTTP_409_CONFLICT,
            "second_factor_enabled",
            "This account already has a second factor.",
        )
    if now - factor.created_at > SECOND_FACTOR_SETUP_LIFETIME:
        raise second_factor_error(
            status.HTTP_409_CONFLICT,
            "second_factor_setup_expired",
            "This set-up has expired. Start it again.",
        )
    await verify_management_code(
        session,
        principal=principal,
        client=client,
        account=account,
        factor=factor,
        code=request.code,
        settings=settings,
        now=now,
        allow_recovery=False,
        purpose="confirm",
    )
    factor.confirmed_at = now
    codes = await _replace_recovery_codes(session, account_id=account.id, now=now)
    audit_identity(
        session,
        workspace_id=principal.workspace_id,
        actor_account_id=principal.account_id,
        device_id=principal.device_id,
        action="identity.second_factor_enabled",
        subject_type="account",
        subject_id=account.id,
        detail={"recovery_code_count": RECOVERY_CODE_COUNT},
    )
    await session.commit()
    return SecondFactorRecoveryCodesView(recovery_codes=codes)


@router.post("/second-factor/recovery-codes", response_model=SecondFactorRecoveryCodesView)
async def second_factor_replace_recovery_codes(
    request: SecondFactorRecoveryCodesRequest,
    http_request: Request,
    response: Response,
    principal: RawCsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> SecondFactorRecoveryCodesView:
    response.headers["Cache-Control"] = "no-store"
    ensure_second_factor_access(principal)
    now = datetime.now(UTC)
    client = client_scope(http_request, settings)
    await lock_management_network(session, client=client, settings=settings, now=now)
    account = await authenticate_current_password(
        session,
        account_id=principal.account_id,
        current_password=request.current_password,
        settings=settings,
        now=now,
    )
    factor = await locked_second_factor(session, account_id=account.id, confirmed_only=True)
    if factor is None:
        raise second_factor_error(
            status.HTTP_409_CONFLICT,
            "second_factor_not_enabled",
            "This account does not have a second factor enabled.",
        )
    await verify_management_code(
        session,
        principal=principal,
        client=client,
        account=account,
        factor=factor,
        code=request.code,
        settings=settings,
        now=now,
        allow_recovery=False,
        purpose="recovery_codes",
    )
    codes = await _replace_recovery_codes(session, account_id=account.id, now=now)
    audit_identity(
        session,
        workspace_id=principal.workspace_id,
        actor_account_id=principal.account_id,
        device_id=principal.device_id,
        action="identity.second_factor_recovery_codes_replaced",
        subject_type="account",
        subject_id=account.id,
        detail={"recovery_code_count": RECOVERY_CODE_COUNT},
    )
    await session.commit()
    return SecondFactorRecoveryCodesView(recovery_codes=codes)


@router.post("/second-factor/disable", status_code=status.HTTP_204_NO_CONTENT)
async def second_factor_disable(
    request: SecondFactorDisableRequest,
    http_request: Request,
    response: Response,
    principal: RawCsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> None:
    response.headers["Cache-Control"] = "no-store"
    ensure_second_factor_access(principal)
    now = datetime.now(UTC)
    client = client_scope(http_request, settings)
    await lock_management_network(session, client=client, settings=settings, now=now)
    account = await authenticate_current_password(
        session,
        account_id=principal.account_id,
        current_password=request.current_password,
        settings=settings,
        now=now,
    )
    factor = await locked_second_factor(session, account_id=account.id, confirmed_only=True)
    if factor is None:
        raise second_factor_error(
            status.HTTP_409_CONFLICT,
            "second_factor_not_enabled",
            "This account does not have a second factor enabled.",
        )
    recovery_used = await verify_management_code(
        session,
        principal=principal,
        client=client,
        account=account,
        factor=factor,
        code=request.code,
        settings=settings,
        now=now,
        allow_recovery=True,
        purpose="disable",
    )
    if recovery_used:
        audit_identity(
            session,
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            action="identity.second_factor_recovery_code_used",
            subject_type="account",
            subject_id=account.id,
            detail={"purpose": "disable"},
        )
    await session.execute(
        delete(AccountRecoveryCode).where(AccountRecoveryCode.account_id == account.id)
    )
    await session.delete(factor)
    audit_identity(
        session,
        workspace_id=principal.workspace_id,
        actor_account_id=principal.account_id,
        device_id=principal.device_id,
        action="identity.second_factor_disabled",
        subject_type="account",
        subject_id=account.id,
        detail={"used_recovery_code": recovery_used},
    )
    await session.commit()


@router.get("/delete-account", response_model=DeleteAccountPreviewView)
async def delete_account_preview(
    response: Response,
    principal: RawPrincipalDependency,
    session: DatabaseSession,
) -> DeleteAccountPreviewView:
    response.headers["Cache-Control"] = "no-store"
    ensure_second_factor_access(principal)
    preview = await account_deletion_preview(session, account_id=principal.account_id)
    return DeleteAccountPreviewView(
        owned_workspaces=[
            DeleteAccountWorkspaceView(
                id=workspace.id,
                name=workspace.name,
                administrators=workspace.administrators,
            )
            for workspace in preview.owned_workspaces
        ],
        workspaces=list(preview.workspaces),
        app_passwords=preview.app_passwords,
        devices=preview.devices,
    )


@router.post("/delete-account", status_code=status.HTTP_204_NO_CONTENT)
async def delete_own_account(
    request: DeleteAccountRequest,
    http_request: Request,
    response: Response,
    principal: RawCsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> None:
    response.headers["Cache-Control"] = "no-store"
    await confirm_current_credentials(
        session,
        http_request=http_request,
        principal=principal,
        current_password=request.current_password,
        code=request.code,
        settings=settings,
        purpose="delete_account",
        allow_recovery=True,
    )
    try:
        result = await delete_account(
            session,
            account_id=principal.account_id,
            confirm_email=request.confirm_email,
            authority=DeletionAuthority(
                account_id=principal.account_id,
                device_id=principal.device_id,
                source="api",
            ),
            auth_active_key=settings.auth_active_key,
        )
    except AccountDeletionBlocked as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "account_owns_workspace",
                "message": str(error),
                "workspaces": [name for _, name in error.workspaces],
            },
        ) from error
    except IdentityManagementError as error:
        status_code = {
            "unauthorized": status.HTTP_401_UNAUTHORIZED,
            "invalid": status.HTTP_422_UNPROCESSABLE_ENTITY,
            "not_found": status.HTTP_404_NOT_FOUND,
            "conflict": status.HTTP_409_CONFLICT,
            "forbidden": status.HTTP_403_FORBIDDEN,
        }[error.code]
        raise HTTPException(status_code=status_code, detail=error.message) from error
    await session.commit()
    response.delete_cookie(settings.session_cookie_name, path="/api")
    response.delete_cookie(settings.csrf_cookie_name, path="/")
    response.delete_cookie(
        known_device_cookie_name(result.account.id),
        path=KNOWN_DEVICE_COOKIE_PATH,
    )


@router.post(
    "/pairing-grants",
    response_model=PairingGrantIssueResponse,
    status_code=status.HTTP_201_CREATED,
)
async def issue_pairing_grant(
    http_request: Request,
    response: Response,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
    request: PairingGrantIssueRequest | None = None,
) -> PairingGrantIssueResponse:
    """Issue a one-use QR sign-in capability from an existing browser session."""
    installation_id = _request_instance_id(http_request)
    if installation_id is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Pairing unavailable",
        )
    if (
        request is not None
        and request.installation_id is not None
        and request.installation_id != installation_id
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Server identity changed",
        )

    await lock_pairing_account(session, principal.account_id)
    account = await session.get(Account, principal.account_id, with_for_update=True)
    workspace = await session.get(Workspace, principal.workspace_id)
    membership = await session.scalar(
        select(WorkspaceMember)
        .where(
            WorkspaceMember.workspace_id == principal.workspace_id,
            WorkspaceMember.account_id == principal.account_id,
            WorkspaceMember.revoked_at.is_(None),
        )
        .with_for_update()
    )
    issuer_session = await session.get(AuthSession, principal.session_id, with_for_update=True)
    now = datetime.now(UTC)
    if (
        issuer_session is None
        or account is None
        or not account.is_active
        or workspace is None
        or not workspace.is_active
        or membership is None
        or issuer_session.revoked_at is not None
        or issuer_session.expires_at <= now
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session unavailable")

    revoked_count = await _revoke_outstanding_pairing_grants(
        session,
        account_id=account.id,
        workspace_id=workspace.id,
        issuer_session_id=issuer_session.id,
        now=now,
    )
    raw_grant = secrets.token_urlsafe(32)
    pairing_grant = PairingGrant(
        id=uuid.uuid7(),
        grant_digest=_pairing_grant_digest(raw_grant),
        account_id=account.id,
        workspace_id=workspace.id,
        issuer_session_id=issuer_session.id,
        issuer_device_id=issuer_session.device_id,
        installation_id=installation_id,
        canonical_origin=_canonical_origin(settings),
        issued_password_changed_at=account.password_changed_at,
        issued_at=now,
        expires_at=now + timedelta(seconds=_PAIRING_GRANT_LIFETIME_SECONDS),
    )
    session.add(pairing_grant)
    audit_identity(
        session,
        workspace_id=workspace.id,
        actor_account_id=account.id,
        device_id=issuer_session.device_id,
        action="identity.pairing_grant_issued",
        subject_type="pairing_grant",
        subject_id=pairing_grant.id,
        detail={
            "replaced_grant_count": revoked_count,
            "expires_at": pairing_grant.expires_at.isoformat(),
        },
    )
    await session.commit()
    response.headers["Cache-Control"] = "no-store"
    return PairingGrantIssueResponse(
        id=pairing_grant.id,
        grant=raw_grant,
        issued_at=pairing_grant.issued_at,
        expires_at=pairing_grant.expires_at,
        installation_id=pairing_grant.installation_id,
        canonical_origin=pairing_grant.canonical_origin,
        account=_account_view(account),
        workspace=WorkspaceView(id=workspace.id, name=workspace.name, slug=workspace.slug),
    )


async def _revoke_pairing_grant(
    grant_id: uuid.UUID,
    *,
    principal: CsrfPrincipal,
    session: AsyncSession,
) -> None:
    await lock_pairing_account(session, principal.account_id)
    account = await session.get(Account, principal.account_id, with_for_update=True)
    membership = await session.scalar(
        select(WorkspaceMember)
        .where(
            WorkspaceMember.account_id == principal.account_id,
            WorkspaceMember.workspace_id == principal.workspace_id,
            WorkspaceMember.revoked_at.is_(None),
        )
        .with_for_update()
    )
    issuer_session = await session.get(AuthSession, principal.session_id, with_for_update=True)
    if account is None or membership is None or issuer_session is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session unavailable")
    pairing_grant = await session.scalar(
        select(PairingGrant)
        .where(
            PairingGrant.id == grant_id,
            PairingGrant.account_id == principal.account_id,
            PairingGrant.workspace_id == principal.workspace_id,
        )
        .with_for_update()
    )
    if pairing_grant is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Pairing grant not found",
        )
    if pairing_grant.issuer_session_id != principal.session_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Pairing grant issuer required",
        )
    if pairing_grant.consumed_at is None and pairing_grant.revoked_at is None:
        pairing_grant.revoked_at = datetime.now(UTC)
        audit_identity(
            session,
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            action="identity.pairing_grant_revoked",
            subject_type="pairing_grant",
            subject_id=pairing_grant.id,
        )
    await session.commit()


@router.post("/pairing-grants/revoke", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_pairing_grant_request(
    request: PairingGrantRevokeRequest,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> None:
    await _revoke_pairing_grant(request.grant_id, principal=principal, session=session)


@router.post("/pairing-grants/{grant_id}/revoke", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_pairing_grant_path(
    grant_id: uuid.UUID,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> None:
    await _revoke_pairing_grant(grant_id, principal=principal, session=session)


@router.post("/pairing-grants/redeem", response_model=AuthResponse)
async def redeem_pairing_grant(
    request: PairingGrantRedeemRequest,
    http_request: Request,
    response: Response,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> AuthResponse:
    """Redeem a browser-issued capability into a normal mobile session."""
    unavailable = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Pairing grant unavailable",
    )
    now = datetime.now(UTC)
    client = client_scope(http_request, settings)
    await _open_network_counter(session, client=client, settings=settings, now=now)
    installation_id = _request_instance_id(http_request)
    grant_digest = _pairing_grant_digest(request.grant)
    # Look up the indexed capability before creating a per-grant throttle row:
    # unknown bearer strings are cheap to manufacture, so they count only
    # against the client's network, which has one bounded row.
    stored_grant_id = await session.scalar(
        select(PairingGrant.id).where(PairingGrant.grant_digest == grant_digest)
    )
    if stored_grant_id is None:
        await record_network_failure(session, client=client, settings=settings, now=now)
        await session.commit()
        raise unavailable

    throttle = await _pairing_redeem_throttle(
        session,
        grant=request.grant,
        settings=settings,
        now=now,
    )
    if installation_id is None:
        await _record_pairing_redeem_failure(
            session,
            counter=throttle,
            client=client,
            settings=settings,
            now=now,
        )
        raise unavailable

    # Load the ORM row only after the per-grant throttle lock. Otherwise two
    # concurrent requests can retain a stale identity-map instance from the
    # existence probe and both pass the one-use check after serialization.
    pairing_grant = await session.scalar(
        select(PairingGrant).where(PairingGrant.id == stored_grant_id)
    )
    if pairing_grant is None:
        await _record_pairing_redeem_failure(
            session,
            counter=throttle,
            client=client,
            settings=settings,
            now=now,
        )
        raise unavailable

    # The digest lookup is intentionally unlocked and only discovers the account
    # scope. All subsequent state transitions share the account advisory lock and
    # fixed account -> membership -> issuer session -> grant row order.
    await lock_pairing_account(session, pairing_grant.account_id)
    account = await session.get(Account, pairing_grant.account_id, with_for_update=True)
    workspace = await session.get(Workspace, pairing_grant.workspace_id)
    membership = await session.scalar(
        select(WorkspaceMember)
        .where(
            WorkspaceMember.workspace_id == pairing_grant.workspace_id,
            WorkspaceMember.account_id == pairing_grant.account_id,
            WorkspaceMember.revoked_at.is_(None),
        )
        .with_for_update()
    )
    issuer_session = await session.get(
        AuthSession,
        pairing_grant.issuer_session_id,
        with_for_update=True,
    )
    # Re-read the row under the account lock for one-use redemption.
    pairing_grant = await session.scalar(
        select(PairingGrant).where(PairingGrant.id == pairing_grant.id).with_for_update()
    )
    if pairing_grant is None:
        await _record_pairing_redeem_failure(
            session,
            counter=throttle,
            client=client,
            settings=settings,
            now=now,
        )
        raise unavailable
    issuer_device = (
        await session.get(Device, pairing_grant.issuer_device_id)
        if pairing_grant.issuer_device_id is not None
        else None
    )
    issuer_valid = (
        issuer_session is not None
        and issuer_session.account_id == pairing_grant.account_id
        and issuer_session.workspace_id == pairing_grant.workspace_id
        and issuer_session.revoked_at is None
        and issuer_session.expires_at > now
        and issuer_session.device_id == pairing_grant.issuer_device_id
        and (issuer_device is None or issuer_device.revoked_at is None)
    )
    grant_valid = (
        pairing_grant.consumed_at is None
        and pairing_grant.revoked_at is None
        and pairing_grant.expires_at > now
        and pairing_grant.installation_id == request.installation_id
        and pairing_grant.installation_id == installation_id
        and pairing_grant.canonical_origin == _canonical_origin(settings)
        and issuer_valid
        and account is not None
        and account.is_active
        and workspace is not None
        and workspace.is_active
        and membership is not None
        and account.password_changed_at == pairing_grant.issued_password_changed_at
    )
    if not grant_valid or account is None or workspace is None or membership is None:
        await _record_pairing_redeem_failure(
            session,
            counter=throttle,
            client=client,
            settings=settings,
            now=now,
        )
        raise unavailable

    auth_session, raw_token, csrf_token, raw_refresh_token = await _create_session(
        session,
        account=account,
        workspace=workspace,
        client_kind="mobile",
        device_input=request.device,
        settings=settings,
    )
    pairing_grant.consumed_at = now
    pairing_grant.redeemed_session_id = auth_session.id
    pairing_grant.redeemed_device_id = auth_session.device_id
    audit_identity(
        session,
        workspace_id=workspace.id,
        actor_account_id=account.id,
        device_id=auth_session.device_id,
        action="identity.pairing_grant_redeemed",
        subject_type="pairing_grant",
        subject_id=pairing_grant.id,
        detail={"issuer_session_id": str(pairing_grant.issuer_session_id)},
    )
    await clear_counter(session, throttle)
    await session.commit()
    response.headers["Cache-Control"] = "no-store"
    return _auth_response(
        account,
        workspace,
        auth_session,
        raw_token,
        csrf_token,
        raw_refresh_token,
        _workspace_role(membership.role),
        "mobile",
    )


@router.post("/refresh", response_model=AuthResponse)
async def refresh_mobile_session(
    request: RefreshRequest,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> AuthResponse:
    now = datetime.now(UTC)
    secret = settings.auth_active_key
    digest = token_digest(request.refresh_token, secret)
    auth_session = await session.scalar(
        select(AuthSession).where(AuthSession.refresh_token_hash == digest).with_for_update()
    )
    if auth_session is None:
        retired = await session.scalar(
            select(RetiredRefreshToken).where(RetiredRefreshToken.token_hash == digest)
        )
        if retired is not None:
            replayed_session = await session.get(
                AuthSession,
                retired.session_id,
                with_for_update=True,
            )
            if replayed_session is not None and replayed_session.revoked_at is None:
                replayed_session.revoked_at = now
                audit_identity(
                    session,
                    workspace_id=replayed_session.workspace_id,
                    actor_account_id=replayed_session.account_id,
                    device_id=replayed_session.device_id,
                    action="identity.refresh_reuse_detected",
                    subject_type="auth_session",
                    subject_id=replayed_session.id,
                )
                await session.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token"
        )

    previous_refresh_expiry = auth_session.refresh_expires_at
    if (
        auth_session.client_kind != "mobile"
        or auth_session.revoked_at is not None
        or previous_refresh_expiry is None
        or previous_refresh_expiry <= now
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh expired")
    assert previous_refresh_expiry is not None

    account = await session.get(Account, auth_session.account_id)
    workspace = await session.get(Workspace, auth_session.workspace_id)
    membership = await session.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == auth_session.workspace_id,
            WorkspaceMember.account_id == auth_session.account_id,
            WorkspaceMember.revoked_at.is_(None),
        )
    )
    device = (
        await session.get(Device, auth_session.device_id)
        if auth_session.device_id is not None
        else None
    )
    if (
        account is None
        or not account.is_active
        or workspace is None
        or not workspace.is_active
        or membership is None
        or device is None
        or device.revoked_at is not None
    ):
        auth_session.revoked_at = now
        await session.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session unavailable")

    session.add(
        RetiredRefreshToken(
            id=uuid.uuid7(),
            workspace_id=auth_session.workspace_id,
            session_id=auth_session.id,
            token_hash=digest,
            # Retain the old credential's own deadline so a replay record does
            # not inherit the newly extended inactive-session deadline.
            expires_at=previous_refresh_expiry,
        )
    )
    raw_access_token = new_session_token()
    raw_refresh_token = new_refresh_token()
    auth_session.token_hash = token_digest(raw_access_token, secret)
    auth_session.refresh_token_hash = token_digest(raw_refresh_token, secret)
    auth_session.expires_at = now + timedelta(minutes=settings.mobile_access_lifetime_minutes)
    auth_session.refresh_expires_at = now + timedelta(days=settings.mobile_refresh_lifetime_days)
    auth_session.refresh_rotated_at = now
    auth_session.last_used_at = now
    device.last_seen_at = now
    audit_identity(
        session,
        workspace_id=auth_session.workspace_id,
        actor_account_id=auth_session.account_id,
        device_id=auth_session.device_id,
        action="identity.refresh_rotated",
        subject_type="auth_session",
        subject_id=auth_session.id,
    )
    await session.commit()
    return _auth_response(
        account,
        workspace,
        auth_session,
        raw_access_token,
        new_csrf_token(),
        raw_refresh_token,
        _workspace_role(membership.role),
        "mobile",
    )


@router.get("/status", response_model=AuthStatus)
async def auth_status(
    http_request: Request,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> AuthStatus:
    installation_id = _request_instance_id(http_request)
    canonical_origin = _canonical_origin(settings)
    password_reset_available = settings.mail_config is not None
    bootstrapped = (await session.scalar(select(func.count(Account.id)))) != 0
    if bootstrapped:
        capability = None
        if installation_id is not None:
            capability = await session.scalar(
                select(BootstrapCapability)
                .where(
                    BootstrapCapability.installation_id == installation_id,
                    BootstrapCapability.canonical_origin == canonical_origin,
                )
                .order_by(BootstrapCapability.issued_at.desc())
                .limit(1)
            )
        return AuthStatus(
            bootstrapped=True,
            bootstrap_token_required=False,
            bootstrap_available=False,
            bootstrap_state="bootstrapped",
            expires_at=capability.expires_at if capability is not None else None,
            installation_id=installation_id,
            canonical_origin=canonical_origin,
            password_reset_available=password_reset_available,
        )

    await _lock_bootstrap_capability(session)
    if (await session.scalar(select(func.count(Account.id)))) != 0:
        return AuthStatus(
            bootstrapped=True,
            bootstrap_token_required=False,
            bootstrap_available=False,
            bootstrap_state="bootstrapped",
            expires_at=None,
            installation_id=installation_id,
            canonical_origin=canonical_origin,
            password_reset_available=password_reset_available,
        )
    capability, changed = await _reconcile_bootstrap_capability(
        session,
        settings=settings,
        installation_id=installation_id,
    )
    if changed:
        await session.commit()
    if capability is None:
        return AuthStatus(
            bootstrapped=False,
            bootstrap_token_required=settings.bootstrap_token_file is not None,
            bootstrap_available=False,
            bootstrap_state="unavailable",
            expires_at=None,
            installation_id=installation_id,
            canonical_origin=canonical_origin,
            password_reset_available=password_reset_available,
        )
    capability_state = _bootstrap_capability_state(capability, now=datetime.now(UTC))
    return AuthStatus(
        bootstrapped=False,
        bootstrap_token_required=capability.token_required,
        bootstrap_available=capability_state == "available",
        bootstrap_state=capability_state,
        expires_at=capability.expires_at,
        installation_id=capability.installation_id,
        canonical_origin=capability.canonical_origin,
        password_reset_available=password_reset_available,
    )


@router.get("/me", response_model=SessionView)
async def me(principal: RawPrincipalDependency, session: DatabaseSession) -> SessionView:
    account = await session.get(Account, principal.account_id)
    workspace = await session.get(Workspace, principal.workspace_id)
    auth_session = await session.get(AuthSession, principal.session_id)
    if account is None or workspace is None or auth_session is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session unavailable")
    return SessionView(
        account_id=principal.account_id,
        workspace_id=principal.workspace_id,
        session_id=principal.session_id,
        device_id=principal.device_id,
        role=principal.role,
        client_kind=principal.client_kind,
        expires_at=auth_session.expires_at,
        account=_account_view(account),
        workspace=WorkspaceView(id=workspace.id, name=workspace.name, slug=workspace.slug),
    )


@router.post(
    "/change-password",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        status.HTTP_429_TOO_MANY_REQUESTS: {
            "description": "Too many wrong current passwords; see Retry-After."
        }
    },
)
async def change_password(
    request: PasswordChangeRequest,
    response: Response,
    principal: RawCsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> None:
    now = datetime.now(UTC)
    await lock_pairing_account(session, principal.account_id)
    # A stolen session must not become an unlimited oracle for the password.
    attempts = await lock_counter(
        session,
        kind=PASSWORD_CHANGE_COUNTER_KIND,
        scope_key=password_change_throttle_digest(principal.account_id, settings),
        window_seconds=settings.auth_login_window_seconds,
        now=now,
    )
    retry_after = attempts.blocked_seconds(now)
    if retry_after is not None:
        raise too_many_attempts(
            "Too many wrong passwords. Try again later.",
            retry_after,
        )
    account = await session.get(Account, principal.account_id, with_for_update=True)
    if account is None or not await asyncio.to_thread(
        verify_password,
        request.current_password,
        account.password_hash if account is not None else DUMMY_PASSWORD_HASH,
    ):
        await add_failure(
            session,
            attempts,
            limit=settings.auth_login_attempt_limit,
            hold_seconds=settings.auth_login_lockout_seconds,
            now=now,
        )
        await session.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid password")
    await clear_counter(session, attempts)
    if request.current_password == request.new_password:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="The new password must be different",
        )
    account.password_hash = await asyncio.to_thread(hash_password, request.new_password)
    account.password_changed_at = now
    account.must_change_password = False
    await session.execute(
        delete(PasswordResetToken).where(PasswordResetToken.account_id == principal.account_id)
    )
    revoked_pairing_grants = await _revoke_outstanding_pairing_grants(
        session,
        account_id=principal.account_id,
        now=now,
    )
    other_sessions = list(
        await session.scalars(
            select(AuthSession).where(
                AuthSession.account_id == principal.account_id,
                AuthSession.id != principal.session_id,
                AuthSession.revoked_at.is_(None),
            )
        )
    )
    for other in other_sessions:
        other.revoked_at = now
    audit_identity(
        session,
        workspace_id=principal.workspace_id,
        actor_account_id=principal.account_id,
        device_id=principal.device_id,
        action="identity.password_changed",
        subject_type="account",
        subject_id=principal.account_id,
        detail={
            "revoked_session_count": len(other_sessions),
            "revoked_pairing_grant_count": revoked_pairing_grants,
        },
    )
    await session.commit()
    if principal.client_kind == "web":
        # The new password retires every known-browser mark; this browser keeps one.
        _set_known_device_cookie(response, settings, account, now)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    response: Response,
    principal: RawCsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> None:
    auth_session = await session.get(AuthSession, principal.session_id)
    if auth_session is not None:
        auth_session.revoked_at = datetime.now(UTC)
        audit_identity(
            session,
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            action="identity.logout",
            subject_type="auth_session",
            subject_id=principal.session_id,
        )
        await session.commit()
    response.delete_cookie(settings.session_cookie_name, path="/api")
    response.delete_cookie(settings.csrf_cookie_name, path="/")

import re
import uuid
from datetime import UTC, datetime
from typing import Any, Literal, cast

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import and_, case, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.sql.elements import ColumnElement

from pandary.api.account_confirmation import (
    client_scope,
    confirm_current_credentials,
    ensure_second_factor_access,
    lock_sensitive_action,
)
from pandary.api.conflicts import assert_expected_version
from pandary.api.pagination import (
    DEFAULT_PAGE_SIZE,
    CursorQuery,
    LimitQuery,
    decode_cursor,
    newest_first,
    page_of,
)
from pandary.config import Settings
from pandary.db.models import (
    Account,
    AuditEvent,
    AuthSession,
    Device,
    Workspace,
    WorkspaceMember,
)
from pandary.dependencies import (
    AdminCsrfPrincipal,
    AdminPrincipal,
    CsrfPrincipal,
    DatabaseSession,
    Principal,
    PrincipalDependency,
    SettingsDependency,
    role_allows,
)
from pandary.domain.bootstrap import seed_workspace_defaults
from pandary.domain.pairing import lock_pairing_account
from pandary.identity.deletion import (
    account_email_label,
    account_is_deleted,
    account_name_label,
)
from pandary.identity.members import (
    assert_can_manage as _assert_identity_can_manage,
)
from pandary.identity.members import (
    create_member as _create_member,
)
from pandary.identity.members import (
    reset_member_password as _reset_identity_member_password,
)
from pandary.identity.models import (
    IdentityManagementError,
    WorkspaceAdministrator,
)
from pandary.identity.models import (
    normalize_email as _normalize_email,
)
from pandary.identity.ownership import (
    OwnershipVersionConflict,
    transfer_workspace_ownership,
)
from pandary.identity.sessions import (
    lock_active_session,
)
from pandary.identity.sessions import (
    revoke_account_sessions as _revoke_account_sessions,
)

router = APIRouter(prefix="/identity", tags=["identity administration"])
AssignableRole = Literal["admin", "member"]


class MemberCreate(BaseModel):
    email: str
    temporary_password: str = Field(min_length=10, max_length=1024)
    display_name: str | None = Field(default=None, max_length=160)
    role: AssignableRole = "member"
    must_change_password: bool = True

    _validate_email = field_validator("email")(_normalize_email)


class MemberAttach(BaseModel):
    email: str
    role: AssignableRole = "member"

    _validate_email = field_validator("email")(_normalize_email)


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    slug: str | None = Field(
        default=None,
        min_length=1,
        max_length=80,
        pattern=r"^[a-z0-9](?:[a-z0-9-]{0,78}[a-z0-9])?$",
    )

    @field_validator("name")
    @classmethod
    def _normalize_name(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Give the workspace a name")
        return normalized


class MemberUpdate(BaseModel):
    expected_version: int = Field(ge=1)
    role: AssignableRole | None = None
    active: bool | None = None


class WorkspaceOwnershipTransferRequest(BaseModel):
    membership_id: uuid.UUID
    expected_membership_version: int = Field(ge=1)
    current_password: str = Field(min_length=1, max_length=1024)
    code: str | None = Field(default=None, min_length=1, max_length=128)


class PasswordResetRequest(BaseModel):
    temporary_password: str = Field(min_length=10, max_length=1024)
    must_change_password: bool = True


class MemberView(BaseModel):
    id: uuid.UUID
    account_id: uuid.UUID
    email: str
    display_name: str | None
    role: Literal["owner", "admin", "member"]
    version: int
    active: bool
    must_change_password: bool
    created_at: datetime
    updated_at: datetime
    deleted: bool = False


class SessionListItem(BaseModel):
    id: uuid.UUID
    account_id: uuid.UUID
    account_email: str
    device_id: uuid.UUID | None
    device_name: str | None
    client_kind: Literal["web", "mobile", "integration"]
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime
    refresh_expires_at: datetime | None
    revoked_at: datetime | None
    active: bool
    current: bool


class DeviceListItem(BaseModel):
    id: uuid.UUID
    account_id: uuid.UUID
    account_email: str
    display_name: str
    platform: str
    app_version: str | None
    api_version: str | None
    last_seen_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime
    current: bool


class SessionPage(BaseModel):
    items: list[SessionListItem]
    total: int
    next_cursor: str | None
    has_more: bool


class DevicePage(BaseModel):
    items: list[DeviceListItem]
    total: int
    next_cursor: str | None
    has_more: bool


class AuditEventView(BaseModel):
    id: uuid.UUID
    actor_account_id: uuid.UUID | None
    device_id: uuid.UUID | None
    action: str
    subject_type: str
    subject_id: uuid.UUID | None
    detail: dict[str, Any]
    occurred_at: datetime


class WorkspaceMembershipView(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    role: Literal["owner", "admin", "member"]
    membership_id: uuid.UUID
    membership_version: int
    current: bool


class WorkspaceOwnershipTransferView(BaseModel):
    previous_owner: MemberView
    new_owner: MemberView


def _member_view(membership: WorkspaceMember, account: Account) -> MemberView:
    role = membership.role
    if role not in {"owner", "admin", "member"}:
        raise HTTPException(status_code=500, detail="Invalid membership role")
    return MemberView(
        id=membership.id,
        account_id=account.id,
        email=account_email_label(account),
        display_name=account_name_label(account),
        role=cast(Literal["owner", "admin", "member"], role),
        version=membership.version,
        active=membership.revoked_at is None and account.is_active,
        must_change_password=account.must_change_password,
        created_at=membership.created_at,
        updated_at=membership.updated_at,
        deleted=account_is_deleted(account),
    )


def _identity_error_http_exception(error: IdentityManagementError) -> HTTPException:
    status_code = {
        "unauthorized": status.HTTP_401_UNAUTHORIZED,
        "invalid": status.HTTP_422_UNPROCESSABLE_ENTITY,
        "not_found": status.HTTP_404_NOT_FOUND,
        "conflict": status.HTTP_409_CONFLICT,
        "forbidden": status.HTTP_403_FORBIDDEN,
    }[error.code]
    return HTTPException(status_code=status_code, detail=error.message)


def _audit(
    session: DatabaseSession,
    principal: Principal,
    *,
    action: str,
    subject_type: str,
    subject_id: uuid.UUID | None,
    detail: dict[str, object] | None = None,
    workspace_id: uuid.UUID | None = None,
    use_principal_device: bool = True,
) -> None:
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=workspace_id or principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id if use_principal_device else None,
            action=action,
            subject_type=subject_type,
            subject_id=subject_id,
            detail=detail or {},
        )
    )


def _generated_workspace_slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().casefold()).strip("-")
    return slug[:80].rstrip("-") or "pandary"


def _workspace_membership_view(
    workspace: Workspace,
    membership: WorkspaceMember,
    principal: Principal,
) -> WorkspaceMembershipView:
    if membership.role not in {"owner", "admin", "member"}:
        raise HTTPException(status_code=500, detail="Invalid membership role")
    return WorkspaceMembershipView(
        id=workspace.id,
        name=workspace.name,
        slug=workspace.slug,
        role=cast(Literal["owner", "admin", "member"], membership.role),
        membership_id=membership.id,
        membership_version=membership.version,
        current=workspace.id == principal.workspace_id,
    )


async def _membership_and_account(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
    membership_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> tuple[WorkspaceMember, Account]:
    statement = (
        select(WorkspaceMember, Account)
        .join(Account, Account.id == WorkspaceMember.account_id)
        .where(
            WorkspaceMember.id == membership_id,
            WorkspaceMember.workspace_id == workspace_id,
        )
    )
    if for_update:
        statement = statement.with_for_update()
    row = (await session.execute(statement)).one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")
    membership, account = row
    return membership, account


def _assert_can_manage(actor: Principal, target: WorkspaceMember, requested: str | None) -> None:
    authority = WorkspaceAdministrator(
        account_id=actor.account_id,
        workspace_id=actor.workspace_id,
        role=cast(Literal["owner", "admin"], actor.role),
        device_id=actor.device_id,
    )
    try:
        _assert_identity_can_manage(authority, target.role, requested)
    except IdentityManagementError as error:
        raise _identity_error_http_exception(error) from error


def _clear_current_browser_session(
    response: Response,
    settings: Settings,
    principal: Principal,
    target_session_id: uuid.UUID | None,
) -> None:
    if target_session_id != principal.session_id or principal.authentication_method != "cookie":
        return
    response.delete_cookie(settings.session_cookie_name, path="/api")
    response.delete_cookie(settings.csrf_cookie_name, path="/")


@router.get("/workspaces", response_model=list[WorkspaceMembershipView])
async def list_workspaces(
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> list[WorkspaceMembershipView]:
    rows = await session.execute(
        select(Workspace, WorkspaceMember)
        .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
        .where(
            WorkspaceMember.account_id == principal.account_id,
            WorkspaceMember.revoked_at.is_(None),
            Workspace.is_active,
        )
        .order_by(Workspace.created_at, Workspace.slug)
    )
    return [
        _workspace_membership_view(workspace, membership, principal)
        for workspace, membership in rows.all()
    ]


@router.post(
    "/workspaces",
    response_model=WorkspaceMembershipView,
    status_code=status.HTTP_201_CREATED,
)
async def create_workspace(
    request: WorkspaceCreate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> WorkspaceMembershipView:
    try:
        _, _, current_membership = await lock_active_session(
            session,
            account_id=principal.account_id,
            workspace_id=principal.workspace_id,
            session_id=principal.session_id,
        )
    except IdentityManagementError as error:
        raise _identity_error_http_exception(error) from error
    if not role_allows(current_membership.role, "admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administrator required")
    # Workspace setup also reconciles deterministic global tool defaults. Serialize
    # this rare administrative path so concurrent creations cannot race that shared
    # bootstrap material or the globally unique slug.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext('pandary:workspace-create'))")
    )
    slug = request.slug or _generated_workspace_slug(request.name)
    if await session.scalar(select(Workspace.id).where(Workspace.slug == slug)) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A workspace already uses that slug",
        )
    workspace = Workspace(
        id=uuid.uuid7(),
        owner_account_id=principal.account_id,
        name=request.name,
        slug=slug,
    )
    membership = WorkspaceMember(
        id=uuid.uuid7(),
        workspace_id=workspace.id,
        account_id=principal.account_id,
        role="owner",
        invited_by_account_id=principal.account_id,
    )
    session.add(workspace)
    session.add(membership)
    try:
        await session.flush()
        await seed_workspace_defaults(session, workspace.id)
        _audit(
            session,
            principal,
            action="identity.workspace_created",
            subject_type="workspace",
            subject_id=workspace.id,
            detail={"slug": slug},
            workspace_id=workspace.id,
            use_principal_device=False,
        )
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A workspace already uses that slug",
        ) from error
    await session.refresh(workspace)
    await session.refresh(membership)
    return _workspace_membership_view(workspace, membership, principal)


@router.post(
    "/workspace/transfer-ownership",
    response_model=WorkspaceOwnershipTransferView,
)
async def transfer_workspace_owner(
    request: WorkspaceOwnershipTransferRequest,
    http_request: Request,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> WorkspaceOwnershipTransferView:
    if principal.role != "owner":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Owner required")
    ensure_second_factor_access(principal)
    target_account_id = await session.scalar(
        select(WorkspaceMember.account_id).where(
            WorkspaceMember.id == request.membership_id,
            WorkspaceMember.workspace_id == principal.workspace_id,
        )
    )
    if target_account_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")
    now = datetime.now(UTC)
    client = client_scope(http_request, settings)
    await lock_sensitive_action(
        session,
        client=client,
        settings=settings,
        now=now,
        account_ids={principal.account_id, target_account_id},
    )
    await confirm_current_credentials(
        session,
        http_request=http_request,
        principal=principal,
        current_password=request.current_password,
        code=request.code,
        settings=settings,
        purpose="transfer_ownership",
        allow_recovery=True,
    )
    try:
        transfer = await transfer_workspace_ownership(
            session,
            workspace_id=principal.workspace_id,
            membership_id=request.membership_id,
            expected_membership_version=request.expected_membership_version,
            authority=WorkspaceAdministrator(
                account_id=principal.account_id,
                workspace_id=principal.workspace_id,
                role="owner",
                device_id=principal.device_id,
            ),
        )
    except OwnershipVersionConflict as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "version_conflict",
                "expected_version": error.expected_version,
                "current_version": error.current_version,
            },
        ) from error
    except IdentityManagementError as error:
        raise _identity_error_http_exception(error) from error
    view = WorkspaceOwnershipTransferView(
        previous_owner=_member_view(transfer.previous_owner, transfer.previous_owner_account),
        new_owner=_member_view(transfer.new_owner, transfer.new_owner_account),
    )
    await session.commit()
    return view


@router.get("/members", response_model=list[MemberView])
async def list_members(
    principal: AdminPrincipal,
    session: DatabaseSession,
) -> list[MemberView]:
    rows = await session.execute(
        select(WorkspaceMember, Account)
        .join(Account, Account.id == WorkspaceMember.account_id)
        .where(WorkspaceMember.workspace_id == principal.workspace_id)
        .order_by(WorkspaceMember.created_at, Account.normalized_email)
    )
    return [_member_view(membership, account) for membership, account in rows.all()]


@router.post("/members", response_model=MemberView, status_code=status.HTTP_201_CREATED)
async def create_member(
    request: MemberCreate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> MemberView:
    authority = WorkspaceAdministrator(
        account_id=principal.account_id,
        workspace_id=principal.workspace_id,
        role=cast(Literal["owner", "admin"], principal.role),
        device_id=principal.device_id,
    )
    try:
        membership, account = await _create_member(
            session,
            workspace_id=principal.workspace_id,
            email=request.email,
            temporary_password=request.temporary_password,
            display_name=request.display_name,
            role=request.role,
            must_change_password=request.must_change_password,
            authority=authority,
        )
    except IdentityManagementError as error:
        raise _identity_error_http_exception(error) from error
    await session.commit()
    await session.refresh(membership)
    await session.refresh(account)
    return _member_view(membership, account)


@router.post("/members/attach", response_model=MemberView, status_code=status.HTTP_201_CREATED)
async def attach_member(
    request: MemberAttach,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> MemberView:
    if request.role == "admin" and principal.role != "owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the owner can attach administrators",
        )
    account = await session.scalar(
        select(Account)
        .where(Account.normalized_email == _normalize_email(request.email))
        .with_for_update()
    )
    if account is None or not account.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found")
    existing = await session.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == principal.workspace_id,
            WorkspaceMember.account_id == account.id,
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This account already has a workspace membership",
        )
    membership = WorkspaceMember(
        id=uuid.uuid7(),
        workspace_id=principal.workspace_id,
        account_id=account.id,
        role=request.role,
        invited_by_account_id=principal.account_id,
    )
    session.add(membership)
    await session.flush()
    _audit(
        session,
        principal,
        action="identity.member_attached",
        subject_type="workspace_member",
        subject_id=membership.id,
        detail={"account_id": str(account.id), "role": request.role},
    )
    await session.commit()
    await session.refresh(membership)
    return _member_view(membership, account)


@router.patch("/members/{membership_id}", response_model=MemberView)
async def update_member(
    membership_id: uuid.UUID,
    request: MemberUpdate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> MemberView:
    membership, account = await _membership_and_account(
        session,
        principal.workspace_id,
        membership_id,
        # Discover the account before taking any row locks. Pairing redemption
        # uses the same account-advisory -> Account -> membership order.
        for_update=False,
    )
    await lock_pairing_account(session, account.id)
    # populate_existing: the identity map already holds both rows from the unlocked
    # read above; without it the locked SELECT would not refresh their values.
    locked_account = await session.get(
        Account, account.id, with_for_update=True, populate_existing=True
    )
    locked_membership = await session.get(
        WorkspaceMember, membership.id, with_for_update=True, populate_existing=True
    )
    if locked_account is None or locked_membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Member not found")
    account = locked_account
    membership = locked_membership
    _assert_can_manage(principal, membership, request.role)
    assert_expected_version(
        current_version=membership.version,
        expected_version=request.expected_version,
    )
    changed = False
    if request.role is not None and membership.role != request.role:
        membership.role = request.role
        changed = True
    now = datetime.now(UTC)
    revoked_sessions = 0
    if request.active is False and membership.revoked_at is None:
        membership.revoked_at = now
        changed = True
        revoked_sessions = await _revoke_account_sessions(
            session,
            workspace_id=principal.workspace_id,
            account_id=membership.account_id,
            now=now,
        )
    elif request.active is True and membership.revoked_at is not None:
        membership.revoked_at = None
        changed = True
    if not changed:
        return _member_view(membership, account)
    membership.version += 1
    _audit(
        session,
        principal,
        action="identity.member_updated",
        subject_type="workspace_member",
        subject_id=membership.id,
        detail={
            "role": membership.role,
            "active": membership.revoked_at is None,
            "revoked_session_count": revoked_sessions,
        },
    )
    await session.commit()
    await session.refresh(membership)
    return _member_view(membership, account)


@router.post("/members/{membership_id}/reset-password", status_code=status.HTTP_204_NO_CONTENT)
async def reset_member_password(
    membership_id: uuid.UUID,
    request: PasswordResetRequest,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> None:
    authority = WorkspaceAdministrator(
        account_id=principal.account_id,
        workspace_id=principal.workspace_id,
        role=cast(Literal["owner", "admin"], principal.role),
        device_id=principal.device_id,
    )
    try:
        await _reset_identity_member_password(
            session,
            membership_id=membership_id,
            temporary_password=request.temporary_password,
            must_change_password=request.must_change_password,
            authority=authority,
        )
    except IdentityManagementError as error:
        raise _identity_error_http_exception(error) from error
    await session.commit()


def _session_expiry(auth_session: AuthSession) -> datetime:
    if auth_session.client_kind == "mobile" and auth_session.refresh_expires_at is not None:
        return auth_session.refresh_expires_at
    return auth_session.expires_at


def _session_active(auth_session: AuthSession, now: datetime) -> bool:
    return auth_session.revoked_at is None and _session_expiry(auth_session) > now


def _active_session_predicate(now: datetime) -> ColumnElement[bool]:
    effective_expiry = case(
        (
            AuthSession.client_kind == "mobile",
            func.coalesce(AuthSession.refresh_expires_at, AuthSession.expires_at),
        ),
        else_=AuthSession.expires_at,
    )
    return and_(AuthSession.revoked_at.is_(None), effective_expiry > now)


@router.get("/sessions", response_model=SessionPage)
async def list_sessions(
    principal: PrincipalDependency,
    session: DatabaseSession,
    all_accounts: bool = Query(default=False),
    include_integrations: bool = Query(default=False),
    active_only: bool = Query(default=False),
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_PAGE_SIZE,
) -> SessionPage:
    if all_accounts and not role_allows(principal.role, "admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administrator required")
    now = datetime.now(UTC)
    statement = (
        select(AuthSession, Account, Device)
        .join(Account, Account.id == AuthSession.account_id)
        .outerjoin(
            Device,
            and_(
                Device.id == AuthSession.device_id,
                Device.workspace_id == principal.workspace_id,
            ),
        )
        .where(AuthSession.workspace_id == principal.workspace_id)
    )
    scope = [AuthSession.workspace_id == principal.workspace_id]
    if not all_accounts:
        scope.append(AuthSession.account_id == principal.account_id)
    if not include_integrations:
        scope.append(AuthSession.client_kind.in_(["web", "mobile"]))
    if active_only:
        scope.append(_active_session_predicate(now))
    total = int(await session.scalar(select(func.count(AuthSession.id)).where(*scope)) or 0)
    rows = await session.execute(
        newest_first(
            statement.where(*scope),
            AuthSession.created_at,
            AuthSession.id,
            cursor=decode_cursor(cursor),
            limit=limit,
        )
    )
    page = page_of(rows.all(), limit, lambda row: (row[0].created_at, row[0].id))
    items = [
        SessionListItem(
            id=auth_session.id,
            account_id=auth_session.account_id,
            account_email=account_email_label(account),
            device_id=auth_session.device_id,
            device_name=device.display_name if device is not None else None,
            client_kind=auth_session.client_kind,
            created_at=auth_session.created_at,
            last_used_at=auth_session.last_used_at,
            expires_at=auth_session.expires_at,
            refresh_expires_at=auth_session.refresh_expires_at,
            revoked_at=auth_session.revoked_at,
            active=_session_active(auth_session, now),
            current=auth_session.id == principal.session_id,
        )
        for auth_session, account, device in page.rows
    ]
    return SessionPage(
        items=items, total=total, next_cursor=page.next_cursor, has_more=page.has_more
    )


@router.post("/sessions/{session_id}/revoke", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_session(
    session_id: uuid.UUID,
    response: Response,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> None:
    target = await session.scalar(
        select(AuthSession)
        .where(
            AuthSession.id == session_id,
            AuthSession.workspace_id == principal.workspace_id,
        )
        .with_for_update()
    )
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    if target.account_id != principal.account_id and not role_allows(principal.role, "admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administrator required")
    if target.account_id != principal.account_id:
        target_membership = await session.scalar(
            select(WorkspaceMember).where(
                WorkspaceMember.workspace_id == principal.workspace_id,
                WorkspaceMember.account_id == target.account_id,
            )
        )
        if target_membership is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
        _assert_can_manage(principal, target_membership, None)
    target.revoked_at = target.revoked_at or datetime.now(UTC)
    _audit(
        session,
        principal,
        action="identity.session_revoked",
        subject_type="auth_session",
        subject_id=target.id,
    )
    await session.commit()
    _clear_current_browser_session(response, settings, principal, target.id)


@router.get("/devices", response_model=DevicePage)
async def list_devices(
    principal: PrincipalDependency,
    session: DatabaseSession,
    all_accounts: bool = Query(default=False),
    active_only: bool = Query(default=False),
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_PAGE_SIZE,
) -> DevicePage:
    if all_accounts and not role_allows(principal.role, "admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administrator required")
    statement = (
        select(Device, Account)
        .join(Account, Account.id == Device.account_id)
        .where(Device.workspace_id == principal.workspace_id)
    )
    scope = [Device.workspace_id == principal.workspace_id]
    if not all_accounts:
        scope.append(Device.account_id == principal.account_id)
    if active_only:
        scope.append(Device.revoked_at.is_(None))
    total = int(await session.scalar(select(func.count(Device.id)).where(*scope)) or 0)
    rows = await session.execute(
        newest_first(
            statement.where(*scope),
            Device.created_at,
            Device.id,
            cursor=decode_cursor(cursor),
            limit=limit,
        )
    )
    page = page_of(rows.all(), limit, lambda row: (row[0].created_at, row[0].id))
    items = [
        DeviceListItem(
            id=device.id,
            account_id=device.account_id,
            account_email=account_email_label(account),
            display_name=device.display_name,
            platform=device.platform,
            app_version=device.app_version,
            api_version=device.api_version,
            last_seen_at=device.last_seen_at,
            revoked_at=device.revoked_at,
            created_at=device.created_at,
            current=device.id == principal.device_id,
        )
        for device, account in page.rows
    ]
    return DevicePage(
        items=items, total=total, next_cursor=page.next_cursor, has_more=page.has_more
    )


@router.post("/devices/{device_id}/revoke", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_device(
    device_id: uuid.UUID,
    response: Response,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> None:
    # Refresh and account deletion take a session before its device.
    await session.execute(
        select(AuthSession.id)
        .where(
            AuthSession.device_id == device_id,
            AuthSession.workspace_id == principal.workspace_id,
        )
        .order_by(AuthSession.id)
        .with_for_update()
    )
    device = await session.scalar(
        select(Device)
        .where(Device.id == device_id, Device.workspace_id == principal.workspace_id)
        .with_for_update(key_share=True)
    )
    if device is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found")
    if device.account_id != principal.account_id and not role_allows(principal.role, "admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administrator required")
    if device.account_id != principal.account_id:
        target_membership = await session.scalar(
            select(WorkspaceMember).where(
                WorkspaceMember.workspace_id == principal.workspace_id,
                WorkspaceMember.account_id == device.account_id,
            )
        )
        if target_membership is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found")
        _assert_can_manage(principal, target_membership, None)
    now = datetime.now(UTC)
    device.revoked_at = device.revoked_at or now
    revoked_sessions = await _revoke_account_sessions(
        session,
        workspace_id=principal.workspace_id,
        account_id=device.account_id,
        now=now,
        device_id=device.id,
    )
    _audit(
        session,
        principal,
        action="identity.device_revoked",
        subject_type="device",
        subject_id=device.id,
        detail={"revoked_session_count": revoked_sessions},
    )
    await session.commit()
    if device.id == principal.device_id:
        _clear_current_browser_session(response, settings, principal, principal.session_id)


@router.get("/audit", response_model=list[AuditEventView])
async def identity_audit(
    principal: AdminPrincipal,
    session: DatabaseSession,
    limit: int = Query(default=100, ge=1, le=200),
) -> list[AuditEventView]:
    events = list(
        await session.scalars(
            select(AuditEvent)
            .where(
                AuditEvent.workspace_id == principal.workspace_id,
                AuditEvent.action.like("identity.%"),
            )
            .order_by(AuditEvent.occurred_at.desc(), AuditEvent.id.desc())
            .limit(limit)
        )
    )
    return [
        AuditEventView(
            id=event.id,
            actor_account_id=event.actor_account_id,
            device_id=event.device_id,
            action=event.action,
            subject_type=event.subject_type,
            subject_id=event.subject_id,
            detail=event.detail,
            occurred_at=event.occurred_at,
        )
        for event in events
    ]

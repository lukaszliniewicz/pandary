"""Each member's own webhook and email destinations in the current workspace."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from pandary.api.conflicts import assert_expected_version
from pandary.api.patching import reject_explicit_nulls
from pandary.api.review import _pending_affected_record_count
from pandary.db.models import Account, AuditEvent, NotificationChannel, Workspace
from pandary.dependencies import (
    CsrfPrincipal,
    DatabaseSession,
    PrincipalDependency,
    SettingsDependency,
)
from pandary.notifications.planner import initial_cursor
from pandary.notifications.webhook import (
    NotificationEvent,
    NotificationFormat,
    send_email_notification,
    send_notification,
    test_message,
    validate_channel_endpoint,
)
from pandary.secret_vault import encrypt_connection_credentials
from pandary.tools.url_policy import UnsafeUrlError

router = APIRouter(prefix="/notification-channels", tags=["notifications"])

MAXIMUM_CHANNELS_PER_PERSON = 5
TEST_INTERVAL = timedelta(seconds=10)

ChannelKind = Literal["webhook", "email"]


def _header_token(value: str) -> str:
    """A token travels in a header, which holds only visible ASCII characters."""
    token = value.strip()
    if not token:
        raise ValueError("Token must not be empty")
    if any(not "!" <= character <= "~" for character in token):
        raise ValueError("A token cannot contain spaces, accents or other special characters")
    return token


class NotificationChannelCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID = Field(default_factory=uuid.uuid7)
    kind: ChannelKind = "webhook"
    format: NotificationFormat | None = None
    display_name: str = Field(min_length=1, max_length=160)
    endpoint: str | None = Field(default=None, min_length=1, max_length=2048)
    token: str | None = Field(default=None, max_length=4096)
    events: list[NotificationEvent] = Field(min_length=1)
    enabled: bool = True
    send_hour: int = Field(default=8, ge=0, le=23)
    time_zone: str = Field(default="UTC", max_length=64)

    @field_validator("display_name")
    @classmethod
    def validate_display_name_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Display name must not be blank")
        return value.strip()

    @field_validator("events")
    @classmethod
    def validate_unique_events(cls, value: list[NotificationEvent]) -> list[NotificationEvent]:
        if len(set(value)) != len(value):
            raise ValueError("An event can be selected only once")
        return value

    @field_validator("time_zone")
    @classmethod
    def validate_time_zone(cls, value: str) -> str:
        return _known_time_zone(value)

    @field_validator("token")
    @classmethod
    def validate_token(cls, value: str | None) -> str | None:
        return _header_token(value) if value is not None else None

    @model_validator(mode="after")
    def _fields_match_the_kind(self) -> NotificationChannelCreate:
        if self.kind == "email":
            if self.model_fields_set & {"format", "endpoint", "token"}:
                raise ValueError("An email channel has no format, address or token")
        elif self.format is None or self.endpoint is None:
            raise ValueError("A webhook channel needs a format and an address")
        return self


class NotificationChannelPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    display_name: str | None = Field(default=None, min_length=1, max_length=160)
    format: NotificationFormat | None = None
    endpoint: str | None = Field(default=None, min_length=1, max_length=2048)
    token: str | None = Field(default=None, max_length=4096)
    events: list[NotificationEvent] | None = Field(default=None, min_length=1)
    enabled: bool | None = None
    send_hour: int | None = Field(default=None, ge=0, le=23)
    time_zone: str | None = Field(default=None, max_length=64)

    @field_validator("display_name")
    @classmethod
    def validate_display_name_not_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("Display name must not be blank")
        return value.strip() if value is not None else None

    @field_validator("events")
    @classmethod
    def validate_unique_events(
        cls, value: list[NotificationEvent] | None
    ) -> list[NotificationEvent] | None:
        if value is not None and len(set(value)) != len(value):
            raise ValueError("An event can be selected only once")
        return value

    @field_validator("time_zone")
    @classmethod
    def validate_time_zone(cls, value: str | None) -> str | None:
        return _known_time_zone(value) if value is not None else None

    @field_validator("token")
    @classmethod
    def validate_token(cls, value: str | None) -> str | None:
        return _header_token(value) if value is not None else None

    @model_validator(mode="after")
    def _no_null_for_configuration(self) -> NotificationChannelPatch:
        reject_explicit_nulls(
            self,
            "display_name",
            "format",
            "endpoint",
            "events",
            "enabled",
            "send_hour",
            "time_zone",
        )
        return self


class NotificationChannelView(BaseModel):
    id: uuid.UUID
    kind: str
    format: str | None
    display_name: str
    endpoint: str | None
    credential_present: bool
    events: list[str]
    enabled: bool
    send_hour: int
    time_zone: str
    version: int
    last_tested_at: datetime | None
    last_success_at: datetime | None
    last_error: str | None
    last_error_at: datetime | None
    created_at: datetime
    updated_at: datetime


class NotificationTestView(BaseModel):
    success: bool
    detail: str
    status_code: int | None


class NotificationOptionsView(BaseModel):
    email_available: bool
    email_address: str


def _known_time_zone(value: str) -> str:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise ValueError("Unknown time zone") from error
    return value


def _audit(
    session: DatabaseSession,
    *,
    principal: CsrfPrincipal,
    action: str,
    subject_id: uuid.UUID,
    detail: dict[str, object],
) -> None:
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            action=action,
            subject_type="notification_channel",
            subject_id=subject_id,
            detail=detail,
            occurred_at=datetime.now(UTC),
        )
    )


def _view(channel: NotificationChannel) -> NotificationChannelView:
    return NotificationChannelView(
        id=channel.id,
        kind=channel.kind,
        format=channel.format,
        display_name=channel.display_name,
        endpoint=channel.endpoint,
        credential_present=channel.credential_ciphertext is not None,
        events=[str(event) for event in channel.events],
        enabled=channel.enabled,
        send_hour=channel.send_hour,
        time_zone=channel.time_zone,
        version=channel.version,
        last_tested_at=channel.last_tested_at,
        last_success_at=channel.last_success_at,
        last_error=channel.last_error,
        last_error_at=channel.last_error_at,
        created_at=channel.created_at,
        updated_at=channel.updated_at,
    )


def _credentials_required(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail={"code": "credentials_required", "message": detail},
    )


def _mail_not_configured() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": "mail_not_configured",
            "message": "This Pandary installation cannot send mail yet.",
        },
    )


def _email_fields_refused() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail={
            "code": "email_channel_fields",
            "message": "An email channel has no format, address or token",
        },
    )


def _validated_endpoint(
    endpoint: str,
    *,
    notification_format: str,
    settings: SettingsDependency,
) -> str:
    try:
        return validate_channel_endpoint(
            endpoint,
            notification_format=notification_format,
            allowlist=settings.outgoing_private_allowlist,
        )
    except UnsafeUrlError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from error


def _require_token_for_format(
    notification_format: str,
    *,
    token: str | None,
    credential_present: bool,
) -> None:
    if notification_format == "gotify" and not token and not credential_present:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A Gotify channel needs an application token",
        )


async def _load_channel(
    session: DatabaseSession,
    principal: PrincipalDependency,
    channel_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> NotificationChannel:
    query = select(NotificationChannel).where(
        NotificationChannel.id == channel_id,
        NotificationChannel.workspace_id == principal.workspace_id,
        NotificationChannel.account_id == principal.account_id,
    )
    if for_update:
        query = query.with_for_update()
    channel = await session.scalar(query)
    if channel is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Notification channel not found"
        )
    return channel


async def _lock_channel_count(
    session: DatabaseSession, *, workspace_id: uuid.UUID, account_id: uuid.UUID
) -> None:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 15))"),
        {"key": f"notification-channels:{workspace_id}:{account_id}"},
    )


@router.get("", response_model=list[NotificationChannelView])
async def list_notification_channels(
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> list[NotificationChannelView]:
    channels = (
        await session.scalars(
            select(NotificationChannel)
            .where(
                NotificationChannel.workspace_id == principal.workspace_id,
                NotificationChannel.account_id == principal.account_id,
            )
            .order_by(NotificationChannel.created_at, NotificationChannel.id)
        )
    ).all()
    return [_view(channel) for channel in channels]


@router.get("/options", response_model=NotificationOptionsView)
async def notification_channel_options(
    principal: PrincipalDependency,
    settings: SettingsDependency,
    session: DatabaseSession,
) -> NotificationOptionsView:
    account = await session.get(Account, principal.account_id)
    assert account is not None
    return NotificationOptionsView(
        email_available=settings.mail_config is not None,
        email_address=account.email,
    )


@router.post("", response_model=NotificationChannelView, status_code=status.HTTP_201_CREATED)
async def create_notification_channel(
    request: NotificationChannelCreate,
    principal: CsrfPrincipal,
    settings: SettingsDependency,
    session: DatabaseSession,
) -> NotificationChannelView:
    endpoint: str | None = None
    if request.kind == "email":
        if settings.mail_config is None:
            raise _mail_not_configured()
    else:
        assert request.format is not None and request.endpoint is not None
        endpoint = _validated_endpoint(
            request.endpoint, notification_format=request.format, settings=settings
        )
        _require_token_for_format(
            request.format,
            token=request.token,
            credential_present=False,
        )
    await _lock_channel_count(
        session, workspace_id=principal.workspace_id, account_id=principal.account_id
    )
    existing = await session.scalar(
        select(func.count(NotificationChannel.id)).where(
            NotificationChannel.workspace_id == principal.workspace_id,
            NotificationChannel.account_id == principal.account_id,
        )
    )
    if int(existing or 0) >= MAXIMUM_CHANNELS_PER_PERSON:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "notification_channel_limit",
                "message": (
                    f"Each person can keep {MAXIMUM_CHANNELS_PER_PERSON} notification "
                    "channels in a workspace"
                ),
            },
        )
    if request.kind == "email":
        existing_email = await session.scalar(
            select(NotificationChannel.id).where(
                NotificationChannel.workspace_id == principal.workspace_id,
                NotificationChannel.account_id == principal.account_id,
                NotificationChannel.kind == "email",
            )
        )
        if existing_email is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "email_channel_exists",
                    "message": "Each person can keep one email channel in a workspace",
                },
            )
    now = datetime.now(UTC)
    review_count = await _pending_affected_record_count(
        session, workspace_id=principal.workspace_id
    )
    channel = NotificationChannel(
        id=request.id,
        workspace_id=principal.workspace_id,
        account_id=principal.account_id,
        kind=request.kind,
        format=request.format,
        display_name=request.display_name,
        endpoint=endpoint,
        events=list(request.events),
        enabled=request.enabled,
        send_hour=request.send_hour,
        time_zone=request.time_zone,
        cursor=initial_cursor(review_count=review_count, now=now),
    )
    if request.token:
        ciphertext, key_id, envelope_version = encrypt_connection_credentials(
            {"token": request.token},
            settings=settings,
            workspace_id=principal.workspace_id,
            record_id=channel.id,
            record_type="notification_channel",
        )
        channel.credential_ciphertext = ciphertext
        channel.credential_key_id = key_id
        channel.credential_envelope_version = envelope_version
        channel.credential_key_version = envelope_version
    session.add(channel)
    _audit(
        session,
        principal=principal,
        action="notification_channel.created",
        subject_id=channel.id,
        detail={"format": channel.format, "events": channel.events},
    )
    try:
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="That notification channel identifier is already in use",
        ) from error
    await session.refresh(channel)
    return _view(channel)


_EVENT_CURSOR_KEYS = {
    "due": "due",
    "low_stock": "low_stock",
    "review": "review",
    "processing_failed": "failed_runs",
    "print_failed": "failed_prints",
}


async def _reset_reactivated_cursors(
    session: DatabaseSession,
    channel: NotificationChannel,
    *,
    principal: CsrfPrincipal,
    was_enabled: bool,
    previous_events: set[str],
) -> None:
    """Start each newly active event from now instead of replaying its pause."""

    current_events = {str(event) for event in channel.events}
    activated = [
        event
        for event in _EVENT_CURSOR_KEYS
        if channel.enabled
        and event in current_events
        and not (was_enabled and event in previous_events)
    ]
    if not activated:
        return
    now = datetime.now(UTC)
    review_count = (
        await _pending_affected_record_count(session, workspace_id=principal.workspace_id)
        if "review" in activated
        else 0
    )
    fresh = initial_cursor(review_count=review_count, now=now)
    cursor = dict(channel.cursor)
    for event in activated:
        if event in {"due", "low_stock"}:
            previous = cursor.get(event)
            announced = previous.get("announced") if isinstance(previous, dict) else []
            cursor[event] = {
                "last_check_date": None,
                "announced": (announced if isinstance(announced, list) and not was_enabled else []),
            }
        else:
            cursor[_EVENT_CURSOR_KEYS[event]] = fresh[_EVENT_CURSOR_KEYS[event]]
    channel.cursor = cursor


@router.patch("/{channel_id}", response_model=NotificationChannelView)
async def update_notification_channel(
    channel_id: uuid.UUID,
    request: NotificationChannelPatch,
    principal: CsrfPrincipal,
    settings: SettingsDependency,
    session: DatabaseSession,
) -> NotificationChannelView:
    channel = await _load_channel(session, principal, channel_id, for_update=True)
    assert_expected_version(
        current_version=channel.version, expected_version=request.expected_version
    )
    changed = request.model_fields_set - {"expected_version"}
    if not changed:
        return _view(channel)
    was_enabled = channel.enabled
    previous_events = {str(event) for event in channel.events}

    if channel.kind == "email":
        if changed & {"format", "endpoint", "token"}:
            raise _email_fields_refused()
    else:
        new_format = request.format if "format" in changed else channel.format
        new_endpoint = channel.endpoint
        if "endpoint" in changed or "format" in changed:
            candidate = request.endpoint if "endpoint" in changed else channel.endpoint
            if candidate is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="A channel needs an address",
                )
            new_endpoint = _validated_endpoint(
                candidate,
                notification_format=new_format or channel.format or "",
                settings=settings,
            )
        address_changed = new_endpoint != channel.endpoint
        format_changed = new_format != channel.format
        token_supplied = "token" in changed
        token_removed = token_supplied and request.token is None
        token_replaced = token_supplied and request.token is not None
        if (
            (address_changed or format_changed)
            and channel.credential_ciphertext is not None
            and not token_replaced
            and not token_removed
        ):
            raise _credentials_required(
                "Send the token again when the webhook address or format changes"
            )
        _require_token_for_format(
            new_format or channel.format or "",
            token=request.token,
            credential_present=channel.credential_ciphertext is not None and not token_removed,
        )
        if "format" in changed and request.format is not None:
            channel.format = request.format
        if "endpoint" in changed:
            channel.endpoint = new_endpoint
        if token_removed:
            channel.credential_ciphertext = None
            channel.credential_key_id = None
            channel.credential_envelope_version = None
            channel.credential_key_version = None
        elif token_replaced and request.token:
            ciphertext, key_id, envelope_version = encrypt_connection_credentials(
                {"token": request.token},
                settings=settings,
                workspace_id=principal.workspace_id,
                record_id=channel.id,
                record_type="notification_channel",
            )
            channel.credential_ciphertext = ciphertext
            channel.credential_key_id = key_id
            channel.credential_envelope_version = envelope_version
            channel.credential_key_version = envelope_version

    if "display_name" in changed and request.display_name is not None:
        channel.display_name = request.display_name
    if "events" in changed and request.events is not None:
        channel.events = list(request.events)
    if "enabled" in changed and request.enabled is not None:
        channel.enabled = request.enabled
    if "send_hour" in changed and request.send_hour is not None:
        channel.send_hour = request.send_hour
    if "time_zone" in changed and request.time_zone is not None:
        channel.time_zone = request.time_zone
    await _reset_reactivated_cursors(
        session,
        channel,
        principal=principal,
        was_enabled=was_enabled,
        previous_events=previous_events,
    )
    channel.version += 1
    _audit(
        session,
        principal=principal,
        action="notification_channel.updated",
        subject_id=channel.id,
        detail={"changed_fields": sorted(changed), "version": channel.version},
    )
    await session.commit()
    await session.refresh(channel)
    return _view(channel)


@router.delete("/{channel_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_notification_channel(
    channel_id: uuid.UUID,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> Response:
    channel = await _load_channel(session, principal, channel_id, for_update=True)
    await session.delete(channel)
    _audit(
        session,
        principal=principal,
        action="notification_channel.deleted",
        subject_id=channel_id,
        detail={"format": channel.format},
    )
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{channel_id}/test", response_model=NotificationTestView)
async def test_notification_channel(
    channel_id: uuid.UUID,
    request: Request,
    principal: CsrfPrincipal,
    settings: SettingsDependency,
    session: DatabaseSession,
) -> NotificationTestView:
    channel = await _load_channel(session, principal, channel_id, for_update=True)
    if channel.kind == "email" and settings.mail_config is None:
        raise _mail_not_configured()
    now = datetime.now(UTC)
    if channel.last_tested_at is not None and now - channel.last_tested_at < TEST_INTERVAL:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "code": "test_too_frequent",
                "message": "Wait ten seconds before testing again",
            },
        )
    channel.last_tested_at = now
    await session.commit()
    message = test_message(web_origin=str(settings.web_origin))
    if channel.kind == "email":
        account = await session.get(Account, principal.account_id)
        assert account is not None
        result = await send_email_notification(
            message,
            settings=settings,
            recipient=account.email,
        )
    else:
        workspace = await session.get(Workspace, channel.workspace_id)
        assert workspace is not None
        result = await send_notification(
            channel,
            message,
            client=request.app.state.notification_http,
            settings=settings,
            workspace_name=workspace.name,
            now=now,
        )
    _audit(
        session,
        principal=principal,
        action="notification_channel.tested",
        subject_id=channel.id,
        detail={"success": result.success, "status_code": result.status_code},
    )
    await session.commit()
    return NotificationTestView(
        success=result.success,
        detail=result.detail,
        status_code=result.status_code,
    )

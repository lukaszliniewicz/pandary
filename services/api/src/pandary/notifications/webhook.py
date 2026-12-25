"""Deliver one notification message to a stored webhook or email channel.

The channel's address and token never appear in a stored error, a log line or an
exception message. Only a short classified outcome leaves this module.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from urllib.parse import urlsplit, urlunsplit

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.config import Settings
from pandary.db.models import (
    Account,
    NotificationChannel,
    OutboxEvent,
    Workspace,
    WorkspaceMember,
)
from pandary.mail import MailError, send_mail
from pandary.net.guarded import BlockedOutgoingAddress
from pandary.secret_vault import (
    SecretDecryptionError,
    credential_envelope_version,
    decrypt_connection_credentials,
)
from pandary.tools.url_policy import (
    PrivateAddressPolicy,
    UnsafeUrlError,
    validate_outgoing_webhook_url,
)

logger = logging.getLogger(__name__)

NotificationFormat = Literal["json", "ntfy", "gotify"]
NotificationEvent = Literal["due", "low_stock", "review", "processing_failed", "print_failed"]

NOTIFICATION_EVENTS: tuple[NotificationEvent, ...] = (
    "due",
    "low_stock",
    "review",
    "processing_failed",
    "print_failed",
)
NOTIFICATION_FORMATS: tuple[NotificationFormat, ...] = ("json", "ntfy", "gotify")
NOTIFICATION_TIMEOUT_SECONDS = 10.0
NOTIFICATION_MAX_AGE = timedelta(hours=24)
RETRYABLE_STATUS_CODES = frozenset({408, 425, 429})

_MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
_DUE_REASONS = {
    "warranty": ("warranty ends on", "warranty ended on"),
    "expiry": ("expires on", "expired on"),
    "service": ("service due on", "service was due on"),
    "loan": ("due back on", "was due back on"),
}


@dataclass(frozen=True, slots=True)
class NotificationMessage:
    event: str
    title: str
    text: str
    link: str
    count: int
    items: list[dict[str, object]] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class DeliveryResult:
    success: bool
    detail: str
    status_code: int | None = None
    retry: bool = False


class NotificationRetry(RuntimeError):
    """A retryable delivery failure that carries no address or server text."""


def _plural(count: int, singular: str, plural: str) -> str:
    return singular if count == 1 else plural


def format_notification_date(value: str) -> str:
    parsed = date.fromisoformat(value)
    return f"{parsed.day} {_MONTHS[parsed.month - 1]} {parsed.year}"


def _item_line(item: dict[str, object]) -> str:
    name = str(item.get("name") or "Unnamed record")
    reason = str(item.get("reason") or "")
    if reason == "low_stock":
        left = item.get("quantity") or "none"
        return f"{name}: {left} left, keep at least {item.get('minimum')}"
    raw_date = item.get("date")
    if not isinstance(raw_date, str) or not raw_date:
        return f"{name}: {reason.replace('_', ' ')}" if reason else name
    try:
        shown = format_notification_date(raw_date)
        overdue = date.fromisoformat(raw_date) < datetime.now(UTC).date()
    except ValueError:
        return f"{name}: {reason.replace('_', ' ')}"
    if reason in _DUE_REASONS:
        before, after = _DUE_REASONS[reason]
        return f"{name}: {after if overdue else before} {shown}"
    return f"{name}: {reason.replace('_', ' ')} on {shown}"


def _summary(event: str, count: int) -> str:
    if event == "due":
        return f"{count} {_plural(count, 'thing', 'things')} {_plural(count, 'is', 'are')} due"
    if event == "low_stock":
        return (
            f"{count} {_plural(count, 'thing', 'things')} {_plural(count, 'is', 'are')} running low"
        )
    if event == "review":
        return (
            f"{count} {_plural(count, 'record', 'records')} "
            f"{_plural(count, 'is', 'are')} waiting for review"
        )
    if event == "processing_failed":
        return f"{count} processing {_plural(count, 'run', 'runs')} failed"
    if event == "print_failed":
        return f"{count} print {_plural(count, 'job', 'jobs')} failed"
    return "Pandary test notification"


def _record_link(event: str, items: list[dict[str, object]]) -> str:
    if len(items) == 1 and event == "due" and items[0].get("record_id"):
        return f"/catalogue/{items[0]['record_id']}"
    return {
        "due": "/due",
        "low_stock": "/shopping",
        "review": "/review",
        "processing_failed": "/activity",
        "print_failed": "/activity",
        "test": "/",
    }.get(event, "/")


def build_message(
    *,
    event: str,
    count: int,
    items: list[dict[str, object]],
    web_origin: str,
) -> NotificationMessage:
    title = _summary(event, count)
    lines = [_item_line(item) for item in items[:10]]
    text = "\n".join(lines) if lines else title
    origin = web_origin.rstrip("/")
    return NotificationMessage(
        event=event,
        title=title,
        text=text,
        link=f"{origin}{_record_link(event, items)}",
        count=count,
        items=items[:10],
    )


def test_message(*, web_origin: str) -> NotificationMessage:
    return NotificationMessage(
        event="test",
        title="Pandary test notification",
        text="This test message came from Pandary.",
        link=f"{web_origin.rstrip('/')}/",
        count=0,
        items=[],
    )


def email_text(message: NotificationMessage, *, web_origin: str) -> str:
    origin = web_origin.rstrip("/")
    return "\n".join(
        [
            *message.text.splitlines(),
            "",
            message.link,
            "",
            f"You get this because of your settings in Pandary: {origin}/account?tab=notifications",
        ]
    )


async def send_email_notification(
    message: NotificationMessage,
    *,
    settings: Settings,
    recipient: str,
    event_id: uuid.UUID | None = None,
) -> DeliveryResult:
    """Send to the account's own current address through the operator's mail server."""
    config = settings.mail_config
    if config is None:
        return DeliveryResult(success=False, detail="Mail is not configured in Pandary.")
    message_id = (
        f"<pandary.{event_id}@{config.from_address.rsplit('@', 1)[1]}>"
        if event_id is not None
        else None
    )
    try:
        await send_mail(
            config,
            recipient,
            f"Pandary: {message.title}",
            email_text(message, web_origin=str(settings.web_origin)),
            message_id=message_id,
        )
    except MailError as error:
        return DeliveryResult(success=False, detail=str(error), retry=error.retryable)
    return DeliveryResult(success=True, detail="The mail server accepted the message.")


def channel_credentials(channel: NotificationChannel, *, settings: Settings) -> dict[str, Any]:
    if channel.credential_ciphertext is None:
        return {}
    return decrypt_connection_credentials(
        channel.credential_ciphertext,
        settings=settings,
        workspace_id=channel.workspace_id,
        record_id=channel.id,
        record_type="notification_channel",
        envelope_version=credential_envelope_version(channel),
        key_id=channel.credential_key_id,
    )


def split_ntfy_endpoint(endpoint: str) -> tuple[str, str]:
    """Return the server address and the topic taken from the last path segment."""

    parsed = urlsplit(endpoint)
    segments = [segment for segment in parsed.path.split("/") if segment]
    if not segments:
        raise UnsafeUrlError("An ntfy address needs a topic as its last path segment.")
    topic = segments[-1]
    base_path = "/" + "/".join(segments[:-1]) if len(segments) > 1 else ""
    return urlunsplit((parsed.scheme, parsed.netloc, base_path, "", "")), topic


def validate_channel_endpoint(
    endpoint: str,
    *,
    notification_format: str,
    allowlist: PrivateAddressPolicy | None,
) -> str:
    """Check and canonicalize a stored channel address for its format."""

    validated = validate_outgoing_webhook_url(endpoint, allowlist=allowlist)
    parsed = urlsplit(validated.url)
    if notification_format in {"ntfy", "gotify"} and (parsed.query or parsed.fragment):
        raise UnsafeUrlError("This format does not accept a query string in its address.")
    if notification_format == "ntfy":
        split_ntfy_endpoint(validated.url)
    return validated.url


def _authorization_headers(token: str | None) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"} if token else {}


def _request_parts(
    channel: NotificationChannel,
    message: NotificationMessage,
    *,
    credentials: dict[str, Any],
    workspace_name: str,
    sent_at: datetime,
    allowlist: PrivateAddressPolicy | None,
) -> tuple[str, dict[str, str], dict[str, object]]:
    if channel.format is None or channel.endpoint is None:
        raise UnsafeUrlError("A webhook channel needs an address and a format.")
    endpoint = validate_channel_endpoint(
        channel.endpoint,
        notification_format=channel.format,
        allowlist=allowlist,
    )
    raw_token = credentials.get("token")
    token = raw_token if isinstance(raw_token, str) and raw_token else None
    headers = {"Accept": "application/json", "User-Agent": "Pandary/notifications"}
    if channel.format == "json":
        headers.update(_authorization_headers(token))
        return (
            endpoint,
            headers,
            {
                "event": message.event,
                "title": message.title,
                "message": message.text,
                "link": message.link,
                "workspace": workspace_name,
                "count": message.count,
                "items": message.items,
                "sent_at": sent_at.astimezone(UTC).isoformat(),
            },
        )
    if channel.format == "ntfy":
        address, topic = split_ntfy_endpoint(endpoint)
        headers.update(_authorization_headers(token))
        return (
            address,
            headers,
            {
                "topic": topic,
                "title": message.title,
                "message": message.text,
                "click": message.link,
            },
        )
    if token is None:
        raise UnsafeUrlError("A Gotify address needs a stored application token.")
    headers["X-Gotify-Key"] = token
    return (
        f"{endpoint.rstrip('/')}/message",
        headers,
        {
            "title": message.title,
            "message": message.text,
            "priority": 5,
            "extras": {"client::notification": {"click": {"url": message.link}}},
        },
    )


async def send_notification(
    channel: NotificationChannel,
    message: NotificationMessage,
    *,
    client: httpx.AsyncClient,
    settings: Settings,
    workspace_name: str,
    now: datetime | None = None,
) -> DeliveryResult:
    sent_at = now or datetime.now(UTC)
    try:
        credentials = channel_credentials(channel, settings=settings)
        url, headers, body = _request_parts(
            channel,
            message,
            credentials=credentials,
            workspace_name=workspace_name,
            sent_at=sent_at,
            allowlist=settings.outgoing_private_allowlist,
        )
    except SecretDecryptionError:
        return DeliveryResult(
            success=False,
            detail="The stored token cannot be decrypted with the active key.",
        )
    except UnsafeUrlError:
        return DeliveryResult(
            success=False,
            detail="The webhook address is not allowed by the operator's policy.",
        )

    request = client.build_request(
        "POST",
        url,
        json=body,
        headers=headers,
        timeout=NOTIFICATION_TIMEOUT_SECONDS,
    )
    try:
        async with asyncio.timeout(NOTIFICATION_TIMEOUT_SECONDS):
            response = await client.send(request, stream=True, follow_redirects=False)
            try:
                status_code = response.status_code
            finally:
                # The answer is never read beyond its status line.
                await response.aclose()
    except TimeoutError:
        return DeliveryResult(
            success=False,
            detail="The webhook did not answer in time.",
            retry=True,
        )
    except BlockedOutgoingAddress:
        return DeliveryResult(
            success=False,
            detail="The webhook address was refused by the operator's policy.",
        )
    except httpx.TimeoutException, httpx.RequestError:
        return DeliveryResult(
            success=False,
            detail="The webhook could not be reached.",
            retry=True,
        )

    if 200 <= status_code < 300:
        return DeliveryResult(
            success=True,
            detail="The webhook accepted the message.",
            status_code=status_code,
        )
    if status_code in RETRYABLE_STATUS_CODES or status_code >= 500:
        return DeliveryResult(
            success=False,
            detail=f"The webhook answered HTTP {status_code}; delivery will be retried.",
            status_code=status_code,
            retry=True,
        )
    return DeliveryResult(
        success=False,
        detail=f"The webhook refused the message with HTTP {status_code}.",
        status_code=status_code,
    )


async def channel_audience(
    session: AsyncSession, channel: NotificationChannel
) -> tuple[Workspace, Account, WorkspaceMember] | None:
    """The channel's workspace and owner, only while both are still active."""

    row = (
        await session.execute(
            select(Workspace, Account, WorkspaceMember)
            .select_from(Workspace)
            .join(Account, Account.id == channel.account_id)
            .join(
                WorkspaceMember,
                (WorkspaceMember.workspace_id == Workspace.id)
                & (WorkspaceMember.account_id == Account.id),
            )
            .where(
                Workspace.id == channel.workspace_id,
                Account.is_active,
                WorkspaceMember.revoked_at.is_(None),
            )
        )
    ).one_or_none()
    return (row[0], row[1], row[2]) if row is not None else None


def retry_failure(result: DeliveryResult) -> httpx.HTTPError:
    """A safe, generic exception that carries a retryable outcome to the outbox."""

    if result.status_code is None:
        return httpx.ConnectError("The webhook could not be reached")
    request = httpx.Request("POST", "https://notification.invalid/")
    return httpx.HTTPStatusError(
        f"Webhook answered HTTP {result.status_code}",
        request=request,
        response=httpx.Response(result.status_code, request=request),
    )


async def handle_notification_send(
    session: AsyncSession,
    event: OutboxEvent,
    *,
    client: httpx.AsyncClient,
    settings: Settings,
    now: datetime | None = None,
) -> None:
    """Send one queued notification, or deliberately do nothing.

    A retryable outcome raises an httpx error so the outbox applies its bounded
    retry. A final refusal is recorded on the channel and completes the event.
    """

    current = now or datetime.now(UTC)
    channel = await session.scalar(
        select(NotificationChannel).where(
            NotificationChannel.id == event.aggregate_id,
            NotificationChannel.workspace_id == event.workspace_id,
        )
    )
    if channel is None or not channel.enabled:
        return
    audience = await channel_audience(session, channel)
    if audience is None:
        return
    workspace, account, _ = audience
    created_at = event.created_at
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=UTC)
    if current - created_at > NOTIFICATION_MAX_AGE:
        return
    payload = event.payload
    raw_items = payload.get("items")
    items = (
        [item for item in raw_items if isinstance(item, dict)]
        if isinstance(raw_items, list)
        else []
    )
    message = build_message(
        event=str(payload.get("kind") or ""),
        count=int(payload.get("count") or 0),
        items=items,
        web_origin=str(settings.web_origin),
    )
    if channel.kind == "email":
        result = await send_email_notification(
            message,
            settings=settings,
            recipient=account.email,
            event_id=event.id,
        )
    else:
        result = await send_notification(
            channel,
            message,
            client=client,
            settings=settings,
            workspace_name=workspace.name,
            now=current,
        )
    if result.success:
        channel.last_success_at = current
        channel.last_error = None
        return
    if result.retry:
        if channel.kind == "email":
            raise NotificationRetry(result.detail)
        raise retry_failure(result)
    channel.last_error = result.detail
    channel.last_error_at = current


__all__ = [
    "NOTIFICATION_EVENTS",
    "NOTIFICATION_FORMATS",
    "DeliveryResult",
    "NotificationMessage",
    "NotificationRetry",
    "build_message",
    "channel_audience",
    "channel_credentials",
    "email_text",
    "handle_notification_send",
    "retry_failure",
    "send_email_notification",
    "send_notification",
    "split_ntfy_endpoint",
    "test_message",
    "validate_channel_endpoint",
]

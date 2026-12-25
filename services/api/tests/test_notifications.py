from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, date, datetime

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from pandary.api.notification_channels import NotificationChannelPatch
from pandary.config import Settings
from pandary.db.models import NotificationChannel
from pandary.net.guarded import (
    BlockedOutgoingAddress,
    OutgoingPrivateAllowlist,
    outgoing_async_client,
)
from pandary.notifications.planner import (
    _latest_print_attempts,
    due_check_moment,
    initial_cursor,
)
from pandary.notifications.webhook import (
    build_message,
    send_notification,
    split_ntfy_endpoint,
    validate_channel_endpoint,
)
from pandary.secret_vault import encrypt_connection_credentials
from pandary.tools.url_policy import UnsafeUrlError, validate_outgoing_webhook_url


async def _loopback_server() -> tuple[asyncio.Server, int]:
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await reader.readuntil(b"\r\n\r\n")
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
            await writer.drain()
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    sockets = server.sockets or []
    return server, sockets[0].getsockname()[1]


def _settings() -> Settings:
    return Settings(environment="test", secret_key=SecretStr("notification-unit-secret"))


def _channel(
    *,
    format: str = "json",
    endpoint: str = "https://hooks.example.test/pandary",
    token: str | None = None,
    settings: Settings | None = None,
) -> NotificationChannel:
    channel = NotificationChannel(
        id=uuid.uuid7(),
        workspace_id=uuid.uuid7(),
        account_id=uuid.uuid7(),
        kind="webhook",
        format=format,
        display_name="My channel",
        endpoint=endpoint,
        events=["due", "review"],
        enabled=True,
        send_hour=8,
        time_zone="UTC",
        version=1,
        cursor={},
    )
    if token is not None:
        resolved = settings or _settings()
        ciphertext, key_id, envelope = encrypt_connection_credentials(
            {"token": token},
            settings=resolved,
            workspace_id=channel.workspace_id,
            record_id=channel.id,
            record_type="notification_channel",
        )
        channel.credential_ciphertext = ciphertext
        channel.credential_key_id = key_id
        channel.credential_envelope_version = envelope
        channel.credential_key_version = envelope
    return channel


def _capturing_client(requests: list[httpx.Request], *, status_code: int = 200):
    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(status_code, json={"ok": True})

    return httpx.AsyncClient(transport=httpx.MockTransport(handle))


def test_due_message_text_and_record_link() -> None:
    record_id = uuid.uuid7()
    message = build_message(
        event="due",
        count=1,
        items=[
            {
                "record_id": str(record_id),
                "name": "Boiler",
                "reason": "service",
                "date": "2027-01-04",
            }
        ],
        web_origin="https://pandary.example.com/",
    )
    assert message.title == "1 thing is due"
    assert message.text == "Boiler: service due on 4 January 2027"
    assert message.link == f"https://pandary.example.com/catalogue/{record_id}"


def test_due_message_lists_several_items_and_links_the_list() -> None:
    message = build_message(
        event="due",
        count=3,
        items=[
            {
                "record_id": str(uuid.uuid7()),
                "name": "Boiler",
                "reason": "service",
                "date": "2027-01-04",
            },
            {
                "record_id": str(uuid.uuid7()),
                "name": "Milk",
                "reason": "expiry",
                "date": "2020-01-04",
            },
        ],
        web_origin="https://pandary.example.com",
    )
    assert message.title == "3 things are due"
    assert message.text.splitlines() == [
        "Boiler: service due on 4 January 2027",
        "Milk: expired on 4 January 2020",
    ]
    assert message.link == "https://pandary.example.com/due"


def test_review_and_failure_titles() -> None:
    assert build_message(event="review", count=1, items=[], web_origin="https://p").title == (
        "1 record is waiting for review"
    )
    assert build_message(event="review", count=4, items=[], web_origin="https://p").title == (
        "4 records are waiting for review"
    )
    assert (
        build_message(event="processing_failed", count=2, items=[], web_origin="https://p").title
        == "2 processing runs failed"
    )
    assert build_message(event="print_failed", count=1, items=[], web_origin="https://p").title == (
        "1 print job failed"
    )


def test_failure_item_text_uses_reason_and_date() -> None:
    message = build_message(
        event="processing_failed",
        count=1,
        items=[
            {
                "record_id": str(uuid.uuid7()),
                "name": "Wrench",
                "reason": "document_stage_failed",
                "date": "2026-03-03",
            }
        ],
        web_origin="https://p",
    )
    assert message.text == "Wrench: document stage failed on 3 March 2026"


@pytest.mark.asyncio
async def test_json_format_posts_the_documented_body_with_a_bearer_token() -> None:
    requests: list[httpx.Request] = []
    settings = _settings()
    channel = _channel(token="json-secret", settings=settings)
    message = build_message(
        event="review", count=2, items=[], web_origin="https://pandary.example.com"
    )
    async with _capturing_client(requests) as client:
        result = await send_notification(
            channel,
            message,
            client=client,
            settings=settings,
            workspace_name="Home",
            now=datetime(2026, 12, 23, 8, 0, tzinfo=UTC),
        )
    assert result.success
    request = requests[0]
    assert str(request.url) == "https://hooks.example.test/pandary"
    assert request.headers["Authorization"] == "Bearer json-secret"
    body = json.loads(request.content)
    assert body == {
        "event": "review",
        "title": "2 records are waiting for review",
        "message": "2 records are waiting for review",
        "link": "https://pandary.example.com/review",
        "workspace": "Home",
        "count": 2,
        "items": [],
        "sent_at": "2026-12-23T08:00:00+00:00",
    }


@pytest.mark.asyncio
async def test_ntfy_format_moves_the_last_path_segment_into_the_body() -> None:
    requests: list[httpx.Request] = []
    settings = _settings()
    channel = _channel(
        format="ntfy",
        endpoint="https://ntfy.example.test/workshop/pandary",
        token="ntfy-secret",
        settings=settings,
    )
    async with _capturing_client(requests) as client:
        result = await send_notification(
            channel,
            build_message(event="due", count=1, items=[], web_origin="https://p"),
            client=client,
            settings=settings,
            workspace_name="Home",
        )
    assert result.success
    request = requests[0]
    assert str(request.url) == "https://ntfy.example.test/workshop"
    assert request.headers["Authorization"] == "Bearer ntfy-secret"
    assert json.loads(request.content)["topic"] == "pandary"


@pytest.mark.asyncio
async def test_gotify_format_posts_to_message_with_its_key_header() -> None:
    requests: list[httpx.Request] = []
    settings = _settings()
    channel = _channel(
        format="gotify",
        endpoint="https://gotify.example.test/",
        token="gotify-secret",
        settings=settings,
    )
    async with _capturing_client(requests) as client:
        result = await send_notification(
            channel,
            build_message(event="print_failed", count=1, items=[], web_origin="https://p"),
            client=client,
            settings=settings,
            workspace_name="Home",
        )
    assert result.success
    request = requests[0]
    assert str(request.url) == "https://gotify.example.test/message"
    assert request.headers["X-Gotify-Key"] == "gotify-secret"
    body = json.loads(request.content)
    assert body["priority"] == 5
    assert body["extras"]["client::notification"]["click"]["url"].startswith("https://p")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status_code", "retry"),
    [
        (200, False),
        (204, False),
        (408, True),
        (425, True),
        (429, True),
        (503, True),
        (401, False),
        (404, False),
    ],
)
async def test_delivery_outcome_classification(status_code: int, retry: bool) -> None:
    settings = _settings()
    requests: list[httpx.Request] = []
    async with _capturing_client(requests, status_code=status_code) as client:
        result = await send_notification(
            _channel(),
            build_message(event="review", count=1, items=[], web_origin="https://p"),
            client=client,
            settings=settings,
            workspace_name="Home",
        )
    assert result.success is (status_code in {200, 204})
    assert result.retry is retry


@pytest.mark.asyncio
async def test_connection_failure_is_retryable() -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    settings = _settings()
    async with httpx.AsyncClient(transport=httpx.MockTransport(fail)) as client:
        result = await send_notification(
            _channel(),
            build_message(event="review", count=1, items=[], web_origin="https://p"),
            client=client,
            settings=settings,
            workspace_name="Home",
        )
    assert result.retry and not result.success


def _allowlist(value: str = "ntfy.home.arpa,192.168.1.0/24") -> OutgoingPrivateAllowlist:
    return OutgoingPrivateAllowlist.parse(value)


@pytest.mark.parametrize(
    "address",
    [
        "https://example.test/hook",
        "https://ntfy.home.arpa/topic",
        "http://ntfy.home.arpa/topic",
        "http://192.168.1.5:8080/topic",
        "https://192.168.1.5/hook",
    ],
)
def test_webhook_addresses_allowed_by_the_operator_policy(address: str) -> None:
    assert validate_outgoing_webhook_url(address, allowlist=_allowlist()).url


@pytest.mark.parametrize(
    "address",
    [
        "http://example.test/hook",
        "http://192.168.2.5/topic",
        "https://127.0.0.1/hook",
        "https://localhost/hook",
        "https://printer.local/hook",
        "ftp://example.test/hook",
        "https://user:secret@example.test/hook",
        "https://0x7f/hook",
    ],
)
def test_webhook_addresses_refused(address: str) -> None:
    with pytest.raises(UnsafeUrlError):
        validate_outgoing_webhook_url(address, allowlist=_allowlist())


def test_allowlisted_loopback_is_usable() -> None:
    allowlist = _allowlist("127.0.0.0/8")
    assert validate_outgoing_webhook_url("http://127.0.0.1:9000/hook", allowlist=allowlist)


def test_ntfy_needs_a_topic_and_no_query_string() -> None:
    allowlist = _allowlist()
    assert split_ntfy_endpoint("https://ntfy.example.test/a/b") == (
        "https://ntfy.example.test/a",
        "b",
    )
    with pytest.raises(UnsafeUrlError):
        validate_channel_endpoint(
            "https://ntfy.example.test", notification_format="ntfy", allowlist=allowlist
        )
    with pytest.raises(UnsafeUrlError):
        validate_channel_endpoint(
            "https://ntfy.example.test/topic?x=1",
            notification_format="ntfy",
            allowlist=allowlist,
        )
    assert validate_channel_endpoint(
        "https://hooks.example.test/path?x=1", notification_format="json", allowlist=allowlist
    ) == ("https://hooks.example.test/path?x=1")


def test_send_hour_follows_the_wall_clock_across_a_daylight_saving_change() -> None:
    winter = datetime(2026, 1, 15, 7, 30, tzinfo=UTC)
    summer = datetime(2026, 7, 15, 6, 30, tzinfo=UTC)
    late_summer = datetime(2026, 7, 15, 5, 30, tzinfo=UTC)
    assert due_check_moment(
        winter, time_zone="Europe/Warsaw", send_hour=8, last_check_date=None
    ) == (date(2026, 1, 15), True)
    assert due_check_moment(
        summer, time_zone="Europe/Warsaw", send_hour=8, last_check_date=None
    ) == (date(2026, 7, 15), True)
    assert due_check_moment(
        late_summer, time_zone="Europe/Warsaw", send_hour=8, last_check_date=None
    ) == (date(2026, 7, 15), False)
    assert due_check_moment(
        summer, time_zone="Europe/Warsaw", send_hour=8, last_check_date="2026-07-15"
    ) == (date(2026, 7, 15), False)


def test_initial_cursor_starts_from_now_and_announces_no_old_items() -> None:
    now = datetime(2026, 12, 23, 9, 0, tzinfo=UTC)
    cursor = initial_cursor(review_count=7, now=now)
    assert cursor["review"] == {"count": 7, "last_message_at": None}
    assert cursor["failed_runs"] == {
        "position_at": "2026-12-23T09:00:00+00:00",
        "position_id": str(uuid.UUID(int=0)),
    }
    assert cursor["due"] == {"last_check_date": None, "announced": []}


@pytest.mark.asyncio
async def test_only_a_notification_client_may_reach_an_allowlisted_private_host() -> None:
    settings = Settings(
        environment="test",
        secret_key=SecretStr("notification-unit-secret"),
        outgoing_private_hosts="127.0.0.0/8",
    )
    server, port = await _loopback_server()
    try:
        async with outgoing_async_client() as shared:
            with pytest.raises(BlockedOutgoingAddress):
                await shared.get(f"http://127.0.0.1:{port}/")
        async with outgoing_async_client(
            allowlist=settings.outgoing_private_allowlist
        ) as notification:
            response = await notification.get(f"http://127.0.0.1:{port}/")
            assert response.status_code == 200
    finally:
        server.close()
        await server.wait_closed()


def test_latest_print_attempts_are_restricted_to_one_workspace() -> None:
    workspace_id = uuid.uuid7()
    compiled = str(
        _latest_print_attempts(workspace_id)
        .select()
        .compile(compile_kwargs={"literal_binds": True})
    )
    assert "print_attempts.workspace_id" in compiled


@pytest.mark.asyncio
async def test_a_delivery_at_info_logging_leaves_the_address_out(caplog) -> None:
    import logging

    from pandary.main import create_app

    httpx_logger = logging.getLogger("httpx")
    httpcore_logger = logging.getLogger("httpcore")
    previous = (httpx_logger.level, httpcore_logger.level)
    httpx_logger.setLevel(logging.NOTSET)
    httpcore_logger.setLevel(logging.NOTSET)
    try:
        create_app(
            Settings(
                environment="development",
                secret_key=SecretStr("notification-unit-secret"),
            )
        )
        assert httpx_logger.level == logging.WARNING
        assert httpcore_logger.level == logging.WARNING
        requests: list[httpx.Request] = []
        channel = _channel(endpoint="https://hooks.example.test/private-path?token=hidden-value")
        with caplog.at_level(logging.INFO):
            async with _capturing_client(requests) as client:
                result = await send_notification(
                    channel,
                    build_message(event="review", count=1, items=[], web_origin="https://p"),
                    client=client,
                    settings=_settings(),
                    workspace_name="Home",
                )
        assert result.success
        logged = "\n".join(record.getMessage() for record in caplog.records)
        assert "private-path" not in logged
        assert "hidden-value" not in logged
    finally:
        httpx_logger.setLevel(previous[0])
        httpcore_logger.setLevel(previous[1])


@pytest.mark.parametrize(
    "address",
    ["http://[::ffff:93.184.216.34]/hook", "http://[2002:5db8:d822::]/hook"],
)
def test_plain_http_to_an_embedded_public_address_needs_an_explicit_entry(
    address: str,
) -> None:
    empty = OutgoingPrivateAllowlist.parse("")
    with pytest.raises(UnsafeUrlError):
        validate_outgoing_webhook_url(address, allowlist=empty)
    with pytest.raises(UnsafeUrlError):
        validate_outgoing_webhook_url(
            address, allowlist=OutgoingPrivateAllowlist.parse("10.0.0.0/8")
        )
    listed = OutgoingPrivateAllowlist.parse("93.184.216.0/24")
    assert validate_outgoing_webhook_url(address, allowlist=listed)
    https_address = address.replace("http://", "https://")
    assert validate_outgoing_webhook_url(https_address, allowlist=empty)


@pytest.mark.asyncio
async def test_a_slow_answer_times_out_as_retryable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pandary.notifications.webhook.NOTIFICATION_TIMEOUT_SECONDS", 0.05)

    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.5)
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(slow)) as client:
        result = await send_notification(
            _channel(),
            build_message(event="review", count=1, items=[], web_origin="https://p"),
            client=client,
            settings=_settings(),
            workspace_name="Home",
        )
    assert result.retry and not result.success


def test_a_token_must_fit_in_a_header() -> None:
    pasted = NotificationChannelPatch.model_validate({"expected_version": 1, "token": " tk_1\n"})
    assert pasted.token == "tk_1"
    for token in ("  ", "zażółć", "two words", "line\nbreak"):
        with pytest.raises(ValidationError):
            NotificationChannelPatch.model_validate({"expected_version": 1, "token": token})

"""Outgoing address checks and per-caller private-network routing."""

import asyncio
import http.server
import ipaddress
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import httpcore
import httpx
import pytest

from pandary.ai.embeddings import EmbeddingInput, invoke_embedding
from pandary.ai.invoke import InvocationRequest, invoke_model
from pandary.ai.provider_probe import ProviderProbeConfig, probe_connection
from pandary.books.google_books import GoogleBooksCatalogue
from pandary.books.models import BookLookupRequest
from pandary.config import Settings
from pandary.net.guarded import (
    BlockedOutgoingAddress,
    CheckedNetworkBackend,
    OutgoingPrivateAllowlist,
    outgoing_async_client,
    private_network_access,
    private_network_allowed,
)
from pandary.processing.transcription import TranscriptionFailure, transcribe_remote
from pandary.tools.external import ToolConnectionConfig, jina_read
from pandary.tools.external import test_tool_connection as probe_tool_connection

_PUBLIC = "93.184.216.34"
_PUBLIC_OTHER = "1.1.1.1"
_BLOCKED_ADDRESSES = [
    "127.0.0.1",
    "10.1.2.3",
    "172.16.0.1",
    "192.168.1.1",
    "169.254.169.254",
    "100.64.0.1",
    "224.0.0.1",
    "0.0.0.0",
    "255.255.255.255",
    "192.0.2.1",
    "168.63.129.16",
    "::",
    "::1",
    "2001:db8::1",
    "fc00::1",
    "fe80::1",
    "fec0::2",
    "ff02::1",
    "::ffff:127.0.0.1",
    "::ffff:169.254.169.254",
    "2002:7f00:1::",
    "64:ff9b::a00:1",
    "2001:0:4136:e378:8000:63bf:f5ff:fffe",
]


class _RecordingBackend(httpcore.AsyncMockBackend):
    def __init__(self, *, failures: int = 0) -> None:
        super().__init__([b""])
        self.hosts: list[str] = []
        self.timeouts: list[float | None] = []
        self.failures = failures

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109
        local_address: str | None = None,
        socket_options: object = None,
    ) -> httpcore.AsyncNetworkStream:
        self.hosts.append(host)
        self.timeouts.append(timeout)
        if self.failures:
            self.failures -= 1
            raise httpcore.ConnectError("connection failed")
        return await super().connect_tcp(host, port, timeout, local_address, socket_options)


def _resolver(*addresses: str):
    calls: list[tuple[str, int]] = []

    async def resolve(host: str, port: int) -> list[str]:
        calls.append((host, port))
        return list(addresses)

    return resolve, calls


@pytest.mark.asyncio
async def test_public_address_is_connected_to_the_checked_answer_once() -> None:
    resolver, calls = _resolver(_PUBLIC)
    backend = _RecordingBackend()
    checked = CheckedNetworkBackend(resolver=resolver, backend=backend)

    await checked.connect_tcp("example.test", 443)

    assert calls == [("example.test", 443)]
    assert backend.hosts == [_PUBLIC]


@pytest.mark.asyncio
@pytest.mark.parametrize("address", _BLOCKED_ADDRESSES)
async def test_each_non_public_address_kind_is_refused(address: str) -> None:
    resolver, _ = _resolver(address)
    backend = _RecordingBackend()
    checked = CheckedNetworkBackend(resolver=resolver, backend=backend)

    with pytest.raises(BlockedOutgoingAddress) as raised:
        await checked.connect_tcp("example.test", 443)

    assert raised.value.args[0] == (
        "Pandary blocked this connection because the host resolves to a non-public address."
    )
    assert address not in str(raised.value)
    assert backend.hosts == []


@pytest.mark.asyncio
async def test_mixed_answer_with_one_private_address_is_refused() -> None:
    resolver, _ = _resolver(_PUBLIC, "127.0.0.1")
    backend = _RecordingBackend()
    checked = CheckedNetworkBackend(resolver=resolver, backend=backend)

    with pytest.raises(BlockedOutgoingAddress):
        await checked.connect_tcp("example.test", 443)

    assert backend.hosts == []


@pytest.mark.asyncio
async def test_other_checked_addresses_are_tried_when_one_fails() -> None:
    resolver, _ = _resolver(_PUBLIC, _PUBLIC_OTHER)
    backend = _RecordingBackend(failures=1)
    checked = CheckedNetworkBackend(resolver=resolver, backend=backend)

    await checked.connect_tcp("example.test", 443)

    assert backend.hosts == [_PUBLIC, _PUBLIC_OTHER]
    # The first attempt may not use up the time of the second.
    assert backend.timeouts == [2.0, None]


@pytest.mark.asyncio
async def test_ipv6_and_ipv4_take_turns() -> None:
    resolver, _ = _resolver("2606:4700::1", "2606:4700::2", "2606:4700::3", _PUBLIC, _PUBLIC_OTHER)
    backend = _RecordingBackend(failures=1)
    checked = CheckedNetworkBackend(resolver=resolver, backend=backend)

    await checked.connect_tcp("example.test", 443)

    assert backend.hosts == ["2606:4700::1", _PUBLIC]


@pytest.mark.asyncio
async def test_a_host_name_that_cannot_be_encoded_is_a_connection_error() -> None:
    with pytest.raises(httpcore.ConnectError):
        await CheckedNetworkBackend().connect_tcp("a..b", 443)


@pytest.mark.asyncio
async def test_connect_timeout_covers_name_resolution() -> None:
    async def slow_resolve(host: str, port: int) -> list[str]:
        await asyncio.sleep(0.2)
        return [_PUBLIC]

    checked = CheckedNetworkBackend(resolver=slow_resolve, backend=_RecordingBackend())

    with pytest.raises(httpcore.ConnectTimeout):
        await checked.connect_tcp("example.test", 443, timeout=0.01)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("allowlist", "host", "address"),
    [
        ("internal.example", "internal.example", "10.9.8.7"),
        ("10.9.8.7", "other.example", "10.9.8.7"),
        ("10.0.0.0/8", "other.example", "10.9.8.7"),
        ("127.0.0.0/8", "other.example", "::ffff:127.0.0.1"),
    ],
)
async def test_allowlist_permits_by_name_address_or_network(
    allowlist: str, host: str, address: str
) -> None:
    resolver, _ = _resolver(address)
    backend = _RecordingBackend()
    checked = CheckedNetworkBackend(
        resolver=resolver,
        backend=backend,
        allowlist=OutgoingPrivateAllowlist.parse(allowlist),
    )

    await checked.connect_tcp(host, 443)

    assert backend.hosts == [address]


@pytest.mark.asyncio
async def test_allowlist_does_not_permit_another_private_address() -> None:
    resolver, _ = _resolver("10.1.2.3")
    checked = CheckedNetworkBackend(
        resolver=resolver,
        backend=_RecordingBackend(),
        allowlist=OutgoingPrivateAllowlist.parse("10.9.8.7, internal.example"),
    )

    with pytest.raises(BlockedOutgoingAddress):
        await checked.connect_tcp("other.example", 443)


@contextmanager
def _local_http_server() -> Iterator[tuple[int, type[http.server.BaseHTTPRequestHandler]]]:
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        connection_count = 0

        def setup(self) -> None:
            super().setup()
            type(self).connection_count += 1

        def do_GET(self) -> None:
            body = b"ok"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1], Handler
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.asyncio
async def test_local_server_is_refused_unless_the_call_allows_private_networks() -> None:
    with _local_http_server() as (port, _):
        async with outgoing_async_client() as client:
            with pytest.raises(BlockedOutgoingAddress):
                await client.get(f"http://localhost:{port}/")
            with private_network_access(True):
                response = await client.get(f"http://127.0.0.1:{port}/")
            assert response.status_code == 200
            with pytest.raises(BlockedOutgoingAddress):
                await client.get(f"http://127.0.0.1:{port}/")
            with pytest.raises(BlockedOutgoingAddress):
                await client.get(f"http://localhost:{port}/")


@pytest.mark.asyncio
async def test_two_host_names_for_one_address_do_not_share_a_connection() -> None:
    with _local_http_server() as (port, handler):
        async with outgoing_async_client() as client:
            with private_network_access(True):
                await client.get(f"http://localhost:{port}/")
                await client.get(f"http://127.0.0.1:{port}/")

    assert handler.connection_count == 2


def _recording_client(seen: list[bool], response: httpx.Response) -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(private_network_allowed())
        return response

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _provider_config(*, allow_private: bool) -> ProviderProbeConfig:
    return ProviderProbeConfig(
        provider_type="openai_compatible",
        base_url="https://models.example.test/v1",
        project=None,
        location=None,
        auth_strategy="api_key",
        credentials={"api_key": "secret"},
        transport_settings=(
            {"allow_private_network": True} if allow_private else {"allow_private_network": False}
        ),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(("allow_private", "expected"), [(False, False), (True, True)])
async def test_provider_probe_routes_by_connection_setting(
    allow_private: bool, expected: bool
) -> None:
    seen: list[bool] = []
    async with _recording_client(seen, httpx.Response(200, json={"data": []})) as client:
        result = await probe_connection(client, _provider_config(allow_private=allow_private))

    assert result.success is True
    assert seen == [expected]


@pytest.mark.asyncio
async def test_provider_probe_says_what_to_do_about_a_private_address() -> None:
    with _local_http_server() as (port, _):
        config = replace(
            _provider_config(allow_private=False), base_url=f"http://localhost:{port}/v1"
        )
        async with outgoing_async_client() as client:
            result = await probe_connection(client, config)

    assert result.success is False
    assert "Allow private networks" in result.detail
    assert "127.0.0.1" not in result.detail


@pytest.mark.asyncio
@pytest.mark.parametrize(("allow_private", "expected"), [(False, False), (True, True)])
async def test_model_invocation_routes_by_connection_setting(
    allow_private: bool, expected: bool
) -> None:
    seen: list[bool] = []
    response = httpx.Response(
        200,
        json={"choices": [{"message": {"content": '{"ok": true}'}}], "usage": {}},
    )
    async with _recording_client(seen, response) as client:
        await invoke_model(
            client,
            _provider_config(allow_private=allow_private),
            provider_model_id="model",
            api_dialect="openai_chat",
            request=InvocationRequest(instruction="Reply", evidence_text="Evidence"),
        )

    assert seen == [expected]


@pytest.mark.asyncio
@pytest.mark.parametrize(("allow_private", "expected"), [(False, False), (True, True)])
async def test_embedding_routes_by_connection_setting(allow_private: bool, expected: bool) -> None:
    seen: list[bool] = []
    response = httpx.Response(200, json={"data": [{"embedding": [1.0]}]})
    async with _recording_client(seen, response) as client:
        await invoke_embedding(
            client,
            _provider_config(allow_private=allow_private),
            provider_model_id="model",
            api_dialect="openai_embeddings",
            default_parameters={},
            embedding_input=EmbeddingInput(text="Pandary"),
        )

    assert seen == [expected]


@pytest.mark.asyncio
@pytest.mark.parametrize(("allow_private", "expected"), [(False, False), (True, True)])
async def test_transcription_routes_by_connection_setting(
    allow_private: bool, expected: bool, tmp_path: Path
) -> None:
    audio = tmp_path / "spoken.wav"
    audio.write_bytes(b"RIFF audio")
    seen: list[bool] = []
    async with _recording_client(seen, httpx.Response(200, json={"text": "Words"})) as client:
        await transcribe_remote(
            client=client,
            audio_path=audio,
            mime_type="audio/wav",
            base_url="https://asr.example.test/v1",
            model_id="voice",
            bearer_token=None,
            allow_private_network=allow_private,
        )

    assert seen == [expected]


@pytest.mark.asyncio
async def test_transcription_to_a_private_address_fails_for_certain(tmp_path: Path) -> None:
    audio = tmp_path / "note.wav"
    audio.write_bytes(b"audio")
    with _local_http_server() as (port, _):
        async with outgoing_async_client() as client:
            with pytest.raises(TranscriptionFailure) as failure:
                await transcribe_remote(
                    client=client,
                    audio_path=audio,
                    mime_type="audio/wav",
                    base_url=f"http://localhost:{port}/v1",
                    model_id="whisper",
                    bearer_token=None,
                )

    assert failure.value.code == "provider_private_address"


@pytest.mark.asyncio
async def test_tool_connection_test_stays_guarded() -> None:
    seen: list[bool] = []
    config = ToolConnectionConfig("google_books", None, {"api_key": "key"}, {})
    async with _recording_client(seen, httpx.Response(200, json={})) as client:
        result = await probe_tool_connection(client, config)

    assert result.success is True
    assert seen == [False]


@pytest.mark.asyncio
async def test_web_read_stays_guarded() -> None:
    seen: list[bool] = []
    config = ToolConnectionConfig("jina_search_reader", None, {"api_key": "key"}, {})
    async with _recording_client(
        seen, httpx.Response(200, json={"data": {"content": "Source"}})
    ) as client:
        await jina_read(
            client,
            config,
            url="https://books.example.test/work",
            max_characters=100,
        )

    assert seen == [False]


@pytest.mark.asyncio
async def test_book_lookup_stays_guarded() -> None:
    seen: list[bool] = []
    async with _recording_client(seen, httpx.Response(200, json={"items": []})) as client:
        await GoogleBooksCatalogue(client, api_key="key").lookup(
            BookLookupRequest(title="Pandary", limit=1)
        )

    assert seen == [False]


def test_outgoing_private_hosts_setting_is_parsed() -> None:
    settings = Settings(
        environment="test",
        outgoing_private_hosts="Example.LOCAL., 10.0.0.0/8, 192.0.2.7",
    )
    allowlist = settings.outgoing_private_allowlist

    assert allowlist.permits_host("example.local")
    assert allowlist.permits_address(ipaddress.ip_address("10.2.3.4"))
    assert allowlist.permits_address(ipaddress.ip_address("192.0.2.7"))


@pytest.mark.parametrize("value", ["not a host", "999.1.1.1", "10.0.0.0/33"])
def test_outgoing_private_hosts_setting_rejects_invalid_entries(value: str) -> None:
    with pytest.raises(ValueError, match="PANDARY_OUTGOING_PRIVATE_HOSTS"):
        Settings(environment="test", outgoing_private_hosts=value)

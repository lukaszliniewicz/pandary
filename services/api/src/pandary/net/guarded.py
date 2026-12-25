"""Outgoing HTTP transports that check the address actually connected to."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import itertools
import socket
import ssl
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, cast

import httpcore
import httpx

from pandary.tools.url_policy import embedded_ipv4_addresses, is_public_address

type IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
type IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network
type AddressResolver = Callable[[str, int], Awaitable[Sequence[str]]]

_NEXT_ADDRESS_SECONDS = 2.0
_ALLOW_PRIVATE_NETWORK: ContextVar[bool] = ContextVar(
    "pandary_allow_private_network", default=False
)


class BlockedOutgoingAddress(httpx.ConnectError):
    """The host resolved to an address that outgoing traffic may not reach."""

    code = "provider_private_address"
    detail = (
        "The provider's address leads to a private network. "
        "Allow private networks for this connection if that is intended."
    )


def private_network_allowed() -> bool:
    """Whether the current call was explicitly allowed to reach private addresses."""

    return _ALLOW_PRIVATE_NETWORK.get()


@contextlib.contextmanager
def private_network_access(
    source: Mapping[str, object] | bool | None,
) -> Iterator[None]:
    """Scope an outgoing call to a connection that may use a private network.

    A mapping is read through its ``allow_private_network`` setting. Anything
    else, including a missing mapping, keeps the call guarded.
    """

    if isinstance(source, bool):
        allowed = source
    else:
        allowed = source is not None and source.get("allow_private_network") is True
    token = _ALLOW_PRIVATE_NETWORK.set(allowed)
    try:
        yield
    finally:
        _ALLOW_PRIVATE_NETWORK.reset(token)


def _normalized_host(host: str) -> str:
    value = host.strip().rstrip(".").casefold()
    if not value:
        return ""
    try:
        ascii_value = value.encode("idna").decode("ascii")
    except UnicodeError:
        return ""
    if len(ascii_value) > 253:
        return ""
    if any(
        not label
        or len(label) > 63
        or not label.replace("-", "").isalnum()
        or label.startswith("-")
        or label.endswith("-")
        for label in ascii_value.split(".")
    ):
        return ""
    return ascii_value


def _alternate_families(addresses: Sequence[IPAddress]) -> list[IPAddress]:
    """Take turns between IPv6 and IPv4, so that one broken family costs one attempt."""

    first = [item for item in addresses if item.version == addresses[0].version]
    other = [item for item in addresses if item.version != addresses[0].version]
    pairs = itertools.zip_longest(first, other)
    return [item for pair in pairs for item in pair if item is not None]


@dataclass(frozen=True, slots=True)
class OutgoingPrivateAllowlist:
    """Operator-approved private host names, addresses and networks."""

    hosts: frozenset[str] = frozenset()
    networks: tuple[IPNetwork, ...] = ()

    @classmethod
    def parse(cls, value: str) -> OutgoingPrivateAllowlist:
        hosts: set[str] = set()
        networks: list[IPNetwork] = []
        for raw_entry in value.split(","):
            entry = raw_entry.strip()
            if not entry:
                continue
            try:
                networks.append(ipaddress.ip_network(entry, strict=False))
                continue
            except ValueError:
                pass
            if ":" in entry or entry.replace(".", "").isdigit():
                raise ValueError(f"Invalid private host allowlist entry: {entry!r}") from None
            host = _normalized_host(entry)
            if not host or any(character in host for character in "/:@"):
                raise ValueError(f"Invalid private host allowlist entry: {entry!r}")
            hosts.add(host)
        return cls(hosts=frozenset(hosts), networks=tuple(networks))

    def permits_host(self, host: str) -> bool:
        return _normalized_host(host) in self.hosts

    def permits_address(self, address: IPAddress) -> bool:
        if any(address in network for network in self.networks):
            return True
        embedded = embedded_ipv4_addresses(address)
        if not embedded:
            return False
        return all(
            is_public_address(item) or any(item in network for network in self.networks)
            for item in embedded
        )

    def permits_explicit_address(self, address: IPAddress) -> bool:
        """Whether a network entry names this address or an IPv4 address it embeds."""

        return any(
            candidate in network
            for network in self.networks
            for candidate in (address, *embedded_ipv4_addresses(address))
        )


class CheckedNetworkBackend(httpcore.AsyncNetworkBackend):
    """Resolve once, check every answer, then connect only to those answers."""

    def __init__(
        self,
        *,
        allow_private: bool = False,
        allowlist: OutgoingPrivateAllowlist | None = None,
        resolver: AddressResolver | None = None,
        backend: httpcore.AsyncNetworkBackend | None = None,
    ) -> None:
        self._allow_private = allow_private
        self._allowlist = allowlist or OutgoingPrivateAllowlist()
        self._resolver = resolver
        self._backend: httpcore.AsyncNetworkBackend = backend or cast(
            httpcore.AsyncNetworkBackend, httpcore.AnyIOBackend()
        )

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109
        local_address: str | None = None,
        socket_options: Iterable[tuple[Any, ...]] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        try:
            async with asyncio.timeout(timeout):
                addresses = await self._resolve(host, port)
                checked = self._checked_addresses(host, addresses)
                return await self._connect(
                    checked,
                    port,
                    local_address=local_address,
                    socket_options=socket_options,
                )
        except TimeoutError as error:
            raise httpcore.ConnectTimeout("Timed out connecting to the host") from error
        except (OSError, UnicodeError) as error:
            # A host name that cannot be encoded is a UnicodeError.
            raise httpcore.ConnectError("Could not connect to the host") from error

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,  # noqa: ASYNC109
        socket_options: Iterable[tuple[Any, ...]] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        return await self._backend.connect_unix_socket(
            path,
            timeout=timeout,
            socket_options=socket_options,
        )

    async def sleep(self, seconds: float) -> None:
        await self._backend.sleep(seconds)

    async def _resolve(self, host: str, port: int) -> Sequence[str]:
        if self._resolver is not None:
            return await self._resolver(host, port)
        loop = asyncio.get_running_loop()
        answers = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        return [str(answer[4][0]) for answer in answers]

    def _checked_addresses(self, host: str, values: Sequence[str]) -> list[IPAddress]:
        addresses: list[IPAddress] = []
        seen: set[IPAddress] = set()
        for value in values:
            try:
                address = ipaddress.ip_address(value)
            except ValueError as error:
                raise httpcore.ConnectError("The host resolved to an invalid address") from error
            if address in seen:
                continue
            seen.add(address)
            if not self._permitted(host, address):
                raise BlockedOutgoingAddress(
                    "Pandary blocked this connection because the host resolves to a "
                    "non-public address."
                )
            addresses.append(address)
        if not addresses:
            raise httpcore.ConnectError("The host did not resolve to any address")
        return _alternate_families(addresses)

    def _permitted(self, host: str, address: IPAddress) -> bool:
        if self._allow_private or is_public_address(address):
            return True
        if self._allowlist.permits_host(host):
            return True
        return self._allowlist.permits_address(address)

    async def _connect(
        self,
        addresses: Sequence[IPAddress],
        port: int,
        *,
        local_address: str | None,
        socket_options: Iterable[tuple[Any, ...]] | None,
    ) -> httpcore.AsyncNetworkStream:
        last_error: httpcore.ConnectError | httpcore.ConnectTimeout | None = None
        for position, address in enumerate(addresses, start=1):
            try:
                return await self._backend.connect_tcp(
                    str(address),
                    port,
                    # A dead address, usually IPv6, must leave time for the next one.
                    timeout=None if position == len(addresses) else _NEXT_ADDRESS_SECONDS,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as error:
                last_error = error
        raise last_error or httpcore.ConnectError("All connection attempts failed")


class GuardedAsyncHTTPTransport(httpx.AsyncHTTPTransport):
    """An HTTP transport whose pool uses the checked network backend."""

    def __init__(
        self,
        *,
        allow_private: bool = False,
        allowlist: OutgoingPrivateAllowlist | None = None,
        resolver: AddressResolver | None = None,
        network_backend: httpcore.AsyncNetworkBackend | None = None,
        verify: ssl.SSLContext | str | bool = True,
        trust_env: bool = True,
        http1: bool = True,
        http2: bool = False,
        limits: httpx.Limits | None = None,
        retries: int = 0,
    ) -> None:
        resolved_limits = limits or httpx.Limits(
            max_connections=100,
            max_keepalive_connections=20,
            keepalive_expiry=5.0,
        )
        backend = network_backend or CheckedNetworkBackend(
            allow_private=allow_private,
            allowlist=allowlist,
            resolver=resolver,
        )
        self._pool = httpcore.AsyncConnectionPool(
            ssl_context=httpx.create_ssl_context(verify=verify, trust_env=trust_env),
            max_connections=resolved_limits.max_connections,
            max_keepalive_connections=resolved_limits.max_keepalive_connections,
            keepalive_expiry=resolved_limits.keepalive_expiry,
            http1=http1,
            http2=http2,
            retries=retries,
            network_backend=backend,
        )


class OutgoingAsyncHTTPTransport(httpx.AsyncBaseTransport):
    """Route each request to a guarded or explicitly private connection pool."""

    def __init__(
        self,
        *,
        allowlist: OutgoingPrivateAllowlist | None = None,
        resolver: AddressResolver | None = None,
        network_backend: httpcore.AsyncNetworkBackend | None = None,
        **transport_options: Any,
    ) -> None:
        self._guarded = GuardedAsyncHTTPTransport(
            allow_private=False,
            allowlist=allowlist,
            resolver=resolver,
            network_backend=network_backend,
            **transport_options,
        )
        self._private = GuardedAsyncHTTPTransport(
            allow_private=True,
            allowlist=allowlist,
            resolver=resolver,
            network_backend=network_backend,
            **transport_options,
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        transport = self._private if private_network_allowed() else self._guarded
        return await transport.handle_async_request(request)

    async def aclose(self) -> None:
        await self._guarded.aclose()
        await self._private.aclose()


def outgoing_async_client(
    *,
    allowlist: OutgoingPrivateAllowlist | None = None,
    verify: ssl.SSLContext | str | bool = True,
    trust_env: bool = True,
    http1: bool = True,
    http2: bool = False,
    limits: httpx.Limits | None = None,
    **client_options: Any,
) -> httpx.AsyncClient:
    """Build an httpx client whose connections are checked unless explicitly exempt."""

    return httpx.AsyncClient(
        transport=OutgoingAsyncHTTPTransport(
            allowlist=allowlist,
            verify=verify,
            trust_env=trust_env,
            http1=http1,
            http2=http2,
            limits=limits,
        ),
        **client_options,
    )

"""Secure, credential-free LAN discovery for Pandary.

The module deliberately advertises only connection metadata. Authentication and
authorization remain HTTP concerns after a client has found the API endpoint.
"""

import asyncio
import ipaddress
import logging
import os
import signal
import socket
import uuid
from collections.abc import Callable
from contextlib import closing, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal
from urllib.parse import urlsplit

from zeroconf import IPVersion, ServiceInfo
from zeroconf.asyncio import AsyncZeroconf

from pandary import __version__
from pandary.config import Settings

SERVICE_TYPE: Final = "_pandary._tcp.local."
DISCOVERY_PROTOCOL: Final = 2
API_PATH: Final = "/api/v1"
INSTANCE_ID_FILENAME: Final = ".pandary-instance-id"
_DEFAULT_ROUTE_PROBE: Final = ("192.0.2.1", 9)

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
ZeroconfFactory = Callable[..., AsyncZeroconf]

logger = logging.getLogger(__name__)


class DiscoveryError(RuntimeError):
    """Base error for discovery startup and identity failures."""


class InstanceIdentityError(DiscoveryError):
    """The persistent, public instance identity cannot be loaded safely."""


class DiscoveryConfigurationError(DiscoveryError):
    """The configured discovery endpoint cannot be advertised safely."""


def _validate_discovery_origin(raw_value: str | None, expected_port: int) -> str:
    """Return the canonical TLS origin advertised by discovery protocol v2.

    mDNS addresses are deliberately *routing hints*, not certificate names.  A
    client connects to one of those addresses while retaining this hostname for
    TLS SNI and hostname verification.  This avoids the very tempting but
    unsafe ``https://192.168…`` shortcut when a certificate names a DNS host.
    """

    raw = raw_value or ""
    if raw != raw.strip():
        raise DiscoveryConfigurationError(
            "PANDARY_DISCOVERY_ORIGIN must not contain leading or trailing whitespace"
        )
    value = raw
    if not value:
        raise DiscoveryConfigurationError("Discovery protocol v2 requires PANDARY_DISCOVERY_ORIGIN")
    if any(
        character.isspace() or ord(character) < 0x20 or ord(character) == 0x7F
        for character in value
    ):
        raise DiscoveryConfigurationError("PANDARY_DISCOVERY_ORIGIN contains a control character")
    if any(ord(character) > 0x7F for character in value) or "%" in value or "\\" in value:
        raise DiscoveryConfigurationError(
            "PANDARY_DISCOVERY_ORIGIN must use an ASCII DNS hostname without percent encoding"
        )
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise DiscoveryConfigurationError(
            "PANDARY_DISCOVERY_ORIGIN must be a canonical HTTPS origin without a path"
        )
    # ``urlsplit`` keeps case and a trailing slash.  Service TXT records must
    # be byte-for-byte stable so clients can compare this value safely.
    try:
        port_value = parsed.port
    except ValueError as error:
        raise DiscoveryConfigurationError("PANDARY_DISCOVERY_ORIGIN has an invalid port") from error
    advertised_port = 443 if port_value is None else port_value
    if advertised_port != expected_port:
        raise DiscoveryConfigurationError(
            f"PANDARY_DISCOVERY_ORIGIN port must match PANDARY_DISCOVERY_PORT ({expected_port})"
        )
    host = parsed.hostname.lower()
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if (
            not host
            or len(host) > 253
            or any(
                not label
                or len(label) > 63
                or not label.replace("-", "").isalnum()
                or label.startswith("-")
                or label.endswith("-")
                for label in host.split(".")
            )
        ):
            raise DiscoveryConfigurationError(
                "PANDARY_DISCOVERY_ORIGIN must contain a canonical ASCII DNS name or IP literal"
            ) from None
    if ":" in host:
        host = f"[{host}]"
    port = f":{port_value}" if port_value is not None and port_value != 443 else ""
    return f"https://{host}{port}"


def _parse_instance_id(raw_value: str, path: Path) -> uuid.UUID:
    normalized = raw_value.strip().lower()
    try:
        instance_id = uuid.UUID(normalized)
    except ValueError as error:
        raise InstanceIdentityError(
            f"Pandary instance identity at {path} is corrupt; restore or remove it explicitly"
        ) from error
    if normalized != str(instance_id):
        raise InstanceIdentityError(
            f"Pandary instance identity at {path} is not in canonical UUID form"
        )
    return instance_id


def _read_instance_id(path: Path) -> uuid.UUID:
    try:
        raw_value = path.read_text(encoding="ascii")
    except FileNotFoundError:
        raise
    except UnicodeError as error:
        raise InstanceIdentityError(
            f"Pandary instance identity at {path} is corrupt; restore or remove it explicitly"
        ) from error
    except OSError as error:
        raise InstanceIdentityError(f"Cannot read Pandary instance identity at {path}") from error
    return _parse_instance_id(raw_value, path)


def _sync_directory(path: Path) -> None:
    """Durably publish a new directory entry where the platform permits it."""

    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    except OSError:
        return
    try:
        with suppress(OSError):
            os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _create_instance_id(path: Path) -> uuid.UUID:
    """Publish a complete identity file without exposing a partial write.

    A hard link is used as the atomic create-if-absent operation. Competing API
    processes can prepare different temporary files, but exactly one inode wins
    the stable path and every process then reads that winner.
    """

    candidate = uuid.uuid4()
    temporary_path = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        descriptor = os.open(temporary_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except OSError as error:
        raise InstanceIdentityError(
            f"Cannot create Pandary instance identity under {path.parent}"
        ) from error
    try:
        with os.fdopen(descriptor, "w", encoding="ascii", newline="\n") as stream:
            stream.write(f"{candidate}\n")
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary_path, path)
        except FileExistsError:
            return _read_instance_id(path)
        except OSError as error:
            raise InstanceIdentityError(
                f"Cannot atomically persist Pandary instance identity at {path}"
            ) from error
        _sync_directory(path.parent)
        return candidate
    except OSError as error:
        raise InstanceIdentityError(f"Cannot write Pandary instance identity at {path}") from error
    finally:
        with suppress(FileNotFoundError):
            temporary_path.unlink()


def load_instance_id(settings: Settings) -> uuid.UUID:
    """Return this installation's stable, non-secret UUID.

    Test settings intentionally remain filesystem-free. The application creates
    one in-memory UUID per test app instead of touching ``media_root``.
    """

    if settings.environment == "test":
        return uuid.uuid4()

    try:
        settings.media_root.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise InstanceIdentityError(
            f"Cannot create Pandary media root at {settings.media_root}"
        ) from error
    path = settings.media_root / INSTANCE_ID_FILENAME
    try:
        return _read_instance_id(path)
    except FileNotFoundError:
        return _create_instance_id(path)


def _validate_discovery_address(raw_value: str) -> IPAddress:
    try:
        address = ipaddress.ip_address(raw_value)
    except ValueError as error:
        raise DiscoveryConfigurationError(
            f"Discovery address {raw_value!r} is not an IP address"
        ) from error
    if address.is_unspecified or address.is_multicast or address.is_loopback:
        raise DiscoveryConfigurationError(
            f"Discovery address {address} must be a non-loopback unicast address"
        )
    if isinstance(address, ipaddress.IPv6Address) and address.scope_id is not None:
        raise DiscoveryConfigurationError(
            "Scoped IPv6 discovery overrides are not supported; use an IPv4 interface address"
        )
    return address


def default_route_address() -> IPAddress:
    """Ask the routing table which IPv4 address owns the default route.

    Connecting a UDP socket performs no network exchange. It only asks the OS to
    select the source address it would use for the documentation-only destination.
    """

    try:
        with closing(socket.socket(socket.AF_INET, socket.SOCK_DGRAM)) as probe:
            probe.connect(_DEFAULT_ROUTE_PROBE)
            raw_address = probe.getsockname()[0]
    except OSError as error:
        raise DiscoveryConfigurationError(
            "Cannot determine the default-route LAN address; set PANDARY_DISCOVERY_ADDRESSES"
        ) from error
    return _validate_discovery_address(raw_address)


def select_discovery_addresses(override: str | None) -> tuple[IPAddress, ...]:
    """Resolve a comma-separated override or select the default-route address."""

    values = [value.strip() for value in (override or "").split(",") if value.strip()]
    if not values:
        return (default_route_address(),)

    addresses: list[IPAddress] = []
    seen: set[IPAddress] = set()
    for value in values:
        address = _validate_discovery_address(value)
        if address not in seen:
            addresses.append(address)
            seen.add(address)
    return tuple(addresses)


def _service_instance_name(configured_name: str) -> str:
    name = configured_name.strip()
    if not name:
        raise DiscoveryConfigurationError("Discovery service name cannot be blank")
    if "." in name or "\\" in name:
        raise DiscoveryConfigurationError(
            "Discovery service name cannot contain a dot or backslash"
        )
    if len(name.encode("utf-8")) > 63:
        raise DiscoveryConfigurationError(
            "Discovery service name must fit in one 63-byte DNS label"
        )
    return name


def _ip_version(addresses: tuple[IPAddress, ...]) -> IPVersion:
    versions = {address.version for address in addresses}
    if versions == {4}:
        return IPVersion.V4Only
    if versions == {6}:
        return IPVersion.V6Only
    return IPVersion.All


@dataclass(frozen=True, slots=True)
class DiscoveryConfiguration:
    """The complete public endpoint description sent over mDNS."""

    instance_id: uuid.UUID
    service_name: str
    scheme: Literal["http", "https"]
    origin: str
    port: int
    addresses: tuple[IPAddress, ...]

    def __post_init__(self) -> None:
        if self.scheme != "https":
            raise DiscoveryConfigurationError("Discovery protocol v2 requires HTTPS")
        canonical_origin = _validate_discovery_origin(self.origin, self.port)
        object.__setattr__(self, "origin", canonical_origin)

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        instance_id: uuid.UUID,
    ) -> DiscoveryConfiguration:
        scheme = settings.discovery_scheme
        origin = getattr(settings, "discovery_origin", None) or ""
        if scheme != "https":
            raise DiscoveryConfigurationError(
                "Discovery protocol v2 requires HTTPS; HTTP is supported only by legacy v1 clients"
            )
        return cls(
            instance_id=instance_id,
            service_name=_service_instance_name(settings.discovery_service_name),
            scheme=scheme,
            origin=origin,
            port=settings.discovery_port,
            addresses=select_discovery_addresses(settings.discovery_addresses),
        )

    @property
    def interfaces(self) -> list[str]:
        return [str(address) for address in self.addresses]

    @property
    def ip_version(self) -> IPVersion:
        return _ip_version(self.addresses)


def _advertised_host(configuration: DiscoveryConfiguration) -> str:
    """The name devices on the network can look up: the origin's own when it ends in .local."""

    host = urlsplit(configuration.origin).hostname or ""
    if host.endswith(".local") and host.count(".") == 1:
        return f"{host}."
    return f"pandary-{configuration.instance_id.hex}.local."


def build_service_info(configuration: DiscoveryConfiguration) -> ServiceInfo:
    """Build the DNS-SD record; TXT data must never contain credentials."""

    properties = {
        "txtvers": "1",
        "protovers": str(DISCOVERY_PROTOCOL),
        "path": API_PATH,
        "tls": "1" if configuration.scheme == "https" else "0",
        "origin": configuration.origin,
        "id": str(configuration.instance_id),
        "version": __version__,
    }
    return ServiceInfo(
        type_=SERVICE_TYPE,
        name=f"{configuration.service_name}.{SERVICE_TYPE}",
        addresses=[address.packed for address in configuration.addresses],
        port=configuration.port,
        properties=properties,
        server=_advertised_host(configuration),
    )


class DiscoveryAdvertiser:
    """Own one AsyncZeroconf registration and close it deterministically."""

    def __init__(
        self,
        configuration: DiscoveryConfiguration,
        *,
        zeroconf_factory: ZeroconfFactory | None = None,
    ) -> None:
        self.configuration = configuration
        self.service_info = build_service_info(configuration)
        self._zeroconf_factory = zeroconf_factory or AsyncZeroconf
        self._zeroconf: AsyncZeroconf | None = None
        self._registered = False

    async def start(self) -> None:
        if self._zeroconf is not None:
            return
        zeroconf = self._zeroconf_factory(
            interfaces=self.configuration.interfaces,
            ip_version=self.configuration.ip_version,
        )
        self._zeroconf = zeroconf
        try:
            broadcast = await zeroconf.async_register_service(
                self.service_info,
                allow_name_change=True,
            )
            await broadcast
            self._registered = True
        except BaseException:
            try:
                await zeroconf.async_close()
            except Exception:
                logger.exception("Failed to close zeroconf after registration error")
            self._zeroconf = None
            raise

    async def close(self) -> None:
        zeroconf = self._zeroconf
        if zeroconf is None:
            return
        self._zeroconf = None
        try:
            if self._registered:
                broadcast = await zeroconf.async_unregister_service(self.service_info)
                await broadcast
        finally:
            self._registered = False
            await zeroconf.async_close()


async def run_discovery(settings: Settings) -> None:
    """Advertise until SIGINT/SIGTERM; used by the host-network sidecar."""

    if not settings.discovery_enabled:
        raise DiscoveryConfigurationError(
            "Discovery is disabled; set PANDARY_DISCOVERY_ENABLED=true"
        )
    instance_id = await asyncio.to_thread(load_instance_id, settings)
    configuration = await asyncio.to_thread(
        DiscoveryConfiguration.from_settings,
        settings,
        instance_id,
    )
    advertiser = DiscoveryAdvertiser(configuration)
    await advertiser.start()
    installed_handlers: list[signal.Signals] = []
    try:
        logger.info(
            "Advertising %s on %s://%s:%d%s via %s",
            configuration.service_name,
            configuration.scheme,
            ",".join(configuration.interfaces),
            configuration.port,
            API_PATH,
            SERVICE_TYPE,
        )
        stopped = asyncio.Event()
        loop = asyncio.get_running_loop()
        for shutdown_signal in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(shutdown_signal, stopped.set)
            except NotImplementedError, RuntimeError:
                continue
            installed_handlers.append(shutdown_signal)
        await stopped.wait()
    finally:
        for shutdown_signal in installed_handlers:
            asyncio.get_running_loop().remove_signal_handler(shutdown_signal)
        await advertiser.close()


def main() -> None:
    settings = Settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    try:
        asyncio.run(run_discovery(settings))
    except DiscoveryError as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    main()

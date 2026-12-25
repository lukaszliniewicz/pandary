import asyncio
import ipaddress
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from typing import cast

import pytest
from zeroconf import IPVersion, ServiceInfo
from zeroconf.asyncio import AsyncZeroconf

from pandary import __version__
from pandary.config import Settings
from pandary.discovery import (
    API_PATH,
    DISCOVERY_PROTOCOL,
    INSTANCE_ID_FILENAME,
    SERVICE_TYPE,
    DiscoveryAdvertiser,
    DiscoveryConfiguration,
    DiscoveryConfigurationError,
    InstanceIdentityError,
    ZeroconfFactory,
    _validate_discovery_origin,
    build_service_info,
    default_route_address,
    load_instance_id,
    select_discovery_addresses,
)
from pandary.main import create_app


def test_instance_identity_is_persisted_and_stable(tmp_path: Path) -> None:
    settings = Settings(environment="development", media_root=tmp_path / "media")

    first = load_instance_id(settings)
    second = load_instance_id(settings)

    assert second == first
    assert (settings.media_root / INSTANCE_ID_FILENAME).read_text(encoding="ascii") == f"{first}\n"
    assert not list(settings.media_root.glob("*.tmp"))


def test_test_environment_identity_never_touches_media_root(tmp_path: Path) -> None:
    media_root = tmp_path / "must-not-exist"

    instance_id = load_instance_id(Settings(environment="test", media_root=media_root))

    assert instance_id.version == 4
    assert not media_root.exists()


def test_concurrent_identity_creation_keeps_one_atomic_winner(tmp_path: Path) -> None:
    settings = Settings(environment="development", media_root=tmp_path / "media")
    barrier = Barrier(8)

    def load_after_barrier() -> uuid.UUID:
        barrier.wait()
        return load_instance_id(settings)

    with ThreadPoolExecutor(max_workers=8) as executor:
        instance_ids = set(executor.map(lambda _index: load_after_barrier(), range(8)))

    assert len(instance_ids) == 1
    assert not list(settings.media_root.glob("*.tmp"))


def test_corrupt_instance_identity_fails_without_rotating_it(tmp_path: Path) -> None:
    media_root = tmp_path / "media"
    media_root.mkdir()
    identity_path = media_root / INSTANCE_ID_FILENAME
    identity_path.write_text("definitely-not-a-uuid\n", encoding="ascii")

    with pytest.raises(InstanceIdentityError, match="corrupt"):
        load_instance_id(Settings(environment="production", media_root=media_root))

    assert identity_path.read_text(encoding="ascii") == "definitely-not-a-uuid\n"


def test_address_override_is_trimmed_validated_and_deduplicated() -> None:
    addresses = select_discovery_addresses("192.168.50.8, 10.20.30.40,192.168.50.8")

    assert addresses == (
        ipaddress.ip_address("192.168.50.8"),
        ipaddress.ip_address("10.20.30.40"),
    )

    with pytest.raises(DiscoveryConfigurationError, match="non-loopback unicast"):
        select_discovery_addresses("127.0.0.1")
    with pytest.raises(DiscoveryConfigurationError, match="not an IP address"):
        select_discovery_addresses("pandary.local")


def test_default_route_address_uses_the_route_selected_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, object]] = []

    class ProbeSocket:
        def connect(self, endpoint: object) -> None:
            calls.append(("connect", endpoint))

        def getsockname(self) -> tuple[str, int]:
            return ("192.168.4.27", 43123)

        def close(self) -> None:
            calls.append(("close", None))

    monkeypatch.setattr("pandary.discovery.socket.socket", lambda *_args: ProbeSocket())

    assert default_route_address() == ipaddress.ip_address("192.168.4.27")
    assert calls == [("connect", ("192.0.2.1", 9)), ("close", None)]


def test_service_info_contains_only_the_versioned_public_contract() -> None:
    instance_id = uuid.UUID("0198a04a-0ef5-7a54-a109-3bfb845e36df")
    configuration = DiscoveryConfiguration(
        instance_id=instance_id,
        service_name="Workshop Pandary",
        scheme="https",
        origin="https://pandary.example.test:8443",
        port=8443,
        addresses=(
            ipaddress.ip_address("192.168.50.8"),
            ipaddress.ip_address("10.20.30.40"),
        ),
    )

    info = build_service_info(configuration)

    assert info.type == SERVICE_TYPE
    assert info.name == f"Workshop Pandary.{SERVICE_TYPE}"
    assert info.server == f"pandary-{instance_id.hex}.local."
    assert info.port == 8443
    assert info.parsed_addresses() == ["192.168.50.8", "10.20.30.40"]
    assert info.decoded_properties == {
        "txtvers": "1",
        "protovers": str(DISCOVERY_PROTOCOL),
        "path": API_PATH,
        "tls": "1",
        "origin": "https://pandary.example.test:8443",
        "id": str(instance_id),
        "version": __version__,
    }


@pytest.mark.parametrize(
    ("origin", "expected"),
    [
        ("https://pandary.local", "pandary.local."),
        ("https://pandary.example.test", None),
        ("https://192.168.50.8", None),
    ],
)
def test_the_origins_own_local_name_is_announced(origin: str, expected: str | None) -> None:
    instance_id = uuid.uuid4()
    configuration = DiscoveryConfiguration(
        instance_id=instance_id,
        service_name="Pandary",
        scheme="https",
        origin=origin,
        port=443,
        addresses=(ipaddress.ip_address("192.168.50.8"),),
    )

    server = build_service_info(configuration).server

    assert server == (expected or f"pandary-{instance_id.hex}.local.")


def test_configuration_uses_external_endpoint_settings() -> None:
    instance_id = uuid.uuid4()
    settings = Settings(
        environment="test",
        discovery_service_name="Garage Library",
        discovery_scheme="https",
        discovery_origin="https://pandary.example.test:18080",
        discovery_port=18080,
        discovery_addresses="192.168.10.5,192.168.10.6",
    )

    configuration = DiscoveryConfiguration.from_settings(settings, instance_id)

    assert configuration.instance_id == instance_id
    assert configuration.service_name == "Garage Library"
    assert configuration.scheme == "https"
    assert configuration.origin == "https://pandary.example.test:18080"
    assert configuration.port == 18080
    assert configuration.interfaces == ["192.168.10.5", "192.168.10.6"]


@pytest.mark.parametrize(
    ("raw", "port", "expected"),
    [
        ("https://Pandary.EXAMPLE.test:8443", 8443, "https://pandary.example.test:8443"),
        ("https://pandary.example.test", 443, "https://pandary.example.test"),
        ("https://[2001:db8::10]", 443, "https://[2001:db8::10]"),
    ],
)
def test_v2_origin_is_canonical_and_bound_to_advertised_port(
    raw: str,
    port: int,
    expected: str,
) -> None:
    assert _validate_discovery_origin(raw, port) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "http://pandary.example.test",
        "https://pandary.example.test/api",
        "https://pandary.example.test?x=1",
        "https://pandary%2eexample.test",
        "https://pändary.example.test",
        "https://pandary.example.test\n",
    ],
)
def test_v2_origin_rejects_ambiguous_or_noncanonical_values(raw: str) -> None:
    with pytest.raises(DiscoveryConfigurationError):
        _validate_discovery_origin(raw, 443)


def test_v2_origin_rejects_port_mismatch() -> None:
    with pytest.raises(DiscoveryConfigurationError, match="port must match"):
        _validate_discovery_origin("https://pandary.example.test:8443", 443)


@pytest.mark.asyncio
async def test_advertiser_binds_only_selected_interfaces_and_closes_cleanly() -> None:
    calls: list[tuple[str, object]] = []

    class FakeAsyncZeroconf:
        async def async_register_service(
            self,
            info: ServiceInfo,
            *,
            allow_name_change: bool,
        ) -> asyncio.Future[None]:
            calls.append(("register", (info, allow_name_change)))
            future = asyncio.get_running_loop().create_future()
            future.set_result(None)
            return future

        async def async_unregister_service(self, info: ServiceInfo) -> asyncio.Future[None]:
            calls.append(("unregister", info))
            future = asyncio.get_running_loop().create_future()
            future.set_result(None)
            return future

        async def async_close(self) -> None:
            calls.append(("close", None))

    def factory(**kwargs: object) -> AsyncZeroconf:
        calls.append(("factory", kwargs))
        return cast(AsyncZeroconf, FakeAsyncZeroconf())

    configuration = DiscoveryConfiguration(
        instance_id=uuid.uuid4(),
        service_name="Pandary",
        scheme="https",
        origin="https://pandary.example.test:8080",
        port=8080,
        addresses=(ipaddress.ip_address("192.168.50.8"),),
    )
    advertiser = DiscoveryAdvertiser(
        configuration,
        zeroconf_factory=cast(ZeroconfFactory, factory),
    )

    await advertiser.start()
    await advertiser.close()
    await advertiser.close()

    assert calls[0] == (
        "factory",
        {"interfaces": ["192.168.50.8"], "ip_version": IPVersion.V4Only},
    )
    assert calls[1][0] == "register"
    registered_info, allowed_name_change = cast(tuple[ServiceInfo, bool], calls[1][1])
    assert registered_info is advertiser.service_info
    assert allowed_name_change is True
    assert calls[2][0] == "unregister"
    assert calls[3] == ("close", None)


@pytest.mark.asyncio
async def test_api_lifespan_starts_and_stops_optional_advertising(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[tuple[str, DiscoveryConfiguration]] = []

    class FakeAdvertiser:
        def __init__(self, configuration: DiscoveryConfiguration) -> None:
            self.configuration = configuration

        async def start(self) -> None:
            events.append(("start", self.configuration))

        async def close(self) -> None:
            events.append(("close", self.configuration))

    monkeypatch.setattr("pandary.main.DiscoveryAdvertiser", FakeAdvertiser)
    app = create_app(
        Settings(
            environment="test",
            discovery_enabled=True,
            discovery_addresses="192.168.50.8",
            discovery_port=9443,
            discovery_scheme="https",
            discovery_origin="https://pandary.example.test:9443",
        )
    )

    async with app.router.lifespan_context(app):
        assert [event for event, _configuration in events] == ["start"]
        assert events[0][1].port == 9443
        assert app.state.discovery_advertiser is not None

    assert [event for event, _configuration in events] == ["start", "close"]

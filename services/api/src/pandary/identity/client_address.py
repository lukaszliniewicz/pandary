"""Resolve the client address behind Pandary's own reverse proxies.

Only proxies listed in ``PANDARY_TRUSTED_PROXIES`` may supply forwarding
headers. The chain in ``X-Forwarded-For`` is read from the right and every
trusted hop is skipped, so a client cannot choose its own address by sending
the header itself: the first proxy it reaches overwrites or extends it.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable, Sequence

from starlette.requests import Request

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network

# One IPv6 subscriber normally receives at least a /64, so counting single
# addresses inside it would let one client rotate through billions of keys.
_IPV6_SUBSCRIBER_PREFIX = 64
_MAXIMUM_FORWARDED_HOPS = 32


def _parse_address(value: str) -> IPAddress | None:
    candidate = value.strip()
    if candidate.startswith("[") and "]" in candidate:
        candidate = candidate[1 : candidate.index("]")]
    try:
        address = ipaddress.ip_address(candidate)
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def _is_trusted(address: IPAddress, trusted: Sequence[IPNetwork]) -> bool:
    return any(address.version == network.version and address in network for network in trusted)


def _forwarded_chain(values: Iterable[str]) -> list[str]:
    chain: list[str] = []
    for value in values:
        chain.extend(part for part in (item.strip() for item in value.split(",")) if part)
    return chain[-_MAXIMUM_FORWARDED_HOPS:]


def resolve_client_address(
    peer: str | None,
    forwarded_for: Iterable[str],
    trusted: Sequence[IPNetwork],
) -> IPAddress | None:
    """Return the nearest untrusted address, or ``None`` when none is known."""
    peer_address = _parse_address(peer) if peer is not None else None
    if peer_address is None or not _is_trusted(peer_address, trusted):
        return peer_address
    chain = _forwarded_chain(forwarded_for)
    if not chain:
        return peer_address
    nearest = peer_address
    for entry in reversed(chain):
        address = _parse_address(entry)
        if address is None:
            # A malformed hop came from the proxy that forwarded it: attribute
            # the request to that proxy rather than to an invented address.
            return nearest
        if not _is_trusted(address, trusted):
            return address
        nearest = address
    # Every hop is trusted, for example a LAN client behind Pandary's own
    # edge. The left-most entry is the address the first proxy saw.
    return nearest


def request_client_address(request: Request, trusted: Sequence[IPNetwork]) -> IPAddress | None:
    peer = request.client.host if request.client is not None else None
    return resolve_client_address(peer, request.headers.getlist("x-forwarded-for"), trusted)


def client_network(address: IPAddress | None) -> str:
    """Return the stable rate-limit scope for a client address."""
    if address is None:
        return "unknown"
    if isinstance(address, ipaddress.IPv6Address):
        return str(ipaddress.IPv6Network((address, _IPV6_SUBSCRIBER_PREFIX), strict=False))
    return str(address)

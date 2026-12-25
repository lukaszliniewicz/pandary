import ipaddress
import re
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlsplit, urlunsplit


class UnsafeUrlError(ValueError):
    """Raised before a research tool is allowed to request an unsafe URL."""


@dataclass(frozen=True, slots=True)
class ValidatedUrl:
    url: str
    hostname: str


class PrivateAddressPolicy(Protocol):
    """The part of an outgoing allowlist that address validation needs."""

    def permits_host(self, host: str) -> bool: ...

    def permits_address(self, address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool: ...

    def permits_explicit_address(
        self, address: ipaddress.IPv4Address | ipaddress.IPv6Address
    ) -> bool: ...


_LOCAL_SUFFIXES = (".local", ".localhost", ".internal", ".home", ".lan")
_AMBIGUOUS_NUMERIC_HOST = re.compile(r"^(?:0x[0-9a-f]+|[0-9.]+)$", re.IGNORECASE)
# The Azure host's own address, which every virtual machine there can reach.
_INTERNAL_THOUGH_GLOBAL = frozenset({ipaddress.ip_address("168.63.129.16")})
_NAT64_PREFIX = ipaddress.ip_network("64:ff9b::/96")


def embedded_ipv4_addresses(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> tuple[ipaddress.IPv4Address, ...]:
    """IPv4 addresses carried by an IPv6 transition or translation address."""

    if not isinstance(address, ipaddress.IPv6Address):
        return ()
    embedded: list[ipaddress.IPv4Address] = []
    if address.ipv4_mapped is not None:
        embedded.append(address.ipv4_mapped)
    if address.sixtofour is not None:
        embedded.append(address.sixtofour)
    if address.teredo is not None:
        embedded.extend(address.teredo)
    if address in _NAT64_PREFIX:
        embedded.append(ipaddress.IPv4Address(int(address) & 0xFFFFFFFF))
    return tuple(dict.fromkeys(embedded))


def is_public_address(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> bool:
    """Whether an address is globally routable rather than local or special-use."""

    embedded = embedded_ipv4_addresses(address)
    if embedded:
        return all(is_public_address(item) for item in embedded)
    if (
        address.is_loopback
        or address.is_private
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
        or address in _INTERNAL_THOUGH_GLOBAL
        or (isinstance(address, ipaddress.IPv6Address) and address.is_site_local)
    ):
        return False
    return address.is_global


def validate_public_https_url(
    value: str,
    *,
    allowed_domains: frozenset[str] | None = None,
) -> ValidatedUrl:
    """Perform literal URL checks before DNS resolution and connection-time checks."""

    if len(value) > 2048:
        raise UnsafeUrlError("URL exceeds the maximum length.")
    try:
        parsed = urlsplit(value)
    except ValueError as error:  # e.g. a malformed IPv6 literal
        raise UnsafeUrlError("URL is malformed.") from error
    if parsed.scheme.casefold() != "https":
        raise UnsafeUrlError("Only HTTPS URLs are allowed.")
    if parsed.username is not None or parsed.password is not None:
        raise UnsafeUrlError("Credentials in URLs are not allowed.")
    if parsed.hostname is None:
        raise UnsafeUrlError("URL must include a hostname.")
    try:
        port = parsed.port
    except ValueError as error:
        raise UnsafeUrlError("URL contains an invalid port.") from error
    if port not in (None, 443):
        raise UnsafeUrlError("Only the default HTTPS port is allowed.")

    hostname = parsed.hostname.casefold().rstrip(".")
    try:
        hostname = hostname.encode("idna").decode("ascii")
    except UnicodeError as error:
        raise UnsafeUrlError("URL hostname is invalid.") from error
    if not hostname or hostname == "localhost" or hostname.endswith(_LOCAL_SUFFIXES):
        raise UnsafeUrlError("Local hostnames are not allowed.")

    try:
        address = ipaddress.ip_address(hostname)
    except ValueError as parse_error:
        if _AMBIGUOUS_NUMERIC_HOST.fullmatch(hostname):
            raise UnsafeUrlError("Ambiguous numeric hostnames are not allowed.") from parse_error
    else:
        if not is_public_address(address):
            raise UnsafeUrlError("Non-public IP addresses are not allowed.")

    if allowed_domains and not any(
        hostname == domain or hostname.endswith("." + domain)
        for domain in (item.casefold().rstrip(".") for item in allowed_domains)
    ):
        raise UnsafeUrlError("Hostname is not allowed by this tool policy.")

    display_host = f"[{hostname}]" if ":" in hostname else hostname
    path = parsed.path or "/"
    canonical = urlunsplit(("https", display_host, path, parsed.query, ""))
    return ValidatedUrl(url=canonical, hostname=hostname)


def validate_outgoing_webhook_url(
    value: str,
    *,
    allowlist: PrivateAddressPolicy | None = None,
) -> ValidatedUrl:
    """Check a stored webhook address before it is saved or contacted.

    HTTPS is always accepted and the connection still checks the resolved address.
    HTTP, and any literal non-public address, is accepted only for a host or
    network the operator explicitly listed.
    """

    if len(value) > 2048:
        raise UnsafeUrlError("URL exceeds the maximum length.")
    try:
        parsed = urlsplit(value)
    except ValueError as error:
        raise UnsafeUrlError("URL is malformed.") from error
    scheme = parsed.scheme.casefold()
    if scheme not in {"http", "https"}:
        raise UnsafeUrlError("Only HTTP and HTTPS addresses are allowed.")
    if parsed.username is not None or parsed.password is not None:
        raise UnsafeUrlError("Credentials in URLs are not allowed.")
    if parsed.hostname is None:
        raise UnsafeUrlError("URL must include a hostname.")
    try:
        port = parsed.port
    except ValueError as error:
        raise UnsafeUrlError("URL contains an invalid port.") from error

    hostname = parsed.hostname.casefold().rstrip(".")
    try:
        hostname = hostname.encode("idna").decode("ascii")
    except UnicodeError as error:
        raise UnsafeUrlError("URL hostname is invalid.") from error
    if not hostname:
        raise UnsafeUrlError("URL must include a hostname.")
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        address = None
        if _AMBIGUOUS_NUMERIC_HOST.fullmatch(hostname):
            raise UnsafeUrlError("Ambiguous numeric hostnames are not allowed.") from None
    permitted_private = allowlist is not None and (
        allowlist.permits_address(address)
        if address is not None
        else allowlist.permits_host(hostname)
    )
    explicitly_permitted = allowlist is not None and (
        allowlist.permits_explicit_address(address)
        if address is not None
        else allowlist.permits_host(hostname)
    )
    if scheme == "http" and not explicitly_permitted:
        raise UnsafeUrlError(
            "Plain HTTP is allowed only for a host or network the operator permits."
        )
    if address is not None and not is_public_address(address) and not permitted_private:
        raise UnsafeUrlError("Non-public IP addresses are not allowed.")
    if (
        address is None
        and (hostname == "localhost" or hostname.endswith(_LOCAL_SUFFIXES))
        and not permitted_private
    ):
        raise UnsafeUrlError("Local hostnames are not allowed.")

    display_host = f"[{hostname}]" if ":" in hostname else hostname
    if port is not None:
        display_host = f"{display_host}:{port}"
    canonical = urlunsplit((scheme, display_host, parsed.path or "/", parsed.query, ""))
    return ValidatedUrl(url=canonical, hostname=hostname)

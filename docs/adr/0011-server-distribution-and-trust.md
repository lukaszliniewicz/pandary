# ADR 0011: One server lifecycle with explicit HTTPS trust

Status: Accepted
Date: 2026-08-08

The access-mode portion of this decision is superseded by
[ADR 0017](0017-canonical-lan-and-domain-access.md). The distribution lifecycle and
trust invariants remain accepted; first-party tunnels/private-network providers are
not a supported Pandary installation mode.

## Context

Source builds and hand-written environment files are useful during development but do
not constitute an installable self-hosted product. Linux and Windows through WSL2
need the same safe install, backup, migration, upgrade, rollback, and uninstall
semantics. LAN discovery is convenient but cannot be treated as server identity, and
WSL multicast behavior is not reliable enough to be the only connection path.

## Decision

Versioned, pull-only Docker Compose releases are the canonical public package on
native Linux and Docker Desktop's WSL2 backend. One Linux lifecycle tool owns
preflight, installation, health, backup, upgrade, rollback, logs, and conservative
uninstall. A thin PowerShell wrapper validates WSL and calls that same tool. Native
systemd remains an advanced packaging backend with the same application and recovery
contracts, as required by ADR 0002; it is not a second installer implementation.

Release images and bundles are immutable, checksummed, and accompanied by provenance
and an SBOM. Lifecycle operations are locked and idempotent. They never invent
fallback secrets, use `latest`, remove volumes during ordinary uninstall, or migrate
without first producing a complete recovery set. Purging data requires a separate
flag and the installation identifier.

The HTTPS edge supports a publicly trusted hostname or a private LAN CA paired to a
single Pandary installation through an out-of-band fingerprint. Plain HTTP is an
explicit testing-only escape hatch. Android never installs a trust-all manager or
globally trusts arbitrary user certificate authorities. Pandary does not install or
manage Tailscale, another overlay, or a tunnel provider; an operator may place such a
network outside Pandary without turning discovery into trust.

DNS-SD remains credential-free and is not authorization. A versioned discovery
contract advertises the externally valid TLS hostname while NSD supplies reachable
addresses. Android uses the hostname for URL validation, TLS SNI, and certificate
verification, may route that one candidate to the advertised addresses, rejects
redirects, and verifies the persistent Pandary installation identifier through the
API. Manual URL and pairing QR flows remain first-class.

## Consequences

End users need Docker and Compose, not the repository's Python, Node, or Android
toolchains. WSL data lives in the Linux filesystem; LAN reachability and firewall
configuration are validated separately from localhost access. Private-CA mode needs
a deliberate browser trust step and an app-scoped Android enrollment flow. Releases
cannot be called installable until clean install, upgrade, backup/restore, rollback,
and conservative uninstall are exercised from versioned artifacts.

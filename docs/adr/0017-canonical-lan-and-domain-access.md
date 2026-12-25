# ADR 0017: Private LAN and user-owned domains are the canonical access modes

**Status:** Accepted

**Date:** 2026-08-10

## Context

[ADR 0011](0011-server-distribution-and-trust.md) made Caddy the production edge,
kept discovery untrusted, and introduced per-installation TLS for a no-domain private
server. The native app can pair with this identity and authenticate over a private LAN. Browsers still require a one-time trust
step for the installation CA.

We considered adding a production loopback-only mode, Tailscale Serve, managed public
tunnels, raw WireGuard integration, and eventually a Pandary-operated relay. Each can
solve a particular networking problem, but each also adds a setup branch, recovery
path, diagnostic surface, and support obligation.

Pandary is phone-first for rapid physical capture. A same-computer loopback mode would
mainly benefit administration and webcam capture, while excluding the primary Android
workflow. Tunnels would exchange the private-CA ceremony for provider accounts,
clients, policy, availability, or public-relay dependencies. Those are legitimate
trade-offs for an expert to make outside Pandary, but they should not dominate the
product.

## Decision

Pandary supports two canonical production access modes.

### 1. Private LAN HTTPS

This is the default self-hosted mode for a person using the Android app and browsers
on one trusted home or small private network.

- The canonical origin is a `.local` HTTPS name: `pandary.local` from `install.sh`, or one
  derived from the stable installation UUID when `pandaryctl` is given none.
- Caddy owns a per-installation private CA whose identity is preserved through backup
  and restore.
- Android receives the exact origin, installation identity, and CA fingerprint through
  explicit QR/manual pairing and pins that trust for later connections.
- A browser performs a documented one-time enrollment of the public CA certificate
  and verifies its fingerprint against installer or local-administration evidence.
- DNS-SD/mDNS is only a routing hint. An unpaired result may say “pairing required” but
  cannot receive credentials or become a login destination.
- Credential-bearing LAN HTTP is never an installation option.

This mode has no provider account and remains usable when the Internet is unavailable.
Networks that isolate clients or suppress multicast use manual pairing and may require
an explicit host-firewall rule.

### 2. User-owned domain HTTPS

This is the mode for remote access, an ordinary browser-trusted certificate, or an
operator who already manages DNS.

- On a dedicated host, Pandary's Caddy edge may own ports 80/443 and public ACME.
- When nginx, CloudPanel, or another established reverse proxy already owns the host
  edge, it retains certificate and port ownership and proxies one exact hostname to a
  loopback-only Pandary listener. Pandary never competes for those ports.
- DNS-01 with private or split DNS may be documented as an advanced domain technique,
  but DNS credentials remain narrowly scoped and outside application/client secrets.
- The canonical origin, trusted-proxy boundary, certificate state, and reverse-proxy
  ownership are verified by installation preflight and `doctor`.

## Setup and migration contract

First-run setup asks one meaningful question: **Home network or your domain?** It then
previews the origin, trust step, network exposure, firewall/DNS prerequisites, and
recovery consequences before applying changes.

Both modes share these invariants:

- The canonical origin is explicit. Changing it is a migration affecting sessions,
  Android pairing, bookmarks, callbacks, backup/restore, and rollback.
- Only the edge is host-reachable. PostgreSQL, Valkey, API, and internal service ports
  remain on loopback or installation-private container networks as designed.
- Forwarded headers are discarded unless they cross the configured local proxy
  boundary. Pandary authentication and authorization remain authoritative.
- Setup never silently opens a firewall, changes DNS, replaces an existing proxy, or
  installs a networking provider.
- Installation identity, private CA when applicable, origin configuration, and
  recovery metadata are backed up and restored as one trust unit.
- A private owner-setup QR/code may carry a short-lived, single-use bootstrap
  capability. The ordinary public Help pairing QR never grants owner creation.
- Web and Android owner setup call the same server state machine: verify the server,
  inspect bootstrap status, create the first owner or sign in, then consume or revoke
  bootstrap material.

## Explicit non-goals

- Production loopback-only HTTP is not implemented. Plain HTTP remains development
  and isolated-test behavior.
- Pandary does not install or manage Tailscale, Cloudflare Tunnel, ngrok, raw
  WireGuard, or another overlay/tunnel provider.
- An operator may route either canonical mode through an independently managed VPN or
  private network. Pandary sees only the explicit origin and trust boundary.
- Pandary does not build an Android VPN, WireGuard control plane, hosted relay, or
  managed subdomain service in the active plan.

These choices may be revisited only after field evidence shows that LAN plus domains
exclude a meaningful audience. A future change requires a new ADR rather than quietly
growing hidden modes in the installer.

## Consequences

- The installation, Help, recovery, and testing matrix stays small enough to make
  reliable.
- The normal phone workflow remains cloud-independent, at the cost of one-time browser
  CA enrollment for LAN-only servers.
- A domain provides the cleanest browser and remote-access experience for users willing
  to manage DNS.
- WSL, macOS, and other platforms are supported only when their LAN/domain lifecycle
  and artifacts pass the same evidence gates; loopback convenience is not used to
  claim partial support.
- Tunnel and VPN expertise remains usable outside Pandary without becoming Pandary's
  maintenance burden.

## Primary references

- [Let's Encrypt challenge types](https://letsencrypt.org/docs/challenge-types/)
- [ACME DNS challenge](https://datatracker.ietf.org/doc/html/rfc8555.html#section-8.4)
- [Caddy automatic HTTPS](https://caddyserver.com/docs/automatic-https)

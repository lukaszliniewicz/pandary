# Deployment architecture

Pandary has one process architecture. A server is installed from the signed production
bundle, which `install.sh` fetches and `pandaryctl` manages, or from the release's plain
`compose.yaml` behind the operator's own reverse proxy. The root Compose stack and the native
unit files are for development and maintainers; they are not a shortcut around production
key, trust, backup, or migration controls.

For an operator-facing installation guide, see
[Installing Pandary Server](server-installation.md).

## Runtime topology

The server consists of:

- PostgreSQL with pgvector, `pg_trgm`, and `unaccent`;
- Valkey with append-only persistence;
- a private FastAPI service;
- one Taskiq worker and one transactional-outbox dispatcher;
- the SvelteKit web service;
- Pandary Caddy as the only application edge, published directly for internal/public
  TLS or bound only to loopback behind an established same-host reverse proxy;
- a persistent media tree shared by API and worker;
- an optional, least-privilege host-network DNS-SD announcer.

Local model servers remain external capability endpoints. Capture acceptance,
catalogue browsing, and queue durability cannot depend on a model being online.
From Compose, a host model service is normally addressed through
`host.docker.internal`, not `localhost`.

Only the configured edge publishes ports. In internal/public modes that is Pandary
Caddy. In external mode nginx/CloudPanel owns public 80/443 and Pandary Caddy publishes
only validated loopback mappings. PostgreSQL, Valkey, API, worker, dispatcher, web and
model services stay on a private container network or loopback interface.

## Production bundle

`deploy/production/compose.yaml` contains no build directives and accepts only
digest-pinned image references supplied by a signed release manifest. The release
workflow:

1. checks the root/package/API/web/Android/OpenAPI version contract;
2. verifies the immutable Astral uv input attestation and fails closed if the reviewed
   Caddy or Valkey tags no longer resolve to their committed digests;
3. builds linux/amd64 API, web and pgvector PostgreSQL images with BuildKit SBOM
   and provenance metadata;
4. signs each immutable Pandary image with keyless Cosign under the exact tagged
   release-workflow identity;
5. creates and signs the release manifest and checksum list;
6. publishes the verified server archive and signature bundles.

`pandaryctl` pins the official `lukaszliniewicz/pandary` workflow identity. A
manifest signed by somebody else's otherwise-valid GitHub workflow is rejected.
Cosign 3.1.3 or newer is required because earlier versions are outside the
accepted verification baseline.

The conventional production state boundary is:

```text
/opt/pandary             immutable release bundles and current link
/etc/pandary             runtime, Caddy config, pairing and protected keys
/var/lib/pandary         PostgreSQL, Valkey, media and Caddy state
/var/backups/pandary     checksummed recovery sets; database dumps restore-validated
/usr/local/sbin/pandaryctl
```

Runtime configuration is parsed as a strict key/value data file, never sourced as
shell. Database identities, protected paths, image digests, active key IDs and
keyring contents are validated before Compose or SQL receives them. Secrets are
file-mounted and loaded into the owning process; they are not put in the Compose
file or static web build.

Schema migration is a one-shot maintenance service. API startup never applies a
migration implicitly. `/ready` checks the exact expected Alembic revision, media
access and security configuration; container health uses `/ready`, not the shallow
`/health` liveness route.

## Key lifecycle and bootstrap

Credential encryption and authentication hashes use independent 256-bit keyrings.
Versioned credential envelopes bind the workspace, record ID, record type and key
ID as authenticated associated data. Old V1 envelopes retain explicit read
compatibility only for migration.

Before the application is exposed on a first production start, a retry-safe marker
guards a one-time offline cutover:

- every legacy provider/tool credential is authenticated and re-encrypted with
  the active vault key;
- zero legacy ciphertext references are asserted;
- all legacy browser/mobile sessions are revoked because a stored token hash cannot
  be re-keyed without the raw token.

Production owner bootstrap uses an installer-authored, root-owned descriptor mounted
from the exact `/run/secrets` file. It contains a random setup token, a bounded
issuance/expiry window, the canonical origin, the installation UUID, and optional
revocation time. The API stores only a domain-separated token digest plus lifecycle
history. The public status route exposes only state, expiry, origin and identity;
neither it nor the public pairing artifact exposes the private capability.

First-owner creation, default-workspace seeding, capability consumption and audit
history commit in one PostgreSQL transaction under a shared advisory lock. Concurrent
claims cannot create two owners, and a failed seed rolls back both owner and
consumption. Local `bootstrap-reissue` and `bootstrap-revoke` replace the protected
descriptor atomically and force-recreate only the API container so Docker re-resolves
the exact file mount and the process reloads cached settings. The derived root-only
onboarding receipt exists only in the reconciled available steady state. Its removal
and each replacement write are atomic, but descriptor replacement plus receipt
reconciliation is intentionally not one filesystem transaction: an interrupted
operation can leave the derived receipt absent or stale while API remains stopped.
Run `sudo pandaryctl repair` before using receipt material after such an interruption.
Repair and upgrade preserve valid descriptor bytes, reconstruct a missing available
receipt, remove terminal receipts, and never silently renew expired or revoked legacy
material. Once any account exists, bootstrap returns conflict regardless of the
protected file.

Key rotation, retirement, upgrade and manual restore all make paired recovery sets.
Exit and signal traps (`SIGINT`, `SIGHUP`, `SIGTERM`) restore the previous
application/database/media/queue/key state when a deep command aborts, including
explicit shell exits that ordinary `set -e` handling would otherwise miss.

## Sign-in protection

Password sign-in, bootstrap and pairing-grant redemption share one failure count per
client network, kept in `authentication_throttles` under keyed digests, with a
separate count per account. Each of those requests takes its network's counter lock
before any password work and holds it to the end of the transaction, so concurrent
requests cannot slip under a threshold together and one address hashes one password
at a time. The lock order is network, then account or grant counter, then account.
The operator view of the limits and the optional check is in
[Server operations](server-operations.md#sign-in-protection).

The API resolves the client from `X-Forwarded-For` only when the TCP peer is in
`PANDARY_TRUSTED_PROXIES` (loopback and private ranges by default, because the API
is never published). It reads the chain from the right, skips trusted hops, and
attributes a malformed hop to the proxy that forwarded it. Each Caddy hop decides
whether to extend or replace the header:

- the edge trusts nobody in internal, public and http modes, so a client cannot
  choose its own address; in external mode it trusts private ranges, because it
  listens only on loopback behind nginx;
- the web container trusts `PANDARY_WEB_TRUSTED_PROXIES`, which production Compose
  sets to the private ranges the edge sends from. The development stack publishes
  web directly and leaves it at `127.0.0.1/32`.

An account under protection accepts a browser carrying its known-device cookie,
`pandary_known_device_<account id>`: an HMAC over the account and its password
epoch, scoped to `/api/v1/auth`, issued on every web sign-in and password change,
and valid for 180 days. It is checked against every key in the authentication
keyring, so a rotation does not forget known browsers. Failures recorded before the
account's last password change are discarded. Other clients need human verification,
or receive 429 when none is configured.

Human verification is configured with `PANDARY_HUMAN_VERIFICATION` (`off` or
`turnstile`), `PANDARY_HUMAN_VERIFICATION_POLICY`, `PANDARY_TURNSTILE_SITE_KEY` and
`PANDARY_TURNSTILE_SECRET_KEY`, or with a JSON file named by
`PANDARY_HUMAN_VERIFICATION_FILE` that replaces all of them when it is not empty.
Production uses the file, staged into the API's runtime tmpfs by the container
entrypoint. The provider appears in `/auth/verification` and in every verification
error, and the API, web and Android code branch on it, so another provider would
slot in beside Turnstile. Accepted Turnstile tokens are recorded in
`spent_verifications` until they expire, because Cloudflare's own duplicate check is
only eventually consistent. A token issued for an action other than `sign-in` is
rejected, and in production its hostname must match the public origin.

## Outgoing connections

The API and the worker check the address that a host name resolves to before they
connect to it, for every address that a user can set. Private, local and other addresses
that are not publicly routable are refused. A model or transcription provider reaches one
only when its connection allows private networks, which also applies to a public host
name that resolves to a private address. These connections do not use an HTTP proxy from
the environment.

## HTTPS and LAN discovery

Discovery protocol 2 advertises `_pandary._tcp.local.` with a stable installation
UUID, API path/version, application version, TLS flag and a canonical HTTPS origin.
The SRV/A/AAAA data supplies routing hints; Android retains the origin hostname for
URL, SNI and hostname verification. It never turns an mDNS IP address into a new
authority.

Fresh installs default to Caddy internal TLS. `install.sh` asks for
`https://pandary.local` unless it is given another address; `pandaryctl install` without
an origin derives `https://pandary-<uuid-without-hyphens>.local`, which is unique when a
network has several servers. Either way the announcer answers for the origin's own
`.local` name, and the canonical installation UUID is in the media tree before runtime
configuration starts. Caddy issues the leaf certificate from the per-install local CA and exposes exactly two non-secret files:
the root certificate at `/pandary-local-ca.pem` and the generated Android pairing
URI at `/pandary-pairing.txt`. It does not expose its state directory,
`/etc/pandary`, or pairing metadata. The web app's public `/help` route explains the browser's
one-time local-CA enrollment, renders that bounded URI as an Android QR code,
and retains copy/download/manual fallback controls.

TXT and `/meta` compatibility checks are discovery, not authentication. For Caddy
internal TLS, the user imports an out-of-band pairing URI containing the exact
origin/instance and CA fingerprint. Android stores that CA only for the paired
origin and instance, retains the platform hostname verifier, disables redirects,
and binds all refresh/search/sync clients to the stored installation identity.
The Android QR scanner is a convenience input method only: it fills the existing
pairing text field and never imports the CA, checks the fingerprint confirmation,
or connects by itself. The installer prints the non-secret CA fingerprint; users
must compare it with the root-only pairing metadata before trusting the CA.
Public TLS uses normal platform trust and has no private-CA pairing artifact or
public pairing endpoint. It requires an explicit DNS origin, ports 80/443, and
`--tls-mode public`; Caddy then obtains ACME certificates.

Existing-edge domain installs use `--tls-mode external`. The origin must be one exact
standard-port HTTPS DNS hostname. A same-host nginx/CloudPanel vhost owns its public
certificate and proxies the whole application to Pandary Caddy's HTTP-only loopback
handoff (default `127.0.0.1:18095`); the inactive Compose HTTPS mapping also remains
loopback-only. External mode forces mDNS and private-CA pairing off, never publishes
FastAPI directly, and retains secure cookies/bootstrap binding to the public HTTPS
origin. Fresh preflight requires DNS resolution, a trusted exact-host certificate,
and the expected 502 while the backend is absent. Lifecycle readiness then requires
the exact bounded Pandary JSON through both the loopback and nginx paths rather than
accepting an arbitrary successful page. The release-packaged nginx example overwrites
forwarded identity at the exact vhost boundary; the API does not broadly trust client-
supplied forwarding headers.

`.local` and mDNS improve the no-domain path but are not a universal network
guarantee. Wi-Fi isolation, VLANs, VPNs, and some routers block multicast or local
name resolution. The pairing/manual-origin route remains the supported fallback.
HTTP requires an explicit origin and remains development-only: it must never carry
credentials, tokens, or trust assertions.

The Linux announcer uses host networking because Docker bridge networks do not
reliably pass link-local multicast. It mounts only the installation-identity media
path read-only and receives no database, broker, provider, vault or auth secrets.
WSL production explicitly disables the announcer and preserves manual URL/pairing as
the reliable fallback.

## Backup, restore and rollout

A restore also brings back [shared links](share-links.md#backups-and-exports) that were
stopped after the backup was made, until they expire. Look through them afterwards.

A production backup first stops edge/API/dispatcher/worker/discovery, dumps
PostgreSQL, performs a synchronous Valkey save and stops Valkey, then archives media,
queue, Caddy and protected runtime state. The PostgreSQL custom dump is restored into
a disposable database and globals are replay-checked before checksums are accepted.

The backup joins the installation identity, Caddy state, and private CA to the same
recovery set. A normal restore therefore retains the exact origin and existing client
pairings. An intentional identity or CA replacement is a new trust boundary and
requires clients to pair again.

For external mode, nginx/CloudPanel vhost configuration and public certificate state
belong to the operator and are not in the Pandary recovery set. Back them up and roll
them back through the edge owner's tools; Pandary restore verifies but does not mutate
that boundary.

The sensitive configuration archive is path-relocatable: new artifacts contain only
semantic `config/` and `install/` roots, while the restore reader retains compatibility
with the legacy canonical layout. Restore validates the archived source bindings,
rebases only the seven deployment-local protected paths to the current controller
roots, and validates again. All four live roots must be canonical, existing,
non-symlink, disjoint directories; deletion, extraction, and copy operations are
directory-descriptor-relative so custom rehearsal paths cannot redirect host writes.

Recovery paths use locally present digest-pinned images and pull only missing digests;
an unreachable registry fails with the exact missing image instead of re-pulling images
already on the host. Upgrade verifies/stages everything before downtime, then creates
that quiesced backup, migrates forward once and starts API before the remaining
services. Failure or interrupt after backup triggers a paired full restore; Alembic
downgrade is never treated as a safe data rollback. Manual restore creates another
safety backup first and arms the same recovery mechanism.

Restore and upgrade replay the erasure ledger before services start. A manual restore
is the `restore` mode and also moves active Trash deadlines seven days ahead, an
upgrade is `upgrade`, and every automatic path back is `rollback`, which warns instead
of failing when the ledger cannot be replayed.

`pandaryctl doctor` validates containers, exact readiness, edge TLS, database/Valkey,
Taskiq stream length/pending/lag/consumers, transactional-outbox unfinished and
dead-letter counts, latest-backup structure/checksums and the expected mDNS origin
and UUID where `avahi-browse` is available.

## Development Compose

The repository-root `compose.yaml` is for source development and isolated tests. It builds local images, exposes a configurable development edge (normally
port 8080), and uses the `lan-discovery` profile only when an external HTTPS origin
has been configured. It defaults `PANDARY_ENVIRONMENT` to `development`; do not
mistake it for the signed production package.

Its Compose project is called `pandary-dev`, so it does not touch an installed server,
whose project is `pandary`. The [quick start](../CONTRIBUTING.md#run-it-from-source) uses
only its database and queue. To run everything in containers instead, build the images,
create the schema and start the stack, then open <http://localhost:8080/setup>. Do not
point it at a database from the quick start: that one belongs to another address and media
folder. Remove it first with `docker compose down --volumes`, which deletes its data.

```sh
docker compose build
docker compose run --rm migrate
docker compose up -d
```

Never use broad `compose down --remove-orphans` on a shared host.

## Upload staging maintenance

An API environment can expire a bounded batch of abandoned, uncommitted upload files:

```sh
pandary-admin expire-upload-staging --limit 100
```

The command is safe to repeat and emits aggregate JSON counts only. It never removes a
committed media asset or original evidence file. The supported development and
production Compose bundles run the same bounded primitive in a dedicated `maintenance`
service: once immediately after startup, then every hour. The same service performs the
daily orphan sweep (unreferenced media files older than seven days, at most 1,000,
never following links) and queues automatic Trash erasure when a workspace has enabled
`trash_auto_empty`. It connects only to PostgreSQL and the media root; it does not
depend on Valkey or Taskiq. Inspect its aggregate output with
`pandaryctl logs maintenance`. The production controller includes it in start, stop,
status, doctor, backup quiescence, restore, upgrade and uninstall, while filtering it
safely when an older active bundle does not declare the service.

Permanent record deletion is an explicit owner/administrator action from the Trash, not
a broad filesystem deletion. The worker removes the files it owns after the database
transaction, and [permanent deletion](permanent-deletion.md) describes what goes, what
stays and how a restore replays the erasure ledger. Old backups keep the data until they
are gone. A rollback to a release that predates the erasures command still comes back,
but warns that erased records may return until the next upgrade.

The native systemd examples below still do not install an equivalent timer and remain
an advanced maintainer path.

## Native systemd path

`deploy/systemd`, `deploy/caddy`, `deploy/nginx`, and `deploy/env` remain reference
material for maintainers who deliberately operate native
PostgreSQL/Valkey/Python/web services. The current environment example predates the
separate production keyrings/bootstrap-token requirements and cannot start a current
production configuration unchanged. There is no equivalent signed installer,
key-rotation wrapper, backup orchestration, or tested Windows story. Treat native
deployment as incomplete/advanced until those examples are modernized, while
preserving the same boundaries: one HTTPS edge, private data services, explicit
migration, independent keys, stable media identity, and paired backups.

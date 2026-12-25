# Pandary architecture

**Status:** Current architecture

**Reviewed:** 2026-10-09

Pandary is a local-first catalogue for physical things. Capture must succeed before
AI, search indexing, network synchronization, or printing succeeds. PostgreSQL is
the canonical server store. Android keeps strong Room/app-private authority over
unacknowledged capture evidence and operations; after acknowledgement it caches the
canonical server record plus explicit version-pinned pending overlays rather than
maintaining a peer catalogue copy. The browser uses persistent IndexedDB staging that
survives ordinary outages but remains subject to browser quota eviction and deliberate
site-data removal.

## System context

```text
Browser ───────────┐
                   ├── public HTTPS edge ── Pandary Caddy ── web Caddy ── FastAPI ── PostgreSQL + pgvector
Android client ────┘   (Caddy TLS, or nginx    (loopback HTTP      (SPA/API)      │
                         TLS → loopback HTTP)    in external mode)                 ├── media tree
       │                                                                          └── outbox ── Valkey ── Taskiq worker
       ├── Room + app media                                                                             │
       └── Bluetooth printer                                                                            ├── model providers
                                                                                                         └── guarded tools
```

The web application is a SvelteKit client-only SPA. Its web-container Caddy serves
the static build, provides SPA fallback, and proxies `/api/*` to FastAPI. Production
adds a separate Pandary Caddy. In internal/public modes it owns the published edge
and TLS; in external mode it is an HTTP-only loopback handoff behind an established
same-host nginx/CloudPanel vhost. The source-development Compose stack publishes the
web gateway directly. Android uses the same canonical edge/API path and is
a Kotlin/Jetpack Compose application with Room, CameraX, WorkManager, Android
Keystore, network service discovery, and bounded Bluetooth printer drivers. Model
runtimes are external HTTP capabilities; heavy ML libraries do not enter the API
environment.

## Principal components

| Component | Responsibility | Durable state |
|---|---|---|
| Web | Capture, catalogue, review, search, administration | IndexedDB ingestion outbox and browser session |
| Android | Rapid/offline capture, cached catalogue, labels and printer execution | Room, app-private media, Keystore session/pairing |
| API | Authentication, workspace isolation, domain commands, media and queries | PostgreSQL and media volume |
| Dispatcher | Transactional-outbox delivery into the broker | PostgreSQL attempts and Valkey stream |
| Worker | Processing stages, tools, projections, retries and cancellation | PostgreSQL stage/attempt state and media |
| PostgreSQL | Canonical catalogue, identity, processing, print and search state | Relational data, FTS, pgvector |
| Valkey | Taskiq transport and wake-up mechanism | Append-only broker data; never the business source of truth |
| Web gateway | Static SPA, fallback routing, `/api/*` proxy | Container image only |
| Pandary edge Caddy | Public TLS edge, or external-proxy loopback application boundary | Certificate/CA state only when Caddy owns TLS |
| External nginx/CloudPanel (optional) | Same-host domain certificate and public 80/443 forwarding to loopback Caddy | Operator-owned vhost and certificate state, outside Pandary backup |
| Discovery announcer | Credential-free DNS-SD hints on Linux LANs | Stable installation UUID mounted read-only |

## Identity and tenancy

One server supports multiple accounts, browser sessions, phones, print agents, and
multiple owner-created workspaces. The data/auth model is workspace-scoped throughout;
web and API expose workspace creation/listing/switching, and Android can switch among
accessible memberships while keeping durable catalogue, outbox, media, and printer
state isolated by workspace. Every catalogue,
ingestion, processing, embedding, bibliography, and printing record is workspace-scoped.
Roles are owner, administrator, and member.

Local operator administration uses the configured database and shared typed account
services rather than HTTP routes or direct ad hoc database edits. CLI parsing,
password input and JSON projection are separate from account/membership rules and
locking/revocation. Operator recovery has explicit audit provenance; workspace API
permissions remain unchanged. See [user administration](user-administration.md).

The browser uses an HTTP-only cookie session plus CSRF protection. `/setup` is the
one-time first-owner route and `/login` is the normal authentication route. Mobile
clients use short-lived bearer access tokens and rotating refresh tokens bound to a
registered device. Revoked membership, device, or session state is checked on each
authenticated boundary. Forced password replacement precedes ordinary navigation.
Within a browser tab, an auth refresh publishes only while its read revision and
session authority remain current. Login, setup, workspace switching, password changes
and sign-out order their managed POST requests. Their subsequent reads stay independently
fenced, allowing sign-out to finish while an obsolete read is pending. A successful
session replacement hides the previous authenticated workspace before the next queued
request starts. Failed confirmation, or a later failed request after that replacement,
leaves anonymous state and reports the error. Workspace changes remount route content;
anonymous state removes protected content.

MCP clients use named app passwords bound to an account and workspace. The API
exposes a stateless Streamable HTTP endpoint at `/api/v1/mcp`; it validates each
request and forwards curated tool calls internally through the same REST
authorization and scope checks. Credentials remain isolated between concurrent
requests. The local stdio adapter remains available for clients that need it.
See [MCP connections](mcp.md) and [integration permissions](integrations.md).

`AccountSecurity` owns ledger reads, authentication writes, one-use grant issuance,
revocation, QR rendering and countdown lifetime. `phoneSignIn.ts` validates connection
trust and constructs sign-in URI/display identity from explicit inputs and time.
Ledger and connection reads publish only while current and mounted; account writes
and grant transitions are serialized. Failed cancellation keeps the grant available
for retry, and known undisplayed grants are revoked on teardown or validation failure
on a best-effort basis. Grant IDs are required for direct cancellation; a lost issue
response can be invalidated by reissue from the same issuer, and server expiry remains
90 seconds. Client teardown does not prove server-side revocation succeeded.

Provider/tool credentials use a vault keyring separate from the authentication and
token-hash keyring. Versioned envelopes bind ciphertext to its workspace, record,
record type, and key ID. Production configuration is file-backed and fails closed;
legacy secret support exists only for controlled migration.

## Physical catalogue

Physical containment is one recursive graph, not hard-coded house/room/box tables.
A configurable record kind (`NodeKind`) says what kind of Pandary record this is and
whether it participates structurally in containment. It is deliberately distinct from
product classification: a printer and a wrench can both be Items while belonging to
different categories. Android Unicode-normalizes sibling names and enforces local
uniqueness; equivalent server-side enforcement remains incomplete.
Incomplete or broadly located records remain valid. A loose wrench assigned only to
a garage is better than an uncatalogued wrench waiting for a perfect category.

Categories use the hierarchical workspace-scoped `Taxon` model. Tags remain lightweight
free-form cross-cutting labels, typed properties hold structured facts, and virtual
collections group records without changing their physical location. The governed
Category contract is now enforced: only owner/administrator lifecycle operations can
change the tree, while processing and review may assign existing active stable keys but
cannot create or reorganize Categories. New workspaces receive a deliberately small
starter tree. Optional curated packs are explicit, previewable administrator imports;
their namespaced stable keys and installation receipts never grant the importer licence
to overwrite a workspace rename, reparent, archive, or incompatible sibling. See
[catalogue semantics](catalogue-semantics.md).

Observations preserve raw text, audio, photographs, imports, and processing provenance.
Catalogue nodes hold accepted state. Splitting a photograph containing multiple objects
or merging duplicates produces immutable lineage and media-specific ownership rather
than rewriting the original evidence. Quantity describes physical units independently
from the number of photographic views. Accepted crop derivatives remain linked to their
immutable source evidence and lineage rather than replacing originals.

Books distinguish work, edition, and physical copy. Labels attach stable identifiers
to any appropriate place or item; QR payloads identify records without embedding
mutable descriptive data.

Deletion has two explicit phases. A tombstone hides a record, stops its work and keeps
it recoverable; a later owner/administrator erasure removes its content and leaves an
empty shell for containment, lineage and recovery history. The erasure registry covers
every table, shared media and evidence stay while any surviving record uses them, and
the media tree's erasure ledger lets a restore replay deletions that an older backup
still contained. See [permanent deletion](permanent-deletion.md).

Pure property and book proposal contracts live in `processing/attribute_contracts`
and `processing/book_contract`. The processing engine freezes definition identities,
revisions, value schemas and units with the stage; `books/proposals` persists proposed
editions and copy bindings. `books/review` supplies complete proposed metadata and
the reviewed Item-to-Book transition under the caller's node lock and transaction.
HTTP review remains the acceptance boundary. Category field policies use the existing
`TaxonAttribute` relationship through `domain/category_fields`; they guide the editor
and metadata discovery without requiring unsupported values.

`media/image_derivatives` separates versioned profiles and identity, bounded native
WebP encoding, and durable publication. Upload completion or a variant read queues
existing outbox work. The worker verifies original bytes, encodes outside the event
loop and publishes an immutable content-addressed rendition before acknowledging
the delivery. Pending or failed production serves the original. `media/model_images`
reuses the preview rendition or prepares equivalent WebP bytes for a new model packet;
the frozen manifest hashes those actual bytes and keeps the original media identity
for crop and lineage. See [image derivatives](image-derivatives.md).

Passive batch HTTP models and routes are separated from shared lease/submission
operations in `processing/passive_queue`. A batch claim has one replay identity;
batch submission commits per item. The MCP adapter groups frozen contracts and review
evidence through pure projections and fetches one frozen attachment without loading
the whole packet into the transport response. Source validation and reviewed
acceptance remain separate. See [MCP and passive processing](mcp.md).

`BookPanel` owns lookup state, editable drafts, API calls and version checks;
`bookMetadata.ts` supplies typed lookup/create/patch payloads and edition-to-draft
conversion. Creation and copy binding are separate server commits. While the panel
remains open, an unfinished attachment retains the supplied edition ID and any
confirmed edition, reconciles a lost create response by reading that ID, and lets
the user refresh the copy before an explicit retry. Refresh also recognizes an
already committed binding. This recovery state is local to the mounted panel;
closing it does not roll back or durably journal a persisted, unbound edition.

`CategorySettings` owns mutation operation IDs, revision guards, the modal draft,
focus and expansion state. `categoryTree.ts` calculates sibling ordering, visible
rows, expansion reconciliation and eligible parents from those inputs. Mutations
reload the authoritative hierarchy because renaming or reparenting changes
paths for descendants. Post-import refresh propagates read failures to the pack panel;
late tree reads cannot apply after a session change, a newer read, or teardown.

`CategoryPackSettings` owns preview reads, confirmation, import serialization and
session fences. `categoryPacks.ts` supplies pure grouping, installation labels and
immutable import payload snapshots. An ambiguous import response retains the same
operation UUID and exact body for an unchanged manifest and session while mounted.
Changing the manifest, session or pack, closing the preview, or a definitive request
rejection abandons that intent. A confirmed import with a failed tree refresh offers
an explicit tree refresh without submitting another import. This is in-memory retry
recovery, not a durable journal or rollback.

`Places` owns hierarchy and vocabulary reads, collection lifecycle writes, modal
state and focus. `places.ts` provides pure tree traversal, type descriptions and
type-draft payload mapping. Traversal preserves server root/sibling order and keeps
orphaned/cyclic records visible once. Read generations and teardown fences prevent
late results from replacing newer data; one write lock keeps submitted inputs and
revision targets fixed until the operation settles.

`CollectionMembershipEditor` owns the active-set draft and independent membership
version; `collectionMembership.ts` canonicalizes IDs and merges selectable metadata.
Archived memberships remain history. A rejected assignment refreshes server truth
without silently replacing the draft. Node identity changes reset the editor scope;
late results and callbacks from the prior scope are ignored. Unchanged ambiguous
membership and Places create/rename retries retain their exact operation ID and body
while mounted. Closing an editor loses that in-memory recovery state; it provides
neither rollback nor a durable mutation journal. Successful callbacks are separate
from the committed membership write, so subscriber failure cannot trigger a replay.

`ToolSettings` owns drafts, credentials, API calls and a single panel write lock;
`tools.ts` provides pure typed payload mapping and compatible connection choices.
Session changes synchronously clear drafts and credentials; read generations and
teardown fences discard late responses. Confirmed writes and failed settings reads
have separate recovery. An unconfirmed connection create can be read back by its
submitted ID without resending credentials. A policy create allocates a new revision;
a matching policy key after refresh does not prove which request created it. Another
submission is explicitly labelled as another revision. These recovery states remain
local to the mounted panel and are abandoned on close or scope change.

`AttributeSettings` owns the property editor and request lifetime; pure grouping,
draft/schema conversion and immutable write snapshots live in `attributeDefinitions.ts`.
Owner/admin session changes clear the editor and lists synchronously. Managed-list
reads and write completions are fenced by session and mount lifetime, with one write
lock. A confirmed mutation and failed list refresh have separate recovery. An
uncertain mutation or revision conflict blocks further writes until a fresh list is
loaded, the editor is closed and the current history is explicitly reviewed.

Property definition create, successor, retire and restore have no operation receipt.
`expected_revision` pins the selected row's fixed revision, not its changing lifecycle
state. Restoring a historical revision can make an old request valid again, so callers
must not automatically replay an uncertain operation. A revision update needs at
least one non-null editable field; null fields in a mixed update keep their values.
Recovery is local to the mounted settings panel, rather than a durable write journal.

`TranscriptionSettings` owns API, draft and session authority; `transcription.ts`
contains typed settings/job views, provider choices and immutable settings payloads.
Separate owned settings and jobs reads preserve unsaved settings during job refresh.
One write lock and full-session/unmount fences guard settings saves and job retries.
An uncertain settings update or version conflict requires a fresh read and an explicit
choice between current settings and a new update from the retained draft. Matching
values do not attribute a lost request. A confirmed retry and failed jobs refresh are
separate outcomes; recovery fetches jobs without sending audio again.

Manual transcription retry requeues the same failed job with a fresh outbox event;
it has no operation receipt. An immediate queued replay conflicts, but the same
request can run again after another failure. Remote retries require confirmation
that the audio is sent again and another charge may occur. After an uncertain retry,
the panel requires a fresh job read and explicit review before a new retry. The list
is paged; missing or failed rows cannot attribute the lost retry. These review states are local to the mounted panel, not durable retry records.

`EmbeddingSettings` retains modal, focus, API, session and polling authority;
`embeddingProjections.ts` owns pure endpoint/default mappings, immutable payloads and
build labels/progress. Full-session changes clear state and cancel polling. One read
sequence prevents an older poll replacing a newer manual refresh; current read errors
retain useful status and block mutations until read-only recovery. Editing and writes
pause polling. A single write lock prevents duplicate submissions and draft/close
changes while pending. Teardown invalidates reads, actions and delayed focus work.

Confirmed writes and failed refreshes have separate outcomes. Uncertain operations
or conflicts require a fresh list, a closed editor and explicit review before a new
operation. A listed UUID or generation describes current state, not a request receipt.
Build reuse lasts while that build is running; a completed or failed rebuild can be
followed by a new generation. Provider probes also issue fresh requests. The panel
never automatically repeats an uncertain create, probe, activation or rebuild.
Projection creation translates only its identified UUID/key/revision uniqueness
conflicts to 409, preserving atomic create/audit behavior and other database errors.

The browser Trash page keeps session, read and write authority separate from the
pure restore packet and expiry helpers in `trash.ts`. Restore requests pin the node,
version and operation UUID. An explicit retry of an uncertain restore uses that same
request; a missing list row does not count as confirmation. Only a matching restore
receipt confirms the operation. Current readback can expose a later deletion, which
requires review before a new restore. Failed refresh or navigation after a confirmed
restore recovers without repeating the write. Reads and completions are fenced by the
full session and mounted lifetime; an expiry timer updates presentation without API
polling, and the server remains authoritative for the recovery deadline.

The application shell scopes online status, review counts, redirects and deferred
focus/scroll work to the active session and mounted lifetime. Health and inbox polling
runs once at a time; its next interval starts after the preceding read settles.
The browser installation hint remains stable across account/workspace changes, while
published device identity comes from the authoritative session read.

The Activity page owns ledger reads, delivery-history reads and one mutation lock;
`activity.ts` contains pure log/count projections and immutable action packets. Mixed
job records keep their outbox/processing identity. Both retry routes use a pinned
operation UUID for explicit recovery of an uncertain request. A refreshed row or audit
entry does not confirm that request, and a replayed receipt can describe an earlier
retry generation. Confirmed writes recover from read failures without another POST.
Cancellation distinguishes a recorded request from completed cancellation and has
read/review recovery when its outcome is unknown. Operational logs remain restricted
to administrators and bounded to the current API process; workspace jobs/audit stay
available to members. Recovery state is local to the mounted page.

Audit continuation uses the last event UUID as a workspace-scoped row reference;
timestamp plus UUID ordering retains equal-time events across page boundaries.
The page appends audit rows once and owns continuation separately from initial
refreshes. Refresh, session replacement and teardown invalidate pending pages;
page failure preserves the current rows and cursor for a read-only retry. Jobs
are paged by cursor, up to 200 at a time; operational logs retain their process limits.

## Capture and synchronization

Web capture first writes an IndexedDB outbox entry. This is durable browser staging,
not equivalent to server acceptance: browser storage quotas and user-directed site
data removal remain risks. Android first commits a Room operation and app-private
media. Both assign stable client IDs before contacting the server and submit
idempotent batches. Media upload is metadata-first and hash-checked.

Browser capture synchronization owns a full account/workspace/session/device/role
scope. Replacement or cleanup pauses further steps and rejects stale queue summaries;
replacement scopes wait for the old flight to settle. Each outbound batch, manifest,
and binary request also carries the queued workspace UUID for the server request
fence. Stable operation IDs and exact legacy payloads survive interruption and replay.
Only matching batch and media receipts clear the staged record. An IndexedDB transaction
commit confirms local staging; later summary or synchronization failures cannot turn
that receipt into a failed save. Browser staging remains subject to storage eviction.

The Capture form scopes options, drafts and local-save completions to the full
session and mounted lifetime. A staging lock freezes evidence and input until the
local transaction settles. Optional destination preferences are workspace-scoped
and cannot turn a committed capture into a failed save. Preview URLs belong only
to accepted files and are revoked on removal, successful staging or scope teardown.
A single-use Capture recorder owns microphone acquisition, chunks and track cleanup;
late grants and stale callbacks cannot attach evidence to a replacement draft.
Capture retains its recording duration/size policy separately from Focus recording.

Android pulls an opaque workspace change cursor, hydrates canonical nodes, and keeps
unsent and retained recovery evidence available alongside cached server state. Server
acknowledgement transfers catalogue authority from the local capture journal to the
server node/version. Offline edits are sparse version-pinned commands with temporary
overlays; they do not turn the retained capture into a peer canonical node. Server-owned
processing status determines whether Process, status or retry is available.
Acknowledged operations are replay-safe; conflicts are explicit decisions rather than
last-write-wins accidents.
Connectivity resumes immediate draining while background scheduling remains a
fallback. Search and browsing continue from the cached corpus when signed out or
offline, without pretending that local lexical matching is server semantic search.

See [Android synchronization](android-sync-protocol.md) and
[authorization/concurrency](authorization-and-concurrency.md).

## AI processing and tools

Logical roles describe required capabilities—vision, audio, structured output,
reasoning, embeddings—not preferred model brands. Providers and model revisions are
configured independently. Processing profiles may combine compatible stages into one
model call or keep them separate. Runs, stage attempts, inputs, outputs, usage, cost,
leases, cancellation, retry generations, and partial results are durable.

The transactional outbox separates database commit from broker availability. Fenced
leases and idempotent commands prevent an expired worker from finalizing newer work.
Provider concurrency, RPM/TPM, and spend reservations are enforced before invocation.
Book and web research are guarded application tools with typed arguments, domain,
privacy, call, and cost budgets; models never receive unrestricted network access.

See [processing execution](processing-execution.md), [provider guardrails](provider-guardrails.md),
[outbox recovery](outbox-recovery.md), and [guarded tools](guarded-research-tools.md).

## Search and embeddings

Search has independent exact, relational, full-text, trigram, structured, semantic
text-to-text, text-to-image, and image-to-image lanes. Reciprocal-rank fusion combines
rank lists; results retain human-readable reasons and the exact matched photograph.
Callers choose which semantic sources and modalities participate.

Embedding revisions use shadow generations and durable per-node build targets. A new
generation becomes serving only after a fenced, complete cutover; the previous
generation remains query-safe until delayed garbage collection. Active records and
lineage-aware media ownership are filtered before top-k ranking. Lexical retrieval
remains available when embeddings or providers are unavailable.

## Review and printing

AI proposals retain evidence, confidence, model/profile revision, and typed edits.
Review can accept, reject, or amend proposals transactionally, including multi-item
splits, duplicate merges, quantities, and representative images.

Focus Review creates separate traversal and edit-state owners for each route instance.
Drafts retain operation identities across uncertain-response retries; edits reset those
identities when their payload changes. Detail reads coalesce, forced refreshes supersede
older reads, and mutation responses invalidate older detail snapshots. Teardown clears
that instance's drafts and prevents new or queued mutations. The route retains editor
focus, write payloads, conflict decisions, split orchestration and voice resources.

General Review renders proposal groups, deferred capture cards and correction cards
through typed presentation components. The route owns queue state, write decisions,
retry/version handling, split orchestration, lightbox state and focus restoration.
Native bindings carry proposal edits, correction drafts, context notes and heading
references across those component boundaries. Voice recording retains its existing
resource owner; the route disposes recordings and revokes draft preview URLs.

Lineage request models and shared fact inheritance live in separate API modules.
The split command owns validation, locking, fact changes, lineage events, outbox
writes and idempotency completion within the supplied database session. The HTTP
route commits a newly completed split and returns its response; an idempotent replay
returns the stored response without committing. Merge shares the fact helpers and
retains its transaction in the route. These boundaries preserve one transaction for
each operation and keep HTTP-aware orchestration in the API layer.

Processing settings keep profile drafts and API orchestration in the main component.
Typed transformations build initial and successor drafts and wire payloads; successor
drafts copy policy objects and preserve role/tool revision pins. Stage editing and
activation preview use presentation components with native bindings and callbacks.
Saving a successor creates a draft; testing and activation remain explicit operations.

The shared notification region owns a bounded, scrollable viewport rail. Its measured
height reserves space below open modal dialogs through their presentation-backdrop /
ARIA-modal boundary; notifications do not cover modal controls. Empty or disposed
regions release the reservation. When the rail changes height, already visible controls
stay in their dialog's own scroll viewport. Existing toast identities, tones, dismissal and
expiry remain in the notification store; placement does not move focus.

Provider settings keep connection credentials, editor drafts, successor revision
selection and API actions in the main component. Typed payload builders receive
explicit snapshots for model defaults, transport settings and declared capabilities;
image policy keeps the endpoint's schema, scope and allowed intents. The activation
preview renders the selected target, current same-alias revision and provider. The
parent retains cancellation and the explicit confirmation that performs activation.
A failed draft save keeps edited fields available for another submission.

Catalogue browsing keeps filters, metadata capability, debounce, pagination, photo
input and URL updates in the route. Read authority changes when text controls change,
when a photo search starts, or when the route is destroyed; obsolete completions
cannot publish results, rewrite URLs or clear a newer operation's busy state. Photo
search waits for collection capability before using a captured collection filter.
Result cards render supplied records and list/grid presentation without fetching or
writing. Home owns one dashboard snapshot and exposes a failed read as a retryable
error rather than an empty catalogue.

Catalogue detail instances live for one record ID. Changing that ID remounts the
page; initial reads capture the ID and publish only while their generation and page
instance remain current. The page retains mutations, optimistic versions, retry
identities, dialogs and focus. Bounded transcript parsing lives in a typed module;
transcript and lineage components render supplied history without fetching or writing.
Supersession uses the complete normalized history even when a capture shows only its
own entries. Original capture notes remain distinct from derived transcripts.

Evidence lightbox geometry lives in `evidenceLightbox.ts`; the component owns focus,
keyboard containment, pointer capture and transform lifetime. Media URLs come from
the caller, and selection follows stable media identity across evidence refreshes.
Reordering preserves zoom; replacing a URL or removing the selected media resets it.
Original evidence remains distinct from a generated crop. `cropDerivativeStatus.ts`
maps the server status to presentation; the component neither polls nor retries jobs.
The catalogue owns explicit status reads and fences their completion to the current
record instance and read generation. Activity retains outbox retry authority.

Split draft validation, crop geometry and request construction already have a typed
helper boundary. The editor retains its draft, semantic operation identity, pinned
source version, pointer interactions and submit orchestration. A failed submission
retains the draft and retry identity; a semantic edit or explicit conflict refresh
starts a new operation identity. Refreshing source data and callbacks preserves the existing draft and pinned
retry identity/version; available evidence and callbacks stay reactive. The component also
owns crop pointer capture and per-result layout observers; observers disconnect when
a crop is removed or the editor is destroyed.

Printer settings keep catalogue data, editable forms, jobs and API actions in the
main component. Profile and media payload builders receive explicit snapshots; a
presentation component renders sample labels, including generated QR images. Template
activation spans three separately committed requests. One pending operation freezes
its template UUID, fields, profile target and original version guards. Retry reads
saved state, skips matching writes and stops on conflicting edits or retired targets.
Closing the dialog preserves recovery on the current page. Explicitly stopping
recovery reloads saved settings without undoing earlier commits. Navigation or reload
clears this local recovery state; it is not a durable server-side operation token.

The bundled printer catalogue is cached as a nested dictionary. Callers must treat it
as read-only; the cache does not enforce deep immutability. Printer jobs store their
frozen render inputs independently of that shared catalogue contract.

The browser API client captures the current public CSRF cookie before a request. A
non-authentication 401 announces session expiry only while that cookie remains current,
so a late response cannot invalidate a replacement browser session. The request caller
still receives the original error. This event guard relies on session cookie rotation
and does not cancel requests or fence successful responses.

Printing is also asynchronous. The server stores logical label jobs and frozen render
inputs; Android owns discovery, exact model/stock binding, rendering, transport, and
attempt journaling. A job whose bytes may have reached hardware becomes
`outcome_unknown` rather than silently printing twice. PD01 V5G and the inspected
D11/D110 NIIMBOT path are the only physically verified exact device paths so far.

## Deployment and trust

The root Compose file is a source-development stack. A server is installed in one of two
ways: with `install.sh`, which sets up a signed, digest-pinned Linux/amd64 bundle managed by
`pandaryctl` (backup, restore, upgrade, rollback, diagnostics, key rotation, removal), or
with the release's `compose.yaml` behind a reverse proxy that the operator already has.
Native systemd is an advanced path for maintainers.

Production exposes only its edge boundary. Internal/public modes publish Pandary
Caddy; external mode publishes no Pandary listener beyond loopback and lets one exact
same-host nginx/CloudPanel vhost own public 80/443. PostgreSQL, Valkey, FastAPI and the
web service remain container-private in both cases. Internal TLS uses an app-scoped
pairing artifact for Android; both public and external TLS use platform trust. External
mode forces discovery off and requires manual exact-origin entry. DNS-SD in LAN mode
is an untrusted discovery hint, never authorization. Plain HTTP and legacy discovery
are development-only.

[ADR 0017](adr/0017-canonical-lan-and-domain-access.md) defines two production routes: private-LAN
HTTPS with the installation's own certificate authority, and HTTPS on the operator's own
domain, either at Pandary's edge or behind an established reverse proxy.

See [deployment architecture](deployment.md), [server installation](server-installation.md),
[ADR 0010](adr/0010-separated-key-lifecycle.md), and
[ADR 0011](adr/0011-server-distribution-and-trust.md).

## Architectural invariants

- A capture is durable before UI success.
- AI, embeddings, printing, and the network may fail without deleting evidence.
- Every shared record is workspace-scoped and authorization is enforced server-side.
- Original evidence and accepted-state lineage remain attributable.
- Permanent deletion removes content, not the identity that history and backups need.
- Identifiers are stable; labels do not encode mutable descriptions.
- Broker delivery is not proof of business completion; PostgreSQL holds the truth.
- Search exposes which signals matched and retains a useful non-AI fallback.
- Discovery is not identity, and pairing is scoped to one origin and installation.
- Production migration is explicit and paired with a recovery set whose database
  dump is restore-validated and whose remaining archives are checksummed.

## Source and quality boundaries

Ruff checks repository Python, including the printer package and deployment tests.
Basedpyright checks API, printer-package and tooling types plus import cycles; strict
mypy retains the existing API typing contract. Web checking combines Svelte/TypeScript,
typed promise linting, Svelte lint rules and Knip dependency/export analysis. See the
[quality policy](quality-policy.md) for scope, existing-debt handling and review rules.

Pure label payload encoding lives in `pandary.label_payload`; API routes consume it
without importing another route module for the protocol. The processing engine still
owns stage orchestration, reservations and commit boundaries. Route-module size does
not justify moving those boundaries without replay and concurrency evidence.

Cover selection provenance is persisted separately from media derivation. Explicit
pins are manual; crop-worker selections are automatic; historical crop selections
with unrecoverable choice history are unknown. A new explicit clear advances the
record version even when the stored selection is already empty, fencing pending
crop delivery. Merge carries selection provenance with the selected asset; immutable
lineage snapshots retain that provenance. See [representative media](review-workbench.md).

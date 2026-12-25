# Android catalogue synchronization contract

**Contract:** `pandary.sync.v1`
**Local operation schema:** `1`
**Minimum Android:** API 30 (Android 11)

This document is the release contract for Pandary's offline Android ingestion path.
The OpenAPI API remains under `/api/v1`; the explicit contract discriminator protects
the opaque pull feed from a server/client upgrade that changes convergence semantics.

## Persist first

Capture never waits for the network. An unfinished capture is an amendable Room
draft containing its stable local identity and retained evidence paths. Saving a
draft does not enqueue ingestion or uploads. Finalization atomically freezes the
capture, assigns its server ingestion identities, and writes the media manifests
and append-only operations. Finalizing the same capture again returns the existing
record without creating more work. Location creation also writes its local record
and durable operation in one transaction.

Operation rows are inserted with collision failure; they are never upserted by
aggregate ID. Once finalized, each client-generated operation UUID remains the
idempotency key through retries, access-token rotation, process death, and a later
authenticated session. Evidence files are retained outside Room; their paths and
manifests are recorded in the database, rather than file bytes being covered by a
database transaction.

Saved local captures expose their ordered photo originals to offline thumbnails,
detail, and the full-screen preview before upload. A local preview reads only direct
app-private capture photos. Upload digest and size may both be absent until the first
drain; any declared integrity metadata is checked exactly before decoding. Browsing
does not initialize or replace that metadata. Canonical evidence and split/crop
sources still require exact acknowledged media identity, digest, and size. Previewing
a local capture neither promotes it to canonical evidence nor downloads server media.

A photo that this phone has no file of is read from the server while somebody looks at it:
the thumbnail for a list, the preview for a record. It is kept in memory only, so nothing
stays behind after a sign-out or a deletion, and it never becomes a source for a split, a
crop or an upload. While the server can't be reached the app tries again every 20 seconds
with one photo, so that a long list away from home does not wait row by row. A photo that
the server refuses is not asked for again, and the others are not affected.

Places are one tree of two sources: the rows of places made on this phone, and the synced
containers made elsewhere. An archived place keeps its row for paths and unsent work, but
neither the tree nor the list of capture destinations offers it, and its name is free again.
If it was the current place, there is none until the person chooses one: the next photos
must not end up somewhere without a word.

A phone starts with a place of its own, "Home", so that something can be put away before it
knows a server. On the first contact it reads the household before it sends anything. If
there are places already and nobody has used "Home", the phone drops it, and takes the
household's place instead if there is only one. With something in it, "Home" stays and is
sent.

The journal currently represents:

- `CreateLocation` for every structural node or container;
- `CreateObservation` for capture metadata and its item node;
- one `UploadMedia` for every photo or audio original;
- `EditNode`, `MoveNode`, `SetNodeAttribute`, `ClearNodeAttribute`, `SetNodeLoan` and
  `SetNodeStock` mutations. `MoveNode` also fits a record in another and takes it out;
- `ChangeNodeQuantity` for units used or added. It pins no version, so several can wait
  for one record and add up with changes made elsewhere;
- `ReplaceNodeCollections`, `SplitNode`, and `SetRepresentativeMedia` mutations;
- `ArchiveNode`, with what became of the thing, and `RestoreNode` lifecycle operations;
- `ProcessNode`, `RetryProcessingRun`, and `RequestReclassification` requests;
- `BindLabel` for an existing label identity;
- `AppendObservation` for later photos, voice notes or text added to a record the
  phone already has. Its media upload as ordinary `UploadMedia` rows without an
  ingestion entry; the append then names the target record, a client-frozen
  observation UUID and the ordered media. It is held while a different account is
  active on the phone, and a lost acknowledgement is reconciled by reading the
  record's evidence;
- `ResolveConflict` as a deliberate, separately recorded user decision;
- version-4 `UpsertLocation`, `UpsertCapture`, and `PrintLabel` rows retained by the
  4→5 migration and translated during replay.

Dependencies impose causal order without making capture synchronous. A child waits
for its parent, observation metadata waits for its destination, and bytes wait for the
observation. Multiple independent uploads may then drain in order.

## Push protocol

Each drain is bounded to 25 operations and 32 MiB of original media (one oversized
file is allowed so it cannot starve). The worker repeats bounded drains and WorkManager
provides the process-death fallback.

1. `POST /nodes` creates locations with the local node and operation UUIDs.
2. `POST /ingestion-batches` creates capture, item, and observation metadata before
   any large transfer. `expected_upload_count` keeps processing gated on evidence.
   `is_request` says that the words ask for something. It goes with `processing_intent`
   `none`, and is left out when it is false.
3. The client streams each file once to compute SHA-256 and byte size, then calls
   `POST /media/uploads`.
4. A workspace hash hit returns committed media and skips byte transfer. Otherwise
   the client streams the original to the returned `upload_url`.
5. A committed response is accepted only when hash and size equal the local manifest.

Canonical field editing uses `EditNode`. The operation pins the cached server version,
sends the name, omits properties, and omits description unless the user explicitly
edited it; an explicit clear is JSON null. The optimistic local projection and durable
operation are written in one Room transaction. This sparse contract prevents a mobile
title edit or conflict rebase from replacing unrelated property or description changes
made by another client.

Archive and restore use separate durable outbox operations with the cached expected
version. Their operation UUID is sent as both the `operation_id` query parameter and
`Idempotency-Key` header on the existing bodyless POST route. A response-loss retry
therefore reuses the exact request identity; a same-state response is acknowledged as a
no-op, while a real conflict fetches the authoritative node before the user may keep
the server state or queue a newly versioned operation. Android never increments the
canonical version optimistically. The phone cannot restore a
deleted record; the Trash in the web app can.

Normal Find excludes archived/deleted cached nodes. **Archived** is a local-only scope:
it reads the Room projection and never invokes lexical, semantic or photo server search.
When detail temporarily removes the list composition, Back reconciles saved results
against current active/archived projections. A cached canonical row that moved scope or
became a tombstone is refreshed or removed, while a genuinely remote-only paginated
server result remains visible until a later authoritative cache projection exists.

Detail evidence is local-first and non-mutating. The projection retains the full
canonical detail JSON, while the display/search derivative admits at most 32 nonblank
captured notes of at most 4096 characters each and carries the authoritative total plus
a partial-preview flag. The screen renders at most eight captured-note previews and
never relabels them as a transcript or generated description. Exact duplicates of the
local capture note and canonical observation note are shown once without changing the
stored source data.

Original audio playback accepts only a readable, nonempty regular file beneath the
app-private capture audio directory. It never follows a server URL. The player is
released when its path/composition changes, pauses on lifecycle `ON_STOP`, cancels an
in-flight prepare before backgrounding, never resumes merely because the app returns
to the foreground, and can explicitly resume/replay a paused or naturally completed
file.

An identical rejected or expired upload manifest resets its server session, so the
same client upload UUID can resume after an outage. Content changes under an existing
UUID remain a conflict.

Successful HTTP response loss is safe: node create/update, ingestion, move, label
identity, and upload endpoints all recognize durable client identities. An
acknowledged journal row is retained as `Synced`; it is not deleted as a side effect
of transport success.

## Pull protocol

`GET /sync/changes` returns append-only changes, `contract_version`, an opaque UUID
cursor, and `has_more`. Internal database sequence numbers are never exposed. The
client hydrates every changed node through the canonical node endpoint and stores:

- the full JSON snapshot plus searchable identity/version columns in `synced_nodes`;
- the applied change in `sync_change_events` for phone activity UI;
- canonical web edits, hierarchy, archive state, labels, accepted proposals, and
  catalogue facts present in the node detail;
- a local tombstone when a changed resource can no longer be hydrated.

A permanently erased record arrives as a `node` change with `operation = purged` and no
changed fields. Android does not know that operation, so it treats it as an ordinary
node change, tries to hydrate the record, receives `404`, and keeps a local missing or
tombstone marker. It never invents a live record. A phone's own cache and media remain
on that phone until it syncs or its owner removes them; the server cannot recall them.
See [permanent deletion](permanent-deletion.md).

Hydration, event insertion, and cursor advancement share one Room transaction. A
crash therefore repeats a page or advances all of it, never half. An invalid cursor
is discarded only after the server returns the workspace-neutral
`invalid_sync_cursor` error; the phone then rebuilds from the beginning. A rebuild replays
history, so a deletion receipt for a record the phone already holds live at a later
version, or a restoration it already holds, is recorded without being applied again.
One collections read covers every collection change on a page.

## Authority transition and offline overlays

Before ingestion acknowledgement, the durable local capture, originals and append-only
operations are authoritative. Once the server acknowledges ingestion and Android
hydrates the resulting node, that server node/version is the sole canonical catalogue
record. The capture row and app-private media remain immutable delivery/recovery
evidence and may support offline viewing, but they are not a peer editable record.

An offline canonical edit is represented as a sparse operation pinned to the last known
server version plus a visibly pending optimistic overlay. The overlay must retain its
base version and changed fields; it is removed or replaced when the server acknowledges
the command, returns a conflict, or a newer canonical projection makes it inapplicable.
Unrelated local capture fallback fields must not silently override a hydrated server
field.

Processing state is server-owned operational state. Canonical detail exposes an exact
active/latest run summary, and Android may poll only a known active run between change
events. A synchronized record with unknown processing state is refreshed before a new
Process action is offered. Pending/running/successful states show status or an explicit
allowed retry instead of creating a competing request. A process conflict means the
server already owns the active request; it is refreshed and displayed, never rebased as
**Keep mine**.

## Cached taxonomy and search

Active place-type metadata uses the existing server kind definitions. Its local
setting is namespaced by server authority and workspace; only a matching session
generation may replace it. Creation validates an explicitly selected canonical
kind against that cache and retains the key in the existing location/outbox
representation. A retired or unavailable selected type requires another choice;
legacy built-in location payloads remain readable. No new Room schema is needed.

Find filters use active attribute definitions marked `facetable`, independently
of whether the phone supports editing that definition. Text, identifier, enum,
boolean, number and date inputs produce typed `eq`, `contains`, `gte` or `lte`
filters as appropriate. Filter-value suggestions retain the scope, category,
collection and other filter context, exclude their own field, and fall back to
accepted cached values. Offline matching uses accepted typed values and tags;
suggestions and free-text facts do not become canonical filter values.

The selected photo query remains in ViewModel memory across pagination, filters
and temporary detail navigation. Saved controls retain its filename, never its
bytes; restoration after process death falls back to text search. Starting text
search or changing workspace/server releases the image. Delayed results cannot
publish across the search generation or authority boundary. Archived and Unsent
search stay local and do not transmit the selected photo.

Hydration publishes the node, memberships and local mirrors in one transaction.
Node and membership versions advance independently, so an older detail fetch
cannot roll either component back. Tombstones require an authoritative restore
receipt before live detail may clear them, and conflict resolution supersedes
only the intent whose operation identity was actually reviewed.

## Ownership, retry, and conflicts

Pre-login work has a null workspace. The first authenticated workspace atomically
claims it. Thereafter locations, captures, media, operations, snapshots, events, and
cursors remain associated with that workspace. Switching accounts selects a separate
local workspace view and cannot push the previous workspace's rows.

Server discovery and user identity live on Android's dedicated **Account**
destination, not in printer settings. A server may host many users and workspaces. One phone has one active server session at a time. Signing out changes
that identity without deleting unsent local captures; passwords are used only for
the credential exchange, while the rotating mobile session remains protected by
Android Keystore. Rotated credentials are committed durably before a refresh result
is exposed; save failures propagate to callers instead of reporting a successful refresh.
Cancellation stops workers without converting an interrupted request into a
successful or terminal result; restart recovery retains its durable operation UUID.

States are `Pending`, `Syncing`, `Retrying`, `Synced`, `Failed`, `Conflict`, and
`Superseded`. Network and service failures use bounded exponential jitter. A numeric
`Retry-After` is a hard lower bound. Missing originals and invalid manifests become
visible permanent failures; optimistic 409 responses become visible conflicts. Only an
outage (no connection, a timeout, 429 or 5xx) retries without limit. Any other
failure is shown as failed after ten attempts, where Try again restarts it. Pull and
metadata refresh failures back off the same way, from five seconds to about eleven
minutes; a complete drain resets them.

At drain start, rows left `Syncing` by a dead process are recovered to immediately
eligible `Retrying` state for the active workspace only. Their operation UUID, payload
and attempt count are retained. This permits idempotent replay after an acknowledged
response was lost without touching another signed-in workspace's journal.

For a conflict the user can:

- keep the server snapshot, superseding the conflicted intent; or
- keep the local edit/move, which appends a replacement operation against the current
  server version and supersedes (but does not erase) the old operation.

Each resolution's local writes commit in one transaction, and a resolution whose
conflict is no longer open does nothing, so a second tap or a retry after a crash
cannot queue a second replacement.

For `EditNode`, the replacement remains sparse and preserves newly fetched unrelated
server fields. If the newly fetched record is archived or deleted, the client retains
that server state, supersedes the local edit and does not create a replacement.

The queue screen exposes retained operations, errors, retry actions, both conflict
choices, and recently applied server changes without blocking another capture.

## Drain triggers

- an in-process coroutine immediately after local save when a session/network exists;
- an in-process drain and unique WorkManager request when Android reports a network;
- a unique immediate request after sign-in;
- a network-constrained periodic 15-minute safety worker.

All paths share a mutex. Printer draining remains independent. Printer support and
physical-output evidence follow the [label printing contract](android-label-printing.md);
passing synchronization tests does not establish printer compatibility.

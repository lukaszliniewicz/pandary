# ADR 0014: Android capture is locally authoritative until acknowledged

Status: Accepted
Date: 2026-08-09
Revised: 2026-08-21

## Context

Garage capture must remain fast through weak Wi-Fi, server maintenance, process
death, and a backlogged AI pipeline. A network-first phone would turn every outage
into lost momentum and eventually into another abandoned organization system.

## Decision

Android commits stable IDs, capture metadata, operations, and media to Room and
app-private storage before reporting success. The append-only operation journal is
the sync authority until the server acknowledges an idempotency key. Media upload is
metadata-first and hash-checked. Active-app draining starts immediately; constrained
WorkManager jobs provide background recovery.

Acknowledgement is an authority transition, not the creation of a peer record. Before
acknowledgement, the local capture and journal are authoritative. After acknowledgement,
the server node/version and server-owned processing state are canonical; Android renders
a cached server projection. A later offline edit is a version-pinned pending command and
an explicitly temporary optimistic overlay, never an independently canonical phone
copy. When the command is acknowledged or rejected, Android replaces or removes the
overlay from the refreshed server projection.

Canonical pulls use an opaque workspace cursor and never erase unsent or retained local
evidence. App-private originals may remain for offline viewing, crop recovery, replay
proof and explicit cross-workspace recovery, but they do not give a synchronized local
capture authority over the corresponding catalogue node.

## Consequences

The phone remains useful offline and can replay after interruption, but Room schema
migrations, operation compatibility, projection freshness and server operational-state
visibility become release-critical. Local search must label its smaller cached corpus
honestly. Processing actions must fail closed when a synchronized record's server run
state is unknown; Android must not infer that a missing local run means the server is
idle. See
[Android synchronization](../android-sync-protocol.md).

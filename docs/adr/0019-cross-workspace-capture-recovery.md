# ADR 0019: Cross-workspace capture recovery is an explicit copy

Status: Accepted
Date: 2026-08-20

## Context

Android can retain finalized captures and their original evidence after the user moves
to another workspace. Ordinary synchronization is intentionally scoped to the active
authenticated workspace, so replaying an old outbox operation would either fail or
silently weaken workspace isolation. Reassigning local or server rows would also erase
their original ownership and provenance.

## Decision

Recovering a capture into another workspace is an explicit, reviewable copy operation,
never ordinary synchronization and never a `workspace_id` reassignment.

- The source capture, media rows and historical outbox remain immutable.
- Android preflights every required original from app-private storage immediately
  before planning and again before future upload. Paths must remain local; the server
  receives only exact hashes, sizes, normalized media types and fresh client upload
  identities.
- The target is authorized solely by the active target-workspace session. Source IDs
  are provenance claims from the retained device, not proof of authorization in the
  source workspace.
- A recovery allocates fresh target batch, operation, entry, node and observation
  identities. The server stores one durable receipt for the target/source-capture pair,
  binds the exact media manifest, rejects identity grafting or conflicting replay, and
  completes only after every expected original is durably attached.
- The Android review surface must hide retained source details by default and require
  the system device credential or biometric before disclosure or submission. Unlocked
  details are cleared on sign-out, workspace change and backgrounding.

The first version includes only complete finalized capture evidence and an explicitly
chosen target location. Processing is forced to `none`. Drafts, missing or duplicate
originals, orphan/generated evidence, old moves, edits, labels, attributes, print work,
processing work and split lineage are excluded.

## Consequences

Workspace isolation and historical provenance remain intact, and retries can be
idempotent without pretending the target record is the original. Recovery requires a
dedicated API, receipt lifecycle, local plan/media tables, a separate dispatcher and a
credential-gated UI. Retained records whose originals are missing remain visible only
through privacy-safe aggregate Queue state and cannot be recovered.

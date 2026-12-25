# ADR 0007: Multi-item review uses immutable evidence and lineage

Status: Accepted
Date: 2026-08-04

## Context

One capture may contain several distinct physical objects, several interchangeable
units of one object type, or several photographs of the same object. Treating each
photograph as a unit overcounts inventory; forcing every mixed photograph into one
record makes the catalogue misleading. Destructive reassignment would also erase why
a record exists and make sync retries unsafe.

## Decision

- An observation remains immutable and retains its original `node_id` as capture
  provenance. A workspace-scoped association links the same observation to additional
  nodes created by an explicit split or merge.
- Several views are evidence for one record. They never imply quantity.
- A model may propose two to 50 distinct item groups. Interchangeable units belong in
  one group with a positive quantity; distinct types become separate groups. The
  proposal is reviewable and cannot create physical records without a user decision.
- A split or merge is one idempotent, optimistic, transactional lineage event. It
  stores ordered source/result membership and immutable snapshots. Source records are
  archived, not deleted. New change, audit, projection, and sync records are emitted
  for every affected node.
- A split shares evidence without copying media or observation rows. Model metadata
  for each result stays proposed; an explicit user title or quantity override becomes
  accepted user data.
- A merge retains the chosen target and archives the duplicate sources. Evidence is
  linked to the target. Non-conflicting metadata may be carried forward with its
  review state; conflicting accepted facts remain visible on the archived source and
  in the lineage snapshot rather than silently overwriting the target.
- Reversal is a future compensating lineage event, never deletion of an earlier event.

## Consequences

The catalogue and embedding projections must read observation associations rather
than only `observations.node_id`. Review queries must ignore archived/deleted source
records while their history remains directly inspectable. Android can consume the
ordinary node changes and effective representative image without duplicating the
original media upload.

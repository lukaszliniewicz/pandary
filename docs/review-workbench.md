# Review workbench and representative media

Pandary treats model output as versioned proposals. Review changes proposal state or
creates a new user-attributed value; it never rewrites the original model artifact or
capture evidence.

## Inbox contract

`GET /api/v1/review` returns current proposals across core fields, typed attributes,
taxonomy values, tags, and book bindings. Each row includes:

- record title, kind, and projected representative image;
- the proposed value, confidence, model/source kind, and creation time;
- the captured name or description when it is a meaningful comparison;
- the originating observation note and up to twenty ordered available evidence assets.

The Web workbench groups these rows by record. Filtering does not hide or mutate the
unselected proposals, and an incompletely reviewed record remains searchable.

## Focus review

Focus review is a keyboard-first workspace for going through records one at a time
with their original evidence in view. It began as the place to finish captures saved
with **Later**: look at the photo, optionally record a voice note (kept on the capture
as evidence) or write a note for the model (used for that classification only), then
classify and move on. It now has three queues: **Later**, **Needs review** (records
with suggestions waiting, whose suggestions are still accepted or rejected in
Suggestions), and **All editable**. Every queue can rename, describe, tag, set
properties, place and split records in line. Titles follow the catalogue: an
unreviewed title proposal, or a title from a book that is only proposed, is shown and
marked as a suggested name.

Focus review reads `GET /api/v1/review/focus`, whose cursor is bound to a database
snapshot through each observation's stored insertion transaction ID. A database
restored onto a fresh PostgreSQL cluster would see those IDs as future transactions,
so `pandaryctl restore` clears them after loading the dump.

## Atomic decisions and edits

`POST /api/v1/review/decisions` accepts one to 100 unique proposal actions. The whole
batch commits or rolls back. It uses a client operation UUID (or `Idempotency-Key`),
so a lost response can be replayed without applying a decision twice.

Supported decisions are:

- `accept`: retain the proposed value as accepted;
- `good_enough`: accept while preserving the reviewer’s less-exacting intent;
- `reject`: make the proposal non-current (or remove a proposed tag binding);
- `edit`: supersede the proposal with a new `source_kind=user`,
  `review_state=edited` value linked back through `supersedes_id`.

Field and tag edits require non-empty bounded text. Attribute edits are validated
against the active definition, including enum, integer, and minimum/maximum rules,
and rebuild their typed search columns. The Web editor receives this type and schema
metadata and renders boolean, number, date, enum, text, or structured-value controls.
Taxonomy and book edits require an existing workspace-scoped taxon or edition
identifier. Every decision records before/after values, reviewer, time, and optional
note. Each affected node is locked once, versioned once, projected once, and emits an
auditable change.

After the transaction, a non-archived node is `ready` only when no current proposal
of any supported type remains. Otherwise it stays `needs_review`. A later model run
cannot replace accepted, edited, or otherwise user-sourced current facts.

The existing single-proposal endpoint uses the same implementation and is also
idempotent.

## Representative images

When no stored selection exists, the catalogue chooses an available image from the
newest observation. Audio, documents, pending media, and quarantined media can never
become a visual representative. A split worker may instead select its generated
crop automatically, while preserving later explicit choices.

`PUT /api/v1/nodes/{node_id}/representative-media` pins an available image attached
to the record, or its own available split crop matching the exact lineage intent.
It requires the current node version and an operation UUID, is idempotent, records
audit/change provenance, and immediately refreshes catalogue and embedding
projections. Passing `null` clears the stored selection and restores the original
image fallback. Every new clear records a version change, including an already-empty
selection, so pending crop work cannot undo it. Choosing an already-current automatic
crop records a manual pin. Exact operation replays return the original response.
Foreign-workspace, unrelated, non-image, and unavailable assets are rejected. A
composite database foreign key prevents cross-workspace references.

Node detail exposes the effective `representative_media_id` and selection source:
`manual`, `automatic`, or `unknown`. The source describes who selected the cover,
not whether the image is an original or a crop. Migration identifies old original
pins as manual; old crop selections retain unknown history because historical
same-value manual choices left no durable record. Web and Android preserve reset
controls for automatic crops and unknown selections. Android retry reconciliation
requires an automatic original (or no image) before accepting a clear as complete.

## Multi-item review and source-photo mapping

The catalogue proposal schema requires every distinct `items` group to have a useful
title. A group may also list one-based `media_indices`. The worker resolves those
indices against the exact filtered media manifest sent in that stage, persists only
available image IDs, and records invalid/out-of-range/audio references as validation
issues. Model-supplied product categories cannot become arbitrary record kinds: only
an active workspace `kind_key` is accepted, otherwise the split safely keeps the
source kind.

The decomposition editor shows the resolved source photographs for each proposed
record. A reviewer may keep the proposal, choose another source image, or use normal
automatic cover selection. `POST /api/v1/nodes/{node_id}/split` independently checks
that every explicit cover is an available image linked through the source record's
immutable observation evidence. It then creates all results, representative-image
bindings, proposal values, evidence links, lineage members, and review decision in
one idempotent transaction. A bad or foreign cover rolls back every result.

A split part may also list its own photos explicitly with `media_asset_ids` (1–50
unique images from the same source evidence). The list replaces the proposal-derived
assignment for that part. Its first photo becomes the part's manual cover when it has
neither a cover nor a crop, the cover still leads when it is not in the list, and the
result's photo order starts with the part's photos while the remaining evidence keeps
its usual order. An unlinked, unavailable or non-image id rolls back every result, and
the request digest covers the list so a changed retry cannot replay an earlier split.

The split lineage event also freezes each result's complete resolved source-media
set, not only its cover. A later rerun targeted at that result sends its selected
views and excludes sibling-only photographs. If an older split lacks this mapping,
the representative image is the safe fallback; Pandary does not silently send every
photo from a multi-item capture to one child.

Each result retains the original observation link even when only one photo is chosen
as its cover. Cover selection is presentation metadata, not evidence deletion.

# Permanent deletion

Deleting a record from the Trash for good is the second phase of the deletion
lifecycle. The first phase ([ADR 0018](adr/0018-reversible-node-tombstones.md)) hides a
record, stops its work and keeps it recoverable until a purge deadline. This page
describes the second phase, which removes its content.

## Who can do it

An owner or administrator, from a normal signed-in web session (cookie plus CSRF).
App passwords, MCP clients and phones are refused, for the erasure and for changing the
Trash settings. Only a record with an **active** tombstone can be erased; a live record
never can. A selection of at most 100 records is erased in one transaction. Emptying the
whole Trash runs in the worker, batch by batch, and reports progress.

Emptying the Trash takes records without an unerased child first, so a box follows when
its contents are gone. A box stays while something that is not in the Trash is inside it,
at any depth, and so does every box around it. The preview counts these as `blocked` and
leaves them out of the counts and the digest. An explicit selection of such a record is
refused with 409. Automatic emptying follows the same rule for records that are due, and
starts no job when nothing can go.

`trash_auto_empty` is off by default. When an owner or administrator turns it on, the
maintenance process queues records whose `purge_after` has passed, in batches, and the
worker erases them. Trash settings are read by every member and changed only by an owner
or administrator.

## What goes

A registry in `domain/erasure_registry.py` records one decision for every table in the
schema: `delete`, `blank` (with the exact columns) or `keep` (with the reason). A unit
test fails when a model table has no decision. In outline:

- **Deleted:** the record's values, tag links, collection memberships, document revisions
  and search projection, embeddings and their build rows, transcription jobs, proposals,
  book bindings, observations and media that nothing else uses, metadata assertions
  about the record, processing runs that worked only for it with their stages and
  artefacts, passive work, and the evidence artefacts of its tool runs. Evidence that
  the record removed earlier is found through its `evidence_removed` history and erased
  too.
- **Blanked in place:** the `nodes` shell (name, description, properties, parent,
  photo order, representative photo, plus `purged_at`), printed page snapshots and
  error text on print jobs, driver diagnostics on print attempts, ingestion titles and
  summaries and entry text, reclassification before/after snapshots, replay receipts,
  queued outbox payloads and their last error, tool arguments and failure text, and
  lineage snapshots and notes, and the captured text of evidence that a kept
  history row pins only by its identifier.
- **Append-only history:** `change_events.changed_fields`, `audit_events.detail` and
  `containment_events.reason` keep their rows but lose that one column. The database
  guards allow exactly that single-column blank, and only inside a transaction that
  has set `SET LOCAL pandary.erasure = 'on'`. A `DELETE` stays refused, and so does any
  other update.

`provider_invocations` stay for the cost figures. Each erased record gets a
`change_events` row with `operation = purged` and no fields, and each batch gets one
`node.purged` audit event with ids and counts only.

A stored answer to an earlier request (a replay receipt) loses what describes the erased
record. Repeating a request about that record then gives `410 deleted_for_good`; a
request about another record, such as a capture batch or a move out of an erased box,
still gets its answer.

## What stays

- The `nodes` row as an empty shell, because containment, lineage, reclassification and
  capture-recovery history point at it. The tombstone stays too.
- Counts, prices, ids and times. Lineage member rows and event identities stay, with
  their quoted snapshots and notes removed.
- Workspace vocabulary: categories, property definitions, place types and collections.
  A collection is a person's own grouping and does not disappear because its last
  record was erased. Tags are different: there is no tag screen where a tag is kept on
  its own, so a tag that no surviving record uses is removed.
- Shared bibliographic authority (book work, edition, identifier, contributor) even
  when the erased record's binding was its only user. A book edition can be shared and
  is not owned by one catalogue record.
- Media and evidence that another record still uses, also when that record is itself in
  the Trash. A purged shell is not a surviving record: owners and links whose node is
  purged do not count as outside use.
- A photo that somebody uploaded again for a record that does not hold it yet. Nothing
  links an upload to the attachment it became, so an unexpired upload keeps the file when
  it was committed after the file was last attached or removed, or when the file was
  uploaded more often than it was attached or removed. An upload for an erased record's
  own entry does not count. Maintenance removes the file, with any renditions made
  meanwhile, once those uploads have expired and no record uses it.
- A media-only embedding is part of the media and goes with it; only an embedding of a
  surviving record keeps its media.
- A retired record code and a revoked label. The code row reserves its unique code key
  forever and the allocator also skips any taken key, so neither an automatic nor a
  custom code is handed out again. The label is detached from the record and revoked,
  so its printed sticker resolves to nothing instead of to another record.

## Backups

**Old backups still contain the data until they are gone.** Erasing a record does not
rewrite backups, exports or other computers.

The media tree carries an erasure ledger at `.erasures/ledger.jsonl`, one line per
erasure with its id, workspace, time and record ids, never a name. Because it is inside
the media tree, every backup contains it.

With [Docker Compose](server-installation.md#back-up-and-restore) you restore into an empty
installation, whose only ledger is the one in the backup. Records deleted for good after that
backup are back and have to be deleted again. The same is true of `pandaryctl` on a new
machine. On a machine where Pandary is installed, `pandaryctl restore`:

1. reads and validates the ledger of the installation as it is now, before stopping
   any service or taking the safety backup;
2. restores the backup, then writes the union of both ledgers back;
3. after the database is restored, and before any service starts, replays the ledger
   with `python -m pandary.admin erasures apply --ledger ... --expect-entries N`,
   which erases every record the ledger names that still exists, **also when it is
   live in the restored copy**. A surviving child of an erased record moves to the
   nearest parent that stays, with a containment event.

The replay has three modes. A manual restore is `restore`, an upgrade replays before
its new services start, and every automatic path back (a failed upgrade, a failed
restore of the safety backup, a key-recovery restore) is `rollback`. A failed
`restore` or `upgrade` replay stops the operation. A `rollback` only prints a loud
warning and carries on, because its paired backup was taken minutes earlier with
services stopped and bringing the server back matters more.

The controller counts the valid entries and passes that number as `--expect-entries`; a mismatch, a
missing ledger or an unreadable one is an error, never "0 entries".

A damaged or incomplete last ledger line is a torn append: it is skipped with a warning.
Any other damage stops a manual restore before anything is replaced, with a message
saying how to continue without it; `pandaryctl restore --repair-ledger` instead keeps
every readable line of a damaged current or backup ledger. During a rollback the
controller keeps a copy as `ledger.jsonl.damaged-<UTC time>`, keeps every readable line
and continues. A new
computer has only the ledger that came with the backup, which is exactly the record of
what that backup must not resurrect.

Before a manual restore, pending erasures are finished in the running release when it
knows the command, so their records reach the ledger too. A manual restore also moves
every active Trash purge deadline at least seven days ahead, so automatic emptying
cannot erase records that somebody took out of the Trash after the backup was taken.

## Exports and phones

Other people's exports and phones are outside its reach. An export taken earlier, a
phone's cache, or a copy of the media directory keeps what it holds until its owner
deletes it; the server cannot recall those copies. The sync feed delivers the `purged`
change event. A phone that does not know that operation treats it as an ordinary node
change, hydrates the record, receives `404`, and keeps its local missing/tombstone
marker instead of inventing a live record.

## Media files

The deletion transaction writes an `erasures` row with the media keys and an
`erasure.finish` outbox event. The worker then:

1. appends the ids, workspace and time to the ledger, flushes and fsyncs it, never a
   second line for the same id;
2. removes each file only after checking again, under the same advisory locks an
   upload or a derivative takes for the same workspace and bytes, that no
   `media_assets` row uses the key;
3. marks the erasure finished and forgets the keys.

A daily sweep in the maintenance process removes files under
`workspaces/*/originals|derivatives` that no row names and that are older than seven
days, at most 1,000 per run. It only looks at folders of workspaces this database knows.
When more than five files of a workspace, and more than a tenth of them, have no row, it
removes nothing there: a database that does not belong to these files must not empty the
disk. It logs the workspace id and both counts, and `doctor` shows the number of files
held back as `media_files_held_back`. It reads the referenced keys first, takes the
upload locks only for files that no row names, checks again under those locks, and
commits every small batch in sorted key order, so a large media tree cannot exhaust the
lock table, deadlock or block uploads for the length of the sweep. It never follows
links and never leaves the media root. A failing batch does not end the sweep.

The same maintenance process finishes any erasure that has stayed pending for more than
an hour, which covers an `erasure.finish` delivery that ended as a dead letter; the
database deletion is already committed, so finishing later is always right. It also
re-queues a Trash job whose run event was lost, at most three times before failing it,
and releases media that were kept only for an upload that has since expired. `doctor`
reports pending erasures, including those older than a day, through the API smoke
output.

## Deliberately retained content

The integration marker test writes a marker into the record's content, erases it, and
searches every text, JSON and byte column of every table. A few kept rows can still
contain it, and each is listed in the test with its reason:

| Table | Why it stays |
|---|---|
| `book_works`, `book_editions` | shared bibliographic authority is not owned by one record |
| `collections` | a person's grouping stays after its last record goes |
| `saved_views` | a person's saved search is workspace-wide |
| `node_codes` | a retired code reserves itself so it can never be reissued |

## Verification

- `test_erasure_registry.py` checks that every table has a decision and every blanked
  column exists.
- `test_erasure_integration.py` builds a record with a photo and derivative, notes, a
  recording with transcript, two document revisions, tags, properties, a label, a code,
  a printed label, processing stages and artefacts, embeddings, a reclassification
  snapshot, tool evidence and a split with a shared photo. It erases it through the
  API, then searches every column of every table for the marker, checks the sibling and
  another workspace are unchanged, runs the file cleanup, repeats the erasure, and
  exercises the restore race, the upload race and the ledger replay.
- The controller tests in `deploy/production/tests` cover the restore-side ledger
  handling.

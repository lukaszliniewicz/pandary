# ADR 0020: Catalogue commands, container capability and record codes

Status: Accepted
Date: 2026-12-01

## Context

People organise a home catalogue by talking about it: "rename the small room to
Office", "put the cables from box 12 into the blue bag", "the backpack is a container
now". Three gaps made this impossible or awkward.

- **MCP clients could not edit anything.** Every catalogue change outside review was
  a separate REST route (PATCH, move, archive, tags, taxons, attributes, collections),
  each with its own guard, and the integration policy denied all of them. A useful
  reorganisation ("create a box, move twelve things into it, give it a code") needed
  many calls with no atomicity.
- **Whether a record is a container depended on its kind only, and was decided
  three ways.** `/locations/tree` used `is_structural OR suggests_children`, search
  scopes and `/locations/unassigned` used `is_structural`, Android moves used
  `is_structural`. A photographed bag, bookcase or toolbox recorded as an Item could
  hold children (ADR 0003 allows it) but never appeared as a place, and Android could
  not move anything into a Box.
- **Label codes are machine codes.** `labels.human_code` (`8P7K2-MQ4S1-H`) is a pure
  function of the QR token on the server and on Android, and Android rejects a label
  whose code does not match its token. It cannot become an editable friendly code.
  It is also tied to one physical sticker: replacing a damaged sticker would change
  the code a person wrote on the box.

## Decision

### Catalogue commands

Direct edits are implemented once, as command functions in the domain layer that
validate, write values, bump the node version and record change/audit events without
committing. Existing REST routes call them, and a batch endpoint,
`POST /api/v1/catalogue/commands`, applies 1-200 commands in one transaction:

- one caller-supplied `operation_id` makes the whole batch replay-safe;
- all referenced nodes are locked in UUID order before the first command runs;
- `expected_version` is optional per command and refers to the version the caller
  read before the batch;
- a failure rolls back every command and reports the failing index, operation, node
  and reason;
- `dry_run` executes and rolls back, returning the same receipt;
- nodes are addressed by UUID, `code:<code>` or `ref:<name>` for a record created
  earlier in the same batch;
- projections run once per touched node at the end, and renaming, re-kinding or
  re-coding a node with children reprojects its subtree, because descendants carry
  its name in their breadcrumbs.

Integration passwords reach commands through a new `catalogue:write` scope that
allows only this endpoint. The individual REST routes stay web-only.

### Container capability

`nodes.holds_items` records that a particular record holds other records, independent
of its kind. The single server predicate is

```text
is_container = holds_items OR kind.suggests_children OR kind.is_structural
```

and every server read, web picker and Android destination uses it. Promoting a bag
keeps its kind, category, properties, evidence and identity. Changing kind remains a
separate, explicit action. A record that still has live children cannot be demoted
unless its kind already makes it a container. Moving into a record that is not a
container is rejected unless the command explicitly promotes the destination.
Promotion through a move or a create assigns an automatic code exactly as promoting
the record directly does. The same kind rules apply to the web's record PATCH: a kind
change that would leave live children inside a non-container is refused, and books
and documents change kind only through review. The batch also refuses archived
destinations and parents; the REST routes that phone sync uses keep accepting them, so
an offline move made before the archive still lands.
`is_structural` keeps its narrower meaning (a fixed place such as a room or shelf) for
the Items/Places search scopes.

### Record codes

A **code** is a short, workspace-unique, human-facing reference for a record: `12`,
`box_3`, `spare_cables`. It belongs to the record, not to a sticker. Labels remain
physical markers with an immutable token and machine `human_code`; new print jobs
also print the record's code.

- Codes are compared after NFKC normalisation and case folding. Allowed characters
  are letters, digits, `_`, `-` and `.`; whitespace becomes `_`; at most 40
  characters. Strings that look like a label payload, UUID or machine label code are
  rejected.
- Allocation is server-side and race-safe: `number` takes the next workspace number,
  `prefixed` takes the next number for a prefix (`box_1`, `container_1`), and a custom
  code that is already taken gets the next free suffix (`spare_cables2`, `box2_2`)
  unless the caller asks for an exact code.
- A replaced or cleared code becomes a former code. Former codes keep resolving to
  the same record and are never allocated again.
- The workspace chooses the default style and whether new containers receive a code
  automatically.
- Android displays and prints server-assigned codes. Offline allocation is not
  supported; an offline-created container receives its code when it syncs.

## Consequences

- REST handlers become thin wrappers around command functions, so web and MCP edits
  share validation, events and projection rules.
- Breadcrumbs, catalogue results, node detail and print snapshots carry codes. Exact
  catalogue search matches current and former codes.
- Existing labels, tokens, print jobs and QR payloads are unchanged.
- Offline code ranges for Android, MCP label printing, vocabulary administration over
  MCP and web bulk selection are later work, not implied by this record.

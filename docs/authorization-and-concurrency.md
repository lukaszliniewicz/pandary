# Authorization, isolation, and concurrency contract

This document defines the server contract for Pandary's trusted self-hosted,
multi-user deployment. It applies equally to browser-cookie, mobile-bearer and integration-bearer
clients unless a section says otherwise.

## Authentication and authorization responses

- `401 Unauthorized` means no usable session exists. Expired or revoked sessions,
  revoked registered devices, inactive accounts or memberships, and invalid access
  credentials all use this boundary.
- `403 Forbidden` means the authenticated account cannot perform the operation. This
  includes role failures, a required password change, a missing browser CSRF token,
  and execution through a tool policy that does not grant the requested tool.
- Resource endpoints return `404 Not Found` when an identifier does not belong to the
  principal's workspace. A real identifier from another workspace must be
  indistinguishable from an unknown identifier.
- A sync cursor that is unknown or belongs to another workspace returns the same
  `400` body: `{"detail":{"code":"invalid_sync_cursor"}}`.

Authentication selects exactly one membership and workspace for the session. The
workspace is taken from the authenticated server-side session, never from a request
body, query parameter, mobile operation, or model/tool output.

Authenticated requests may additionally send `X-Pandary-Workspace-Id` with the
workspace UUID that owns their intent. The server compares it with the authenticated
session before touching that session or executing the route: a mismatch returns `409`
with `detail.code` equal to `workspace_context_mismatch`; malformed UUIDs return `422`.
The header never selects a workspace or grants access. Omitting it preserves existing
clients. Browser capture sends it on each batch and media request so a cookie switch
cannot relocate a queued capture into another workspace. Returning to its workspace
replays the original operation and upload IDs.

## Roles

| Capability | Member | Admin | Owner |
|---|---:|---:|---:|
| Browse, search, capture, edit, move, review, label, and request processing | Yes | Yes | Yes |
| Read shared printing configuration and ordinary activity | Yes | Yes | Yes |
| Configure providers, models, embeddings, processing profiles, tools, and printers | No | Yes | Yes |
| Read members, sessions, devices, and identity audit history | No | Yes | Yes |
| Create, reset, activate, or deactivate ordinary members | No | Yes | Yes |
| Create or manage administrators | No | No | Yes |
| Change or deactivate the owner membership (ownership only moves by a transfer) | No | No | No |

Ordinary authenticated mutations accept a bearer-authenticated mobile request or
a browser request with a matching CSRF cookie/header pair. Integration requests also
require a granted scope and an explicitly allowed route. Accounts that must change
their temporary password can access only the raw authentication/password lifecycle
until the change succeeds.

### Integration credentials and browser approval

Integration sessions carry a stable bearer credential, a fixed workspace, expiry
and one or more scopes. `catalogue:read` is mandatory; `capture:write`, `catalogue:write`,
`processing:run` and `review:write` are granted separately. Route
templates are checked against a deny-by-default allowlist before ordinary endpoint
authorization. A missing scope or unlisted operation returns `403` with
`detail.code` equal to `integration_scope_required`. An integration credential in
a browser cookie is rejected. Account/password readiness, workspace activity and
membership remain live authorization requirements on every request.

Only an authenticated, password-ready browser can list, issue and revoke its own
workspace's credentials through `/api/v1/integrations`; mutations require CSRF.
Account locking and issuer-session revalidation prevent logout, password reset or
deactivation races from issuing a usable credential after revocation. Existing
session revocation and account lifecycle operations apply to integration sessions.

`GET /api/v1/shared` and `GET /api/v1/shared/photos/{number}` are open to whoever holds
the secret of a [shared link](share-links.md). They ignore any session. Each request
checks again that the link has not expired, that its record is neither archived nor
deleted, and that whoever made it is still an active owner or administrator.

The public `/api/v1/integration-authorizations` start/poll endpoints support an
explicit browser consent flow. Start returns a client-held candidate secret, a
human confirmation code and a canonical verification link. The server retains only
digests. Browser approval locks the account and request and activates that same
candidate once. Concurrent or repeated approvals by the same account/workspace do
not create another credential; conflicting actors or decisions fail. Polling never
returns a new raw secret. Pending requests last ten minutes; issuance and polling
are bounded. Credential and authorization responses, including client errors, use
`Cache-Control: no-store`. See [integration access](integrations.md) for client
recovery, storage, limits and the complete permission contract.

### Passwordless phone pairing

An already authenticated browser may explicitly issue a `POST /api/v1/auth/pairing-grants`
capability with CSRF protection. The server returns the raw 32-byte URL-safe grant once,
along with its 90-second expiry, account/workspace display metadata, canonical origin,
and installation identity. Only a domain-separated digest is persisted. Reissuing for
the same issuer session revokes its previous outstanding grant; the issuer may also
revoke a grant explicitly.

`POST /api/v1/auth/pairing-grants/redeem` is the only public grant operation. It accepts
the grant, exact server installation identity, and mobile `DeviceInput`, and atomically
creates the normal mobile access/refresh session while consuming the grant. Redemption
checks the canonical origin, server instance, issuer session and device, account and
membership activity, and the account password-change timestamp captured at issuance.
Invalid, expired, replayed, cross-instance, and revoked grants share a generic `401`
response. Anonymous redemption is bounded per stored grant and by the client-network
counter it shares with password sign-in and bootstrap, both kept under keyed digests; no
raw grant or source address is stored in audit details or logs. Password changes explicitly
revoke outstanding grants, while logout, device revocation, membership deactivation,
and account deactivation make them unredeemable through the same issuer/activity checks.

### Second-factor sign-in

An account with a confirmed second factor cannot obtain a session from its password
alone. `POST /api/v1/auth/login` verifies the password as before, then answers `403`
with `detail.code = second_factor_required` and a signed five-minute challenge. The
challenge is bound to the account, `client_kind`, issue time and a digest of the
account password-change instant and the factor's creation identity, and is accepted
only on its own client kind with any authentication key in the keyring. A password
change, password reset, disabling the factor or replacing it invalidates the
challenge.

`POST /api/v1/auth/login/second-factor` locks the account, rechecks that it is active
and that the challenge still matches, then accepts either a six-digit RFC 6238 code
with one 30-second step of tolerance or a recovery code. A TOTP step is accepted only
when greater than the factor's `last_used_step`, updated under a row lock, so a code
works once under simultaneous requests; confirmation uses the same watermark, so the
code that enabled the factor cannot sign in again. Recovery codes are marked used
under the same account and row locks. Recovery codes are stored as SHA-256 digests
over a domain string, the account id and the normalised code, independent of the
authentication key ring. A wrong TOTP code counts on the shared network counter and
on a per-account `second_factor` counter; five wrong TOTP codes within 24 hours block
TOTP codes for one hour, with no known-device exemption. The count survives the end
of a block inside the window, so the next wrong code blocks again immediately; only
a valid code clears it, and a newly created factor starts without the old block. A
wrong recovery code counts only on the network counter, so it can neither start nor
prolong an account block. Recovery codes remain accepted while TOTP codes are
blocked, and input that is neither six digits nor a well-formed recovery code gets
the blocked response while blocked. Each block start emits one
`identity.second_factor_blocked` audit event with the client kind or purpose and no
secrets. Errors use `detail = {code, message}` and blocked responses include
`Retry-After`.

The `/api/v1/auth/second-factor` management routes use the same authenticated
principal and CSRF or bearer rules as password change, and integration app passwords
are denied by the route allowlist and an explicit check. Wrong current passwords use
the password-change counter; wrong TOTP codes use the `second_factor` counter and
count on the network counter as sign-in does, while wrong recovery codes count only
on the network counter. Password changes and password resets do not clear or shorten
an existing `second_factor` block. Successful enabling, disabling, recovery-code
replacement and recovery-code use emit `identity.second_factor_*` audit events
without secrets. Enabling the factor leaves existing sessions, pairing grants and
named app passwords valid.

Every other way to obtain access remains safe with the factor on. Workspace switching
requires an existing authenticated session. Pairing grants require an authenticated
issuer session and still check the password-change timestamp. Mobile refresh rotates
an existing mobile session. Integration credentials require an authenticated browser
issuer or the separate app-password approval flow. Bootstrap only creates the first
account. Workspace and operator password resets change the password and revoke
sessions or grants, but leave the factor queried at the next sign-in. The password
login client in `mcp_auth/login.py` cannot answer a second-factor challenge and
refuses with a clear instruction to use an app password.

### Workspace ownership and account deletion

A workspace has exactly one active owner membership. A partial unique index on
`workspace_members` enforces it for rows with role `owner` and no revocation, and
`workspaces.owner_account_id` always names that membership's account. Ownership
transfer is available only to the current owner and only to an active administrator
of the same workspace whose account is active and does not have to change its
password. The former owner becomes an administrator. Both membership versions
increase together. Sessions stay valid because the role is read from the membership
on every request.

Both sensitive actions confirm the current password and, when a confirmed second
factor exists, an authenticator or recovery code. A missing code is `403` with
`detail.code = second_factor_code_required` after the password succeeded. App
passwords cannot reach either route.

Transfer takes the network failure counter first, as sign-in, second-factor,
pairing and deletion do. It then takes the two account advisory locks in
account-id order. Password confirmation follows with the network counter again,
the password counter, and the caller's account row. The transfer then locks the
workspace row, the two membership rows in id order, and the two account rows in
id order. Account and workspace rows are locked in a mode that does not block
foreign key checks from ordinary inserts. A stale
`expected_membership_version` returns the normal `version_conflict`.

Account deletion takes the account advisory lock and account row, then its
memberships, sessions, devices, print agents and print jobs. Sessions precede
devices because refresh locks them in that order. Print agents precede jobs
because a print claim does.

Account deletion refuses while the account owns any workspace, active or not, with
`409` and `detail.code = account_owns_workspace`. It empties the account instead of
deleting the row: the address and name are replaced, the password becomes
unusable, and private credentials and memberships are removed. Devices are kept
as revoked rows without a name and with a new installation hint. Their ids stay,
because history refers to them, so the audit can show that a later account signed
in on the same phone. Historical rows keep a reference to the account id without a
name. Audit events stay append-only and
keep the id, never the old address or name.

### Permanent deletion

Permanent deletion is narrower than ordinary administration. It requires an owner or
administrator in a normal signed-in web session (cookie authentication, web client
kind, CSRF); app passwords, MCP clients and phones are refused even when the account is
an administrator. It applies only to a record with an active tombstone, never to a live
record, and at most 100 records in one request. One transaction locks the `nodes` rows in
id order, consistent with the node command order, rebuilds the plan and compares its
digest with the confirmed preview; a restored or edited record changes the digest and
the request is refused with `erasure_preview_changed`. A whole-Trash request runs in
the worker, batch by batch.

Trash settings are readable by every member and writable by owners and administrators.
See [permanent deletion](permanent-deletion.md).

## Workspace isolation rule

Every table carrying `workspace_id` is selected, joined, updated, and deleted with an
explicit predicate for the principal's workspace. This applies to parent resources
and dependent rows such as media attachments, metadata values, bibliography links,
processing stages and artifacts, model capabilities, tool grants, print attempts,
and catalogue projections.

Background work receives the workspace from the persisted outbox event and must match
both that workspace and the payload identifier when loading its aggregate. It must not
infer a workspace from an untrusted payload ID. Search documents, embeddings, review,
activity, generic jobs, print jobs, and sync feeds use the same boundary.

## Optimistic versions

Mutable shared records expose a positive integer `version`. A client must send the
version it read as `expected_version` (or the documented `expected_node_version`) for
a change. The server locks the row, compares versions, applies the mutation, and
increments the version in the same transaction.

On a stale write the server returns:

```json
{
  "detail": {
    "code": "version_conflict",
    "expected_version": 3,
    "current_version": 4
  }
}
```

The contract currently covers:

- nodes and node-owned metadata, taxonomy, tags, book bindings, moves, archive state,
  and label binding;
- shared book works and editions;
- workspace memberships;
- mutable provider drafts and model capability declarations;
- printer profiles and the workspace printing policy.

Provider/model probe, discovery, activation, and retirement operations use database
row locks and update the affected versions because they change health or lifecycle
state. Active provider configuration is immutable; replacement is a new record.
Model-role, processing-profile, embedding-model, tool-policy, and label-template
configuration uses immutable revisions and an explicitly locked activation step
instead of in-place edits.

Append-only observations, immutable original media, audit/change events, processing
artifacts, and print attempts are not edited in place. Idempotency keys protect the
capture and queued-operation paths that may be replayed. Review decisions and
processing retries lock their current rows. Print claims use bounded leases and
attempt identifiers; an uncertain hardware result remains `outcome_unknown` and is
never silently retried.

### Client recovery

After `version_conflict`, a client must reload the current representation, show or
merge the competing changes where appropriate, and submit a deliberate new mutation
using the new version. It must never retry a stale body automatically as an overwrite.
Offline operation logs retain their original operation and idempotency identifiers;
conflict resolution is a new operation.

## Canonical sync cursor

`GET /api/v1/sync/changes` accepts an optional opaque UUID `after_cursor` and returns
an ordered page with `next_cursor` and `has_more`. Change-event sequence numbers are
internal and are never exposed. The cursor identifies an append-only event only
inside the authenticated workspace:

- omit `after_cursor` to begin the retained feed;
- persist `next_cursor` only after the page is durably applied locally;
- when a page is empty, `next_cursor` repeats the supplied cursor (or is `null` for an
  empty initial feed);
- while `has_more` is true, request the next page immediately;
- treat `invalid_sync_cursor` as a resynchronization requirement, not as permission to
  guess or inspect cursors.

Pages follow commit order. Each event is stamped at commit time, under one lock, by a
deferred trigger, so an event that commits after a later-inserted one has been served
is still delivered. The cursor is a per-event alias (`cursor_id`), not the event ID.
A migration or a restore can regenerate every alias, which makes each outstanding
cursor invalid once and sends every phone back to the start of the feed. A cursor
cannot be used to learn whether an event exists in another workspace.

## Verification anchors

- `services/api/tests/test_authorization_contract.py` checks every API operation for
  authentication, mutation CSRF/bearer boundaries, and administrator-only route
  families.
- `services/api/tests/integration/test_identity_workflow.py` exercises two users,
  browser and mobile clients, roles, revocation, refresh replay, password lifecycle,
  throttling, audit records, and membership conflicts.
- `services/api/tests/integration/test_workspace_isolation.py` uses real identifiers
  across every resource family and asserts IDOR denial, list/search/feed isolation,
  identical invalid-cursor behavior, and background-event workspace enforcement.
- Catalogue, bibliography, provider, printing, and processing integration suites
  exercise stale writes, row-locked lifecycle transitions, idempotency, and durable
  queue behavior.

## List pages

Lists that can grow without bound take `cursor` and `limit` (1 to 200, default 50)
and return `next_cursor`, `has_more` and a `total` counted by the database, never
from the returned rows. This covers Trash (`/nodes/deleted`), identity sessions and
devices, the corrections queue, processing runs, transcription history and the job
ledger. Rows run newest first by creation time, with the row id breaking ties, so
equal timestamps never repeat or skip a row. The cursor is an opaque position: a
malformed one returns `422`, and a deleted anchor row does not break continuation.

The job ledger pages outbox events and processing runs together: both tables
continue after the same position. The review inbox keeps its confidence order and
`pending_count`; its cursor carries the confidence, time and identifiers of the last
suggestion, so all seven sources continue from the same place. Sessions and devices
accept `active_only=true` for counts of unrevoked records.

## Audit continuation

`GET /api/v1/activity` accepts an optional `cursor` event UUID and returns
`next_cursor` while older events remain. The anchor is resolved only in the current
principal's workspace, with the requested subject filter. Equal timestamps continue
by descending UUID; missing, foreign or filter-incompatible anchors return `422`
without exposing existence. `cursor` and legacy `before` cannot be combined.
The existing `before`/`next_before` fields remain compatible but their timestamp-only
continuation can skip equal-time rows; new clients should use `cursor`/`next_cursor`.
A removed anchor requires a fresh initial read. The cursor is navigation input and
never selects tenancy. Continuation is a live ordered view, not a historical snapshot.

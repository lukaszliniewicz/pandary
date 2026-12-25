# Integration access

Pandary app passwords are named integration bearer tokens. Each belongs to one
account and one workspace, has explicit permissions and expiry, and can be revoked
independently. They let MCP clients connect without retaining an account password
or competing over a rotating refresh token. Clients can connect directly over
Streamable HTTP or use the local stdio adapter. Pandary does not provide an OAuth
authorization server.

## Connect and manage a client

Open **Account → MCP & integrations** to create an app password. Give each client
a recognizable name, permissions and expiry. The raw secret is shown only in the
creation result and is masked until revealed; the list never returns it.

For HTTP, use the server URL displayed in the account screen:
`https://your-pandary.example/api/v1/mcp`. Select Streamable HTTP in your client
and use the app password as its bearer token. Disable OAuth when the client offers
that option. No local adapter or login command is required. Keep the secret in the
client's private credential settings or process environment, never in the URL or
repository configuration. See [MCP connections](mcp.md#connect-over-http) for Codex
and OpenCode examples.

For local stdio, run `pandary-mcp-login --server URL --workspace SLUG --name NAME`
and enter that app password at the private prompt. The CLI validates the server, account,
workspace and expiry before storing it. The generated app password authorizes
the client directly. `--token` remains an explicit alias for this default flow.
Permissions and expiry come from the app password created in the account screen.

For optional browser setup, add `--browser` to create a new credential through
approval. Check the code against the terminal, then inspect the account, workspace,
permissions and lifetime before approving. `--no-browser` selects this same setup
with a printed link for another device. Browser setup defaults to read-only;
`--permissions processing` selects processing and review, `--permissions organise`
adds catalogue editing, `--permissions full` selects every permission, and `--expires-in-days`
selects a lifetime within the server's configured maximum. These options apply
when creating a credential through browser setup.

The account screen lists the current workspace's credentials, their permissions,
expiry and last use. Active credentials appear first in the bounded 1000-entry
list. Last use is updated on the server's authentication-touch
interval, not on every request. Revoke an unused or compromised credential there.
Password changes, password resets, account deactivation, membership revocation and
session revocation invalidate the corresponding integration sessions. Re-enabling
an account does not restore a revoked credential. Integration tokens cannot change
their workspace, create more credentials or manage account security.

The ordinary `/api/v1/identity/sessions` page keeps browser and mobile kinds
by default. API clients can
request `include_integrations=true` to include integration sessions. The account
screen's separate app-password list provides their names and permissions.

To renew an HTTP connection, create a replacement app password, update the client's
private credential or environment, and reconnect. For local stdio, stop MCP processes
holding the credential file, run setup again using the same `--credentials PATH`,
and reconnect them. Revoke the old credential after the replacement works; replacing
a client credential does not itself revoke the old server key.

## Permissions

| Scope | Allows |
|---|---|
| `catalogue:read` | Catalogue, evidence, relevant metadata, processing status, review and passive-work reads. Required for every credential. |
| `capture:write` | Uploading and finalizing captures, including upload/batch status, and adding later evidence (photos, recordings, notes) to an existing record. Default or pinned processing also needs `processing:run`. |
| `processing:run` | Starting, retrying and cancelling processing or transcription, retrying jobs, and claiming, renewing, releasing or submitting passive work. |
| `review:write` | Explicitly accepting, editing or rejecting proposals, and saving document corrections. |
| `catalogue:write` | Organising and editing records through catalogue commands: creating records and places, renaming, describing, moving, making a record a container, changing kind, codes, properties, tags, categories, collections, label marking, archiving, and reversible deletion and restoration. |

Account membership and role checks still apply. The API enforces the route allowlist
before endpoint execution; MCP client hints do not grant access. The HTTP MCP
endpoint validates the app password on every request and runs tools through those
same REST routes with request-specific credentials. Catalogue editing reaches the
server only through the batch command route, so the individual edit routes used by
the web app stay denied. Unlisted routes, including configuration writes, category,
kind and property administration, and account administration, are denied even when
all scopes are present. Existing credentials gain neither capture nor editing
permission. Select them explicitly when creating a replacement. Processing permission can invoke
configured providers or delivery endpoints. Submission does not accept proposals;
review permission is a separate choice in the account form.

## Storage, approval and recovery

The server stores a keyed digest of the credential, never its raw secret. The CLI
stores the stable secret and non-secret credential metadata in a bounded, owner-only
file using atomic replacement. It rejects symlinks and files accessible to other
users. Integration files have shared read locks; provisioning takes an exclusive
lock. Existing legacy rotating-session files retain exclusive lifetime locking.

Browser requests expire after ten minutes and are bounded by source and global
issuance limits. The client generates no redirect target: verification URLs come
from the server's configured browser origin, and the CLI rejects a different origin.
The raw credential is never included in the URL or confirmation code.

Before opening the browser, the CLI saves the candidate secret privately in a
sibling `.pending` file. Approval activates that same secret in one transaction.
Polling returns state and metadata, so repeating a lost reply cannot mint another
key. Re-running setup with matching options resumes the request. If the approval
window has elapsed, the CLI first checks whether the candidate is already active
and recovers it when possible. An unapproved expired request must be started again.

The default server lifetime is 365 days and the maximum is 3650 days. If you run the API
yourself, from source or with the systemd examples, you can change them with
`PANDARY_INTEGRATION_TOKEN_DEFAULT_LIFETIME_DAYS` and
`PANDARY_INTEGRATION_TOKEN_MAX_LIFETIME_DAYS`; the default must not exceed the maximum.
An installed server uses the defaults, because `pandaryctl` does not accept these keys,
and the development `compose.yaml` does not pass them on.
Downgrading the integration migration deletes integration sessions to restore the
older session constraint, while preserving ordinary web and mobile sessions.

Code responsibilities are separate: `identity.integrations` owns policy, issuance
and browser decisions; HTTP adapters own authentication, CSRF and response schemas;
`mcp_auth` owns client setup, approval polling and secure pending storage;
`mcp_credentials` owns retained credential validation and process locking. Domain
services leave commit ownership with their callers.

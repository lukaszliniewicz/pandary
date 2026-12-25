# Local user administration

`pandary-admin users` manages server accounts through the configured PostgreSQL
database. It works without a signed-in browser, including when an owner has forgotten
their password. Access belongs to a trusted server operator who can read the server's
protected configuration. It does not add a remote recovery endpoint.

## Choose the entry point

An installed production release exposes:

```sh
sudo pandaryctl users list
sudo pandaryctl users create person@example.org --workspace home --role member
sudo pandaryctl users reset-password owner@example.org
sudo pandaryctl users reset-second-factor owner@example.org
sudo pandaryctl users disable person@example.org
sudo pandaryctl users enable person@example.org
sudo pandaryctl users delete person@example.org --confirm person@example.org
sudo pandaryctl workspaces transfer-ownership home person@example.org
```

With [Docker Compose](server-installation.md#docker-compose-behind-your-own-proxy), run the
same commands through the API image, in the folder with `compose.yaml`:

```sh
docker compose run --rm api pandary-admin users list
```

For a development installation, use `pandary-devctl` in place of `pandaryctl`.
Both controllers use the installed API image and protected runtime configuration;
the installed release must contain these commands. Lifecycle options such as
`--dry-run` are not user-command options.

From a source checkout with the intended database configuration selected:

```sh
uv run --locked --all-packages pandary-admin users list
uv run --locked --all-packages pandary-admin users create person@example.org \
  --workspace home --role admin --display-name "Example person"
uv run --locked --all-packages pandary-admin users reset-password owner@example.org
uv run --locked --all-packages pandary-admin users reset-second-factor owner@example.org
uv run --locked --all-packages pandary-admin users delete person@example.org \
  --confirm person@example.org
uv run --locked --all-packages pandary-admin workspaces transfer-ownership home \
  person@example.org
```

List output includes account UUIDs and workspace UUIDs/slugs. Replace `home` with
the intended workspace. Creation requires an existing active workspace and accepts
`member` or `admin`; it does not grant installation-wide system administrator rights.
Creating an existing email is a conflict, not a password change or an attachment to
another workspace. Existing membership attachment remains available in web settings.

## Forgotten passwords

When mail is configured, a person can use **Forgot your password** on the sign-in
page. Pandary mails a single-use link valid for 30 minutes, at most three times in
that same 30 minutes for one address. The link opens `<web_origin>/reset-password`
with the token in the fragment, so it reaches no server log or referrer. A new
request replaces the older link.

Setting a new password there ends every signed-in session, app password and pairing
grant. A second factor stays on and is asked for at the next sign-in. Any other
password change, an operator reset or disabling the account also deletes an open
link. The change is audited as `identity.password_reset_by_mail` in each workspace
the person still belongs to.

If mail is off or the person cannot receive it, an operator can still reset the
password from the server with the commands above.

## Password input and output

Creation and reset ask twice for a hidden temporary password. They require a terminal
and never fall back to visible input. For automation, pass `--password-stdin` and
supply one password line through stdin, optionally ending in LF or CRLF:

```sh
sudo pandaryctl users reset-password owner@example.org --password-stdin \
  < protected-password-file
```

Passwords are 10–1024 characters. Spaces are preserved; multiple lines and oversized
input are rejected. There is no command-line password argument. The person must
replace the temporary password after signing in. Normal output is JSON and excludes
passwords, password hashes and tokens. Errors return a nonzero exit code.

## Scope and recovery guarantees

`list` includes inactive accounts and memberships. `list --workspace SLUG_OR_UUID`
selects accounts belonging to that workspace while retaining all their memberships
in the output. Reset, disable and enable accept an account email or UUID and operate
across the server, rather than changing just one workspace membership.

A reset changes the account password and revokes its active web, mobile and integration
sessions and outstanding pairing grants in one transaction. Named app passwords
must be recreated after reset. It leaves a confirmed second factor on, so the account
still needs its authenticator code after the reset unless an operator also runs
`reset-second-factor`. Local operators can recover owner accounts and
accounts shared by several workspaces. The workspace administration API retains its
existing owner and multi-workspace restrictions and has no route to turn off another
account's second factor.

`reset-second-factor` turns off the optional authenticator-app factor and removes its
recovery codes. The JSON result includes `changed` and `had_second_factor`, so an
operator can see whether anything was enabled. Existing sessions, paired devices and
named app passwords stay valid when a factor is enabled or reset; a password change
or operator reset still governs those credentials.

## Optional second-factor sign-in

An account can enable an RFC 6238 authenticator-app code from its signed-in account
page, or through `/api/v1/auth/second-factor`. Enabling it creates a 20-byte key kept
in the credential vault under the `account_second_factor` record type and bound to a
named nil workspace UUID, because accounts are not workspace resources. The vault
audit and rotation commands cover these rows and report `account_second_factors`
counts.

Confirmation returns ten single-use recovery codes. Each code carries 100 random bits
in an unambiguous 32-character alphabet, shown in five-character groups. Sign-in
accepts either group separators or their absence in either case. Only SHA-256 digests
over a domain string, the account id and the normalised code are stored, so recovery
codes do not depend on the authentication key ring. Recovery codes and TOTP secrets
are never written to audit details.

Login and workspace switching serialize session creation with account changes.
Workspace creation revalidates the account and session under the same lock, so an
in-flight request cannot create a workspace owned by a newly disabled account.

Disabling an account revokes the same sessions and grants. An account owning any
workspace cannot be disabled or deleted until it hands every workspace to another
administrator. `workspaces transfer-ownership` makes an active administrator the
owner and the former owner an administrator. Re-enabling an account does not
resurrect sessions, pairing grants or revoked memberships.

`users delete` empties an account instead of removing its row, because catalogue
history keeps a reference to its author. The address and display name are
replaced, the password becomes unusable, and its sessions, app passwords, pairing
grants, second factor, recovery codes, reset links, notification settings and
memberships are
removed. Its devices are kept as revoked rows with no name and a replaced
installation hint. Catalogue records, audit events and other history stay readable
and keep the account id without a name. `users list` shows the emptied account as
"Deleted account". The confirmed email address can then be used by a new account.
Its workspace-owned print agents have their unfinished jobs cancelled, or marked
`outcome_unknown` when label data may already have been sent. Workspaces, nodes and other catalogue
records are never deleted by this command. App password names remain in the
append-only audit details of their issue and revoke events.

Changes are recorded in the identity audit of each affected workspace. Operator
entries have no impersonated account/device actor and identify `local_cli` in their
detail. Rejected operations and no-op enable/disable requests leave no change event.
Accounts without any workspace membership cannot be reset, disabled or enabled through these commands, but can still be deleted.

## Code boundaries

`pandary.admin` owns process execution, the transaction and safe error mapping.
The `administration` package separates argument parsing, password input, user JSON
projections and secret lifecycle commands. The `identity` package separates typed
authority/validation, account transitions, membership operations, and shared locking/
revocation. The HTTP identity routes retain authentication, CSRF, schema and response
ownership while calling the same account services. Domain services never commit or
import CLI or HTTP adapters.

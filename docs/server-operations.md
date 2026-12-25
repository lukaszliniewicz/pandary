# Server operations

Reference for a server that `install.sh` set up. [Installing Pandary
Server](server-installation.md) covers installing, the first sign-in and everyday use, and
the Compose route, which has no `pandaryctl`.

`sudo pandaryctl help` lists every command.

## Addresses and certificates

| Mode | `install.sh` option | Certificate | How phones connect |
|---|---|---|---|
| `internal` | none, or `--address` | Made by the server's own authority | They scan the pairing code, which carries the authority's certificate |
| `public` | `--domain` | Let's Encrypt | They use the address |
| `external` | `--behind-proxy` | Your web server's | They use the address |

`pandaryctl install --tls-mode http` exists for development. Never use it for a server
that people sign in to.

In `internal` mode, discovery announces the server on the local network
(`_pandary._tcp.local`) together with its `.local` name. An announcement is a hint: the
app connects only when the certificate matches the one it was paired with.

`/etc/pandary/pandary-pairing.txt` holds the pairing text: the address, the installation's
ID, the authority's certificate and its fingerprint. None of it is secret. The server
shows it as a QR code on `/help` and serves it at `/pandary-pairing.txt`. The certificate
alone is at `/pandary-local-ca.pem`. If a browser refuses to download it before it is
trusted, copy `/etc/pandary/caddy-root-ca.pem` from the server.

### Behind your own web server

Use this when nginx or CloudPanel on the same machine keeps ports 80 and 443 and you
still want `pandaryctl` with its backups and checked upgrades. Pandary then listens on
`127.0.0.1:18095` only.

1. Create the site for the exact hostname in nginx or CloudPanel, with a certificate that
   browsers trust. The address must use the standard port and have no path.
2. Add the directives from
   [`pandary-cloudpanel.conf.example`](../deploy/nginx/pandary-cloudpanel.conf.example).
   They pass everything to `http://127.0.0.1:18095`. Don't proxy the API separately, and
   don't open Pandary's own ports.
3. Open the address. It has to answer with a 502 error, which shows that the site and its
   certificate work and that nothing is behind them yet.
4. Install:

   ```sh
   sudo bash install.sh --behind-proxy pandary.example
   ```

The installer stops if step 3 gives any other answer. In this mode there is no discovery
and no pairing code: phones use the address. Your web server's configuration and
certificate are not part of Pandary's backups.

## Backups

```sh
sudo pandaryctl backup
```

A backup stops the server for a moment and writes a folder under `/var/backups/pandary`
with the database, the media, the queue, the certificates, the configuration and the keys.
The database is restored into a temporary one before the backup counts as good.

`config-and-keys.tar.gz` opens everything that is encrypted. Encrypt any copy that leaves
the machine. `pandaryctl` never deletes a backup.

### Restore

```sh
sudo pandaryctl restore \
  --from /var/backups/pandary/TIMESTAMP \
  --confirm-instance-id YOUR-INSTANCE-UUID
```

The ID is the one in the backup:

```sh
sudo tar -xOf /var/backups/pandary/TIMESTAMP/media.tar.gz media/.pandary-instance-id
```

A safety backup is made first, and put back if the restore fails. The address, the certificates and the phones' pairings
stay as they were.

If the computer stops in the middle, run `sudo pandaryctl repair` to start the services
again, then repeat the restore at once with the same options. Until it has finished,
photos can be missing and records deleted for good can be back.

Records that were deleted for good after the backup was made are deleted again, and Trash
is not emptied automatically for seven days, so that you can look at what came back. This
works from a list of deletions that the server keeps. If that list is damaged beyond its
last line, the restore stops before changing anything; `--repair-ledger` continues with
every line that can be read. See [Permanent deletion](permanent-deletion.md).

`sudo pandaryctl rollback` takes the same options and does the same for the backup that an
upgrade made. The database is never migrated backwards.

## Sign-in protection

Pandary limits password sign-in, first-owner setup and phone pairing itself, so
this works without any configuration:

- Failures are counted per client network across every credential entry point:
  sign-in, first-owner setup, phone pairing, a wrong password-reset link and a wrong
  second-factor code. The network is one IPv4 address, or one IPv6 /64. After 5
  failures within 15 minutes, that network has to pass a Turnstile check if one is
  configured. After 30 it is refused for 15 minutes.
- Failures are also counted per account. After 8 wrong passwords within 5 minutes
  the account is protected for 15 minutes. A browser that has signed in to it before
  still signs in as usual, because Pandary gave it an HttpOnly known-browser cookie
  for that account. Anyone else has to pass the Turnstile check or, if none is
  configured, wait. Someone guessing at an account can hold up strangers but cannot
  lock its owner out of the browsers they already use.
- Changing a password needs the current one and is limited in the same way. A new
  password retires the known-browser cookies of every other browser, keeps the one
  that made the change, and drops any protection caused by guesses at the old
  password. An operator reset drops that protection too.

These counts need the real client address. The bundled Caddy configuration passes
it on in every TLS mode. Behind your own web server, keep
`proxy_set_header X-Forwarded-For $remote_addr;` from the CloudPanel example: the
loopback-only Caddy trusts the address nginx sends. If a CDN such as Cloudflare
proxies the hostname, nginx must first restore the visitor's address with its
`real_ip` module and the CDN's published ranges; otherwise every visitor shares one
count. The CloudPanel example also limits these endpoints in nginx (10 a minute per
address, in bursts of up to 20), which sheds a flood before it reaches Pandary. Its
`map` and `limit_req_zone` lines go above the vhost's first `server {` line.

### Cloudflare Turnstile

The check is off by default. To use it, create a Turnstile widget for the Pandary
hostname in the Cloudflare dashboard. Browsers then load Cloudflare's script when a
check is needed, and the API asks Cloudflare to confirm each answer.

`pandaryctl` creates an empty `/etc/pandary/secrets/human_verification.json`. To
turn the check on, write the widget's keys to it as root, keep it mode `0600`, then
run `sudo pandaryctl repair`, which recreates the API with the new setting:

```json
{
  "provider": "turnstile",
  "turnstile_site_key": "0x4AAAAAAA...",
  "turnstile_secret_key": "0x4AAAAAAA..."
}
```

With the default `"policy": "adaptive"`, the check appears only in the situations
above. `"policy": "always"` asks every browser that has not signed in before. Unknown
fields or invalid JSON make `/ready` fail, so `sudo pandaryctl doctor` reports the
mistake instead of the server running without the check. Empty the file and run
`repair` to turn the check off again. If Cloudflare cannot be reached, sign-ins that
need the check are refused with a message to try again shortly; the others carry on.
Cloudflare's testing keys always return the same dummy token, so with them only the
first check in any six minutes passes: Pandary refuses a token it has already seen.

Turnstile has no native Android form, so when the server wants a check, the Android
app asks the user to sign in on the web and connect the phone from
**Account → Connect a phone**. The legacy `pandary-mcp-login --password` route cannot
answer a check either; the default browser approval is unaffected.

## Mail

Pandary sends notification email and password-reset links through the operator's
mail server. It is off until `/etc/pandary/secrets/mail.json` holds settings.
`pandaryctl` creates the file empty. Write it as root, keep it mode `0600`, then run
`sudo pandaryctl repair` so the API and worker read it:

```json
{
  "host": "smtp.example.org",
  "port": 587,
  "security": "starttls",
  "username": "pandary",
  "password": "the mail account password",
  "from": "Pandary <pandary@example.org>"
}
```

`security` is `starttls` (the default), `tls`, or `none`. The port defaults to 587,
or 465 with `tls`. A username or password with `none` is refused. `from` is an
address, optionally with a display name. Certificate checks are always on. An
empty file means mail is off.

Password-reset requests are also counted per network. When a human check is
configured, it is asked for after five requests in fifteen minutes; after thirty the
network must wait fifteen minutes. A reset link is valid for thirty minutes, and one
address can receive three in that time.

Send a test after the repair:

```sh
sudo pandaryctl mail test you@example.org
```

The password is never printed by the API, the worker or the test command. With
invalid settings the API refuses to start, and `sudo pandaryctl logs api` shows the
reason without printing any value. `sudo pandaryctl doctor` reports the server as
unhealthy. Empty the file and run `repair` to turn mail off again.

## Upgrades

`install.sh` verifies the new release and runs its `pandaryctl upgrade`. The images and the
new control files are fetched while the old release is still running. Then a backup is
made, the database is migrated, the new release starts, and its address is checked. If any
of this fails, the backup is put back.

## Keys

Two sets of keys were made at installation: the vault keys encrypt the passwords and
tokens that you save in Pandary, and the authentication keys sign sessions. They are in
`/etc/pandary/secrets`.

```sh
sudo pandaryctl secrets-audit                              # can everything be decrypted?
sudo pandaryctl rotate-vault --new-key-id vault-2026-09    # encrypt again with a new key
sudo pandaryctl rotate-auth --new-key-id auth-2026-09      # signs everybody out
```

Both rotations make a backup and keep the old key, so that you can still go back. Remove
it when the new one has proved itself:

```sh
sudo pandaryctl retire-vault-key --key-id vault-v1
sudo pandaryctl retire-auth-key --key-id auth-v1
```

A vault key is removed only when nothing is encrypted with it any more.

## Checking a release by hand

`install.sh` does all of this. To do it yourself, download these files from the release page into one folder:

- `install.sh`
- `pandary-server-vVERSION.tar.gz`
- `pandary-release-vVERSION.manifest.json` and its `.bundle`
- `pandary-release-vVERSION.SHA256SUMS` and its `.bundle`

With [Cosign](https://docs.sigstore.dev/cosign/system_config/installation/) 3.1.3 or newer:

```sh
VERSION=0.2.0-alpha.1
cosign verify-blob \
  --bundle "pandary-release-v$VERSION.SHA256SUMS.bundle" \
  --certificate-identity "https://github.com/lukaszliniewicz/pandary/.github/workflows/release.yml@refs/tags/v$VERSION" \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  "pandary-release-v$VERSION.SHA256SUMS"
sha256sum --check --ignore-missing "pandary-release-v$VERSION.SHA256SUMS"
sudo bash install.sh --from .
```

The container images are signed in the same way, and `pandaryctl` checks them before it
starts them. It uses the Cosign on your machine, or its container image if there is none.

## Where things are, and removing them

| | |
|---|---|
| `/opt/pandary` | The installed releases |
| `/etc/pandary` | Settings, Caddy's configuration, pairing data and keys |
| `/var/lib/pandary` | The database, the media, the queue and the certificates |
| `/var/backups/pandary` | Backups |
| `/usr/local/sbin/pandaryctl` | The command |

`sudo pandaryctl uninstall` stops the server and keeps all data; `sudo pandaryctl repair`
starts it again. To delete everything except the backups:

```sh
sudo cat /var/lib/pandary/media/.pandary-instance-id
sudo pandaryctl uninstall --purge --confirm-instance-id YOUR-INSTANCE-UUID
```

# Development distribution

This is a route, signed with a local key, for trying an exact untagged Pandary commit on a
server of your own. It is not a production release,
publication record, prerelease tag, or substitute for the GitHub tag-workflow
trust boundary. Production uses only `pandaryctl` and its keyless GitHub
identity. Development uses only `pandary-devctl` and a supplied local Cosign
public key. They are deliberately not interchangeable.

The development distribution is for a controlled private deployment, such as
`pandary.example.com` behind an external TLS edge you already operate. It does
not authorize changing that host, nginx, certificates, registry, firewall, or
other applications by itself.

## Trust contract

`scripts/build-development-distribution.sh` refuses a dirty checkout, detached
HEAD, or a commit with a tag. It builds the current branch's exact 40-character
commit for `linux/amd64`, pushes three application images, and records only
immutable `repository@sha256:...` references in the manifest. It locally signs
those API, web, and PostgreSQL image digests plus the manifest and checksum
blobs with the caller-provided Cosign private key. The builder and installer
require Cosign 3.1.3 or newer for this bundle format.

The output contains these non-secret transfer artifacts:

- `pandary-development-COMMIT.tar.gz` — development controller and the shared
  production lifecycle core;
- `pandary-development-COMMIT.manifest.json` and its Cosign bundle;
- `pandary-development-COMMIT.SHA256SUMS` and its Cosign bundle;
- `cosign.pub` — the corresponding non-secret public key.

The private key is never printed, copied to the output, archived, or transferred
to the target. Copying `cosign.pub` into the protected development installation
is intentional: it is required to verify later lifecycle operations. There is
no `--insecure` mode, mutable application reference, signature bypass, patched
Cosign executable, or production CLI development switch.

## Build from a clean checkout

Use a registry reachable from the later Ubuntu target. A loopback registry
transport is supported, for example through an operator-managed tunnel or a
registry running on the target host; it is not a disposable build cache. The
registry must remain reachable for `pandary-devctl repair`, `upgrade`, and
`restore` when a required immutable digest is not already present locally; those
paths keep using local digest-matching images and pull only missing ones.

Run from a clean Linux checkout with a local key that is kept outside
the repository:

```sh
scripts/build-development-distribution.sh \
  --registry 127.0.0.1:5000/pandary-dev \
  --cosign-key /protected/path/pandary-dev.cosign.key \
  --output /protected/path/pandary-development-output
```

The registry prefix is an example. It must identify the actual private registry
that the target can use. Do not use a mutable `latest` tag as the installation
input; the installer uses only the digest references in its signed manifest.

## Verify before executing or installing

Transfer the four signed artifacts, archive, and `cosign.pub` through the
private operator channel. On the target, enter a new protected directory and
verify the archive before extracting or executing it:

```sh
export COMMIT='40_LOWERCASE_HEX_COMMIT'
export MANIFEST="pandary-development-$COMMIT.manifest.json"
export SUMS="pandary-development-$COMMIT.SHA256SUMS"
export ARCHIVE="pandary-development-$COMMIT.tar.gz"

cosign verify-blob --key cosign.pub --bundle "$SUMS.bundle" "$SUMS"
cosign verify-blob --key cosign.pub --bundle "$MANIFEST.bundle" "$MANIFEST"
sha256sum --check --strict "$SUMS"
tar -tzf "$ARCHIVE" >/dev/null
tar -xzf "$ARCHIVE"
```

Then invoke only the extracted development controller. It repeats every
verification before it writes Pandary state, including the manifest marker,
repository, exact commit, `linux/amd64` platform, checksum coverage, local-key
blob signatures, immutable image references, and local-key application image
signatures.

```sh
MANIFEST_SHA256="$(sha256sum "$MANIFEST" | awk '{print $1}')"
sudo "./pandary-development-$COMMIT/deploy/development/pandary-devctl" install \
  --manifest "$PWD/$MANIFEST" \
  --manifest-sha256 "$MANIFEST_SHA256" \
  --cosign-public-key "$PWD/cosign.pub" \
  --distribution-archive "$PWD/$ARCHIVE" \
  --tls-mode external \
  --public-origin https://pandary.example.com
```

For the external route, prepare the exact existing-proxy vhost and certificate
under its separate operational authority first. The controller keeps Caddy on
the existing loopback handoff and refuses an unsafe origin, proxy prerequisite,
or port collision. It does not create or modify the nginx vhost for you.

## Lifecycle and recovery

After installation, use `pandary-devctl`, never `pandaryctl`:

```sh
sudo pandary-devctl status
sudo pandary-devctl doctor
sudo pandary-devctl backup
sudo pandary-devctl repair
```

The installed `runtime.env` has an explicit development marker. Root-owned
development trust metadata, the public key, signed manifest/checksum blobs,
source commit, platform, image digests, and the development controller are
retained under Pandary's protected install/configuration roots. Backup and
restore therefore preserve development trust as development trust; they do not
silently turn it into a production installation. If the marker, public key,
metadata, signature, checksum, repository/commit/platform binding, or digest
binding is missing or modified, status, doctor, repair, backup, restore, and
upgrade fail closed before calling Compose.

Each selected runtime names its exact versioned metadata record under
`development-trust/VERSION.json`. New development releases also retain the exact
public key as `development-trust/cosign.pub`; legacy selected releases without
that versioned copy remain valid. The protected installation key is stable during
an ordinary upgrade. A candidate signed by a different key is always rejected
before backup, release staging, or Compose activity.

For a later development upgrade, repeat the build and outer verification with a
new exact commit, then run the newly extracted controller with the same four
artifact arguments and `upgrade` in place of `install`. Keep the old recovery
set until the new installation has passed `pandary-devctl doctor`.

### Backup retention

Every upgrade takes a restore-tested recovery set under
`/var/backups/pandary/TIMESTAMP`, a full copy of the database and media, which
would otherwise fill a small disk after a handful of deploys. After an upgrade
has succeeded, `pandary-devctl` therefore keeps only the newest N recovery sets,
counting the one that upgrade just took, and removes the rest. The default N is
2: the backup paired with this upgrade plus the one before it. Removal happens
only after the new backup passed its restore test and the upgrade itself
completed; a failed upgrade restores its paired backup and prunes nothing.

Set N with `--keep-backups N` on `upgrade`, or for every run with
`PANDARY_DEVELOPMENT_BACKUP_RETENTION=N`. `off` keeps everything. `0` is not
accepted, because it would delete the backup just taken.

```sh
sudo pandary-devctl upgrade ... --keep-backups 3
sudo pandary-devctl prune-backups --dry-run   # report what would be removed
sudo pandary-devctl prune-backups --keep-backups 2
```

Only directories named like a recovery set (`YYYYMMDDTHHMMSS-NNNNNNNNNZ`) are
ever considered. Symlinks, scratch files and anything else under the backup root
are left alone, and the backup just taken is always kept. Each removed path is
printed in the upgrade output, followed by a summary and the sets that were
kept. A removal that fails is reported and skipped; it does not fail an upgrade
that already succeeded.

`prune-backups` applies the same policy on demand, for example to clear the
backlog before the first retained upgrade. It takes the lifecycle lock, refuses
to run while a signing-key recovery journal exists, and verifies the newest set's
checksums before removing anything older. `--dry-run` only reports. Pruning
happens only there and at the end of a successful upgrade: a manual
`pandary-devctl backup`, the safety backup taken by `restore` or `rollback`, and
the paired backup of a signing-key recovery are never removed by the command
that made them. They share the backup root and naming, though, so the next
upgrade counts them like any other set; copy one elsewhere, or raise
`--keep-backups`, if it must outlive that. The production `pandaryctl` has no
retention policy and never removes a backup.

### Explicit development signing-key recovery

Losing the private half of the installed development signing key does not make a
different public key an ordinary upgrade authority. Rotation is an explicit root
recovery ceremony. First verify the current installation under its installed key
and independently verify the new distribution under the candidate key. Record the
canonical installation UUID plus the SHA-256 digests of the old and new public-key
files through a protected operator channel; the digests must be distinct lowercase
hex values.

Invoke only the newly extracted, independently verified candidate controller and
include the normal four candidate artifact arguments:

```sh
sudo "./pandary-development-$COMMIT/deploy/development/pandary-devctl" upgrade \
  --recover-development-signing-key \
  --confirm-instance-id "$INSTALLATION_UUID" \
  --confirm-old-public-key-sha256 "$OLD_PUBLIC_KEY_SHA256" \
  --confirm-new-public-key-sha256 "$NEW_PUBLIC_KEY_SHA256" \
  --manifest "$PWD/$MANIFEST" \
  --manifest-sha256 "$MANIFEST_SHA256" \
  --cosign-public-key "$PWD/cosign.pub" \
  --distribution-archive "$PWD/$ARCHIVE"
```

The controller locks first, validates the selected runtime and image signatures
under the old key, snapshots and verifies every candidate artifact and image under
the new key, pre-pulls immutable images, installs the recovery-capable development
controller, and creates a quiesced restore-tested paired backup. Only then may it
write a root-owned recovery journal and change release or trust state.

The journal has three durable phases. `rollback` permits only restoration of the
paired old state; `restored` resumes that already-restored old state without
replaying its database backup; and `committed` resumes the new state without
rolling back acknowledged writes. Ordinary lifecycle commands fail closed while
the journal exists. An interrupted ceremony is resumed with the installed
recovery-capable controller and the same three confirmations; candidate artifacts
are not required for this restore-or-resume step:

```sh
sudo pandary-devctl upgrade \
  --recover-development-signing-key \
  --confirm-instance-id "$INSTALLATION_UUID" \
  --confirm-old-public-key-sha256 "$OLD_PUBLIC_KEY_SHA256" \
  --confirm-new-public-key-sha256 "$NEW_PUBLIC_KEY_SHA256"
```

Never replace `/etc/pandary/development-cosign.pub` manually, delete the recovery
journal, or run production lifecycle commands around this ceremony. Preserve the
paired backup and both public keys until `status`, `doctor`, and the external
readiness route all pass under the new exact release.

Production distribution does not package `deploy/development`, this guide, or
the development build script. A production release archive remains accepted
only through keyless GitHub tag-workflow identities, and a development artifact is never a
release.

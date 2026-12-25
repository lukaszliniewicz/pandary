# ADR 0010: Separate authentication and credential-vault keys

Status: Accepted
Date: 2026-08-08

## Context

The original `PANDARY_SECRET_KEY` serves three unrelated purposes: it derives the
AES-GCM key used for provider and tool credentials, hashes browser and mobile session
tokens, and hashes login-throttle identities. Replacing it directly invalidates every
session and makes every stored credential unreadable. A database backup without the
matching encryption key is also not a complete recovery artifact.

## Decision

Authentication and credential encryption use independent, identified keyrings loaded
from protected files. Credential envelopes record their key identifier and envelope
version and bind the workspace, record type, record identifier, key identifier, and
version as authenticated data.

Vault rotation is an offline operator action, never a web endpoint. It locks all
credential records, authenticates every provider and tool credential before changing
any row, and re-encrypts all records in one transaction. A corrupt or unknown record
therefore produces no partial rotation. Old vault keys cannot be retired while a live
record still references them.

Authentication-key rotation explicitly revokes all sessions, removes retired refresh
tokens, and clears keyed login-throttle state. Preserving opaque sessions across the
first rotation is not worth a multi-key token-verification protocol; durable Android
captures remain local and drain after the user signs in again.

Production startup and readiness validate the key configuration: placeholders,
missing active keys, malformed keyrings, and shared active authentication/vault roots
are rejected. `pandary-admin audit` is the explicit offline database gate: it
authenticates every stored ciphertext and fails closed on missing keys or corruption.
Backups and restores treat PostgreSQL, media, installation identity, configuration,
and the required key files as one versioned recovery set.

## Consequences

The legacy secret remains readable only for a bounded migration path. The first live
rotation requires a brief maintenance window and signs every client out. Rollback
after rotation pairs the pre-rotation database with the pre-rotation keys; swapping
only application images or key files is unsafe.

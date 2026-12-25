# ADR 0002: Docker and native Linux are equal packaging paths

Status: Superseded by ADR 0011
Date: 2026-08-03
Superseded: 2026-08-08

## Context

Compose is convenient for a reproducible self-hosted stack. The intended environments
also include CloudPanel or ordinary Ubuntu servers where PostgreSQL, Valkey, Nginx, and
systemd may already be managed natively.

## Decision

Compose and native Linux run the same uv lock, pnpm lock, migrations, static web
artifact, API entry point, worker entry point, environment names, and media layout.
Only process supervision, service discovery, and filesystem locations differ.

Container builds and Compose integration tests run on Linux.
Native deployment uses an unprivileged service account, systemd, loopback API binding,
and CloudPanel Nginx or Caddy at the HTTPS edge.

## Consequences

Features may not depend on Docker-only DNS names, mounted secrets, or startup ordering.
Migration and backup commands must work from either package. Both paths require smoke
tests before release.

ADR 0011 later selected the signed Compose bundle as the canonical public package.
Native systemd remains an advanced maintainer path that shares application and data
contracts, but it is no longer an equal installer surface.

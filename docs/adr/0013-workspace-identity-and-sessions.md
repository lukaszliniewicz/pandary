# ADR 0013: Workspace-scoped identity and device sessions

Status: Accepted
Date: 2026-08-09

## Context

One Pandary server serves several people and several clients. Per-user ownership on
individual catalogue rows would make shared homes and collections awkward, while a
single undifferentiated server identity would make authorization and device loss
unsafe.

## Decision

Accounts join workspaces as owner, administrator, or member. Every shared domain row
is scoped by `workspace_id`, and the authenticated principal carries one validated
workspace membership. Browser and mobile sessions are distinct: browsers use
HTTP-only cookie/CSRF protection, while registered devices use short-lived access
tokens and rotating refresh tokens. Revoked accounts, memberships, devices, or
sessions fail at the server boundary.

First-owner bootstrap is a one-time operation. Additional users are created by an
authorized existing user; `/login` is authentication, not public registration.

## Consequences

Queries and foreign keys must preserve workspace isolation, synchronization cursors
are workspace-scoped, and a client changing workspace must discard incompatible
in-memory results. Device/session administration and audit history are product
features rather than deployment trivia. See
[authorization and concurrency](../authorization-and-concurrency.md).

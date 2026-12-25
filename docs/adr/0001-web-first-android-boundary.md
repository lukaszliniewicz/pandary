# ADR 0001: Complete the web product before Android

Status: Accepted
Date: 2026-08-03
Outcome: Completed 2026-08-04

## Context

Capture, containment, catalogue editing, search, model configuration, review, and sync
all share a domain contract. Developing that contract while also debugging camera,
Bluetooth, WorkManager, and proprietary printers would multiply uncertainty. Android
build and hardware work also belongs on Linux.

## Decision

Milestones M0 through M5 produce a useful standalone web product and freeze the first
Android-facing API. Sustained Kotlin work begins only after ingestion, editing,
processing, review, and search work end to end in the browser.

Android requirements still shape IDs, idempotency, change sequences, media sessions,
and sync DTOs now. No Android source modules are created before the hand-off gate.

## Consequences

Web users receive value earlier and hardware work consumes a proven API. Mobile-specific
constraints must be represented in contract tests so web-first does not become
browser-only design.

The hand-off gate was subsequently met and the native Android client now ships in
the same repository. This record remains the reason for the original sequencing; it
is no longer a constraint against Android work.

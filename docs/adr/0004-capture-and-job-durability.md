# ADR 0004: Capture persistence precedes asynchronous work

Status: Accepted
Date: 2026-08-03

## Context

The user must never wait for AI, embeddings, enrichment, or printing. Browsers and
phones retry. Brokers can lose or duplicate deliveries.

## Decision

An ingestion request becomes successful only after its manifest, entries, accepted
evidence metadata, and transactional outbox intent are committed in PostgreSQL. Media
uploads are resumable and idempotent. Original bytes enter content-addressed immutable
storage before processing is eligible.

An entry manifest records the number of uploads the client intends to attach. A
processing run remains pending until every declared upload session is committed, so a
multi-view capture cannot be released after only its first photograph. Photograph
count is evidence count, not physical quantity; quantity is an optional catalogue
attribute supplied by the user or proposed conservatively by a model.

Taskiq and Valkey coordinate delivery, while PostgreSQL run and outbox rows are the
authority. Workers are idempotent and a reconciler republishes stranded intents.

## Consequences

Queue depth is not catalogue truth. Every side effect needs a stable operation key,
state transition rules, and duplicate-delivery tests.

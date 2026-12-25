# ADR 0016: Embedding projections cut over atomically by generation

Status: Accepted
Date: 2026-08-09

## Context

Activating an embedding revision before all catalogue records are projected exposes a
partially empty index. Updating records while a rebuild is calling an external model
can also let stale vectors overwrite newer catalogue state.

## Decision

Each embedding revision has a serving generation and durable shadow builds with
per-node targets. Provider calls happen outside the workspace lock. Before storing a
result, the worker rechecks build, generation, document version, and target state.
Cutover takes the workspace advisory lock, reconciles the current active target set,
and atomically swaps the serving generation only when every target completed. Failed
targets block cutover. Superseded generations remain temporarily available for
in-flight reads and are removed by delayed garbage collection.

## Consequences

Rebuilds require more state and storage but never expose a half-built projection.
Archive/delete and lineage-aware media ownership must be applied consistently to
build targets and retrieval. Release evaluation must use the real build/cutover path,
not standalone embedding calls.

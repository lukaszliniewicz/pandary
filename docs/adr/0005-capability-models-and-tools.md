# ADR 0005: Capabilities and guarded tools, not model brands

Status: Accepted
Date: 2026-08-03

## Context

Providers and model names change. Some models accept images or audio, some support
reasoning controls and native tools, and capable models can fuse steps that weaker
models require separately.

## Decision

Processing profiles assign required capabilities to logical roles. Versioned provider
connections and model endpoints declare capabilities, limits, and reasoning mappings.
A profile may fuse, decompose, or adapt stages while retaining the same output contract.

Models never receive unrestricted network access. Application-owned tools validate
typed inputs, active policy, privacy class, URL, deadlines, rate/cost budgets, and
result size. Tool output is untrusted evidence and cannot mutate accepted catalogue
facts directly.

## Consequences

Provider adapters remain replaceable. Native tool calling and orchestrated prefetch
must produce equivalent evidence. Configuration revisions are immutable once used.

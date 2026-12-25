# ADR 0012: PostgreSQL hybrid search with independent retrievers

Status: Accepted
Date: 2026-08-03
Renumbered: 2026-08-09 (formerly duplicated as ADR 0007)

## Context

Exact labels and ISBNs, misspellings, structured facets, vague descriptions, and photo
queries need different retrieval signals. Their raw scores are not comparable.

## Decision

PostgreSQL provides exact identifiers, relational filters, full-text search, trigram
matching, and pgvector retrieval. Each retriever produces its own rank list. Reciprocal
rank fusion combines lists, and results expose human-readable match reasons.

For a text query, the caller can independently include lexical matching, semantic
catalogue-description retrieval, and text-to-photo retrieval. The last lane requires a
multimodal projection whose text and image vectors share one space. A photo query uses
that projection's image-to-image lane. Results from a photo lane identify the exact
media asset that matched so the UI can show it instead of an arbitrary representative
image.

Embeddings are versioned projections that can be rebuilt and switched. Search remains
useful when no embedding model is configured.

## Consequences

No separate search service is needed initially. Per-query modality selection makes
retrieval behavior inspectable without creating separate indexes for each query mode.
Relevance needs a saved query set and measured tuning rather than arbitrary score
addition.

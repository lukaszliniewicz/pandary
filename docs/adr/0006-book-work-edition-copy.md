# ADR 0006: Separate a book work, edition, and physical copy

Status: Accepted
Date: 2026-08-03

## Context

Google Books, Open Library, cover OCR, and web pages often identify a work but disagree
about edition details. Several owned copies may share an edition while living in
different places or having different condition.

## Decision

Bibliographic works, editions, contributors, identifiers, and physical-copy bindings
are separate records. Location and condition belong to the physical node. ISBN,
publisher, date, format, pages, language, cover, and source assertions belong to an
edition unless explicitly copy-specific.

External values are per-field assertions with source, record ID, retrieval time, and
evidence. Conflicts remain reviewable. A minimal unidentified book is always valid.

## Consequences

Resolution is more involved than copying one provider payload, but false metadata is
less likely to overwrite physical truth and duplicate copies remain representable.

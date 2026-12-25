# ADR 0009: Pandrator-inspired practical visual family

Status: Accepted
Date: 2026-08-03

## Context

An editorial interface felt too refined for fast work among books, boxes, dust, and
garage tools. The user's Pandrator application already establishes a friendlier and
more practical visual language.

## Decision

Pandary uses warm neutral light surfaces, intentional charcoal dark surfaces, violet
accents, bundled Inter typography, Lucide line icons, compact rounded controls,
restrained shadows, a collapsible desktop rail, and a mobile drawer.

The catalogue prioritizes dense rows and contact sheets over decorative dashboard
tiles. All components consume semantic tokens. A deterministic internal fixture
exercises light/dark desktop and phone states without network-loaded assets.

## Consequences

Pandrator is a visual-family reference, not a code or runtime dependency. Accessibility
and catalogue density may override superficial screen-by-screen similarity.

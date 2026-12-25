# ADR 0015: Freeze label inputs and treat ambiguous printing as unknown

Status: Accepted
Date: 2026-08-09

## Context

Cheap Bluetooth label printers expose several proprietary protocols and often cannot
confirm whether the final bytes reached paper. Retrying an apparently failed request
can silently produce duplicate physical labels. Rendering also depends on exact stock
dimensions and printer resolution.

## Decision

The server stores logical jobs with immutable identifiers and frozen template,
profile, stock, and media inputs. Android binds an exact device/model and owns raster
rendering, bounded transport, and durable attempt journaling. A stable attempt ID is
reused across uncertain HTTP acknowledgement, but bytes are never automatically sent
again after delivery may have begun. Such an attempt becomes `outcome_unknown` and
requires user resolution.

Catalogue support uses the executable `android_support` states: `catalogued`,
`implemented`, `experimental`, or `verified`. A label QR identifies a stable record
and does not embed mutable descriptive state.

## Consequences

Printer-family extrapolation remains possible without lying about hardware evidence.
The UI must eventually resolve unknown outcomes and support scan/bind/move/replacement
flows. See [Android label printing](../android-label-printing.md).

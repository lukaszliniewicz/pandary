# ADR 0003: One physical containment graph

Status: Accepted
Date: 2026-08-03

## Context

Real storage is inconsistent. A house contains rooms, a room may contain loose items,
a cabinet contains drawers, and a box might temporarily contain another box. Requiring
an ideal taxonomy before capture defeats the product.

## Decision

Every physical entity is a node. A node may contain other nodes through versioned move
events, subject only to authorization and cycle prevention. Node kinds and UI hints are
configurable; they do not become rigid database tables or allowed-parent matrices.

Loose and unassigned are valid states. Effective location, descendants, and movement
history are derived from the same containment model.

## Consequences

Queries need recursive containment support and explicit cycle tests. UI can recommend
common shapes without rejecting unusual but true arrangements.

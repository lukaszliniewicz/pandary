"""The single server predicate for "this record can hold other records"."""

from __future__ import annotations

from pandary.db.models import Node, NodeKind


def is_container_flags(*, holds_items: bool, suggests_children: bool, is_structural: bool) -> bool:
    """Boolean form of the predicate for SQL row projections."""

    return holds_items or suggests_children or is_structural


def is_container(node: Node, kind: NodeKind) -> bool:
    """Return whether a record may hold children, independent of its kind.

    ``is_structural`` keeps its narrower "fixed place" meaning for the search
    scopes, but a structural record is still a destination.  The capability is
    recorded on the record itself, so promoting a bag keeps its kind, category,
    properties and evidence.
    """

    return is_container_flags(
        holds_items=node.holds_items,
        suggests_children=kind.suggests_children,
        is_structural=kind.is_structural,
    )

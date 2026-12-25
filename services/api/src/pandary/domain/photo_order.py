"""Helpers for effective per-node photo presentation order."""

import uuid
from collections.abc import Sequence


def ordered_photo_ids(
    preferred: Sequence[uuid.UUID], available: Sequence[uuid.UUID]
) -> list[uuid.UUID]:
    """Keep available preferred IDs first, then append remaining available IDs once."""
    available_ids = set(available)
    seen: set[uuid.UUID] = set()
    ordered: list[uuid.UUID] = []

    for photo_id in preferred:
        if photo_id in available_ids and photo_id not in seen:
            ordered.append(photo_id)
            seen.add(photo_id)

    for photo_id in available:
        if photo_id not in seen:
            ordered.append(photo_id)
            seen.add(photo_id)

    return ordered

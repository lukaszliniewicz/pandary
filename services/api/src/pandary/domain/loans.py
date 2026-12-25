"""Built-in properties that say who has a thing, since when, and when it is due back."""

from __future__ import annotations

import uuid

from pandary.domain.due_dates import ReadyMadeProperty

LENT_TO_KEY = "lent_to"
LENT_ON_KEY = "lent_on"
DUE_BACK_KEY = "due_back"

_LENDABLE_KIND_KEYS = ("item", "book", "document", "box")

LOAN_PROPERTY_DEFINITIONS = (
    ReadyMadeProperty(
        stable_key=LENT_TO_KEY,
        display_name="Lent to",
        value_type="text",
        value_schema={},
        applicable_kind_keys=_LENDABLE_KIND_KEYS,
        display_priority=41,
    ),
    ReadyMadeProperty(
        stable_key=LENT_ON_KEY,
        display_name="Lent on",
        value_type="date",
        value_schema={},
        applicable_kind_keys=_LENDABLE_KIND_KEYS,
        display_priority=40,
    ),
    ReadyMadeProperty(
        stable_key=DUE_BACK_KEY,
        display_name="Due back",
        value_type="date",
        value_schema={},
        applicable_kind_keys=_LENDABLE_KIND_KEYS,
        display_priority=39,
    ),
)

# One loan is spread over these. Whatever sets, clears or carries one of them has to
# treat them together, or a new borrower ends up with the previous one's return date.
LOAN_PROPERTY_KEYS = frozenset(item.stable_key for item in LOAN_PROPERTY_DEFINITIONS)


def loan_property_definition_id(
    workspace_id: uuid.UUID, stable_key: str, revision: int = 1
) -> uuid.UUID:
    """Return a deterministic ID tied to a workspace, loan key, and revision."""
    return uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"pandary:loan-property:{workspace_id}:{stable_key}:revision:{revision}",
    )

"""Shared rules for partial updates."""

from pydantic import BaseModel


def reject_explicit_nulls(model: BaseModel, *fields: str) -> None:
    """Refuse ``null`` for fields that cannot be cleared.

    A PATCH field typed ``X | None`` means "may be omitted", but an explicit ``null`` for
    a column that cannot hold one would otherwise reach the database. Raised inside a
    model validator, this becomes a 422 naming the fields.
    """
    sent_null = sorted(
        field
        for field in fields
        if field in model.model_fields_set and getattr(model, field) is None
    )
    if sent_null:
        raise ValueError(
            f"{', '.join(sent_null)} cannot be null; omit a field to leave it unchanged",
        )

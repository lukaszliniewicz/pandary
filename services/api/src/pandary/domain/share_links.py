"""What of a record may be shown to somebody without an account.

One list serves three purposes: the choices a person is offered, the check when the
link is made, and what the link shows each time it is opened. A value that stops being
shareable, because it was cleared or became a suggestion again, therefore disappears
from links that already exist.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.config import Settings
from pandary.db.models import (
    AttributeDefinition,
    BookContributor,
    BookEdition,
    BookEditionContributor,
    BookIdentifier,
    MediaAsset,
    Node,
    NodeAttributeValue,
    NodeBookBinding,
    NodeFieldValue,
    NodeKind,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
)
from pandary.domain.display_titles import resolve_display_descriptions
from pandary.domain.loans import LOAN_PROPERTY_KEYS
from pandary.domain.photo_order import ordered_photo_ids
from pandary.domain.stock import QUANTITY_KEY, STOCK_PROPERTY_KEYS
from pandary.media.derivatives import media_is_valid_representative
from pandary.media.image_derivatives.service import image_derivative_eligible

# Who has a thing and what to buy say something about a household, not about the thing.
NEVER_SHARED_KEYS = LOAN_PROPERTY_KEYS | STOCK_PROPERTY_KEYS

# Ticked at first, because they describe the thing. Everything else, prices, serial
# numbers, dates and a workspace's own properties, waits for a person to tick it.
SUGGESTED_KEYS = frozenset(
    {
        "object_type",
        "quantity",
        "colour",
        "material",
        "condition",
        "estimated_era",
        "brand",
        "model",
        "size",
        "dimensions",
        "connectors",
        "storage_capacity",
        "battery_capacity",
        "volume_capacity",
        "voltage",
        "power",
        "distinguishing_features",
    }
)


@dataclass(frozen=True, slots=True)
class ShareableProperty:
    key: str
    display_name: str
    value_type: str
    text: str
    """What is shown, word for word. A date stays in ISO form for the reader's own."""


@dataclass(frozen=True, slots=True)
class ShareableBook:
    title: str | None
    subtitle: str | None
    authors: list[str]
    publisher: str | None
    published: str | None
    isbn: str | None


@dataclass(frozen=True, slots=True)
class Shareable:
    title: str | None
    kind: str
    description: str | None = None
    book: ShareableBook | None = None
    photos: list[MediaAsset] = field(default_factory=list)
    """The cover first, then the others in the record's own order."""
    properties: list[ShareableProperty] = field(default_factory=list)


async def shareable_parts(
    session: AsyncSession, *, workspace_id: uuid.UUID, node: Node, settings: Settings
) -> Shareable:
    """Everything about the record a link could show, confirmed values only."""
    book = await _book(session, workspace_id, node.id)
    description = (await resolve_display_descriptions(session, workspace_id, [node]))[node.id]
    kind = await session.scalar(
        select(NodeKind.display_name).where(
            NodeKind.workspace_id == workspace_id, NodeKind.id == node.kind_id
        )
    )
    return Shareable(
        kind=kind or "Record",
        title=await _title_field(session, workspace_id, node.id)
        or (book.title if book else None)
        or (node.provisional_name or "").strip()
        or None,
        description=(None if description.suggested else (description.text or "").strip() or None),
        book=book,
        photos=await _photos(session, workspace_id, node, settings),
        properties=await _properties(session, workspace_id, node.id),
    )


async def _title_field(
    session: AsyncSession, workspace_id: uuid.UUID, node_id: uuid.UUID
) -> str | None:
    """The confirmed title. The one the catalogue displays can be a guess, or a note."""
    title = await session.scalar(
        select(NodeFieldValue.value).where(
            NodeFieldValue.workspace_id == workspace_id,
            NodeFieldValue.node_id == node_id,
            NodeFieldValue.field_key == "title",
            NodeFieldValue.is_current,
            NodeFieldValue.review_state.in_(["accepted", "edited"]),
        )
    )
    return title.strip() if isinstance(title, str) else None


async def _photos(
    session: AsyncSession, workspace_id: uuid.UUID, node: Node, settings: Settings
) -> list[MediaAsset]:
    linked = list(
        await session.scalars(
            select(MediaAsset)
            .join(ObservationMedia, ObservationMedia.media_asset_id == MediaAsset.id)
            .join(Observation, Observation.id == ObservationMedia.observation_id)
            .join(ObservationNodeLink, ObservationNodeLink.observation_id == Observation.id)
            .where(
                MediaAsset.workspace_id == workspace_id,
                ObservationMedia.workspace_id == workspace_id,
                Observation.workspace_id == workspace_id,
                ObservationNodeLink.workspace_id == workspace_id,
                ObservationNodeLink.node_id == node.id,
                MediaAsset.status == "available",
                MediaAsset.mime_type.startswith("image/"),
            )
            .order_by(
                Observation.received_at.desc(), Observation.id.desc(), ObservationMedia.position
            )
        )
    )
    by_id = {media.id: media for media in linked}
    order = ordered_photo_ids(node.photo_order_ids, list(by_id))
    cover_id = node.representative_media_id
    if cover_id is not None:
        if cover_id not in by_id and await media_is_valid_representative(
            session, workspace_id=workspace_id, node_id=node.id, media_id=cover_id
        ):
            # A crop made for the cover is not one of the record's own photos.
            crop = await session.get(MediaAsset, cover_id)
            if crop is not None and crop.mime_type.startswith("image/"):
                by_id[cover_id] = crop
        if cover_id in by_id:
            order = [cover_id, *(photo_id for photo_id in order if photo_id != cover_id)]
    # Only a photo that can get a re-encoded copy: the original carries the place and
    # time it was taken at, and is never shown.
    return [by_id[item] for item in order if image_derivative_eligible(by_id[item], settings)]


async def _properties(
    session: AsyncSession, workspace_id: uuid.UUID, node_id: uuid.UUID
) -> list[ShareableProperty]:
    in_use = {
        definition.stable_key: definition
        for definition in await session.scalars(
            select(AttributeDefinition)
            .where(
                AttributeDefinition.workspace_id == workspace_id,
                AttributeDefinition.retired_at.is_(None),
                AttributeDefinition.stable_key.not_in(NEVER_SHARED_KEYS),
            )
            .order_by(AttributeDefinition.revision)
        )
    }
    values: dict[str, ShareableProperty] = {}
    stocked = False
    for value, key in await session.execute(
        select(NodeAttributeValue, AttributeDefinition.stable_key)
        .join(
            AttributeDefinition,
            AttributeDefinition.id == NodeAttributeValue.attribute_definition_id,
        )
        .where(
            NodeAttributeValue.workspace_id == workspace_id,
            AttributeDefinition.workspace_id == workspace_id,
            NodeAttributeValue.node_id == node_id,
            NodeAttributeValue.is_current,
            NodeAttributeValue.review_state.in_(["accepted", "edited"]),
        )
        .order_by(NodeAttributeValue.created_at)
    ):
        stocked = stocked or key in STOCK_PROPERTY_KEYS
        definition = in_use.get(key)
        if definition is None:
            continue
        shown = _text(value.value)
        if shown is None:
            values.pop(key, None)
            continue
        values[key] = ShareableProperty(
            key=key,
            display_name=definition.display_name,
            value_type=definition.value_type,
            text=f"{shown} {value.unit}" if value.unit else shown,
        )
    if stocked:
        # "Six chairs" describes a thing. How many are left of a supply does not.
        values.pop(QUANTITY_KEY, None)
    return sorted(
        values.values(), key=lambda item: (-in_use[item.key].display_priority, item.display_name)
    )


def _text(value: object) -> str | None:
    """The value in words, or nothing for a structure that could hold more than it shows."""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, int | float):
        return f"{value:.12g}"
    if isinstance(value, list):
        parts = [_text(part) for part in value if not isinstance(part, list)]
        return ", ".join(part for part in parts if part) if all(parts) and parts else None
    if isinstance(value, dict) and value.get("amount") and value.get("currency"):
        # A price also holds notes and where it came from. Those stay here.
        return f"{value['amount']} {value['currency']}"
    return None


async def _book(
    session: AsyncSession, workspace_id: uuid.UUID, node_id: uuid.UUID
) -> ShareableBook | None:
    edition = await session.scalar(
        select(BookEdition)
        .join(NodeBookBinding, NodeBookBinding.edition_id == BookEdition.id)
        .where(
            BookEdition.workspace_id == workspace_id,
            NodeBookBinding.workspace_id == workspace_id,
            NodeBookBinding.node_id == node_id,
            NodeBookBinding.is_current,
            NodeBookBinding.review_state.in_(["accepted", "edited"]),
        )
        .limit(1)
    )
    if edition is None:
        return None
    authors = await session.scalars(
        select(BookContributor.display_name)
        .join(BookEditionContributor, BookEditionContributor.contributor_id == BookContributor.id)
        .where(
            BookContributor.workspace_id == workspace_id,
            BookEditionContributor.edition_id == edition.id,
            BookEditionContributor.role == "author",
        )
        .order_by(BookEditionContributor.position)
    )
    isbn = await session.scalar(
        select(BookIdentifier.normalized_value)
        .where(
            BookIdentifier.workspace_id == workspace_id,
            BookIdentifier.edition_id == edition.id,
            BookIdentifier.identifier_type.startswith("isbn"),
            BookIdentifier.review_state.in_(["accepted", "edited"]),
        )
        .order_by(func.length(BookIdentifier.normalized_value).desc())
        .limit(1)
    )
    return ShareableBook(
        title=edition.title,
        subtitle=edition.subtitle,
        authors=list(authors),
        publisher=edition.publisher,
        published=edition.publication_date_text
        or (str(edition.publication_date.year) if edition.publication_date else None),
        isbn=isbn,
    )


def missing_choices(
    parts: Shareable, *, photo_ids: Collection[uuid.UUID], property_keys: Collection[str]
) -> bool:
    """Whether something chosen is not, or no longer, among what may be shown."""
    return not (
        set(photo_ids) <= {photo.id for photo in parts.photos}
        and set(property_keys) <= {item.key for item in parts.properties}
    )

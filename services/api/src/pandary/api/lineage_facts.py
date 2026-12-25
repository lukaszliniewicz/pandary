from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.api.lineage_models import SplitPartInput
from pandary.api.metadata import _normalized_attribute_parts, _validate_attribute_value
from pandary.db.base import JsonObject
from pandary.db.models import (
    AttributeDefinition,
    Node,
    NodeAttributeValue,
    NodeBookBinding,
    NodeDecompositionProposal,
    NodeFieldValue,
    NodeTag,
    NodeTaxonValue,
    Taxon,
)
from pandary.domain.stock import QUANTITY_KEY, STOCK_PROPERTY_KEYS
from pandary.domain.tags import normalized_tag_name, resolve_tag
from pandary.domain.taxonomy import resolve_category_key
from pandary.processing.proposals import (
    NormalizedProposal,
    TaxonomyProposal,
    normalize_model_proposal,
)


def _canonical_taxonomy_proposals(proposal: NormalizedProposal) -> list[TaxonomyProposal]:
    """Order taxonomy advisory locks independently from model-output order."""

    return sorted(proposal.taxonomy, key=lambda taxonomy: taxonomy.path)


def _canonical_tag_names(proposal: NormalizedProposal) -> list[str]:
    """Order tag advisory locks by their normalized identity."""

    return sorted(proposal.tags, key=lambda tag: (normalized_tag_name(tag), tag))


def _snapshot(node: Node, kind_key: str, quantity: int | None) -> JsonObject:
    return {
        "node_id": str(node.id),
        "parent_id": str(node.parent_id) if node.parent_id is not None else None,
        "kind_key": kind_key,
        "title": node.provisional_name,
        "description": node.description,
        "quantity": quantity,
        "record_state": node.record_state,
        "representative_media_id": (
            str(node.representative_media_id) if node.representative_media_id is not None else None
        ),
        "representative_media_source": (
            node.representative_media_source
            if node.representative_media_id is not None
            and node.representative_media_source in {"manual", "automatic", "unknown"}
            else "unknown"
            if node.representative_media_id is not None
            else None
        ),
        "version": node.version,
    }


async def _definitions(
    session: AsyncSession, workspace_id: uuid.UUID
) -> dict[str, AttributeDefinition]:
    rows = list(
        (
            await session.scalars(
                select(AttributeDefinition)
                .where(
                    AttributeDefinition.workspace_id == workspace_id,
                    AttributeDefinition.retired_at.is_(None),
                )
                .order_by(
                    AttributeDefinition.stable_key,
                    AttributeDefinition.revision.desc(),
                )
            )
        ).all()
    )
    result: dict[str, AttributeDefinition] = {}
    for definition in rows:
        result.setdefault(definition.stable_key, definition)
    return result


async def _quantity_for_node(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    definition: AttributeDefinition | None,
) -> int | None:
    if definition is None:
        return None
    value = await session.scalar(
        select(NodeAttributeValue.value)
        .join(
            AttributeDefinition,
            AttributeDefinition.id == NodeAttributeValue.attribute_definition_id,
        )
        .where(
            NodeAttributeValue.workspace_id == workspace_id,
            NodeAttributeValue.node_id == node_id,
            # Counts entered before the property was last edited still count.
            AttributeDefinition.stable_key == definition.stable_key,
            NodeAttributeValue.is_current,
            NodeAttributeValue.review_state.not_in(["rejected", "superseded"]),
        )
        .order_by(NodeAttributeValue.created_at.desc())
        .limit(1)
    )
    return value if isinstance(value, int) and not isinstance(value, bool) else None


async def _inherit_source_facts(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    source_node_id: uuid.UUID,
    result_node_id: uuid.UUID,
    inherit_stock: bool,
    excluded_field_keys: set[str],
    excluded_property_keys: frozenset[str] = frozenset(),
) -> None:
    # Values the result already holds (its own proposal or overrides) stay; the
    # current-value indexes allow one per key.
    held_fields = set(
        await session.scalars(
            select(NodeFieldValue.field_key).where(
                NodeFieldValue.node_id == result_node_id, NodeFieldValue.is_current
            )
        )
    )
    held_attributes = set(
        await session.scalars(
            select(NodeAttributeValue.attribute_definition_id).where(
                NodeAttributeValue.node_id == result_node_id,
                NodeAttributeValue.is_current,
            )
        )
    )
    held_taxa = set(
        await session.scalars(
            select(NodeTaxonValue.taxon_id).where(
                NodeTaxonValue.node_id == result_node_id, NodeTaxonValue.is_current
            )
        )
    )
    excluded_field_keys = excluded_field_keys | held_fields
    field_values = (
        await session.scalars(
            select(NodeFieldValue).where(
                NodeFieldValue.workspace_id == workspace_id,
                NodeFieldValue.node_id == source_node_id,
                NodeFieldValue.is_current,
                or_(
                    NodeFieldValue.review_state.in_(["accepted", "edited"]),
                    NodeFieldValue.source_kind == "user",
                ),
            )
        )
    ).all()
    session.add_all(
        [
            NodeFieldValue(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=result_node_id,
                field_key=value.field_key,
                value=value.value,
                source_kind="lineage",
                confidence=None,
                review_state="accepted",
                evidence_observation_id=value.evidence_observation_id,
                is_current=True,
            )
            for value in field_values
            if value.field_key not in excluded_field_keys
        ]
    )
    attribute_values = (
        await session.scalars(
            select(NodeAttributeValue)
            .join(
                AttributeDefinition,
                AttributeDefinition.id == NodeAttributeValue.attribute_definition_id,
            )
            .where(
                NodeAttributeValue.workspace_id == workspace_id,
                NodeAttributeValue.node_id == source_node_id,
                NodeAttributeValue.is_current,
                AttributeDefinition.stable_key != QUANTITY_KEY,
                AttributeDefinition.stable_key.not_in(excluded_property_keys),
                or_(
                    literal(inherit_stock),
                    AttributeDefinition.stable_key.not_in(STOCK_PROPERTY_KEYS),
                    AttributeDefinition.value_type != "number",
                ),
                or_(
                    NodeAttributeValue.review_state.in_(["accepted", "edited"]),
                    NodeAttributeValue.source_kind == "user",
                ),
            )
        )
    ).all()
    session.add_all(
        [
            NodeAttributeValue(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=result_node_id,
                attribute_definition_id=value.attribute_definition_id,
                value=value.value,
                normalized_text=value.normalized_text,
                numeric_value=value.numeric_value,
                boolean_value=value.boolean_value,
                date_value=value.date_value,
                unit=value.unit,
                source_kind="lineage",
                confidence=None,
                review_state="accepted",
                evidence_observation_id=value.evidence_observation_id,
                is_current=True,
            )
            for value in attribute_values
            if value.attribute_definition_id not in held_attributes
        ]
    )
    taxon_values = (
        await session.scalars(
            select(NodeTaxonValue)
            .join(Taxon, Taxon.id == NodeTaxonValue.taxon_id)
            .where(
                NodeTaxonValue.workspace_id == workspace_id,
                Taxon.workspace_id == workspace_id,
                Taxon.governance_state == "governed",
                Taxon.archived_at.is_(None),
                NodeTaxonValue.node_id == source_node_id,
                NodeTaxonValue.is_current,
                or_(
                    NodeTaxonValue.review_state.in_(["accepted", "edited"]),
                    NodeTaxonValue.source_kind == "user",
                ),
            )
        )
    ).all()
    session.add_all(
        [
            NodeTaxonValue(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=result_node_id,
                taxon_id=value.taxon_id,
                source_kind="lineage",
                confidence=None,
                review_state="accepted",
                evidence_observation_id=value.evidence_observation_id,
                is_current=True,
            )
            for value in taxon_values
            if value.taxon_id not in held_taxa
        ]
    )
    tag_values = (
        await session.scalars(
            select(NodeTag).where(
                NodeTag.workspace_id == workspace_id,
                NodeTag.node_id == source_node_id,
                NodeTag.review_state.not_in(["proposed", "rejected", "superseded"]),
            )
        )
    ).all()
    session.add_all(
        [
            NodeTag(
                workspace_id=workspace_id,
                node_id=result_node_id,
                tag_id=value.tag_id,
                source_kind="lineage",
                review_state="accepted",
            )
            for value in tag_values
        ]
    )
    book_value = await session.scalar(
        select(NodeBookBinding).where(
            NodeBookBinding.workspace_id == workspace_id,
            NodeBookBinding.node_id == source_node_id,
            NodeBookBinding.is_current,
            or_(
                NodeBookBinding.review_state.in_(["accepted", "edited"]),
                NodeBookBinding.source_kind == "user",
            ),
        )
    )
    if book_value is not None:
        session.add(
            NodeBookBinding(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=result_node_id,
                edition_id=book_value.edition_id,
                source_kind="lineage",
                confidence=None,
                review_state="accepted",
                evidence_observation_id=book_value.evidence_observation_id,
                is_current=True,
            )
        )


async def _apply_item_proposal(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node: Node,
    proposal_record: NodeDecompositionProposal,
    content: dict[str, Any],
    part: SplitPartInput,
    definitions: dict[str, AttributeDefinition],
) -> tuple[int, list[str]]:
    proposal = normalize_model_proposal(content, allow_items=False)
    issues = list(proposal.issues)
    applied = 0
    title_override = (
        part.provisional_name.strip()
        if "provisional_name" in part.model_fields_set
        and part.provisional_name is not None
        and part.provisional_name.strip()
        else None
    )
    description_override = (
        part.description.strip()
        if "description" in part.model_fields_set
        and part.description is not None
        and part.description.strip()
        else None
    )
    title_proposal = proposal.fields.get("title")
    if title_override is not None:
        node.provisional_name = title_override
        session.add(
            NodeFieldValue(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=node.id,
                field_key="title",
                value=title_override,
                source_kind="user",
                confidence=None,
                review_state="accepted",
                evidence_observation_id=proposal_record.evidence_observation_id,
                is_current=True,
            )
        )
    elif title_proposal is not None and isinstance(title_proposal.value, str):
        node.provisional_name = title_proposal.value[:320]
    if description_override is not None:
        node.description = description_override
        session.add(
            NodeFieldValue(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=node.id,
                field_key="description",
                value=description_override,
                source_kind="user",
                confidence=None,
                review_state="accepted",
                evidence_observation_id=proposal_record.evidence_observation_id,
                is_current=True,
            )
        )
    for key, value in proposal.fields.items():
        if (key == "title" and title_override is not None) or (
            key == "description" and description_override is not None
        ):
            continue
        session.add(
            NodeFieldValue(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=node.id,
                field_key=key,
                value=value.value,
                source_kind="model",
                confidence=value.confidence,
                review_state="proposed",
                evidence_observation_id=proposal_record.evidence_observation_id,
                stage_run_id=proposal_record.stage_run_id,
                is_current=True,
            )
        )
        applied += 1
    for attribute in proposal.attributes:
        if attribute.key == "quantity" and part.quantity is not None:
            continue
        definition = definitions.get(attribute.key)
        if definition is None:
            issues.append(f"Ignored unknown attribute key {attribute.key!r}")
            continue
        try:
            _validate_attribute_value(definition, attribute.value)
        except HTTPException:
            issues.append(
                f"Ignored {attribute.key!r}: value does not match {definition.value_type}"
            )
            continue
        normalized_text, numeric_value, boolean_value, date_value = _normalized_attribute_parts(
            attribute.value
        )
        session.add(
            NodeAttributeValue(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=node.id,
                attribute_definition_id=definition.id,
                value=attribute.value,
                normalized_text=normalized_text,
                numeric_value=numeric_value,
                boolean_value=boolean_value,
                date_value=date_value,
                unit=attribute.unit,
                source_kind="model",
                confidence=attribute.confidence,
                review_state="proposed",
                evidence_observation_id=proposal_record.evidence_observation_id,
                stage_run_id=proposal_record.stage_run_id,
                is_current=True,
            )
        )
        applied += 1
    for _taxonomy in _canonical_taxonomy_proposals(proposal):
        issues.append("Ignored legacy model taxonomy path; Categories are selected by key")
    for category in sorted(proposal.categories, key=lambda value: value.stable_key):
        if proposal_record.stage_run_id is None:
            issues.append("Ignored category without a durable model stage")
            continue
        taxon = await resolve_category_key(
            session, workspace_id=workspace_id, stable_key=category.stable_key
        )
        if taxon is None:
            issues.append(
                f"Unmapped category suggestion {category.stable_key!r} retained for review"
            )
            continue
        session.add(
            NodeTaxonValue(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=node.id,
                taxon_id=taxon.id,
                source_kind="model",
                confidence=category.confidence,
                review_state="proposed",
                evidence_observation_id=proposal_record.evidence_observation_id,
                stage_run_id=proposal_record.stage_run_id,
                is_current=True,
            )
        )
        applied += 1
    for name in _canonical_tag_names(proposal):
        tag = await resolve_tag(session, workspace_id=workspace_id, name=name)
        session.add(
            NodeTag(
                workspace_id=workspace_id,
                node_id=node.id,
                tag_id=tag.id,
                source_kind="model",
                review_state="proposed",
            )
        )
        applied += 1
    return applied, issues


async def _supersede_source_proposals(
    session: AsyncSession, *, workspace_id: uuid.UUID, node_id: uuid.UUID
) -> None:
    values: list[NodeFieldValue | NodeAttributeValue | NodeTaxonValue | NodeBookBinding] = []
    values.extend(
        (
            await session.scalars(
                select(NodeFieldValue).where(
                    NodeFieldValue.workspace_id == workspace_id,
                    NodeFieldValue.node_id == node_id,
                    NodeFieldValue.review_state == "proposed",
                    NodeFieldValue.is_current,
                )
            )
        ).all()
    )
    values.extend(
        (
            await session.scalars(
                select(NodeAttributeValue).where(
                    NodeAttributeValue.workspace_id == workspace_id,
                    NodeAttributeValue.node_id == node_id,
                    NodeAttributeValue.review_state == "proposed",
                    NodeAttributeValue.is_current,
                )
            )
        ).all()
    )
    values.extend(
        (
            await session.scalars(
                select(NodeTaxonValue).where(
                    NodeTaxonValue.workspace_id == workspace_id,
                    NodeTaxonValue.node_id == node_id,
                    NodeTaxonValue.review_state == "proposed",
                    NodeTaxonValue.is_current,
                )
            )
        ).all()
    )
    values.extend(
        (
            await session.scalars(
                select(NodeBookBinding).where(
                    NodeBookBinding.workspace_id == workspace_id,
                    NodeBookBinding.node_id == node_id,
                    NodeBookBinding.review_state == "proposed",
                    NodeBookBinding.is_current,
                )
            )
        ).all()
    )
    for value in values:
        value.is_current = False
        value.review_state = "superseded"
    tags = (
        await session.scalars(
            select(NodeTag).where(
                NodeTag.workspace_id == workspace_id,
                NodeTag.node_id == node_id,
                NodeTag.review_state == "proposed",
            )
        )
    ).all()
    for tag_value in tags:
        tag_value.review_state = "superseded"
    decomposition_values = (
        await session.scalars(
            select(NodeDecompositionProposal).where(
                NodeDecompositionProposal.workspace_id == workspace_id,
                NodeDecompositionProposal.node_id == node_id,
                NodeDecompositionProposal.review_state == "proposed",
                NodeDecompositionProposal.is_current,
            )
        )
    ).all()
    for decomposition_value in decomposition_values:
        decomposition_value.is_current = False
        decomposition_value.review_state = "superseded"

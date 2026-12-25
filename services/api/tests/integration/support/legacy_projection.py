"""Frozen copy of services/api/src/pandary/domain/projection.py at aa27796.

Kept only as test evidence that the batched projection produces the same rows,
search text, taxonomy order, embedding schedules and change events as the
per-node implementation it replaced. Do not update this module.
"""

import uuid

from sqlalchemy import delete, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import (
    AttributeDefinition,
    BookContributor,
    BookEdition,
    BookEditionContributor,
    BookIdentifier,
    BookWork,
    CatalogueDocument,
    MediaAsset,
    Node,
    NodeAttributeValue,
    NodeBookBinding,
    NodeFieldValue,
    NodeKind,
    NodeTag,
    NodeTaxonValue,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    Tag,
    Taxon,
)
from pandary.documents.service import selected_document_text
from pandary.domain.taxonomy import category_paths
from pandary.media.derivatives import media_is_valid_representative
from pandary.search.embeddings import schedule_node_embeddings


async def _book_projection(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
) -> tuple[dict[str, object], list[str], str | None, str | None]:
    row = (
        await session.execute(
            select(NodeBookBinding, BookEdition, BookWork)
            .join(BookEdition, BookEdition.id == NodeBookBinding.edition_id)
            .outerjoin(BookWork, BookWork.id == BookEdition.work_id)
            .where(
                NodeBookBinding.workspace_id == workspace_id,
                BookEdition.workspace_id == workspace_id,
                or_(BookWork.id.is_(None), BookWork.workspace_id == workspace_id),
                NodeBookBinding.node_id == node_id,
                NodeBookBinding.is_current,
                NodeBookBinding.review_state.not_in(["rejected", "superseded"]),
            )
        )
    ).one_or_none()
    if row is None:
        return {}, [], None, None
    _, edition, work = row
    contributor_rows = (
        await session.execute(
            select(BookEditionContributor, BookContributor)
            .join(
                BookContributor,
                BookContributor.id == BookEditionContributor.contributor_id,
            )
            .where(
                BookEditionContributor.workspace_id == workspace_id,
                BookContributor.workspace_id == workspace_id,
                BookEditionContributor.edition_id == edition.id,
            )
            .order_by(BookEditionContributor.position)
        )
    ).all()
    identifier_subjects = [BookIdentifier.edition_id == edition.id]
    if edition.work_id is not None:
        identifier_subjects.append(BookIdentifier.work_id == edition.work_id)
    identifiers = list(
        (
            await session.scalars(
                select(BookIdentifier)
                .where(
                    BookIdentifier.workspace_id == workspace_id,
                    or_(*identifier_subjects),
                    BookIdentifier.review_state.not_in(["rejected", "superseded"]),
                )
                .order_by(BookIdentifier.identifier_type, BookIdentifier.normalized_value)
            )
        ).all()
    )
    contributor_data = [
        {
            "name": contributor.display_name,
            "role": association.role,
            "credited_as": association.credited_as,
        }
        for association, contributor in contributor_rows
    ]
    identifier_data = [
        {"scheme": identifier.identifier_type, "value": identifier.normalized_value}
        for identifier in identifiers
    ]
    bibliographic: dict[str, object] = {
        "edition_id": str(edition.id),
        "work_id": str(edition.work_id) if edition.work_id is not None else None,
        "title": edition.title,
        "work_title": work.canonical_title if work is not None else None,
        "subtitle": edition.subtitle,
        "contributors": contributor_data,
        "publisher": edition.publisher,
        "publication_date": (
            edition.publication_date.isoformat()
            if edition.publication_date is not None
            else edition.publication_date_text
        ),
        "languages": edition.languages,
        "identifiers": identifier_data,
        "subjects": edition.subjects,
        "series": edition.series,
        "series_volume": edition.series_volume,
        "physical_format": edition.physical_format,
        "cover_references": edition.cover_references,
    }
    search_parts = [
        value
        for value in (
            edition.title,
            work.canonical_title if work is not None else None,
            edition.subtitle,
            edition.publisher,
            edition.series,
            *(contributor.display_name for _, contributor in contributor_rows),
            *(identifier.normalized_value for identifier in identifiers),
            *(value for value in edition.subjects if isinstance(value, str)),
        )
        if value
    ]
    return bibliographic, search_parts, edition.title, edition.description


async def project_catalogue_node(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    source_version: int,
) -> None:
    row = (
        await session.execute(
            select(Node, NodeKind)
            .join(NodeKind, NodeKind.id == Node.kind_id)
            .where(
                Node.id == node_id,
                Node.workspace_id == workspace_id,
                NodeKind.workspace_id == workspace_id,
            )
        )
    ).one_or_none()
    if row is None:
        return
    node, kind = row
    if node.deleted_at is not None:
        await session.execute(
            delete(CatalogueDocument).where(
                CatalogueDocument.workspace_id == workspace_id,
                CatalogueDocument.node_id == node_id,
            )
        )
        await schedule_node_embeddings(
            session,
            workspace_id=workspace_id,
            node_id=node_id,
            source_version=source_version,
        )
        return

    observations = (
        await session.scalars(
            select(Observation)
            .join(
                ObservationNodeLink,
                ObservationNodeLink.observation_id == Observation.id,
            )
            .where(
                Observation.workspace_id == workspace_id,
                ObservationNodeLink.workspace_id == workspace_id,
                ObservationNodeLink.node_id == node_id,
            )
            .order_by(Observation.received_at)
        )
    ).all()
    field_values = (
        await session.scalars(
            select(NodeFieldValue)
            .where(
                NodeFieldValue.workspace_id == workspace_id,
                NodeFieldValue.node_id == node_id,
                NodeFieldValue.is_current,
                NodeFieldValue.review_state.not_in(["rejected", "superseded"]),
            )
            .order_by(NodeFieldValue.created_at.desc())
        )
    ).all()
    current_fields = {value.field_key: value.value for value in field_values}
    attribute_rows = (
        await session.execute(
            select(NodeAttributeValue, AttributeDefinition)
            .join(
                AttributeDefinition,
                AttributeDefinition.id == NodeAttributeValue.attribute_definition_id,
            )
            .where(
                NodeAttributeValue.workspace_id == workspace_id,
                AttributeDefinition.workspace_id == workspace_id,
                NodeAttributeValue.node_id == node_id,
                NodeAttributeValue.is_current,
                NodeAttributeValue.review_state.not_in(["rejected", "superseded"]),
            )
        )
    ).all()
    attributes = {definition.stable_key: value.value for value, definition in attribute_rows}
    taxonomy_rows = list(
        await session.scalars(
            select(Taxon)
            .join(NodeTaxonValue, NodeTaxonValue.taxon_id == Taxon.id)
            .where(
                Taxon.workspace_id == workspace_id,
                Taxon.governance_state == "governed",
                Taxon.archived_at.is_(None),
                NodeTaxonValue.workspace_id == workspace_id,
                NodeTaxonValue.node_id == node_id,
                NodeTaxonValue.is_current,
                NodeTaxonValue.review_state.not_in(["rejected", "superseded"]),
            )
            .order_by(Taxon.sort_order, Taxon.display_name)
        )
    )
    taxon_paths = await category_paths(
        session, workspace_id=workspace_id, category_ids=[taxon.id for taxon in taxonomy_rows]
    )
    taxonomy_paths = [
        {
            "id": str(taxon.id),
            "stable_key": taxon.stable_key,
            "full_path": list(taxon_paths.get(taxon.id, (taxon.display_name,))),
            "governance_state": taxon.governance_state,
            "origin": taxon.origin,
        }
        for taxon in taxonomy_rows
    ]
    tags = list(
        (
            await session.scalars(
                select(Tag.name)
                .join(NodeTag, NodeTag.tag_id == Tag.id)
                .where(
                    Tag.workspace_id == workspace_id,
                    NodeTag.workspace_id == workspace_id,
                    NodeTag.node_id == node_id,
                )
                .order_by(Tag.name)
            )
        ).all()
    )
    bibliographic, book_search_parts, book_title, book_description = await _book_projection(
        session,
        workspace_id=workspace_id,
        node_id=node_id,
    )
    evidence_parts = [
        value
        for observation in observations
        for value in (observation.raw_user_text, observation.barcode_value)
        if value
    ]
    evidence_parts.extend(book_search_parts)
    selected_document = await selected_document_text(session, workspace_id, node_id)
    if selected_document:
        evidence_parts.append(selected_document)
    breadcrumb = (
        await session.execute(
            text(
                """
                WITH RECURSIVE ancestors AS (
                    SELECT node.id, node.parent_id, node.provisional_name,
                           kind.stable_key AS kind_key, current_code.code, 0 AS depth
                    FROM nodes AS node
                    JOIN node_kinds AS kind
                      ON kind.id = node.kind_id AND kind.workspace_id = :workspace_id
                    LEFT JOIN node_codes AS current_code
                      ON current_code.workspace_id = :workspace_id
                     AND current_code.node_id = node.id
                     AND current_code.state = 'current'
                    WHERE node.workspace_id = :workspace_id AND node.id = :node_id
                    UNION ALL
                    SELECT parent.id, parent.parent_id, parent.provisional_name,
                           kind.stable_key, current_code.code, child.depth + 1
                    FROM nodes AS parent
                    JOIN ancestors AS child ON parent.id = child.parent_id
                    JOIN node_kinds AS kind
                      ON kind.id = parent.kind_id AND kind.workspace_id = :workspace_id
                    LEFT JOIN node_codes AS current_code
                      ON current_code.workspace_id = :workspace_id
                     AND current_code.node_id = parent.id
                     AND current_code.state = 'current'
                    WHERE parent.workspace_id = :workspace_id
                )
                SELECT array_agg(
                    jsonb_build_object(
                        'id', ancestors.id, 'name', ancestors.provisional_name,
                        'kind_key', ancestors.kind_key, 'code', ancestors.code
                    )
                    ORDER BY ancestors.depth DESC
                )
                FROM ancestors
                """
            ),
            {"workspace_id": workspace_id, "node_id": node_id},
        )
    ).scalar_one()
    representative_media_id = None
    if node.representative_media_id is not None:
        representative_media_id = (
            node.representative_media_id
            if await media_is_valid_representative(
                session,
                workspace_id=workspace_id,
                node_id=node_id,
                media_id=node.representative_media_id,
            )
            else None
        )
    if representative_media_id is None:
        representative_media_id = await session.scalar(
            select(MediaAsset.id)
            .join(ObservationMedia, ObservationMedia.media_asset_id == MediaAsset.id)
            .join(Observation, Observation.id == ObservationMedia.observation_id)
            .join(
                ObservationNodeLink,
                ObservationNodeLink.observation_id == Observation.id,
            )
            .where(
                Observation.workspace_id == workspace_id,
                ObservationMedia.workspace_id == workspace_id,
                ObservationNodeLink.workspace_id == workspace_id,
                ObservationNodeLink.node_id == node_id,
                MediaAsset.workspace_id == workspace_id,
                MediaAsset.status == "available",
                MediaAsset.mime_type.like("image/%"),
            )
            .order_by(Observation.received_at.desc(), ObservationMedia.position)
            .limit(1)
        )
    fallback_title = next(
        (
            observation.raw_user_text.strip()[:120]
            for observation in reversed(observations)
            if observation.raw_user_text and observation.raw_user_text.strip()
        ),
        None,
    )
    proposed_title = current_fields.get("title")
    title = (
        proposed_title
        if isinstance(proposed_title, str) and proposed_title.strip()
        else book_title
        or node.provisional_name
        or fallback_title
        or f"Unidentified {kind.display_name.casefold()}"
    )
    proposed_description = current_fields.get("description")
    description = (
        proposed_description
        if isinstance(proposed_description, str)
        else node.description or book_description
    )
    values = {
        "id": uuid.uuid7(),
        "workspace_id": workspace_id,
        "node_id": node_id,
        "source_version": source_version,
        "parent_id": node.parent_id,
        "kind_key": kind.stable_key,
        "title": title,
        "description": description,
        "breadcrumb": breadcrumb or [],
        "taxonomy_paths": taxonomy_paths,
        "attributes": attributes,
        "tags": tags,
        "bibliographic": bibliographic,
        "evidence_text": "\n".join(evidence_parts),
        "representative_media_id": representative_media_id,
        "review_state": node.record_state,
    }
    statement = (
        insert(CatalogueDocument)
        .values(**values)
        .on_conflict_do_update(
            constraint="uq_catalogue_documents_workspace_id_node_id",
            set_={key: value for key, value in values.items() if key not in {"id", "workspace_id"}},
            where=CatalogueDocument.source_version <= source_version,
        )
    )
    await session.execute(statement)
    await schedule_node_embeddings(
        session,
        workspace_id=workspace_id,
        node_id=node_id,
        source_version=source_version,
    )

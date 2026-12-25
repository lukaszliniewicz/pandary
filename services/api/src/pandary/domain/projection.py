import uuid
from collections.abc import Mapping, Sequence

from sqlalchemy import bindparam, delete, or_, select, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID, insert
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import (
    AttributeDefinition,
    BookContributor,
    BookEdition,
    BookEditionContributor,
    BookIdentifier,
    BookWork,
    CatalogueDocument,
    DocumentRevision,
    MediaAsset,
    Node,
    NodeAttributeValue,
    NodeBookBinding,
    NodeFieldValue,
    NodeKind,
    NodeLineageEvent,
    NodeLineageMember,
    NodeTag,
    NodeTaxonValue,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    Tag,
    Taxon,
)
from pandary.documents.contracts import SourcePage
from pandary.documents.service import source_digest
from pandary.media.derivatives import (
    CropIntentError,
    crop_intent_matches_media,
    parse_crop_intent,
)
from pandary.search.embeddings import schedule_nodes_embeddings

_PROJECTION_BATCH_SIZE = 200


def _category_path_map(
    categories: Sequence[Taxon],
    category_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, tuple[str, ...]]:
    """Render canonical root-to-leaf paths from one loaded taxonomy snapshot."""

    by_id = {category.id: category for category in categories}
    result: dict[uuid.UUID, tuple[str, ...]] = {}
    for category_id in category_ids:
        current = by_id.get(category_id)
        if current is None:
            continue
        path: list[str] = []
        visited: set[uuid.UUID] = set()
        while current.id not in visited:
            visited.add(current.id)
            path.append(current.display_name)
            if current.parent_id is None:
                break
            parent = by_id.get(current.parent_id)
            if parent is None:
                break
            current = parent
        result[category_id] = tuple(reversed(path))
    return result


def _book_projection_values(
    edition: BookEdition,
    work: BookWork | None,
    contributor_rows: Sequence[tuple[BookEditionContributor, BookContributor]],
    identifiers: Sequence[BookIdentifier],
) -> tuple[dict[str, object], list[str], str | None, str | None]:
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


async def _project_catalogue_chunk(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: list[uuid.UUID],
    source_versions: Mapping[uuid.UUID, int] | None,
    taxonomy: list[Taxon] | None,
) -> tuple[list[Taxon] | None, list[uuid.UUID]]:
    node_rows = (
        await session.execute(
            select(Node, NodeKind)
            .join(NodeKind, NodeKind.id == Node.kind_id)
            .where(
                Node.id.in_(node_ids),
                Node.workspace_id == workspace_id,
                NodeKind.workspace_id == workspace_id,
            )
            .order_by(Node.id)
        )
    ).all()
    if not node_rows:
        return taxonomy, []
    found_ids = [node.id for node, _ in node_rows]
    deleted_ids = [node.id for node, _ in node_rows if node.deleted_at is not None]
    active_rows = [(node, kind) for node, kind in node_rows if node.deleted_at is None]
    if deleted_ids:
        await session.execute(
            delete(CatalogueDocument).where(
                CatalogueDocument.workspace_id == workspace_id,
                CatalogueDocument.node_id.in_(deleted_ids),
            )
        )
    if not active_rows:
        return taxonomy, found_ids

    active_ids = [node.id for node, _ in active_rows]
    nodes_by_id = {node.id: node for node, _ in active_rows}
    if taxonomy is None:
        taxonomy = list(
            (await session.scalars(select(Taxon).where(Taxon.workspace_id == workspace_id))).all()
        )

    observations_by_node: dict[uuid.UUID, list[Observation]] = {
        node_id: [] for node_id in active_ids
    }
    for observation, node_id in (
        await session.execute(
            select(Observation, ObservationNodeLink.node_id)
            .join(ObservationNodeLink, ObservationNodeLink.observation_id == Observation.id)
            .where(
                Observation.workspace_id == workspace_id,
                ObservationNodeLink.workspace_id == workspace_id,
                ObservationNodeLink.node_id.in_(active_ids),
            )
            .order_by(ObservationNodeLink.node_id, Observation.received_at)
        )
    ).all():
        observations_by_node[node_id].append(observation)

    current_fields_by_node: dict[uuid.UUID, dict[str, object]] = {
        node_id: {} for node_id in active_ids
    }
    for field_value in (
        await session.scalars(
            select(NodeFieldValue)
            .where(
                NodeFieldValue.workspace_id == workspace_id,
                NodeFieldValue.node_id.in_(active_ids),
                NodeFieldValue.is_current,
                NodeFieldValue.review_state.not_in(["rejected", "superseded"]),
            )
            .order_by(NodeFieldValue.node_id, NodeFieldValue.created_at.desc())
        )
    ).all():
        current_fields_by_node[field_value.node_id][field_value.field_key] = field_value.value

    attributes_by_node: dict[uuid.UUID, dict[str, object]] = {node_id: {} for node_id in active_ids}
    for value, definition in (
        await session.execute(
            select(NodeAttributeValue, AttributeDefinition)
            .join(
                AttributeDefinition,
                AttributeDefinition.id == NodeAttributeValue.attribute_definition_id,
            )
            .where(
                NodeAttributeValue.workspace_id == workspace_id,
                AttributeDefinition.workspace_id == workspace_id,
                NodeAttributeValue.node_id.in_(active_ids),
                NodeAttributeValue.is_current,
                NodeAttributeValue.review_state.not_in(["rejected", "superseded"]),
            )
        )
    ).all():
        attributes_by_node[value.node_id][definition.stable_key] = value.value

    taxonomy_by_node: dict[uuid.UUID, list[Taxon]] = {node_id: [] for node_id in active_ids}
    for taxon, node_id in (
        await session.execute(
            select(Taxon, NodeTaxonValue.node_id)
            .join(NodeTaxonValue, NodeTaxonValue.taxon_id == Taxon.id)
            .where(
                Taxon.workspace_id == workspace_id,
                Taxon.governance_state == "governed",
                Taxon.archived_at.is_(None),
                NodeTaxonValue.workspace_id == workspace_id,
                NodeTaxonValue.node_id.in_(active_ids),
                NodeTaxonValue.is_current,
                NodeTaxonValue.review_state.not_in(["rejected", "superseded"]),
            )
            .order_by(NodeTaxonValue.node_id, Taxon.sort_order, Taxon.display_name)
        )
    ).all():
        taxonomy_by_node[node_id].append(taxon)
    taxonomy_ids = list(
        dict.fromkeys(taxon.id for taxa in taxonomy_by_node.values() for taxon in taxa)
    )
    taxon_paths = _category_path_map(taxonomy, taxonomy_ids)

    tags_by_node: dict[uuid.UUID, list[str]] = {node_id: [] for node_id in active_ids}
    for tag_name, node_id in (
        await session.execute(
            select(Tag.name, NodeTag.node_id)
            .join(NodeTag, NodeTag.tag_id == Tag.id)
            .where(
                Tag.workspace_id == workspace_id,
                NodeTag.workspace_id == workspace_id,
                NodeTag.node_id.in_(active_ids),
            )
            .order_by(NodeTag.node_id, Tag.name)
        )
    ).all():
        tags_by_node[node_id].append(tag_name)

    book_rows = (
        await session.execute(
            select(NodeBookBinding, BookEdition, BookWork)
            .join(BookEdition, BookEdition.id == NodeBookBinding.edition_id)
            .outerjoin(BookWork, BookWork.id == BookEdition.work_id)
            .where(
                NodeBookBinding.workspace_id == workspace_id,
                BookEdition.workspace_id == workspace_id,
                or_(BookWork.id.is_(None), BookWork.workspace_id == workspace_id),
                NodeBookBinding.node_id.in_(active_ids),
                NodeBookBinding.is_current,
                NodeBookBinding.review_state.not_in(["rejected", "superseded"]),
            )
        )
    ).all()
    book_by_node: dict[uuid.UUID, tuple[BookEdition, BookWork | None]] = {
        binding.node_id: (edition, work) for binding, edition, work in book_rows
    }
    edition_ids = list({edition.id for edition, _ in book_by_node.values()})
    contributors_by_edition: dict[
        uuid.UUID, list[tuple[BookEditionContributor, BookContributor]]
    ] = {edition_id: [] for edition_id in edition_ids}
    if edition_ids:
        for association, contributor in (
            await session.execute(
                select(BookEditionContributor, BookContributor)
                .join(
                    BookContributor,
                    BookContributor.id == BookEditionContributor.contributor_id,
                )
                .where(
                    BookEditionContributor.workspace_id == workspace_id,
                    BookContributor.workspace_id == workspace_id,
                    BookEditionContributor.edition_id.in_(edition_ids),
                )
                .order_by(BookEditionContributor.edition_id, BookEditionContributor.position)
            )
        ).all():
            contributors_by_edition[association.edition_id].append((association, contributor))
    work_ids = list({work.id for _, work in book_by_node.values() if work is not None})
    identifiers: list[BookIdentifier] = []
    if edition_ids:
        identifier_subjects = [BookIdentifier.edition_id.in_(edition_ids)]
        if work_ids:
            identifier_subjects.append(BookIdentifier.work_id.in_(work_ids))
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
    book_projection_by_node: dict[
        uuid.UUID, tuple[dict[str, object], list[str], str | None, str | None]
    ] = {}
    for node_id, (edition, work) in book_by_node.items():
        edition_identifiers = [
            identifier
            for identifier in identifiers
            if identifier.edition_id == edition.id
            or (edition.work_id is not None and identifier.work_id == edition.work_id)
        ]
        book_projection_by_node[node_id] = _book_projection_values(
            edition,
            work,
            contributors_by_edition.get(edition.id, []),
            edition_identifiers,
        )

    current_revisions = {
        revision.node_id: revision
        for revision in (
            await session.scalars(
                select(DocumentRevision).where(
                    DocumentRevision.workspace_id == workspace_id,
                    DocumentRevision.node_id.in_(active_ids),
                    DocumentRevision.is_current,
                    DocumentRevision.review_state.in_(("accepted", "edited", "proposed")),
                )
            )
        ).all()
    }
    selected_document_by_node: dict[uuid.UUID, str] = {}
    document_node_ids = [
        node_id
        for node_id in active_ids
        if node_id in current_revisions
        and nodes_by_id[node_id].archived_at is None
        and nodes_by_id[node_id].deleted_at is None
    ]
    if document_node_ids:
        manifest_rows_by_node: dict[
            uuid.UUID, list[tuple[Observation, ObservationMedia, MediaAsset]]
        ] = {node_id: [] for node_id in document_node_ids}
        for observation, association, media, node_id in (
            await session.execute(
                select(Observation, ObservationMedia, MediaAsset, ObservationNodeLink.node_id)
                .join(
                    ObservationNodeLink,
                    (ObservationNodeLink.observation_id == Observation.id)
                    & (ObservationNodeLink.workspace_id == workspace_id),
                )
                .join(
                    ObservationMedia,
                    (ObservationMedia.observation_id == Observation.id)
                    & (ObservationMedia.workspace_id == workspace_id),
                )
                .join(
                    MediaAsset,
                    (MediaAsset.id == ObservationMedia.media_asset_id)
                    & (MediaAsset.workspace_id == workspace_id),
                )
                .where(
                    Observation.workspace_id == workspace_id,
                    ObservationNodeLink.node_id.in_(document_node_ids),
                    MediaAsset.status == "available",
                    MediaAsset.original_asset_id.is_(None),
                )
                .order_by(
                    ObservationNodeLink.node_id,
                    Observation.received_at,
                    Observation.id,
                    ObservationMedia.position,
                )
            )
        ).all():
            manifest_rows_by_node[node_id].append((observation, association, media))
        for node_id in document_node_ids:
            candidates: list[tuple[uuid.UUID, dict[str, object]]] = []
            seen: set[uuid.UUID] = set()
            for observation, _association, media in manifest_rows_by_node[node_id]:
                if media.id in seen or not (
                    media.mime_type.startswith("image/") or media.mime_type == "application/pdf"
                ):
                    continue
                seen.add(media.id)
                candidates.append(
                    (
                        media.id,
                        SourcePage(
                            page_id=str(media.id),
                            observation_id=observation.id,
                            media_asset_id=media.id,
                            original_sha256=media.sha256,
                            position=len(candidates),
                        ).model_dump(mode="json", exclude_none=True),
                    )
                )
            node = nodes_by_id[node_id]
            if node.photo_order_ids:
                photo_rank = {
                    media_id: index for index, media_id in enumerate(node.photo_order_ids)
                }
                candidates.sort(
                    key=lambda item: (
                        (0, photo_rank[item[0]])
                        if item[0] in photo_rank
                        else (1, item[1]["position"])
                    )
                )
            manifest = [dict(page, position=index) for index, (_, page) in enumerate(candidates)]
            revision = current_revisions[node_id]
            if source_digest(manifest) == revision.source_digest:
                selected_document_by_node[node_id] = revision.plain_text

    breadcrumb_by_node = {
        node_id: breadcrumb or []
        for node_id, breadcrumb in (
            await session.execute(
                text(
                    """
                    WITH RECURSIVE ancestors AS (
                        SELECT node.id AS origin_id, node.id, node.parent_id,
                               node.provisional_name,
                               kind.stable_key AS kind_key, current_code.code, 0 AS depth
                        FROM nodes AS node
                        JOIN node_kinds AS kind
                          ON kind.id = node.kind_id AND kind.workspace_id = :workspace_id
                        LEFT JOIN node_codes AS current_code
                          ON current_code.workspace_id = :workspace_id
                         AND current_code.node_id = node.id
                         AND current_code.state = 'current'
                        WHERE node.workspace_id = :workspace_id
                          AND node.id = ANY(:node_ids)
                        UNION ALL
                        SELECT child.origin_id, parent.id, parent.parent_id,
                               parent.provisional_name,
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
                    SELECT ancestors.origin_id,
                           array_agg(
                               jsonb_build_object(
                                   'id', ancestors.id,
                                   'name', ancestors.provisional_name,
                                   'kind_key', ancestors.kind_key,
                                   'code', ancestors.code
                               )
                               ORDER BY ancestors.depth DESC
                           )
                    FROM ancestors
                    GROUP BY ancestors.origin_id
                    """
                ).bindparams(bindparam("node_ids", type_=ARRAY(UUID(as_uuid=True)))),
                {"workspace_id": workspace_id, "node_ids": active_ids},
            )
        ).all()
    }

    representative_by_node: dict[uuid.UUID, uuid.UUID | None] = dict.fromkeys(active_ids)
    candidate_rep_ids = [
        node.representative_media_id
        for node, _ in active_rows
        if node.representative_media_id is not None
    ]
    if candidate_rep_ids:
        rep_media_by_id = {
            media.id: media
            for media in (
                await session.scalars(
                    select(MediaAsset).where(
                        MediaAsset.id.in_(set(candidate_rep_ids)),
                        MediaAsset.workspace_id == workspace_id,
                        MediaAsset.status == "available",
                        MediaAsset.mime_type.like("image/%"),
                    )
                )
            ).all()
        }
        original_media_ids = {
            media.id for media in rep_media_by_id.values() if media.original_asset_id is None
        }
        linked_pairs: set[tuple[uuid.UUID, uuid.UUID]] = set()
        if original_media_ids:
            linked_pairs = {
                (media_id, node_id)
                for media_id, node_id in (
                    await session.execute(
                        select(ObservationMedia.media_asset_id, ObservationNodeLink.node_id)
                        .join(
                            ObservationNodeLink,
                            (ObservationNodeLink.observation_id == ObservationMedia.observation_id)
                            & (ObservationNodeLink.workspace_id == ObservationMedia.workspace_id),
                        )
                        .where(
                            ObservationMedia.workspace_id == workspace_id,
                            ObservationNodeLink.workspace_id == workspace_id,
                            ObservationMedia.media_asset_id.in_(original_media_ids),
                            ObservationNodeLink.node_id.in_(active_ids),
                        )
                    )
                ).all()
            }
        derived_candidates = {
            node.id: rep_media_by_id[node.representative_media_id]
            for node, _ in active_rows
            if node.representative_media_id is not None
            and node.representative_media_id in rep_media_by_id
            and rep_media_by_id[node.representative_media_id].original_asset_id is not None
            and isinstance(
                rep_media_by_id[node.representative_media_id].derivation,
                dict,
            )
        }
        matched_derived: set[uuid.UUID] = set()
        if derived_candidates:
            lineage_rows = (
                await session.execute(
                    select(NodeLineageEvent, NodeLineageMember.node_id)
                    .join(
                        NodeLineageMember,
                        (NodeLineageMember.event_id == NodeLineageEvent.id)
                        & (NodeLineageMember.workspace_id == NodeLineageEvent.workspace_id),
                    )
                    .where(
                        NodeLineageEvent.workspace_id == workspace_id,
                        NodeLineageEvent.event_type.in_(("split", "crop")),
                        NodeLineageMember.workspace_id == workspace_id,
                        NodeLineageMember.node_id.in_(list(derived_candidates)),
                        NodeLineageMember.role == "result",
                    )
                )
            ).all()
            events_by_node: dict[uuid.UUID, list[NodeLineageEvent]] = {
                node_id: [] for node_id in derived_candidates
            }
            for event, node_id in lineage_rows:
                events_by_node[node_id].append(event)
            source_pairs: set[tuple[uuid.UUID, uuid.UUID]] = set()
            event_ids = {event.id for event, _ in lineage_rows}
            if event_ids:
                source_pairs = {
                    (event_id, media_id)
                    for event_id, media_id in (
                        await session.execute(
                            select(
                                NodeLineageMember.event_id,
                                ObservationMedia.media_asset_id,
                            )
                            .join(
                                ObservationNodeLink,
                                (ObservationNodeLink.node_id == NodeLineageMember.node_id)
                                & (
                                    ObservationNodeLink.workspace_id
                                    == NodeLineageMember.workspace_id
                                ),
                            )
                            .join(
                                ObservationMedia,
                                (
                                    ObservationMedia.observation_id
                                    == ObservationNodeLink.observation_id
                                )
                                & (
                                    ObservationMedia.workspace_id
                                    == ObservationNodeLink.workspace_id
                                ),
                            )
                            .where(
                                NodeLineageMember.workspace_id == workspace_id,
                                NodeLineageMember.event_id.in_(event_ids),
                                NodeLineageMember.role == "source",
                                ObservationNodeLink.workspace_id == workspace_id,
                                ObservationMedia.workspace_id == workspace_id,
                            )
                        )
                    ).all()
                }
            for node_id, media in derived_candidates.items():
                for event in events_by_node[node_id]:
                    raw_intents = (
                        event.detail.get("crop_intents") if isinstance(event.detail, dict) else None
                    )
                    raw_intent = (
                        raw_intents.get(str(node_id)) if isinstance(raw_intents, Mapping) else None
                    )
                    if not isinstance(raw_intent, Mapping):
                        continue
                    try:
                        intent = parse_crop_intent(raw_intent)
                    except CropIntentError:
                        continue
                    if (
                        crop_intent_matches_media(media, intent)
                        and (event.id, intent.source_media_id) in source_pairs
                    ):
                        matched_derived.add(node_id)
                        break
        for node, _ in active_rows:
            if node.representative_media_id is None:
                continue
            media = rep_media_by_id.get(node.representative_media_id)
            if media is None:
                continue
            if media.original_asset_id is None:
                if (media.id, node.id) in linked_pairs:
                    representative_by_node[node.id] = media.id
            elif node.id in matched_derived:
                representative_by_node[node.id] = media.id

    fallback_ids = [node_id for node_id in active_ids if representative_by_node[node_id] is None]
    if fallback_ids:
        for node_id, media_id in (
            await session.execute(
                select(ObservationNodeLink.node_id, MediaAsset.id)
                .select_from(MediaAsset)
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
                    ObservationNodeLink.node_id.in_(fallback_ids),
                    MediaAsset.workspace_id == workspace_id,
                    MediaAsset.status == "available",
                    MediaAsset.mime_type.like("image/%"),
                )
                .order_by(
                    ObservationNodeLink.node_id,
                    Observation.received_at.desc(),
                    ObservationMedia.position,
                )
                .distinct(ObservationNodeLink.node_id)
            )
        ).all():
            representative_by_node[node_id] = media_id

    values_rows: list[dict[str, object]] = []
    for node, kind in active_rows:
        node_id = node.id
        observations = observations_by_node[node_id]
        current_fields = current_fields_by_node[node_id]
        taxonomy_rows = taxonomy_by_node[node_id]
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
        bibliographic, book_search_parts, book_title, book_description = (
            book_projection_by_node.get(node_id, ({}, [], None, None))
        )
        evidence_parts = [
            value
            for observation in observations
            for value in (observation.raw_user_text, observation.barcode_value)
            if value
        ]
        evidence_parts.extend(book_search_parts)
        selected_document = selected_document_by_node.get(node_id)
        if selected_document:
            evidence_parts.append(selected_document)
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
        source_version = (
            source_versions[node_id]
            if source_versions is not None and node_id in source_versions
            else node.version
        )
        values_rows.append(
            {
                "id": uuid.uuid7(),
                "workspace_id": workspace_id,
                "node_id": node_id,
                "source_version": source_version,
                "parent_id": node.parent_id,
                "kind_key": kind.stable_key,
                "title": title,
                "description": description,
                "breadcrumb": breadcrumb_by_node.get(node_id, []),
                "taxonomy_paths": taxonomy_paths,
                "attributes": attributes_by_node[node_id],
                "tags": tags_by_node[node_id],
                "bibliographic": bibliographic,
                "evidence_text": "\n".join(evidence_parts),
                "representative_media_id": representative_by_node.get(node_id),
                "review_state": node.record_state,
            }
        )
    if values_rows:
        statement = insert(CatalogueDocument).values(values_rows)
        statement = statement.on_conflict_do_update(
            constraint="uq_catalogue_documents_workspace_id_node_id",
            set_={
                key: statement.excluded[key]
                for key in values_rows[0]
                if key not in {"id", "workspace_id"}
            },
            where=CatalogueDocument.source_version <= statement.excluded.source_version,
        )
        await session.execute(statement)
    return taxonomy, found_ids


async def project_catalogue_nodes(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: Sequence[uuid.UUID],
    source_versions: Mapping[uuid.UUID, int] | None = None,
    chunk_size: int = _PROJECTION_BATCH_SIZE,
) -> int:
    """Project catalogue documents for a set of nodes with batched input loads.

    The taxonomy is loaded once per call, large sets are processed in fixed-size
    chunks inside the caller's transaction, and embedding scheduling runs once
    for every node that was found.
    """
    ordered_ids = sorted(set(node_ids))
    if not ordered_ids:
        return 0
    taxonomy: list[Taxon] | None = None
    scheduled_ids: list[uuid.UUID] = []
    for start in range(0, len(ordered_ids), chunk_size):
        chunk_ids = ordered_ids[start : start + chunk_size]
        taxonomy, found_ids = await _project_catalogue_chunk(
            session,
            workspace_id=workspace_id,
            node_ids=chunk_ids,
            source_versions=source_versions,
            taxonomy=taxonomy,
        )
        scheduled_ids.extend(found_ids)
    if scheduled_ids:
        await schedule_nodes_embeddings(
            session,
            workspace_id=workspace_id,
            node_ids=scheduled_ids,
        )
    return len(scheduled_ids)


async def project_catalogue_node(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    source_version: int,
) -> None:
    await project_catalogue_nodes(
        session,
        workspace_id=workspace_id,
        node_ids=[node_id],
        source_versions={node_id: source_version},
    )


async def project_catalogue_subtree(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    root_node_id: uuid.UUID,
) -> int:
    """Refresh a moved node and every descendant using each node's current version."""
    rows = (
        await session.execute(
            text(
                """
                WITH RECURSIVE subtree AS (
                    SELECT id, version
                    FROM nodes
                    WHERE workspace_id = :workspace_id AND id = :root_node_id
                    UNION ALL
                    SELECT child.id, child.version
                    FROM nodes AS child
                    JOIN subtree AS parent ON child.parent_id = parent.id
                    WHERE child.workspace_id = :workspace_id
                )
                SELECT id, version FROM subtree
                """
            ),
            {"workspace_id": workspace_id, "root_node_id": root_node_id},
        )
    ).all()
    versions = {row[0]: row[1] for row in rows}
    await project_catalogue_nodes(
        session,
        workspace_id=workspace_id,
        node_ids=list(versions),
        source_versions=versions,
    )
    return len(rows)

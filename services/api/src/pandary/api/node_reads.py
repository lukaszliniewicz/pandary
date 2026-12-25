import uuid
from collections.abc import Sequence
from typing import Literal

from fastapi import HTTPException, status
from sqlalchemy import exists, func, or_, select, text
from sqlalchemy.engine import Row

from pandary.api.node_models import (
    AttributeValueView,
    BreadcrumbPart,
    CropDerivativeStatusView,
    FieldValueView,
    LabelView,
    NodeBookView,
    NodeCollectionView,
    NodeDetail,
    NodeKindView,
    NodeLineageEventView,
    NodeLineageMemberView,
    NodeProcessingRunView,
    NodeProcessingSummary,
    ObservationMediaView,
    ObservationView,
    TagValueView,
    TaxonValueView,
    TranscriptHistoryEntryView,
)
from pandary.api.processing_runs import (
    NODE_PROCESSING_ACTIVE_STATES,
    NODE_PROCESSING_RETRY_STATES,
    load_node_processing_runs,
)
from pandary.db.models import (
    BookEdition,
    BookWork,
    Collection,
    ContainmentEvent,
    Label,
    MediaAsset,
    Node,
    NodeBookBinding,
    NodeCollectionMembership,
    NodeFieldValue,
    NodeKind,
    NodeLineageEvent,
    NodeLineageMember,
    NodeTag,
    NodeTaxonValue,
    NodeTombstone,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    ProcessingRun,
    Tag,
    Taxon,
)
from pandary.dependencies import DatabaseSession
from pandary.documents.service import document_view_for_node
from pandary.domain.containment import is_container
from pandary.domain.display_titles import (
    resolve_display_descriptions,
    resolve_display_titles,
)
from pandary.domain.lineage import visible_lineage_detail
from pandary.domain.parts import kept_before
from pandary.domain.photo_order import ordered_photo_ids
from pandary.domain.record_codes import current_codes, former_codes
from pandary.domain.tags import tag_proposal_id
from pandary.domain.taxonomy import category_paths
from pandary.label_payload import printed_label_payload
from pandary.media.derivatives import (
    CropDerivativeStatus,
    media_is_valid_representative,
    resolve_crop_derivative_status,
)

__all__ = [
    "_breadcrumb",
    "_crop_derivative_status_view",
    "_kind_view",
    "_node_processing_run_view",
    "_node_processing_summary",
    "node_detail",
]


def _kind_view(kind: NodeKind) -> NodeKindView:
    return NodeKindView(
        id=kind.id,
        key=kind.stable_key,
        display_name=kind.display_name,
        icon=kind.icon,
        suggests_children=kind.suggests_children,
        label_by_default=kind.label_by_default,
        usually_portable=kind.usually_portable,
        is_structural=kind.is_structural,
        is_system=kind.is_system,
        version=kind.version,
        archived_at=kind.archived_at,
    )


def _crop_derivative_status_view(status: CropDerivativeStatus) -> CropDerivativeStatusView:
    return CropDerivativeStatusView(
        state=status.state,
        lineage_event_id=status.lineage_event_id,
        source_media_id=status.source_media_id,
        derivative_media_id=status.derivative_media_id,
        active_representative=status.active_representative,
        outbox_event_id=status.outbox_event_id,
        outbox_state=status.outbox_state,
        attempts=status.attempts,
        retry_generation=status.retry_generation,
        next_attempt_at=status.next_attempt_at,
        failure_code=status.failure_code,
        retryable=status.retryable,
    )


async def _breadcrumb(
    session: DatabaseSession, workspace_id: uuid.UUID, node_id: uuid.UUID
) -> list[BreadcrumbPart]:
    rows = (
        await session.execute(
            text(
                """
                WITH RECURSIVE ancestors AS (
                    SELECT node.id, node.parent_id, node.provisional_name,
                           kind.stable_key AS kind_key, 0 AS depth
                    FROM nodes AS node
                    JOIN node_kinds AS kind
                      ON kind.id = node.kind_id AND kind.workspace_id = :workspace_id
                    WHERE node.workspace_id = :workspace_id AND node.id = :node_id
                    UNION ALL
                    SELECT parent.id, parent.parent_id, parent.provisional_name,
                           kind.stable_key, child.depth + 1
                    FROM nodes AS parent
                    JOIN ancestors AS child ON parent.id = child.parent_id
                    JOIN node_kinds AS kind
                      ON kind.id = parent.kind_id AND kind.workspace_id = :workspace_id
                    WHERE parent.workspace_id = :workspace_id
                )
                SELECT ancestors.id, ancestors.provisional_name, ancestors.kind_key,
                       current_code.code, ancestors.depth
                FROM ancestors
                LEFT JOIN node_codes AS current_code
                  ON current_code.workspace_id = :workspace_id
                 AND current_code.node_id = ancestors.id
                 AND current_code.state = 'current'
                ORDER BY ancestors.depth DESC
                """
            ),
            {"workspace_id": workspace_id, "node_id": node_id},
        )
    ).all()
    return [
        BreadcrumbPart(
            id=row.id,
            name=row.provisional_name,
            kind_key=row.kind_key,
            code=row.code,
        )
        for row in rows
    ]


def _node_processing_run_view(run: ProcessingRun) -> NodeProcessingRunView:
    """Project a validated ordinary run without exposing its input manifest."""

    # The query helper only returns known ordinary sources. Keep this guard close to
    # the response boundary so a malformed legacy manifest cannot silently become a
    # misleading client-visible origin.
    source = run.input_manifest.get("source")
    if source not in {"ingestion", "node_process", "rerun"}:
        raise RuntimeError("Node processing summary received an unsupported run source")
    return NodeProcessingRunView(
        id=run.id,
        observation_id=run.observation_id,
        state=run.state,
        source=source,
        origin="automatic" if source == "ingestion" else "manual",
        requested_at=run.created_at,
        started_at=run.started_at,
        completed_at=run.completed_at,
        updated_at=run.updated_at,
        retry_allowed=run.state in NODE_PROCESSING_RETRY_STATES,
    )


def _node_processing_summary(
    runs: list[ProcessingRun], *, has_unrepresented_active_run: bool = False
) -> NodeProcessingSummary:
    """Select newest active and newest overall runs from descending history."""

    latest = _node_processing_run_view(runs[0]) if runs else None
    active = next(
        (
            _node_processing_run_view(run)
            for run in runs
            if run.state in NODE_PROCESSING_ACTIVE_STATES
        ),
        None,
    )
    return NodeProcessingSummary(
        active_run=active,
        latest_run=latest,
        has_unrepresented_active_run=has_unrepresented_active_run and active is None,
    )


async def node_detail(
    session: DatabaseSession, workspace_id: uuid.UUID, node_id: uuid.UUID
) -> NodeDetail:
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
    if row is None or row[0].deleted_at is not None or row[0].purged_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found")
    node, kind = row
    processing_runs, has_unrepresented_active_run = await load_node_processing_runs(
        session,
        workspace_id=workspace_id,
        node_id=node.id,
    )
    observations = list(
        (
            await session.scalars(
                select(Observation)
                .join(
                    ObservationNodeLink,
                    ObservationNodeLink.observation_id == Observation.id,
                )
                .where(
                    Observation.workspace_id == workspace_id,
                    ObservationNodeLink.workspace_id == workspace_id,
                    ObservationNodeLink.node_id == node.id,
                )
                .order_by(Observation.received_at.desc(), Observation.id.desc())
            )
        ).all()
    )
    observation_ids = [observation.id for observation in observations]
    processing_eligible_observation_ids: set[uuid.UUID] = set()
    if node.archived_at is None and node.deleted_at is None:
        if node.record_state == "captured":
            processing_eligible_observation_ids = set(observation_ids)
        elif node.record_state in {"ready", "needs_review"} and observation_ids:
            later_user_observation_ids = set(
                (
                    await session.scalars(
                        select(ObservationNodeLink.observation_id).where(
                            ObservationNodeLink.workspace_id == workspace_id,
                            ObservationNodeLink.node_id == node.id,
                            ObservationNodeLink.observation_id.in_(observation_ids),
                            ObservationNodeLink.role == "later",
                            ObservationNodeLink.source_kind == "user",
                        )
                    )
                ).all()
            )
            processing_eligible_observation_ids = {
                observation.id
                for observation in observations
                if observation.node_id == node.id and observation.id in later_user_observation_ids
            }
    media_by_observation: dict[uuid.UUID, list[ObservationMediaView]] = {
        observation_id: [] for observation_id in observation_ids
    }
    if observation_ids:
        media_rows = (
            await session.execute(
                select(ObservationMedia, MediaAsset)
                .join(MediaAsset, MediaAsset.id == ObservationMedia.media_asset_id)
                .where(
                    ObservationMedia.workspace_id == workspace_id,
                    MediaAsset.workspace_id == workspace_id,
                    MediaAsset.status == "available",
                    ObservationMedia.observation_id.in_(observation_ids),
                )
                .order_by(ObservationMedia.observation_id, ObservationMedia.position)
            )
        ).all()
        for association, media in media_rows:
            media_by_observation[association.observation_id].append(
                ObservationMediaView(
                    id=media.id,
                    mime_type=media.mime_type,
                    byte_size=media.byte_size,
                    width=media.width,
                    height=media.height,
                    role=association.role,
                    position=association.position,
                    url=f"/api/v1/media/assets/{media.id}",
                )
            )

    image_media_ids = [
        media.id
        for observation in observations
        for media in media_by_observation[observation.id]
        if media.mime_type.startswith("image/")
    ]
    photo_order = ordered_photo_ids(node.photo_order_ids, image_media_ids)
    stored_representative = (
        node.representative_media_id
        if node.representative_media_id is not None
        and await media_is_valid_representative(
            session,
            workspace_id=workspace_id,
            node_id=node.id,
            media_id=node.representative_media_id,
        )
        else None
    )
    representative_media_id = (
        stored_representative
        if stored_representative is not None
        else next(iter(image_media_ids), None)
    )
    representative_media_source: Literal["manual", "automatic", "unknown"] | None
    if stored_representative is not None:
        if node.representative_media_source == "manual":
            representative_media_source = "manual"
        elif node.representative_media_source == "automatic":
            representative_media_source = "automatic"
        else:
            representative_media_source = "unknown"
    else:
        representative_media_source = "automatic" if representative_media_id is not None else None
    crop_derivative_status = await resolve_crop_derivative_status(
        session,
        workspace_id=workspace_id,
        node=node,
    )

    attribute_rows = (
        await session.execute(
            text(
                """
                SELECT value.id, definition.stable_key, definition.display_name,
                       value.value, value.unit, value.source_kind,
                       value.confidence, value.review_state
                FROM node_attribute_values AS value
                JOIN attribute_definitions AS definition
                  ON definition.id = value.attribute_definition_id
                WHERE value.workspace_id = :workspace_id
                  AND definition.workspace_id = :workspace_id
                  AND value.node_id = :node_id AND value.is_current
                ORDER BY definition.display_priority DESC, definition.display_name
                """
            ),
            {"workspace_id": workspace_id, "node_id": node.id},
        )
    ).all()
    taxon_rows = (
        await session.execute(
            select(NodeTaxonValue, Taxon)
            .join(Taxon, Taxon.id == NodeTaxonValue.taxon_id)
            .where(
                NodeTaxonValue.workspace_id == workspace_id,
                Taxon.workspace_id == workspace_id,
                NodeTaxonValue.node_id == node.id,
                NodeTaxonValue.is_current,
            )
            .order_by(Taxon.display_name)
        )
    ).all()
    collection_rows = (
        (
            await session.execute(
                select(Collection)
                .join(
                    NodeCollectionMembership,
                    (NodeCollectionMembership.collection_id == Collection.id)
                    & (NodeCollectionMembership.workspace_id == Collection.workspace_id),
                )
                .where(
                    Collection.workspace_id == workspace_id,
                    NodeCollectionMembership.workspace_id == workspace_id,
                    NodeCollectionMembership.node_id == node.id,
                )
                .order_by(Collection.display_name, Collection.id)
            )
        )
        .scalars()
        .all()
    )
    tag_rows = (
        await session.execute(
            select(NodeTag, Tag)
            .join(Tag, Tag.id == NodeTag.tag_id)
            .where(
                NodeTag.workspace_id == workspace_id,
                Tag.workspace_id == workspace_id,
                NodeTag.node_id == node.id,
            )
            .order_by(Tag.name)
        )
    ).all()
    field_values = (
        await session.scalars(
            select(NodeFieldValue)
            .where(
                NodeFieldValue.workspace_id == workspace_id,
                NodeFieldValue.node_id == node.id,
                NodeFieldValue.is_current,
            )
            .order_by(NodeFieldValue.field_key)
        )
    ).all()
    transcript_history_count = int(
        await session.scalar(
            select(func.count(NodeFieldValue.id)).where(
                NodeFieldValue.workspace_id == workspace_id,
                NodeFieldValue.node_id == node.id,
                NodeFieldValue.field_key == "transcription",
                func.jsonb_typeof(NodeFieldValue.value) == "string",
            )
        )
        or 0
    )
    transcript_history_newest_first = (
        await session.scalars(
            select(NodeFieldValue)
            .where(
                NodeFieldValue.workspace_id == workspace_id,
                NodeFieldValue.node_id == node.id,
                NodeFieldValue.field_key == "transcription",
                func.jsonb_typeof(NodeFieldValue.value) == "string",
            )
            .order_by(NodeFieldValue.created_at.desc(), NodeFieldValue.id.desc())
            .limit(20)
        )
    ).all()
    transcript_history = list(reversed(transcript_history_newest_first))
    labels = (
        await session.scalars(
            select(Label)
            .where(Label.workspace_id == workspace_id, Label.node_id == node.id)
            .order_by(Label.created_at.desc())
        )
    ).all()
    book_row = (
        await session.execute(
            select(NodeBookBinding, BookEdition, BookWork)
            .join(BookEdition, BookEdition.id == NodeBookBinding.edition_id)
            .outerjoin(BookWork, BookWork.id == BookEdition.work_id)
            .where(
                NodeBookBinding.workspace_id == workspace_id,
                BookEdition.workspace_id == workspace_id,
                or_(BookWork.id.is_(None), BookWork.workspace_id == workspace_id),
                NodeBookBinding.node_id == node.id,
                NodeBookBinding.is_current,
            )
        )
    ).one_or_none()
    child_count, part_count = (
        await session.execute(
            select(
                func.count(Node.id),
                func.count(Node.id).filter(Node.is_part, Node.archived_at.is_(None)),
            ).where(
                Node.workspace_id == workspace_id,
                Node.parent_id == node.id,
                Node.deleted_at.is_(None),
            )
        )
    ).one()
    had_parts = bool(part_count) or bool(
        await session.scalar(
            select(
                exists().where(
                    ContainmentEvent.workspace_id == workspace_id,
                    ContainmentEvent.new_parent_id == node.id,
                    ContainmentEvent.as_part,
                )
            )
        )
    )
    lineage_event_ids = list(
        (
            await session.scalars(
                select(NodeLineageMember.event_id).where(
                    NodeLineageMember.workspace_id == workspace_id,
                    NodeLineageMember.node_id == node.id,
                )
            )
        ).all()
    )
    lineage_rows: Sequence[Row[tuple[NodeLineageEvent, NodeLineageMember]]] = (
        (
            await session.execute(
                select(NodeLineageEvent, NodeLineageMember)
                .join(
                    NodeLineageMember,
                    NodeLineageMember.event_id == NodeLineageEvent.id,
                )
                .where(
                    NodeLineageEvent.workspace_id == workspace_id,
                    NodeLineageMember.workspace_id == workspace_id,
                    NodeLineageEvent.id.in_(lineage_event_ids),
                )
                .order_by(
                    NodeLineageEvent.occurred_at.desc(),
                    NodeLineageMember.role,
                    NodeLineageMember.position,
                )
            )
        ).all()
        if lineage_event_ids
        else []
    )
    lineage_by_event: dict[uuid.UUID, NodeLineageEventView] = {}
    # The durable ledger, rather than the current node table, decides whether a
    # snapshot is safe to render.  A future hard purge may remove the node row,
    # while this ledger and immutable lineage member still deliberately survive.
    active_tombstoned_lineage_node_ids = set(
        (
            await session.scalars(
                select(NodeTombstone.node_id).where(
                    NodeTombstone.workspace_id == workspace_id,
                    NodeTombstone.node_id.in_({member.node_id for _, member in lineage_rows}),
                    NodeTombstone.state == "active",
                )
            )
        ).all()
    )
    for event, member in lineage_rows:
        view = lineage_by_event.get(event.id)
        if view is None:
            view = NodeLineageEventView(
                id=event.id,
                event_type=event.event_type,
                occurred_at=event.occurred_at,
                detail=event.detail,
                members=[],
            )
            lineage_by_event[event.id] = view
        view.members.append(
            NodeLineageMemberView(
                node_id=member.node_id,
                role=member.role,
                position=member.position,
                # Retain immutable evidence at rest, but a deleted counterpart must
                # not expose its historical title or description through a live
                # member's lineage response.
                snapshot=(
                    {} if member.node_id in active_tombstoned_lineage_node_ids else member.snapshot
                ),
            )
        )
    for view in lineage_by_event.values():
        view.detail = visible_lineage_detail(
            view.detail,
            deleted_ids=active_tombstoned_lineage_node_ids,
            target_id=next(
                (member.node_id for member in view.members if member.role == "target"), None
            ),
        )
    # Keep the full current-field projection above available to review/mobile clients,
    # including model proposals.  Only reviewed values may serve as a historical
    # fallback for the canonical node columns; a proposed, rejected, or superseded
    # model value must never change the record title or description shown here.
    canonical_fields = {
        value.field_key: value.value
        for value in field_values
        if value.review_state in {"accepted", "edited"}
    }
    canonical_title = canonical_fields.get("title")
    canonical_description = canonical_fields.get("description")
    transcript_history_entries: list[TranscriptHistoryEntryView] = []
    for value in transcript_history:
        # The SQL predicate selects JSON strings only. Keep the response model honest if a
        # future query edit weakens that guarantee.
        if not isinstance(value.value, str):
            raise RuntimeError("Transcript history query returned a non-string value")
        transcript_history_entries.append(
            TranscriptHistoryEntryView(
                id=value.id,
                observation_id=value.evidence_observation_id,
                value=value.value,
                source_kind=value.source_kind,
                confidence=float(value.confidence) if value.confidence is not None else None,
                review_state=value.review_state,
                stage_run_id=value.stage_run_id,
                supersedes_id=value.supersedes_id,
                is_current=value.is_current,
                created_at=value.created_at,
                transcript_kind=(
                    "user_correction"
                    if value.source_kind == "user" and value.supersedes_id is not None
                    else "generated"
                    if value.source_kind in {"model", "asr"}
                    else "other"
                ),
            )
        )
    taxon_paths = await category_paths(
        session,
        workspace_id=workspace_id,
        category_ids=[taxon.id for _, taxon in taxon_rows],
    )
    node_codes = await current_codes(session, workspace_id, [node.id])
    breadcrumb = await _breadcrumb(session, workspace_id, node.id)
    title_nodes = {node.id: node}
    title_nodes.update(
        (ancestor.id, ancestor)
        for ancestor in await session.scalars(
            select(Node).where(
                Node.workspace_id == workspace_id,
                Node.id.in_([part.id for part in breadcrumb]),
            )
        )
    )
    titles = await resolve_display_titles(session, workspace_id, list(title_nodes.values()))
    breadcrumb = [
        part.model_copy(
            update={
                "name": (
                    titles[part.id].title
                    if part.id in titles and titles[part.id].title
                    else part.name
                )
            }
        )
        for part in breadcrumb
    ]
    resolved_title = titles.get(node.id)
    resolved_description = (await resolve_display_descriptions(session, workspace_id, [node])).get(
        node.id
    )
    return NodeDetail(
        id=node.id,
        parent_id=node.parent_id,
        kind=_kind_view(kind),
        holds_items=node.holds_items,
        is_container=is_container(node, kind),
        is_part=node.is_part,
        kept_before_id=(
            (await kept_before(session, workspace_id=workspace_id, node_ids=[node.id])).get(node.id)
            if node.is_part
            else None
        ),
        part_count=part_count or 0,
        had_parts=had_parts,
        left_as=node.left_as,
        code=node_codes.get(node.id),
        former_codes=await former_codes(session, workspace_id, node.id),
        provisional_name=(
            node.provisional_name
            if isinstance(node.provisional_name, str) and node.provisional_name.strip()
            else canonical_title.strip()
            if isinstance(canonical_title, str) and canonical_title.strip()
            else node.provisional_name
        ),
        display_title=resolved_title.title if resolved_title is not None else node.provisional_name,
        display_title_suggested=(resolved_title.suggested if resolved_title is not None else False),
        description=(
            node.description
            if node.description is not None
            else canonical_description
            if isinstance(canonical_description, str)
            else node.description
        ),
        display_description=(
            resolved_description.text if resolved_description is not None else node.description
        ),
        display_description_suggested=(
            resolved_description.suggested if resolved_description is not None else False
        ),
        record_state=node.record_state,
        processing_summary=_node_processing_summary(
            processing_runs,
            has_unrepresented_active_run=has_unrepresented_active_run,
        ),
        version=node.version,
        collection_membership_version=node.collection_membership_version,
        collections=[
            NodeCollectionView(
                id=collection.id,
                display_name=collection.display_name,
                normalized_name=collection.normalized_name,
                revision=collection.revision,
                archived_at=collection.archived_at,
            )
            for collection in collection_rows
        ],
        properties=node.properties,
        representative_media_id=representative_media_id,
        representative_media_source=representative_media_source,
        crop_derivative_status=(
            _crop_derivative_status_view(crop_derivative_status)
            if crop_derivative_status is not None
            else None
        ),
        breadcrumb=breadcrumb,
        direct_child_count=child_count or 0,
        observations=[
            ObservationView(
                id=observation.id,
                kind=observation.kind,
                raw_user_text=observation.raw_user_text,
                barcode_value=observation.barcode_value,
                captured_at=observation.captured_at,
                received_at=observation.received_at,
                media=media_by_observation[observation.id],
                processing_eligible=observation.id in processing_eligible_observation_ids,
            )
            for observation in observations
        ],
        photo_order=photo_order,
        attributes=[
            AttributeValueView(
                id=row.id,
                key=row.stable_key,
                display_name=row.display_name,
                value=row.value,
                unit=row.unit,
                source_kind=row.source_kind,
                confidence=float(row.confidence) if row.confidence is not None else None,
                review_state=row.review_state,
            )
            for row in attribute_rows
        ],
        taxons=[
            TaxonValueView(
                id=value.id,
                taxon_id=taxon.id,
                display_name=taxon.display_name,
                full_path=list(taxon_paths.get(taxon.id, (taxon.display_name,))),
                stable_key=taxon.stable_key,
                archived_at=taxon.archived_at,
                governance_state=taxon.governance_state,
                origin=taxon.origin,
                source_kind=value.source_kind,
                confidence=float(value.confidence) if value.confidence is not None else None,
                review_state=value.review_state,
            )
            for value, taxon in taxon_rows
        ],
        tags=[
            TagValueView(
                id=tag.id,
                name=tag.name,
                source_kind=value.source_kind,
                review_state=value.review_state,
                proposal_id=tag_proposal_id(value.node_id, value.tag_id),
            )
            for value, tag in tag_rows
        ],
        field_values=[
            FieldValueView(
                id=value.id,
                field_key=value.field_key,
                value=value.value,
                source_kind=value.source_kind,
                confidence=float(value.confidence) if value.confidence is not None else None,
                review_state=value.review_state,
                evidence_observation_id=value.evidence_observation_id,
                stage_run_id=value.stage_run_id,
                supersedes_id=value.supersedes_id,
            )
            for value in field_values
        ],
        transcript_history=transcript_history_entries,
        transcript_history_count=transcript_history_count,
        transcript_history_truncated=transcript_history_count > len(transcript_history),
        labels=[
            LabelView(
                id=label.id,
                token=label.token,
                human_code=label.human_code,
                payload=printed_label_payload(label.token, label.payload_version),
                template_revision=label.template_revision,
                marking_method=label.marking_method,
                version=label.version,
                status=label.status,
            )
            for label in labels
        ],
        document=await document_view_for_node(session, workspace_id, node.id),
        book=(
            NodeBookView(
                binding_id=book_row[0].id,
                edition_id=book_row[1].id,
                work_id=book_row[1].work_id,
                title=book_row[1].title,
                subtitle=book_row[1].subtitle,
                work_title=book_row[2].canonical_title if book_row[2] is not None else None,
                source_kind=book_row[0].source_kind,
                review_state=book_row[0].review_state,
            )
            if book_row is not None
            else None
        ),
        lineage_events=list(lineage_by_event.values()),
        created_at=node.created_at,
        updated_at=node.updated_at,
        archived_at=node.archived_at,
    )

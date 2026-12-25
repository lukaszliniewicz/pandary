"""Read one consistent workspace snapshot and spool its export text members."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

from sqlalchemy import ARRAY, Uuid, and_, any_, cast, exists, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pandary import __version__
from pandary.db.models import (
    Account,
    AttributeDefinition,
    BookContributor,
    BookEdition,
    BookEditionContributor,
    BookIdentifier,
    BookWork,
    Collection,
    ContainmentEvent,
    DocumentRevision,
    Label,
    MediaAsset,
    Node,
    NodeAttributeValue,
    NodeBookBinding,
    NodeCode,
    NodeCollectionMembership,
    NodeFieldValue,
    NodeKind,
    NodeKindAttribute,
    NodeLineageEvent,
    NodeLineageMember,
    NodeTag,
    NodeTaxonValue,
    NodeTombstone,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    SavedView,
    Tag,
    Taxon,
    TaxonAttribute,
    TranscriptionJob,
    Workspace,
)
from pandary.domain.containment import is_container
from pandary.domain.display_titles import (
    DisplayDescription,
    DisplayTitle,
    resolve_display_descriptions,
    resolve_display_titles,
)
from pandary.domain.lineage import visible_lineage_detail
from pandary.domain.record_codes import current_codes
from pandary.domain.taxonomy import category_paths
from pandary.exports.archive import (
    MediaFilePlan,
    MediaTarget,
    PreparedExport,
    TextMember,
)
from pandary.exports.formatting import (
    format_date,
    format_utc,
    json_number,
    media_extension,
    new_text_spool,
    write_json_document,
    write_json_line,
)
from pandary.label_payload import printed_label_payload
from pandary.media.storage import safe_media_path

CHUNK_SIZE = 500


@dataclass(slots=True)
class DefinitionData:
    kinds: list[NodeKind]
    kinds_by_id: dict[uuid.UUID, NodeKind]
    taxons: list[Taxon]
    taxons_by_id: dict[uuid.UUID, Taxon]
    category_paths: dict[uuid.UUID, tuple[str, ...]]
    definitions: list[AttributeDefinition]
    definitions_by_id: dict[uuid.UUID, AttributeDefinition]
    taxon_attributes: list[TaxonAttribute]
    kind_attributes: list[NodeKindAttribute]
    tags: list[Tag]
    collections: list[Collection]
    saved_views: list[SavedView]


@dataclass(slots=True)
class _Spools:
    readme: IO[bytes]
    definitions: IO[bytes]
    records: IO[bytes]
    evidence: IO[bytes]
    documents: IO[bytes]
    history: IO[bytes]
    media: IO[bytes]

    def close(self) -> None:
        for stream in (
            self.readme,
            self.definitions,
            self.records,
            self.evidence,
            self.documents,
            self.history,
            self.media,
        ):
            with suppress(Exception):
                stream.close()


def _new_spools() -> _Spools:
    return _Spools(
        readme=new_text_spool(),
        definitions=new_text_spool(),
        records=new_text_spool(),
        evidence=new_text_spool(),
        documents=new_text_spool(),
        history=new_text_spool(),
        media=new_text_spool(),
    )


def _is_preview(media: MediaAsset) -> bool:
    return isinstance(media.derivation, dict) and media.derivation.get("schema") == "image_v1"


async def _display_names(
    session: AsyncSession,
    account_ids: Iterable[uuid.UUID | None],
) -> dict[uuid.UUID, str | None]:
    requested = {account_id for account_id in account_ids if account_id is not None}
    if not requested:
        return {}
    rows = (
        await session.execute(
            select(Account.id, Account.display_name).where(Account.id.in_(requested))
        )
    ).all()
    result: dict[uuid.UUID, str | None] = {}
    for account_id, display_name in rows:
        name = display_name.strip() if isinstance(display_name, str) else ""
        result[account_id] = name or None
    return result


async def former_codes_for_nodes(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    node_ids: Iterable[uuid.UUID],
) -> dict[uuid.UUID, list[str]]:
    """Bulk counterpart of the per-record ``domain.record_codes.former_codes`` helper."""

    requested = list(node_ids)
    result: dict[uuid.UUID, list[str]] = {node_id: [] for node_id in requested}
    if not requested:
        return result
    rows = (
        await session.execute(
            select(NodeCode.node_id, NodeCode.code)
            .where(
                NodeCode.workspace_id == workspace_id,
                NodeCode.node_id.in_(requested),
                NodeCode.state == "retired",
            )
            .order_by(
                NodeCode.node_id,
                NodeCode.retired_at.desc(),
                NodeCode.id.desc(),
            )
        )
    ).all()
    for node_id, code in rows:
        result[node_id].append(code)
    return result


def _readme_text(workspace_name: str) -> str:
    return (
        "Pandary workspace export\n"
        "\n"
        f'This archive contains the "{workspace_name}" workspace as it stood when the\n'
        "export was made.\n"
        "\n"
        "records.jsonl has one record or place per line.\n"
        "evidence.jsonl has the notes, photos, recordings and barcodes captured for them.\n"
        "documents.jsonl has the current text of each document.\n"
        "history.jsonl has moves, splits, merges and crops.\n"
        "media.jsonl describes the original files in media/.\n"
        "definitions.json has the kinds, properties, categories, tags, collections and "
        "saved views.\n"
        "manifest.json is written last and lists counts and any missing or damaged files.\n"
        "\n"
        "Times are UTC. IDs are UUIDs and stay the same between exports. Files in media/\n"
        "are the originals as uploaded; photos can contain the place where they were taken.\n"
        "Accounts, passwords, sessions, settings, AI connections and print jobs are not\n"
        "included.\n"
    )


async def load_definitions(session: AsyncSession, workspace_id: uuid.UUID) -> DefinitionData:
    kinds = list(
        (
            await session.scalars(
                select(NodeKind)
                .where(NodeKind.workspace_id == workspace_id)
                .order_by(NodeKind.sort_order, NodeKind.stable_key, NodeKind.id)
            )
        ).all()
    )
    taxons = list(
        (
            await session.scalars(
                select(Taxon)
                .where(Taxon.workspace_id == workspace_id)
                .order_by(Taxon.sort_order, Taxon.stable_key, Taxon.id)
            )
        ).all()
    )
    definitions = list(
        (
            await session.scalars(
                select(AttributeDefinition)
                .where(AttributeDefinition.workspace_id == workspace_id)
                .order_by(
                    AttributeDefinition.stable_key,
                    AttributeDefinition.revision,
                    AttributeDefinition.id,
                )
            )
        ).all()
    )
    taxon_attributes = list(
        (
            await session.scalars(
                select(TaxonAttribute)
                .where(TaxonAttribute.workspace_id == workspace_id)
                .order_by(
                    TaxonAttribute.taxon_id,
                    TaxonAttribute.importance.desc(),
                    TaxonAttribute.attribute_definition_id,
                )
            )
        ).all()
    )
    kind_attributes = list(
        (
            await session.scalars(
                select(NodeKindAttribute).where(NodeKindAttribute.workspace_id == workspace_id)
            )
        ).all()
    )
    tags = list(
        (
            await session.scalars(
                select(Tag).where(Tag.workspace_id == workspace_id).order_by(Tag.name, Tag.id)
            )
        ).all()
    )
    collections = list(
        (
            await session.scalars(
                select(Collection)
                .where(Collection.workspace_id == workspace_id)
                .order_by(Collection.display_name, Collection.id)
            )
        ).all()
    )
    saved_views = list(
        (
            await session.scalars(
                select(SavedView)
                .where(SavedView.workspace_id == workspace_id)
                .order_by(SavedView.normalized_name, SavedView.id)
            )
        ).all()
    )
    paths = await category_paths(session, workspace_id=workspace_id)
    return DefinitionData(
        kinds=kinds,
        kinds_by_id={kind.id: kind for kind in kinds},
        taxons=taxons,
        taxons_by_id={taxon.id: taxon for taxon in taxons},
        category_paths=paths,
        definitions=definitions,
        definitions_by_id={definition.id: definition for definition in definitions},
        taxon_attributes=taxon_attributes,
        kind_attributes=kind_attributes,
        tags=tags,
        collections=collections,
        saved_views=saved_views,
    )


def _definitions_document(
    data: DefinitionData,
    referenced_definition_ids: set[uuid.UUID],
) -> dict[str, object]:
    kinds = [
        {
            "id": str(kind.id),
            "key": kind.stable_key,
            "display_name": kind.display_name,
            "icon": kind.icon,
            "suggests_children": kind.suggests_children,
            "label_by_default": kind.label_by_default,
            "usually_portable": kind.usually_portable,
            "is_structural": kind.is_structural,
            "is_system": kind.is_system,
            "version": kind.version,
            "sort_order": kind.sort_order,
            "settings": kind.settings,
            "archived_at": format_utc(kind.archived_at),
        }
        for kind in data.kinds
    ]

    by_key: dict[str, list[AttributeDefinition]] = defaultdict(list)
    for definition in data.definitions:
        by_key[definition.stable_key].append(definition)
    selected_definition_ids: set[uuid.UUID] = set(referenced_definition_ids)
    for revisions in by_key.values():
        active = [item for item in revisions if item.retired_at is None]
        candidates = active or revisions
        if candidates:
            selected_definition_ids.add(max(candidates, key=lambda item: item.revision).id)
    kind_keys_by_definition: dict[uuid.UUID, set[str]] = defaultdict(set)
    for association in data.kind_attributes:
        kind = data.kinds_by_id.get(association.node_kind_id)
        if kind is not None:
            kind_keys_by_definition[association.attribute_definition_id].add(kind.stable_key)
    properties = [
        {
            "id": str(definition.id),
            "key": definition.stable_key,
            "revision": definition.revision,
            "display_name": definition.display_name,
            "value_type": definition.value_type,
            "value_schema": definition.value_schema,
            "facetable": definition.facetable,
            "searchable": definition.searchable,
            "display_priority": definition.display_priority,
            "search_weight": json_number(definition.search_weight),
            "applicable_kind_keys": sorted(kind_keys_by_definition.get(definition.id, set())),
            "active_from": format_utc(definition.active_from),
            "retired_at": format_utc(definition.retired_at),
            "is_system": definition.is_system,
        }
        for definition in sorted(
            (
                data.definitions_by_id[definition_id]
                for definition_id in selected_definition_ids
                if definition_id in data.definitions_by_id
            ),
            key=lambda item: (item.stable_key, item.revision, str(item.id)),
        )
    ]

    attached: dict[uuid.UUID, list[tuple[int, str, str]]] = defaultdict(list)
    for taxon_attribute in data.taxon_attributes:
        attached_definition = data.definitions_by_id.get(taxon_attribute.attribute_definition_id)
        if attached_definition is None:
            continue
        attached[taxon_attribute.taxon_id].append(
            (
                taxon_attribute.importance,
                attached_definition.stable_key,
                str(taxon_attribute.attribute_definition_id),
            )
        )
    categories = []
    for taxon in data.taxons:
        parent = data.taxons_by_id.get(taxon.parent_id) if taxon.parent_id is not None else None
        property_keys: list[str] = []
        seen_keys: set[str] = set()
        for _importance, key, _definition_id in sorted(
            attached.get(taxon.id, []), key=lambda item: (-item[0], item[1], item[2])
        ):
            if key not in seen_keys:
                seen_keys.add(key)
                property_keys.append(key)
        path = data.category_paths.get(taxon.id, (taxon.display_name,))
        categories.append(
            {
                "id": str(taxon.id),
                "key": taxon.stable_key,
                "parent_key": parent.stable_key if parent is not None else None,
                "display_name": taxon.display_name,
                "path": list(path),
                "revision": taxon.revision,
                "sort_order": taxon.sort_order,
                "origin": taxon.origin,
                "governance_state": taxon.governance_state,
                "localized_labels": taxon.localized_labels,
                "synonyms": taxon.synonyms,
                "archived_at": format_utc(taxon.archived_at),
                "properties": property_keys,
            }
        )

    tags = [
        {
            "id": str(tag.id),
            "name": tag.name,
            "colour": tag.colour,
        }
        for tag in data.tags
    ]
    collections = [
        {
            "id": str(collection.id),
            "name": collection.display_name,
            "revision": collection.revision,
            "archived_at": format_utc(collection.archived_at),
        }
        for collection in data.collections
    ]
    saved_views = [
        {
            "id": str(view.id),
            "name": view.name,
            "query": view.query,
            "revision": view.revision,
            "created_at": format_utc(view.created_at),
            "updated_at": format_utc(view.updated_at),
        }
        for view in data.saved_views
    ]
    return {
        "kinds": kinds,
        "properties": properties,
        "categories": categories,
        "tags": tags,
        "collections": collections,
        "saved_views": saved_views,
    }


async def _ancestor_nodes(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    nodes: list[Node],
) -> dict[uuid.UUID, Node]:
    ancestors: dict[uuid.UUID, Node] = {}
    frontier = {node.parent_id for node in nodes if node.parent_id is not None}
    visited: set[uuid.UUID] = set()
    while frontier:
        frontier -= visited
        if not frontier:
            break
        visited.update(frontier)
        rows = list(
            (
                await session.scalars(
                    select(Node).where(
                        Node.workspace_id == workspace_id,
                        Node.deleted_at.is_(None),
                        Node.id.in_(frontier),
                    )
                )
            ).all()
        )
        ancestors.update((row.id, row) for row in rows)
        frontier = {row.parent_id for row in rows if row.parent_id is not None}
    return ancestors


def _record_path_details(
    node: Node,
    nodes_by_id: dict[uuid.UUID, Node],
    titles: dict[uuid.UUID, DisplayTitle],
) -> tuple[list[str | None], bool]:
    path: list[str | None] = []
    unreviewed = False
    current = node.parent_id
    visited: set[uuid.UUID] = set()
    while current is not None and current not in visited:
        visited.add(current)
        parent = nodes_by_id.get(current)
        if parent is None:
            break
        title = titles.get(parent.id)
        if title is not None:
            path.append(title.title)
            if title.suggested:
                unreviewed = True
        else:
            path.append(parent.provisional_name)
        current = parent.parent_id
    path.reverse()
    return path, unreviewed


@dataclass(slots=True)
class RecordValues:
    """Everything both record exports show, loaded once per chunk of records."""

    titles: dict[uuid.UUID, DisplayTitle]
    descriptions: dict[uuid.UUID, DisplayDescription]
    paths: dict[uuid.UUID, list[str | None]]
    path_unreviewed: dict[uuid.UUID, bool]
    codes: dict[uuid.UUID, str]
    properties: dict[uuid.UUID, list[tuple[NodeAttributeValue, AttributeDefinition]]]
    categories: dict[uuid.UUID, list[tuple[NodeTaxonValue, Taxon]]]
    tags: dict[uuid.UUID, list[tuple[NodeTag, Tag]]]
    collections: dict[uuid.UUID, list[Collection]]


async def load_record_values(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    nodes: list[Node],
) -> RecordValues:
    """Load visible record values for a chunk with bulk queries."""

    node_ids = [node.id for node in nodes]
    if not node_ids:
        return RecordValues(
            titles={},
            descriptions={},
            paths={},
            path_unreviewed={},
            codes={},
            properties={},
            categories={},
            tags={},
            collections={},
        )
    titles_nodes = await _ancestor_nodes(session, workspace_id, nodes)
    title_nodes_by_id: dict[uuid.UUID, Node] = {node.id: node for node in nodes}
    title_nodes_by_id.update(titles_nodes)
    titles = await resolve_display_titles(session, workspace_id, list(title_nodes_by_id.values()))
    descriptions = await resolve_display_descriptions(session, workspace_id, nodes)
    paths: dict[uuid.UUID, list[str | None]] = {}
    path_unreviewed: dict[uuid.UUID, bool] = {}
    for node in nodes:
        path, unreviewed = _record_path_details(node, title_nodes_by_id, titles)
        paths[node.id] = path
        path_unreviewed[node.id] = unreviewed
    codes = await current_codes(session, workspace_id, node_ids)

    attributes_by_node: dict[uuid.UUID, list[tuple[NodeAttributeValue, AttributeDefinition]]] = (
        defaultdict(list)
    )
    for value, definition in (
        await session.execute(
            select(NodeAttributeValue, AttributeDefinition)
            .join(
                AttributeDefinition,
                and_(
                    AttributeDefinition.id == NodeAttributeValue.attribute_definition_id,
                    AttributeDefinition.workspace_id == workspace_id,
                ),
            )
            .where(
                NodeAttributeValue.workspace_id == workspace_id,
                NodeAttributeValue.node_id.in_(node_ids),
                NodeAttributeValue.is_current,
                NodeAttributeValue.review_state.not_in(["rejected", "superseded"]),
            )
            .order_by(
                NodeAttributeValue.node_id,
                AttributeDefinition.stable_key,
                NodeAttributeValue.created_at,
                NodeAttributeValue.id,
            )
        )
    ).all():
        attributes_by_node[value.node_id].append((value, definition))

    categories_by_node: dict[uuid.UUID, list[tuple[NodeTaxonValue, Taxon]]] = defaultdict(list)
    for value, taxon in (
        await session.execute(
            select(NodeTaxonValue, Taxon)
            .join(
                Taxon,
                and_(
                    Taxon.id == NodeTaxonValue.taxon_id,
                    Taxon.workspace_id == workspace_id,
                ),
            )
            .where(
                NodeTaxonValue.workspace_id == workspace_id,
                NodeTaxonValue.node_id.in_(node_ids),
                NodeTaxonValue.is_current,
                NodeTaxonValue.review_state.not_in(["rejected", "superseded"]),
            )
            .order_by(
                NodeTaxonValue.node_id,
                Taxon.sort_order,
                Taxon.display_name,
                Taxon.id,
            )
        )
    ).all():
        categories_by_node[value.node_id].append((value, taxon))

    tags_by_node: dict[uuid.UUID, list[tuple[NodeTag, Tag]]] = defaultdict(list)
    for value, tag in (
        await session.execute(
            select(NodeTag, Tag)
            .join(
                Tag,
                and_(Tag.id == NodeTag.tag_id, Tag.workspace_id == workspace_id),
            )
            .where(
                NodeTag.workspace_id == workspace_id,
                NodeTag.node_id.in_(node_ids),
                NodeTag.review_state.not_in(["rejected", "superseded"]),
            )
            .order_by(NodeTag.node_id, Tag.name, Tag.id)
        )
    ).all():
        tags_by_node[value.node_id].append((value, tag))

    collections_by_node: dict[uuid.UUID, list[Collection]] = defaultdict(list)
    for association, collection in (
        await session.execute(
            select(NodeCollectionMembership, Collection)
            .join(
                Collection,
                and_(
                    Collection.id == NodeCollectionMembership.collection_id,
                    Collection.workspace_id == workspace_id,
                ),
            )
            .where(
                NodeCollectionMembership.workspace_id == workspace_id,
                NodeCollectionMembership.node_id.in_(node_ids),
            )
            .order_by(
                NodeCollectionMembership.node_id,
                Collection.display_name,
                Collection.id,
            )
        )
    ).all():
        collections_by_node[association.node_id].append(collection)

    return RecordValues(
        titles=titles,
        descriptions=descriptions,
        paths=paths,
        path_unreviewed=path_unreviewed,
        codes=codes,
        properties=attributes_by_node,
        categories=categories_by_node,
        tags=tags_by_node,
        collections=collections_by_node,
    )


def _field_value_json(value: NodeFieldValue) -> dict[str, object]:
    return {
        "key": value.field_key,
        "value": value.value,
        "source": value.source_kind,
        "review_state": value.review_state,
        "confidence": json_number(value.confidence),
        "evidence_id": (
            str(value.evidence_observation_id)
            if value.evidence_observation_id is not None
            else None
        ),
        "updated_at": format_utc(value.updated_at),
    }


def _attribute_value_json(
    value: NodeAttributeValue,
    definition: AttributeDefinition,
) -> dict[str, object]:
    return {
        "key": definition.stable_key,
        "name": definition.display_name,
        "value": value.value,
        "unit": value.unit,
        "source": value.source_kind,
        "review_state": value.review_state,
        "confidence": json_number(value.confidence),
        "evidence_id": (
            str(value.evidence_observation_id)
            if value.evidence_observation_id is not None
            else None
        ),
        "updated_at": format_utc(value.updated_at),
    }


def _book_json(
    binding: NodeBookBinding,
    edition: BookEdition,
    work: BookWork | None,
    contributors: list[tuple[BookEditionContributor, BookContributor]],
    identifiers: list[BookIdentifier],
) -> dict[str, object]:
    work_json: dict[str, object] | None = None
    if work is not None:
        work_json = {
            "id": str(work.id),
            "canonical_title": work.canonical_title,
            "sort_title": work.sort_title,
            "description": work.description,
            "original_language": work.original_language,
            "first_publication_date": format_date(work.first_publication_date),
            "external_identifiers": work.external_identifiers,
            "subjects": work.subjects,
            "archived_at": format_utc(work.archived_at),
        }
    return {
        "id": str(edition.id),
        "work_id": str(edition.work_id) if edition.work_id is not None else None,
        "work": work_json,
        "title": edition.title,
        "work_title": work.canonical_title if work is not None else None,
        "subtitle": edition.subtitle,
        "edition_statement": edition.edition_statement,
        "languages": edition.languages,
        "publisher": edition.publisher,
        "imprint": edition.imprint,
        "publication_date_text": edition.publication_date_text,
        "publication_date": format_date(edition.publication_date),
        "page_count": edition.page_count,
        "physical_format": edition.physical_format,
        "dimensions": edition.dimensions,
        "series": edition.series,
        "series_volume": edition.series_volume,
        "description": edition.description,
        "subjects": edition.subjects,
        "classifications": edition.classifications,
        "cover_references": edition.cover_references,
        "metadata_state": edition.metadata_state,
        "archived_at": format_utc(edition.archived_at),
        "contributors": [
            {
                "name": contributor.display_name,
                "role": association.role,
                "credited_as": association.credited_as,
            }
            for association, contributor in contributors
        ],
        "identifiers": [
            {
                "id": str(identifier.id),
                "scheme": identifier.identifier_type,
                "value": identifier.normalized_value,
                "observed_value": identifier.observed_value,
                "checksum_valid": identifier.checksum_valid,
                "source": identifier.source_kind,
                "review_state": identifier.review_state,
                "confidence": json_number(identifier.confidence),
            }
            for identifier in identifiers
        ],
        "source": binding.source_kind,
        "review_state": binding.review_state,
        "confidence": json_number(binding.confidence),
    }


async def _write_record_chunk(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    nodes: list[Node],
    data: DefinitionData,
    spools: _Spools,
    referenced_definition_ids: set[uuid.UUID],
    cover_media: dict[uuid.UUID, set[uuid.UUID]],
    counts: dict[str, int],
) -> None:
    node_ids = [node.id for node in nodes]
    record_values = await load_record_values(session, workspace_id=workspace_id, nodes=nodes)
    titles = record_values.titles
    descriptions = record_values.descriptions
    codes = record_values.codes
    former_codes = await former_codes_for_nodes(session, workspace_id, node_ids)
    names = await _display_names(session, (node.created_by_account_id for node in nodes))

    fields_by_node: dict[uuid.UUID, list[NodeFieldValue]] = defaultdict(list)
    for value in (
        await session.scalars(
            select(NodeFieldValue)
            .where(
                NodeFieldValue.workspace_id == workspace_id,
                NodeFieldValue.node_id.in_(node_ids),
                NodeFieldValue.is_current,
                NodeFieldValue.review_state.not_in(["rejected", "superseded"]),
            )
            .order_by(NodeFieldValue.node_id, NodeFieldValue.created_at, NodeFieldValue.id)
        )
    ).all():
        fields_by_node[value.node_id].append(value)

    attributes_by_node = record_values.properties
    for entries in attributes_by_node.values():
        for _value, definition in entries:
            referenced_definition_ids.add(definition.id)
    categories_by_node = record_values.categories
    tags_by_node = record_values.tags
    collections_by_node = record_values.collections

    book_rows = (
        await session.execute(
            select(NodeBookBinding, BookEdition, BookWork)
            .join(
                BookEdition,
                and_(
                    BookEdition.id == NodeBookBinding.edition_id,
                    BookEdition.workspace_id == workspace_id,
                ),
            )
            .outerjoin(
                BookWork,
                and_(
                    BookWork.id == BookEdition.work_id,
                    BookWork.workspace_id == workspace_id,
                ),
            )
            .where(
                NodeBookBinding.workspace_id == workspace_id,
                NodeBookBinding.node_id.in_(node_ids),
                NodeBookBinding.is_current,
                NodeBookBinding.review_state.not_in(["rejected", "superseded"]),
            )
        )
    ).all()
    books_by_node: dict[uuid.UUID, tuple[NodeBookBinding, BookEdition, BookWork | None]] = {
        binding.node_id: (binding, edition, work) for binding, edition, work in book_rows
    }
    edition_ids = [edition.id for _, edition, _ in books_by_node.values()]
    work_ids = [work.id for _, edition, work in books_by_node.values() if work is not None]
    contributors_by_edition: dict[
        uuid.UUID, list[tuple[BookEditionContributor, BookContributor]]
    ] = defaultdict(list)
    identifiers_by_subject: list[BookIdentifier] = []
    if edition_ids:
        for association, contributor in (
            await session.execute(
                select(BookEditionContributor, BookContributor)
                .join(
                    BookContributor,
                    and_(
                        BookContributor.id == BookEditionContributor.contributor_id,
                        BookContributor.workspace_id == workspace_id,
                    ),
                )
                .where(
                    BookEditionContributor.workspace_id == workspace_id,
                    BookEditionContributor.edition_id.in_(edition_ids),
                )
                .order_by(BookEditionContributor.edition_id, BookEditionContributor.position)
            )
        ).all():
            contributors_by_edition[association.edition_id].append((association, contributor))
        subjects = [BookIdentifier.edition_id.in_(edition_ids)]
        if work_ids:
            subjects.append(BookIdentifier.work_id.in_(work_ids))
        identifiers_by_subject = list(
            (
                await session.scalars(
                    select(BookIdentifier)
                    .where(
                        BookIdentifier.workspace_id == workspace_id,
                        or_(*subjects),
                        BookIdentifier.review_state.not_in(["rejected", "superseded"]),
                    )
                    .order_by(
                        BookIdentifier.identifier_type,
                        BookIdentifier.normalized_value,
                        BookIdentifier.id,
                    )
                )
            ).all()
        )

    labels_by_node: dict[uuid.UUID, list[Label]] = defaultdict(list)
    for label in (
        await session.scalars(
            select(Label)
            .where(
                Label.workspace_id == workspace_id,
                Label.node_id.in_(node_ids),
            )
            .order_by(Label.node_id, Label.created_at, Label.id)
        )
    ).all():
        if label.node_id is not None:
            labels_by_node[label.node_id].append(label)

    evidence_by_node: dict[uuid.UUID, dict[uuid.UUID, datetime]] = {
        node_id: {} for node_id in node_ids
    }
    for observation_id, node_id, received_at in (
        await session.execute(
            select(Observation.id, Observation.node_id, Observation.received_at).where(
                Observation.workspace_id == workspace_id,
                Observation.node_id.in_(node_ids),
            )
        )
    ).all():
        evidence_by_node[node_id][observation_id] = received_at
    for node_id, observation_id, received_at in (
        await session.execute(
            select(
                ObservationNodeLink.node_id,
                Observation.id,
                Observation.received_at,
            )
            .join(
                Observation,
                and_(
                    Observation.id == ObservationNodeLink.observation_id,
                    Observation.workspace_id == workspace_id,
                ),
            )
            .where(
                ObservationNodeLink.workspace_id == workspace_id,
                ObservationNodeLink.node_id.in_(node_ids),
            )
        )
    ).all():
        evidence_by_node[node_id][observation_id] = received_at

    # A removed photo can still stand in the stored order, so only what is attached
    # to the record's evidence counts. A cover can also be a crop, which is not.
    photo_ids = {
        media_id
        for node in nodes
        for media_id in (node.representative_media_id, *(node.photo_order_ids or []))
        if media_id is not None
    }
    crop_ids: set[uuid.UUID] = set()
    observations_by_photo: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    if photo_ids:
        for media, observation_id in (
            await session.execute(
                select(MediaAsset, ObservationMedia.observation_id)
                .outerjoin(
                    ObservationMedia,
                    and_(
                        ObservationMedia.media_asset_id == MediaAsset.id,
                        ObservationMedia.workspace_id == workspace_id,
                    ),
                )
                .where(
                    MediaAsset.workspace_id == workspace_id,
                    MediaAsset.id.in_(photo_ids),
                    MediaAsset.status == "available",
                )
            )
        ).all():
            if _is_preview(media):
                continue
            if media.original_asset_id is not None:
                crop_ids.add(media.id)
            if observation_id is not None:
                observations_by_photo[media.id].add(observation_id)

    for node in nodes:
        kind = data.kinds_by_id[node.kind_id]
        title = titles.get(node.id)
        description = descriptions.get(node.id)
        attached = {
            media_id
            for media_id in (node.representative_media_id, *(node.photo_order_ids or []))
            if media_id is not None
            and not observations_by_photo[media_id].isdisjoint(evidence_by_node[node.id])
        }
        cover = node.representative_media_id
        representative = cover if cover in attached or cover in crop_ids else None
        if representative is not None:
            cover_media[representative].add(node.id)
        photo_order = [
            media_id for media_id in (node.photo_order_ids or []) if media_id in attached
        ]
        evidence_ids = [
            str(observation_id)
            for observation_id, _received_at in sorted(
                evidence_by_node[node.id].items(),
                key=lambda item: (item[1], item[0]),
            )
        ]
        book_row = books_by_node.get(node.id)
        book: dict[str, object] | None = None
        if book_row is not None:
            binding, edition, work = book_row
            edition_identifiers = [
                identifier
                for identifier in identifiers_by_subject
                if identifier.edition_id == edition.id
                or (edition.work_id is not None and identifier.work_id == edition.work_id)
            ]
            book = _book_json(
                binding,
                edition,
                work,
                contributors_by_edition.get(edition.id, []),
                edition_identifiers,
            )
        record = {
            "id": str(node.id),
            "kind": kind.stable_key,
            "title": {
                "value": title.title if title is not None else node.provisional_name,
                "reviewed": not title.suggested if title is not None else True,
            },
            "description": {
                "value": description.text if description is not None else node.description,
                "reviewed": not description.suggested if description is not None else True,
            },
            "entered_name": node.provisional_name,
            "entered_description": node.description,
            "parent_id": str(node.parent_id) if node.parent_id is not None else None,
            "path": record_values.paths[node.id],
            "holds_items": is_container(node, kind),
            "is_part": node.is_part,
            "code": codes.get(node.id),
            "former_codes": former_codes.get(node.id, []),
            "state": node.record_state,
            "created_at": format_utc(node.created_at),
            "updated_at": format_utc(node.updated_at),
            "last_confirmed_at": format_utc(node.last_confirmed_at),
            "archived_at": format_utc(node.archived_at),
            "left_as": node.left_as,
            "created_by": names.get(node.created_by_account_id),
            "fields": [_field_value_json(value) for value in fields_by_node.get(node.id, [])],
            "properties": [
                _attribute_value_json(value, definition)
                for value, definition in attributes_by_node.get(node.id, [])
            ],
            "categories": [
                {
                    "key": taxon.stable_key,
                    "path": list(data.category_paths.get(taxon.id, (taxon.display_name,))),
                    "source": value.source_kind,
                    "review_state": value.review_state,
                    "confidence": json_number(value.confidence),
                }
                for value, taxon in categories_by_node.get(node.id, [])
            ],
            "tags": [
                {
                    "name": tag.name,
                    "source": value.source_kind,
                    "review_state": value.review_state,
                }
                for value, tag in tags_by_node.get(node.id, [])
            ],
            "collections": [
                {"id": str(collection.id), "name": collection.display_name}
                for collection in collections_by_node.get(node.id, [])
            ],
            "book": book,
            "labels": [
                {
                    "token": str(label.token),
                    "human_code": label.human_code,
                    "marking_method": label.marking_method,
                    "status": label.status,
                    "payload": printed_label_payload(label.token, label.payload_version),
                }
                for label in labels_by_node.get(node.id, [])
            ],
            "main_photo_id": str(representative) if representative is not None else None,
            "photo_order": [str(media_id) for media_id in photo_order],
            "evidence_ids": evidence_ids,
            "extra": node.properties,
        }
        write_json_line(spools.records, record)
        counts["records"] += 1
        if node.archived_at is not None:
            counts["archived_records"] += 1

    documents = list(
        (
            await session.scalars(
                select(DocumentRevision)
                .where(
                    DocumentRevision.workspace_id == workspace_id,
                    DocumentRevision.node_id.in_(node_ids),
                    DocumentRevision.is_current,
                    DocumentRevision.review_state.not_in(["rejected", "superseded"]),
                )
                .order_by(DocumentRevision.node_id, DocumentRevision.id)
            )
        ).all()
    )
    for revision in documents:
        write_json_line(
            spools.documents,
            {
                "record_id": str(revision.node_id),
                "revision_id": str(revision.id),
                "source": revision.source_kind,
                "review_state": revision.review_state,
                "completeness": revision.completeness,
                "created_at": format_utc(revision.created_at),
                "metadata": revision.metadata_,
                "pages": revision.pages,
                "plain_text": revision.plain_text,
            },
        )


def _exported_observation_condition(workspace_id: uuid.UUID) -> Any:
    live_nodes = select(Node.id).where(
        Node.workspace_id == workspace_id,
        Node.deleted_at.is_(None),
    )
    any_link = exists(
        select(ObservationNodeLink.observation_id).where(
            ObservationNodeLink.workspace_id == workspace_id,
            ObservationNodeLink.observation_id == Observation.id,
        )
    )
    live_link = exists(
        select(ObservationNodeLink.observation_id)
        .join(
            Node,
            and_(
                Node.id == ObservationNodeLink.node_id,
                Node.workspace_id == workspace_id,
            ),
        )
        .where(
            ObservationNodeLink.workspace_id == workspace_id,
            ObservationNodeLink.observation_id == Observation.id,
            Node.deleted_at.is_(None),
        )
    )
    # Removing the only file of an observation leaves an empty one behind.
    has_content = or_(
        Observation.raw_user_text.is_not(None),
        Observation.barcode_value.is_not(None),
        exists(
            select(ObservationMedia.media_asset_id)
            .where(
                ObservationMedia.workspace_id == workspace_id,
                ObservationMedia.observation_id == Observation.id,
            )
            .correlate(Observation)
        ),
    )
    return or_(
        Observation.node_id.in_(live_nodes),
        live_link,
        and_(Observation.node_id.is_(None), ~any_link, has_content),
    )


async def _write_evidence(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    spools: _Spools,
    counts: dict[str, int],
) -> None:
    exported_condition = _exported_observation_condition(workspace_id)
    last_id: uuid.UUID | None = None
    while True:
        query = select(Observation).where(
            Observation.workspace_id == workspace_id,
            exported_condition,
        )
        if last_id is not None:
            query = query.where(Observation.id > last_id)
        observations = list(
            (await session.scalars(query.order_by(Observation.id).limit(CHUNK_SIZE))).all()
        )
        if not observations:
            break
        last_id = observations[-1].id
        observation_ids = [observation.id for observation in observations]

        links_by_observation: dict[uuid.UUID, list[tuple[uuid.UUID, str, datetime]]] = defaultdict(
            list
        )
        for link in (
            await session.scalars(
                select(ObservationNodeLink)
                .where(
                    ObservationNodeLink.workspace_id == workspace_id,
                    ObservationNodeLink.observation_id.in_(observation_ids),
                )
                .order_by(
                    ObservationNodeLink.observation_id,
                    ObservationNodeLink.created_at,
                    ObservationNodeLink.node_id,
                )
            )
        ).all():
            links_by_observation[link.observation_id].append(
                (link.node_id, link.role, link.created_at)
            )

        associated_node_ids = {
            node_id
            for observation in observations
            if observation.node_id is not None
            for node_id in (observation.node_id,)
        } | {
            node_id
            for links in links_by_observation.values()
            for node_id, _role, _created_at in links
        }
        live_node_ids: set[uuid.UUID] = set()
        if associated_node_ids:
            live_node_ids = set(
                (
                    await session.scalars(
                        select(Node.id).where(
                            Node.workspace_id == workspace_id,
                            Node.deleted_at.is_(None),
                            Node.id.in_(associated_node_ids),
                        )
                    )
                ).all()
            )

        media_by_observation: dict[uuid.UUID, list[dict[str, str]]] = defaultdict(list)
        for association, media in (
            await session.execute(
                select(ObservationMedia, MediaAsset)
                .join(
                    MediaAsset,
                    and_(
                        MediaAsset.id == ObservationMedia.media_asset_id,
                        MediaAsset.workspace_id == workspace_id,
                    ),
                )
                .where(
                    ObservationMedia.workspace_id == workspace_id,
                    ObservationMedia.observation_id.in_(observation_ids),
                    MediaAsset.status == "available",
                )
                .order_by(
                    ObservationMedia.observation_id,
                    ObservationMedia.position,
                    ObservationMedia.media_asset_id,
                )
            )
        ).all():
            if _is_preview(media):
                continue
            media_by_observation[association.observation_id].append(
                {"id": str(media.id), "role": association.role}
            )

        transcripts_by_observation: dict[uuid.UUID, list[dict[str, object]]] = defaultdict(list)
        for job in (
            await session.scalars(
                # The job outlives a recording that was removed from the record.
                select(TranscriptionJob)
                .join(
                    ObservationMedia,
                    and_(
                        ObservationMedia.workspace_id == workspace_id,
                        ObservationMedia.observation_id == TranscriptionJob.observation_id,
                        ObservationMedia.media_asset_id == TranscriptionJob.media_asset_id,
                    ),
                )
                .where(
                    TranscriptionJob.workspace_id == workspace_id,
                    TranscriptionJob.observation_id.in_(observation_ids),
                    TranscriptionJob.state == "succeeded",
                )
                .order_by(
                    TranscriptionJob.observation_id,
                    TranscriptionJob.created_at,
                    TranscriptionJob.id,
                )
            )
        ).all():
            transcripts_by_observation[job.observation_id].append(
                {
                    "media_id": str(job.media_asset_id),
                    "text": job.transcript_text,
                    "created_at": format_utc(job.created_at),
                }
            )

        names = await _display_names(
            session, (observation.actor_account_id for observation in observations)
        )
        for observation in observations:
            record_roles: dict[uuid.UUID, str] = {}
            if observation.node_id is not None and observation.node_id in live_node_ids:
                record_roles[observation.node_id] = "origin"
            for node_id, role, _created_at in links_by_observation.get(observation.id, []):
                if node_id in live_node_ids:
                    record_roles[node_id] = role
            write_json_line(
                spools.evidence,
                {
                    "id": str(observation.id),
                    "kind": observation.kind,
                    "note": observation.raw_user_text,
                    "barcode": observation.barcode_value,
                    "captured_at": format_utc(observation.captured_at),
                    "received_at": format_utc(observation.received_at),
                    "captured_by": names.get(observation.actor_account_id),
                    "records": [
                        {"id": str(node_id), "role": record_roles[node_id]}
                        for node_id in sorted(record_roles, key=str)
                    ],
                    "media": media_by_observation.get(observation.id, []),
                    "transcripts": transcripts_by_observation.get(observation.id, []),
                },
            )
            counts["evidence"] += 1


async def _write_history(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    spools: _Spools,
) -> None:
    live_nodes = select(Node.id).where(
        Node.workspace_id == workspace_id,
        Node.deleted_at.is_(None),
    )
    last_move_id: uuid.UUID | None = None
    while True:
        query = select(ContainmentEvent).where(
            ContainmentEvent.workspace_id == workspace_id,
            ContainmentEvent.node_id.in_(live_nodes),
        )
        if last_move_id is not None:
            query = query.where(ContainmentEvent.id > last_move_id)
        events = list(
            (await session.scalars(query.order_by(ContainmentEvent.id).limit(CHUNK_SIZE))).all()
        )
        if not events:
            break
        last_move_id = events[-1].id
        names = await _display_names(session, (event.actor_account_id for event in events))
        for event in events:
            write_json_line(
                spools.history,
                {
                    "id": str(event.id),
                    "at": format_utc(event.occurred_at),
                    "by": names.get(event.actor_account_id),
                    "type": "move",
                    "record_id": str(event.node_id),
                    "from_id": (
                        str(event.previous_parent_id)
                        if event.previous_parent_id is not None
                        else None
                    ),
                    "to_id": str(event.new_parent_id) if event.new_parent_id is not None else None,
                    "as_part": event.as_part,
                    "reason": event.reason,
                },
            )

    lineage_condition = (
        select(NodeLineageMember.event_id)
        .join(
            Node,
            and_(
                Node.id == NodeLineageMember.node_id,
                Node.workspace_id == workspace_id,
            ),
        )
        .where(
            NodeLineageMember.workspace_id == workspace_id,
            Node.deleted_at.is_(None),
        )
    )
    last_lineage_id: uuid.UUID | None = None
    while True:
        lineage_query = select(NodeLineageEvent).where(
            NodeLineageEvent.workspace_id == workspace_id,
            NodeLineageEvent.id.in_(lineage_condition),
        )
        if last_lineage_id is not None:
            lineage_query = lineage_query.where(NodeLineageEvent.id > last_lineage_id)
        lineage_events = list(
            (
                await session.scalars(lineage_query.order_by(NodeLineageEvent.id).limit(CHUNK_SIZE))
            ).all()
        )
        if not lineage_events:
            break
        last_lineage_id = lineage_events[-1].id
        event_ids = [event.id for event in lineage_events]
        members = list(
            (
                await session.scalars(
                    select(NodeLineageMember)
                    .where(
                        NodeLineageMember.workspace_id == workspace_id,
                        NodeLineageMember.event_id.in_(event_ids),
                    )
                    .order_by(
                        NodeLineageMember.event_id,
                        NodeLineageMember.role,
                        NodeLineageMember.position,
                        NodeLineageMember.node_id,
                    )
                )
            ).all()
        )
        members_by_event: dict[uuid.UUID, list[NodeLineageMember]] = defaultdict(list)
        for member in members:
            members_by_event[member.event_id].append(member)
        member_node_ids = {member.node_id for member in members}
        deleted_node_ids: set[uuid.UUID] = set()
        if member_node_ids:
            deleted_node_ids = set(
                (
                    await session.scalars(
                        select(NodeTombstone.node_id).where(
                            NodeTombstone.workspace_id == workspace_id,
                            NodeTombstone.node_id.in_(member_node_ids),
                            NodeTombstone.state == "active",
                        )
                    )
                ).all()
            )
        names = await _display_names(
            session, (lineage_event.actor_account_id for lineage_event in lineage_events)
        )
        for lineage_event in lineage_events:
            write_json_line(
                spools.history,
                {
                    "id": str(lineage_event.id),
                    "at": format_utc(lineage_event.occurred_at),
                    "by": names.get(lineage_event.actor_account_id),
                    "type": lineage_event.event_type,
                    "records": [
                        {
                            "id": str(member.node_id),
                            "role": member.role,
                            "position": member.position,
                            "snapshot": (
                                {} if member.node_id in deleted_node_ids else member.snapshot
                            ),
                        }
                        for member in members_by_event.get(lineage_event.id, [])
                    ],
                    "detail": visible_lineage_detail(
                        lineage_event.detail,
                        deleted_ids=deleted_node_ids,
                        target_id=next(
                            (
                                member.node_id
                                for member in members_by_event[lineage_event.id]
                                if member.role == "target"
                            ),
                            None,
                        ),
                    ),
                },
            )


async def _media_records_map(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    media_ids: list[uuid.UUID],
) -> dict[uuid.UUID, set[uuid.UUID]]:
    result: dict[uuid.UUID, set[uuid.UUID]] = {media_id: set() for media_id in media_ids}
    direct_rows = (
        await session.execute(
            select(ObservationMedia.media_asset_id, Node.id)
            .join(
                Observation,
                and_(
                    Observation.id == ObservationMedia.observation_id,
                    Observation.workspace_id == workspace_id,
                ),
            )
            .join(
                Node,
                and_(
                    Node.id == Observation.node_id,
                    Node.workspace_id == workspace_id,
                ),
            )
            .where(
                ObservationMedia.workspace_id == workspace_id,
                ObservationMedia.media_asset_id.in_(media_ids),
                Node.deleted_at.is_(None),
            )
        )
    ).all()
    for media_id, node_id in direct_rows:
        result[media_id].add(node_id)
    link_rows = (
        await session.execute(
            select(ObservationMedia.media_asset_id, Node.id)
            .join(
                ObservationNodeLink,
                and_(
                    ObservationNodeLink.observation_id == ObservationMedia.observation_id,
                    ObservationNodeLink.workspace_id == workspace_id,
                ),
            )
            .join(
                Node,
                and_(
                    Node.id == ObservationNodeLink.node_id,
                    Node.workspace_id == workspace_id,
                ),
            )
            .where(
                ObservationMedia.workspace_id == workspace_id,
                ObservationMedia.media_asset_id.in_(media_ids),
                Node.deleted_at.is_(None),
            )
        )
    ).all()
    for media_id, node_id in link_rows:
        result[media_id].add(node_id)
    return result


async def _write_media(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    media_root: Path,
    files: bool,
    spools: _Spools,
    cover_media: dict[uuid.UUID, set[uuid.UUID]],
    counts: dict[str, int],
    problems: list[dict[str, object]],
    media_files: list[MediaFilePlan],
) -> None:
    exported_observations = _exported_observation_condition(workspace_id)
    evidence_media = (
        select(ObservationMedia.media_asset_id.label("media_id"))
        .join(
            Observation,
            and_(
                Observation.id == ObservationMedia.observation_id,
                Observation.workspace_id == workspace_id,
            ),
        )
        .where(
            ObservationMedia.workspace_id == workspace_id,
            exported_observations,
        )
    )
    selection = or_(
        MediaAsset.id.in_(evidence_media),
        MediaAsset.id == any_(cast(list(cover_media), ARRAY(Uuid))),
    )
    plans_by_zip_path: dict[str, MediaFilePlan] = {}
    zip_path_by_sha: dict[str, str] = {}
    counted_bytes_by_sha: dict[str, int] = {}
    last_id: uuid.UUID | None = None
    while True:
        query = select(MediaAsset).where(
            MediaAsset.workspace_id == workspace_id,
            MediaAsset.status == "available",
            selection,
        )
        if last_id is not None:
            query = query.where(MediaAsset.id > last_id)
        page = list((await session.scalars(query.order_by(MediaAsset.id).limit(CHUNK_SIZE))).all())
        if not page:
            break
        last_id = page[-1].id
        assets = [asset for asset in page if not _is_preview(asset)]
        media_ids = [asset.id for asset in assets]
        records_by_media = await _media_records_map(
            session, workspace_id=workspace_id, media_ids=media_ids
        )
        for asset in assets:
            owners = records_by_media.get(asset.id, set()) | cover_media.get(asset.id, set())
            record_ids = tuple(str(node_id) for node_id in sorted(owners, key=str))
            target = MediaTarget(media_id=str(asset.id), record_ids=record_ids)
            zip_path = zip_path_by_sha.get(asset.sha256)
            if zip_path is None:
                zip_path = f"media/{asset.sha256}.{media_extension(asset.mime_type)}"
                zip_path_by_sha[asset.sha256] = zip_path
            file_path: str | None = None
            if files:
                exists_on_disk = False
                path: Path | None = None
                try:
                    path = safe_media_path(media_root, asset.storage_key)
                    exists_on_disk = path.is_file()
                except RuntimeError:
                    exists_on_disk = False
                if exists_on_disk and path is not None:
                    file_path = zip_path
                    plan = plans_by_zip_path.get(zip_path)
                    if plan is None:
                        plan = MediaFilePlan(
                            zip_path=zip_path,
                            source_path=path,
                            expected_sha256=asset.sha256,
                        )
                        plans_by_zip_path[zip_path] = plan
                        media_files.append(plan)
                    plan.entries.append(target)
                    counted_bytes_by_sha.setdefault(asset.sha256, asset.byte_size)
                else:
                    problems.append(
                        {
                            "media_id": str(asset.id),
                            "problem": "missing",
                            "record_ids": list(record_ids),
                        }
                    )
            write_json_line(
                spools.media,
                {
                    "id": str(asset.id),
                    "sha256": asset.sha256,
                    "bytes": asset.byte_size,
                    "mime_type": asset.mime_type,
                    "width": asset.width,
                    "height": asset.height,
                    "duration_ms": asset.duration_ms,
                    "derived_from": (
                        str(asset.original_asset_id)
                        if asset.original_asset_id is not None
                        else None
                    ),
                    "derivation": asset.derivation,
                    "file": file_path,
                },
            )
    counts["files"] = len(counted_bytes_by_sha)
    counts["file_bytes"] = sum(counted_bytes_by_sha.values())


async def read_workspace_export(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    media_root: Path,
    files: bool,
    created_at: datetime | None = None,
) -> PreparedExport:
    """Read one snapshot through an already-open session and return spooled text."""

    workspace = await session.scalar(select(Workspace).where(Workspace.id == workspace_id))
    if workspace is None:
        raise LookupError("Workspace not found")
    created = created_at or datetime.now(UTC)
    data = await load_definitions(session, workspace_id)
    spools = _new_spools()
    counts = {
        "records": 0,
        "archived_records": 0,
        "evidence": 0,
        "files": 0,
        "file_bytes": 0,
    }
    problems: list[dict[str, object]] = []
    media_files: list[MediaFilePlan] = []
    referenced_definition_ids: set[uuid.UUID] = set()
    cover_media: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    try:
        spools.readme.write(_readme_text(workspace.name).encode("utf-8"))
        last_record_id: uuid.UUID | None = None
        while True:
            query = select(Node).where(
                Node.workspace_id == workspace_id,
                Node.deleted_at.is_(None),
            )
            if last_record_id is not None:
                query = query.where(Node.id > last_record_id)
            nodes = list((await session.scalars(query.order_by(Node.id).limit(CHUNK_SIZE))).all())
            if not nodes:
                break
            last_record_id = nodes[-1].id
            await _write_record_chunk(
                session,
                workspace_id=workspace_id,
                nodes=nodes,
                data=data,
                spools=spools,
                referenced_definition_ids=referenced_definition_ids,
                cover_media=cover_media,
                counts=counts,
            )
        write_json_document(
            spools.definitions,
            _definitions_document(data, referenced_definition_ids),
        )
        await _write_evidence(
            session,
            workspace_id=workspace_id,
            spools=spools,
            counts=counts,
        )
        await _write_history(
            session,
            workspace_id=workspace_id,
            spools=spools,
        )
        await _write_media(
            session,
            workspace_id=workspace_id,
            media_root=media_root,
            files=files,
            spools=spools,
            cover_media=cover_media,
            counts=counts,
            problems=problems,
            media_files=media_files,
        )
        for stream in (
            spools.readme,
            spools.definitions,
            spools.records,
            spools.evidence,
            spools.documents,
            spools.history,
            spools.media,
        ):
            stream.seek(0)
        text_members = [
            TextMember("README.txt", spools.readme),
            TextMember("definitions.json", spools.definitions),
            TextMember("records.jsonl", spools.records),
            TextMember("evidence.jsonl", spools.evidence),
            TextMember("documents.jsonl", spools.documents),
            TextMember("history.jsonl", spools.history),
            TextMember("media.jsonl", spools.media),
        ]
        return PreparedExport(
            created_at=created,
            pandary_version=__version__,
            workspace_id=str(workspace.id),
            workspace_name=workspace.name,
            workspace_slug=workspace.slug,
            includes_files=files,
            text_members=text_members,
            media_files=media_files,
            problems=problems,
            counts=counts,
        )
    except BaseException:
        spools.close()
        raise


async def prepare_workspace_export(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    workspace_id: uuid.UUID,
    media_root: Path,
    files: bool = True,
    created_at: datetime | None = None,
) -> PreparedExport:
    """Read everything in one repeatable-read, read-only transaction of its own."""

    prepared: PreparedExport | None = None
    try:
        async with session_factory() as session, session.begin():
            await session.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )
            prepared = await read_workspace_export(
                session,
                workspace_id=workspace_id,
                media_root=media_root,
                files=files,
                created_at=created_at,
            )
    except BaseException:
        if prepared is not None:
            prepared.close()
        raise
    assert prepared is not None
    return prepared

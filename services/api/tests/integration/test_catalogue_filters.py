from __future__ import annotations

import csv
import io
import json
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    Account,
    AttributeDefinition,
    AuditEvent,
    CatalogueDocument,
    Embedding,
    EmbeddingModelRevision,
    NodeKind,
    NodeKindAttribute,
    NodeTaxonValue,
    Taxon,
    Workspace,
)
from pandary.main import create_app
from pandary.search.embeddings import CatalogueCandidateFilters, semantic_node_ranks
from pandary.search.property_filters import parse_property_filters, resolve_property_filters

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None,
        reason="PANDARY_TEST_DATABASE_URL is not configured",
    ),
]


async def _truncate() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()


async def _create_node(
    client: httpx.AsyncClient,
    csrf: str,
    *,
    name: str,
    kind: str = "item",
) -> dict[str, object]:
    response = await client.post(
        "/api/v1/nodes",
        headers={"X-CSRF-Token": csrf},
        json={
            "id": str(uuid.uuid7()),
            "operation_id": str(uuid.uuid7()),
            "kind_key": kind,
            "provisional_name": name,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _document(
    *,
    workspace_id: uuid.UUID,
    node: dict[str, object],
    attributes: dict[str, object],
    tags: list[str],
) -> CatalogueDocument:
    return CatalogueDocument(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        node_id=uuid.UUID(str(node["id"])),
        source_version=int(node["version"]),
        parent_id=None,
        kind_key=str(node["kind"]["key"]),  # type: ignore[index]
        title=str(node["provisional_name"]),
        description="",
        breadcrumb=[],
        taxonomy_paths=[],
        attributes=attributes,
        tags=tags,
        bibliographic={},
        evidence_text="",
        representative_media_id=None,
        review_state=str(node["record_state"]),
    )


def _property(key: str, operator: str, value: object) -> str:
    return json.dumps([{"key": key, "operator": operator, "value": value}])


@pytest.mark.asyncio
async def test_catalogue_typed_filters_and_value_suggestions(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("catalogue-filter-test-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "catalogue-filters@example.test",
                        "password": "a long catalogue filter password",
                        "workspace_name": "Filter workspace",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                csrf = bootstrap.json()["csrf_token"]
                workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])

                nodes = {
                    "cotton": await _create_node(client, csrf, name="Cotton record"),
                    "legacy": await _create_node(client, csrf, name="Legacy record"),
                    "bolt": await _create_node(client, csrf, name="Bolt record"),
                    "book": await _create_node(client, csrf, name="Book record", kind="book"),
                    "archived": await _create_node(client, csrf, name="Archived category record"),
                    "legacy_proposed": await _create_node(
                        client, csrf, name="Legacy proposed category record"
                    ),
                }
                async with app.state.session_factory() as session:
                    kind_rows = list(
                        (
                            await session.scalars(
                                select(NodeKind).where(
                                    NodeKind.workspace_id == workspace_id,
                                    NodeKind.stable_key.in_(["item", "book"]),
                                )
                            )
                        ).all()
                    )
                    kinds = {kind.stable_key: kind for kind in kind_rows}
                    definitions: dict[str, AttributeDefinition] = {}
                    definition_specs = [
                        ("label", "text", {}, True, ["item"]),
                        ("finish", "enum", {"enum": ["steel", "wood"]}, True, ["item"]),
                        ("fragile", "boolean", {}, True, ["item"]),
                        ("acquired_on", "date", {}, True, ["item"]),
                        ("stock_count", "number", {"minimum": 1, "integer": True}, True, ["item"]),
                        ("book_reference", "identifier", {}, True, ["book"]),
                        ("hidden_note", "text", {}, False, ["item"]),
                        ("retired_note", "text", {}, True, ["item"]),
                    ]
                    for key, value_type, schema, facetable, applicable_kinds in definition_specs:
                        definition = AttributeDefinition(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            stable_key=key,
                            revision=1,
                            display_name=key.replace("_", " ").title(),
                            value_type=value_type,
                            value_schema=schema,
                            facetable=facetable,
                            searchable=True,
                            is_system=False,
                        )
                        definitions[key] = definition
                        session.add(definition)
                        for applicable_kind in applicable_kinds:
                            session.add(
                                NodeKindAttribute(
                                    workspace_id=workspace_id,
                                    node_kind_id=kinds[applicable_kind].id,
                                    attribute_definition_id=definition.id,
                                )
                            )

                    account_id = await session.scalar(
                        select(Account.id).where(
                            Account.normalized_email == "catalogue-filters@example.test"
                        )
                    )
                    assert account_id is not None
                    foreign_workspace_id = uuid.uuid7()
                    session.add(
                        Workspace(
                            id=foreign_workspace_id,
                            owner_account_id=account_id,
                            name="Other workspace",
                            slug="other-workspace",
                        )
                    )
                    await session.flush()
                    session.add(
                        AttributeDefinition(
                            id=uuid.uuid7(),
                            workspace_id=foreign_workspace_id,
                            stable_key="foreign_only",
                            revision=1,
                            display_name="Foreign only",
                            value_type="text",
                            value_schema={},
                            facetable=True,
                            searchable=True,
                            is_system=False,
                        )
                    )
                    definitions["retired_note"].retired_at = datetime.now(UTC)
                    label_definition_id = definitions["label"].id

                    seed_taxon_id = await session.scalar(
                        select(Taxon.id).where(
                            Taxon.workspace_id == workspace_id,
                            Taxon.governance_state == "governed",
                            Taxon.archived_at.is_(None),
                        )
                    )
                    assert seed_taxon_id is not None
                    archived_taxon = Taxon(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="archived-category",
                        display_name="Archived category",
                        normalized_name="archived category",
                        revision=1,
                        sort_order=90,
                        origin="user",
                        governance_state="governed",
                        archived_at=datetime.now(UTC),
                    )
                    legacy_taxon = Taxon(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="legacy-category",
                        display_name="Legacy category",
                        normalized_name="legacy category",
                        revision=1,
                        sort_order=91,
                        origin="legacy",
                        governance_state="legacy",
                    )
                    session.add_all([archived_taxon, legacy_taxon])
                    await session.flush()
                    for key, review_state, taxon_id in (
                        ("cotton", "accepted", seed_taxon_id),
                        ("bolt", "proposed", seed_taxon_id),
                        ("book", "rejected", seed_taxon_id),
                        ("archived", "accepted", archived_taxon.id),
                        ("legacy_proposed", "proposed", legacy_taxon.id),
                    ):
                        session.add(
                            NodeTaxonValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=uuid.UUID(str(nodes[key]["id"])),
                                taxon_id=taxon_id,
                                source_kind="user" if review_state == "accepted" else "model",
                                review_state=review_state,
                                is_current=True,
                            )
                        )

                    await session.execute(
                        delete(CatalogueDocument).where(
                            CatalogueDocument.workspace_id == workspace_id,
                            CatalogueDocument.node_id.in_(
                                [uuid.UUID(str(node["id"])) for node in nodes.values()]
                            ),
                        )
                    )

                    session.add_all(
                        [
                            _document(
                                workspace_id=workspace_id,
                                node=nodes["cotton"],
                                attributes={
                                    "label": "100%_cotton",
                                    "finish": "steel",
                                    "fragile": True,
                                    "acquired_on": "2025-06-01",
                                    "stock_count": 2,
                                    "book_reference": "stale-item-value",
                                    "hidden_note": "private-facet-value",
                                    "retired_note": "retired-facet-value",
                                    "object_type": "tool",
                                    "quantity": 2,
                                    "colour": "red",
                                    "material": "sterling metal",
                                    "condition": "good",
                                },
                                tags=["Fragile", "C%_tool"],
                            ),
                            _document(
                                workspace_id=workspace_id,
                                node=nodes["legacy"],
                                attributes={
                                    "label": "100X_cotton",
                                    "finish": "wood",
                                    "fragile": False,
                                    "acquired_on": "2026-02-30",
                                    "stock_count": "malformed-number",
                                    "book_reference": "stale-item-value",
                                    "hidden_note": "private-facet-value",
                                    "retired_note": "retired-facet-value",
                                    "object_type": "tool",
                                    "quantity": 1,
                                    "colour": "blue",
                                    "material": "plastic",
                                    "condition": "poor",
                                },
                                tags=["Fragile"],
                            ),
                            _document(
                                workspace_id=workspace_id,
                                node=nodes["bolt"],
                                attributes={
                                    "label": "Bolt",
                                    "finish": "steel",
                                    "fragile": True,
                                    "acquired_on": "2026-01-15",
                                    "stock_count": 10,
                                    "book_reference": "stale-item-value",
                                    "hidden_note": "private-facet-value",
                                    "retired_note": "retired-facet-value",
                                    "object_type": "tool",
                                    "quantity": 8,
                                    "colour": "green",
                                    "material": "metal",
                                    "condition": "fair",
                                },
                                tags=["Workshop"],
                            ),
                            _document(
                                workspace_id=workspace_id,
                                node=nodes["book"],
                                attributes={
                                    "label": "Archive volume",
                                    "finish": "steel",
                                    "fragile": False,
                                    "acquired_on": "2024-01-01",
                                    "stock_count": 1,
                                    "book_reference": "book-only-value",
                                    "object_type": "book",
                                    "quantity": 1,
                                    "colour": "brown",
                                },
                                tags=["Archive"],
                            ),
                            _document(
                                workspace_id=workspace_id,
                                node=nodes["archived"],
                                attributes={"label": "Archived category text"},
                                tags=[],
                            ),
                            _document(
                                workspace_id=workspace_id,
                                node=nodes["legacy_proposed"],
                                attributes={"label": "Legacy proposed text"},
                                tags=[],
                            ),
                        ]
                    )
                    await session.flush()
                    revision = EmbeddingModelRevision(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="catalogue-filter-semantic-test",
                        revision=1,
                        model_identifier="catalogue-filter-test",
                        modality="text",
                        dimensions=3,
                        normalized=True,
                        distance_metric="l2",
                        active_generation=1,
                    )
                    revision_id = revision.id
                    session.add(revision)
                    await session.flush()
                    session.add_all(
                        [
                            Embedding(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                model_revision_id=revision.id,
                                node_id=uuid.UUID(str(nodes["cotton"]["id"])),
                                source_checksum="1" * 64,
                                vector=[0.0, 0.0, 0.0],
                                index_generation=1,
                                is_active=True,
                            ),
                            Embedding(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                model_revision_id=revision.id,
                                node_id=uuid.UUID(str(nodes["bolt"]["id"])),
                                source_checksum="2" * 64,
                                vector=[1.0, 0.0, 0.0],
                                index_generation=1,
                                is_active=True,
                            ),
                        ]
                    )
                    await session.commit()

                async def catalogue_ids(**params: str) -> set[str]:
                    response = await client.get("/api/v1/catalogue", params=params)
                    assert response.status_code == 200, response.text
                    return {result["id"] for result in response.json()["results"]}

                cotton_id = str(nodes["cotton"]["id"])
                legacy_id = str(nodes["legacy"]["id"])
                bolt_id = str(nodes["bolt"]["id"])
                book_id = str(nodes["book"]["id"])
                archived_id = str(nodes["archived"]["id"])
                legacy_proposed_id = str(nodes["legacy_proposed"]["id"])
                assert archived_id not in await catalogue_ids(category_state="none")
                assert await catalogue_ids(
                    property_filters=_property("label", "contains", "%_")
                ) == {cotton_id}
                assert await catalogue_ids(property_filters=_property("finish", "eq", "steel")) == {
                    cotton_id,
                    bolt_id,
                }
                assert await catalogue_ids(property_filters=_property("fragile", "eq", True)) == {
                    cotton_id,
                    bolt_id,
                }
                assert await catalogue_ids(
                    property_filters=_property("acquired_on", "gte", "2026-01-15")
                ) == {bolt_id}
                assert await catalogue_ids(property_filters=_property("stock_count", "gte", 0)) == {
                    cotton_id,
                    bolt_id,
                }
                assert await catalogue_ids(
                    property_filters=_property("object_type", "eq", "tool")
                ) == {cotton_id, legacy_id, bolt_id}
                assert await catalogue_ids(
                    property_filters=_property("quantity", "gte", 0), kind="item"
                ) == {cotton_id, legacy_id, bolt_id}
                assert await catalogue_ids(property_filters=_property("colour", "eq", "red")) == {
                    cotton_id
                }
                assert (
                    await catalogue_ids(
                        property_filters=_property("book_reference", "eq", "stale-item-value")
                    )
                    == set()
                )
                assert await catalogue_ids(
                    property_filters=_property("book_reference", "eq", "book-only-value")
                ) == {book_id}
                assert await catalogue_ids(tag="fRaGiLe") == {cotton_id, legacy_id}
                assert await catalogue_ids(material="metal") == {cotton_id, bolt_id}
                assert await catalogue_ids(colour="red", condition="good") == {cotton_id}

                assert await catalogue_ids(category_state="none") == {legacy_id, book_id}
                assert await catalogue_ids(category_state="suggested") == {
                    bolt_id,
                    legacy_proposed_id,
                }
                uncategorised_ids = await catalogue_ids(uncategorised="true")
                assert uncategorised_ids == {
                    legacy_id,
                    book_id,
                    bolt_id,
                    legacy_proposed_id,
                }
                assert (
                    await catalogue_ids(category_state="none")
                    | await catalogue_ids(category_state="suggested")
                ) == uncategorised_ids
                assert archived_id not in uncategorised_ids
                assert await catalogue_ids(
                    category_state="suggested", category_id=str(seed_taxon_id)
                ) == {bolt_id}
                assert (
                    await catalogue_ids(category_state="none", category_id=str(seed_taxon_id))
                    == set()
                )

                async def csv_ids(**params: str) -> set[str]:
                    exported = await client.get("/api/v1/export/records.csv", params=params)
                    assert exported.status_code == 200, exported.text
                    rows = list(
                        csv.reader(io.StringIO(exported.content.decode("utf-8-sig"), newline=""))
                    )
                    id_index = rows[0].index("ID")
                    return {row[id_index] for row in rows[1:] if row}

                assert await csv_ids(category_state="none") == {legacy_id, book_id}
                assert await csv_ids(category_state="suggested") == {
                    bolt_id,
                    legacy_proposed_id,
                }
                async with app.state.session_factory() as session:
                    audit = await session.scalar(
                        select(AuditEvent)
                        .where(
                            AuditEvent.workspace_id == workspace_id,
                            AuditEvent.action == "records.exported",
                        )
                        .order_by(AuditEvent.occurred_at.desc())
                        .limit(1)
                    )
                    assert audit is not None
                    assert audit.detail["filtered"] is True

                for unavailable_key in (
                    "unknown_key",
                    "hidden_note",
                    "retired_note",
                    "foreign_only",
                ):
                    unavailable = await client.get(
                        "/api/v1/catalogue",
                        params={"property_filters": _property(unavailable_key, "eq", "private")},
                    )
                    assert unavailable.status_code == 422, unavailable.text
                    values = await client.get(
                        "/api/v1/catalogue/filter-values",
                        params={"field": "property", "key": unavailable_key},
                    )
                    assert values.status_code == 422, values.text

                suggestions = await client.get(
                    "/api/v1/catalogue/filter-values",
                    params={"field": "property", "key": "label", "q": "100", "limit": 1},
                )
                assert suggestions.status_code == 200, suggestions.text
                assert suggestions.json()["key"] == "label"
                assert suggestions.json()["has_more"] is True
                assert len(suggestions.json()["suggestions"]) == 1
                context_suggestions = await client.get(
                    "/api/v1/catalogue/filter-values",
                    params={
                        "field": "property",
                        "key": "label",
                        "q": "100",
                        "property_filters": _property("finish", "eq", "steel"),
                    },
                )
                assert context_suggestions.status_code == 200, context_suggestions.text
                assert context_suggestions.json()["suggestions"] == [
                    {"value": "100%_cotton", "count": 1}
                ]
                date_suggestions = await client.get(
                    "/api/v1/catalogue/filter-values",
                    params={"field": "property", "key": "acquired_on"},
                )
                assert date_suggestions.status_code == 200, date_suggestions.text
                suggested_dates = {
                    value["value"] for value in date_suggestions.json()["suggestions"]
                }
                assert "2026-02-30" not in suggested_dates
                numeric_suggestions = await client.get(
                    "/api/v1/catalogue/filter-values",
                    params={"field": "property", "key": "stock_count"},
                )
                assert numeric_suggestions.status_code == 422, numeric_suggestions.text
                tag_suggestions = await client.get(
                    "/api/v1/catalogue/filter-values",
                    params={"field": "tag", "q": "frag"},
                )
                assert tag_suggestions.status_code == 200, tag_suggestions.text
                assert tag_suggestions.json()["suggestions"] == [{"value": "Fragile", "count": 2}]
                assert tag_suggestions.json()["key"] is None
                unscoped_suggestions = await client.get(
                    "/api/v1/catalogue/filter-values",
                    params={"field": "property", "key": "label"},
                )
                assert unscoped_suggestions.status_code == 200, unscoped_suggestions.text
                assert {item["value"] for item in unscoped_suggestions.json()["suggestions"]} == {
                    "100%_cotton",
                    "100X_cotton",
                    "Bolt",
                    "Archived category text",
                    "Legacy proposed text",
                }
                none_suggestions = await client.get(
                    "/api/v1/catalogue/filter-values",
                    params={
                        "field": "property",
                        "key": "label",
                        "category_state": "none",
                    },
                )
                assert none_suggestions.status_code == 200, none_suggestions.text
                assert none_suggestions.json()["suggestions"] == [
                    {"value": "100X_cotton", "count": 1}
                ]
                suggested_suggestions = await client.get(
                    "/api/v1/catalogue/filter-values",
                    params={
                        "field": "property",
                        "key": "label",
                        "category_state": "suggested",
                    },
                )
                assert suggested_suggestions.status_code == 200, suggested_suggestions.text
                assert suggested_suggestions.json()["suggestions"] == [
                    {"value": "Bolt", "count": 1},
                    {"value": "Legacy proposed text", "count": 1},
                ]

                invalid_tag_key = await client.get(
                    "/api/v1/catalogue/filter-values",
                    params={"field": "tag", "key": "label"},
                )
                assert invalid_tag_key.status_code == 422

                async with app.state.session_factory() as session:
                    revision = await session.get(EmbeddingModelRevision, revision_id)
                    assert revision is not None
                    parsed = parse_property_filters(_property("label", "eq", "Bolt"))
                    resolved = await resolve_property_filters(
                        session,
                        workspace_id=workspace_id,
                        items=parsed,
                    )
                    ranks = await semantic_node_ranks(
                        session,
                        revision=revision,
                        vector=[0.0, 0.0, 0.0],
                        limit=1,
                        filters=CatalogueCandidateFilters(property_filters=resolved),
                    )
                    assert [rank.node_id for rank in ranks] == [uuid.UUID(bolt_id)]
                    assert ranks[0].rank == 1
                    suggested_ranks = await semantic_node_ranks(
                        session,
                        revision=revision,
                        vector=[0.0, 0.0, 0.0],
                        limit=10,
                        filters=CatalogueCandidateFilters(category_state="suggested"),
                    )
                    assert [rank.node_id for rank in suggested_ranks] == [uuid.UUID(bolt_id)]
                    none_ranks = await semantic_node_ranks(
                        session,
                        revision=revision,
                        vector=[0.0, 0.0, 0.0],
                        limit=10,
                        filters=CatalogueCandidateFilters(category_state="none"),
                    )
                    assert none_ranks == []

                revised = await client.post(
                    f"/api/v1/metadata/attribute-definitions/{label_definition_id}/revisions",
                    headers={"X-CSRF-Token": csrf},
                    json={"expected_revision": 1, "facetable": False},
                )
                assert revised.status_code == 201, revised.text
                unavailable_after_revision = await client.get(
                    "/api/v1/catalogue/filter-values",
                    params={"field": "property", "key": "label"},
                )
                assert unavailable_after_revision.status_code == 422
    finally:
        await _truncate()

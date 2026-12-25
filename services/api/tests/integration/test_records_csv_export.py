from __future__ import annotations

import csv
import io
import json
import os
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AttributeDefinition,
    AuditEvent,
    CatalogueDocument,
    Collection,
    Node,
    NodeAttributeValue,
    NodeCollectionMembership,
    NodeFieldValue,
    NodeKind,
    NodeTag,
    NodeTaxonValue,
    Tag,
    Taxon,
    Workspace,
    WorkspaceMember,
)
from pandary.domain.bootstrap import seed_workspace_defaults
from pandary.domain.projection import project_catalogue_node
from pandary.domain.record_codes import assign_code
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
OWNER_EMAIL = "csv-owner@example.test"
MEMBER_EMAIL = "csv-member@example.test"
OWNER_PASSWORD = "a long csv export password"
MEMBER_PASSWORD = "a long member csv password"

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


def _app(tmp_path: Path, *, secret: str) -> Any:
    assert DATABASE_URL is not None
    return create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr(secret),
        )
    )


async def _bootstrap(client: httpx.AsyncClient) -> tuple[dict[str, str], uuid.UUID, uuid.UUID, str]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": OWNER_EMAIL,
            "password": OWNER_PASSWORD,
            "workspace_name": "CSV workshop",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return (
        {"X-CSRF-Token": body["csrf_token"]},
        uuid.UUID(body["workspace"]["id"]),
        uuid.UUID(body["account"]["id"]),
        body["workspace"]["slug"],
    )


async def _create_node(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    name: str | None,
    kind_key: str = "item",
    parent_id: uuid.UUID | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/nodes",
        headers=headers,
        json={
            "id": str(uuid.uuid7()),
            "operation_id": str(uuid.uuid7()),
            "kind_key": kind_key,
            "provisional_name": name,
            "parent_id": str(parent_id) if parent_id is not None else None,
            "description": description,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _archive_node(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    node: dict[str, Any],
) -> None:
    response = await client.post(
        f"/api/v1/nodes/{node['id']}/archive",
        headers=headers,
        params={"expected_version": node["version"]},
    )
    assert response.status_code == 200, response.text


async def _tombstone_node(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    node: dict[str, Any],
) -> None:
    response = await client.post(
        f"/api/v1/nodes/{node['id']}/tombstone",
        headers=headers,
        params={"expected_version": node["version"]},
    )
    assert response.status_code == 200, response.text


def _parse_csv(response: httpx.Response) -> tuple[list[str], list[dict[str, str]]]:
    decoded = response.content.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(decoded, newline="")))
    header = rows[0]
    records = [dict(zip(header, row, strict=True)) for row in rows[1:]]
    return header, records


def _property(key: str, operator: str, value: object) -> str:
    return json.dumps([{"key": key, "operator": operator, "value": value}])


async def _catalogue_ids(
    client: httpx.AsyncClient,
    params: dict[str, str],
) -> tuple[list[str], int]:
    ids: list[str] = []
    pages = 0
    offset = 0
    while True:
        response = await client.get(
            "/api/v1/catalogue",
            params={**params, "limit": 20, "offset": offset},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        pages += 1
        ids.extend(result["id"] for result in body["results"])
        if not body["has_more"]:
            return ids, pages
        offset += 20


async def _add_member(client: httpx.AsyncClient, headers: dict[str, str]) -> None:
    member = await client.post(
        "/api/v1/identity/members",
        headers=headers,
        json={
            "email": MEMBER_EMAIL,
            "temporary_password": MEMBER_PASSWORD,
            "role": "member",
            "must_change_password": False,
        },
    )
    assert member.status_code == 201, member.text


async def _add_second_workspace_secret(
    app: Any,
    *,
    account_id: uuid.UUID,
) -> uuid.UUID:
    other_workspace_id = uuid.uuid7()
    other_node_id = uuid.uuid7()
    async with app.state.session_factory() as session:
        session.add(
            Workspace(
                id=other_workspace_id,
                owner_account_id=account_id,
                name="Other workspace",
                slug="other-csv-workspace",
            )
        )
        await session.flush()
        session.add(
            WorkspaceMember(
                id=uuid.uuid7(),
                workspace_id=other_workspace_id,
                account_id=account_id,
                role="owner",
            )
        )
        await seed_workspace_defaults(session, other_workspace_id)
        await session.flush()
        other_kind = await session.scalar(
            select(NodeKind).where(
                NodeKind.workspace_id == other_workspace_id,
                NodeKind.stable_key == "item",
            )
        )
        assert other_kind is not None
        session.add(
            Node(
                id=other_node_id,
                workspace_id=other_workspace_id,
                kind_id=other_kind.id,
                created_by_account_id=account_id,
                provisional_name="Other workspace secret",
                record_state="ready",
            )
        )
        await session.flush()
        await project_catalogue_node(
            session,
            workspace_id=other_workspace_id,
            node_id=other_node_id,
            source_version=1,
        )
        await session.commit()
    return other_node_id


@pytest.mark.asyncio
async def test_records_csv_has_every_column_and_expected_values(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = _app(tmp_path, secret="records-csv-columns-secret")
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, account_id, slug = await _bootstrap(client)
                await _add_member(client, headers)

                home = await _create_node(client, headers, name="Home", kind_key="place")
                workshop = await _create_node(
                    client,
                    headers,
                    name="Workshop",
                    kind_key="room",
                    parent_id=uuid.UUID(home["id"]),
                )
                item = await _create_node(
                    client,
                    headers,
                    name="Wrench",
                    parent_id=uuid.UUID(workshop["id"]),
                    description="A trusty wrench",
                )
                item_id = uuid.UUID(item["id"])
                mystery = await _create_node(client, headers, name="Mystery")
                mystery_id = uuid.UUID(mystery["id"])
                archived = await _create_node(client, headers, name="Archived lamp")
                archived_id = uuid.UUID(archived["id"])
                await _archive_node(client, headers, archived)
                deleted = await _create_node(client, headers, name="Deleted item")
                deleted_id = uuid.UUID(deleted["id"])
                await _tombstone_node(client, headers, deleted)
                other_node_id = await _add_second_workspace_secret(
                    app,
                    account_id=account_id,
                )

                base_time = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
                async with app.state.session_factory() as session:
                    definitions = {
                        definition.stable_key: definition
                        for definition in (
                            await session.scalars(
                                select(AttributeDefinition).where(
                                    AttributeDefinition.workspace_id == workspace_id,
                                    AttributeDefinition.retired_at.is_(None),
                                )
                            )
                        ).all()
                    }
                    brand_revision1 = definitions["brand"]
                    purchase_price = definitions["purchase_price"]
                    brand_revision2 = AttributeDefinition(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="brand",
                        revision=2,
                        display_name="Brand",
                        value_type="text",
                        value_schema={},
                        facetable=True,
                        searchable=True,
                        display_priority=60,
                        active_from=base_time,
                        is_system=True,
                    )
                    brand_revision1.retired_at = base_time
                    length_definition = AttributeDefinition(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="length",
                        revision=1,
                        display_name="Length",
                        value_type="number",
                        value_schema={"units": ["mm"], "default_unit": "mm"},
                        facetable=True,
                        searchable=True,
                        display_priority=90,
                        active_from=base_time,
                        is_system=False,
                    )
                    finish_definition = AttributeDefinition(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="finish",
                        revision=1,
                        display_name="Finish",
                        value_type="enum",
                        value_schema={"enum": ["wood", "metal"]},
                        facetable=True,
                        searchable=True,
                        display_priority=50,
                        active_from=base_time,
                        is_system=False,
                    )
                    fragile_definition = AttributeDefinition(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="fragile",
                        revision=1,
                        display_name="Fragile",
                        value_type="boolean",
                        value_schema={},
                        facetable=True,
                        searchable=True,
                        display_priority=40,
                        active_from=base_time,
                        is_system=False,
                    )
                    inspection_definition = AttributeDefinition(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="inspection_date",
                        revision=1,
                        display_name="Inspection date",
                        value_type="date",
                        value_schema={},
                        facetable=True,
                        searchable=True,
                        display_priority=30,
                        active_from=base_time,
                        is_system=False,
                    )
                    metadata_definition = AttributeDefinition(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="metadata_json",
                        revision=1,
                        display_name="Metadata",
                        value_type="json",
                        value_schema={},
                        facetable=True,
                        searchable=True,
                        display_priority=20,
                        active_from=base_time,
                        is_system=False,
                    )
                    hardware = Taxon(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="hardware_csv",
                        display_name="Hardware",
                        normalized_name="hardware csv",
                        revision=1,
                        sort_order=1,
                        origin="user",
                        governance_state="governed",
                    )
                    spanners = Taxon(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        parent_id=hardware.id,
                        stable_key="spanners_csv",
                        display_name="Spanners",
                        normalized_name="spanners csv",
                        revision=1,
                        sort_order=2,
                        origin="user",
                        governance_state="governed",
                    )
                    tools = Taxon(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="tools_csv",
                        display_name="Tools",
                        normalized_name="tools csv",
                        revision=1,
                        sort_order=3,
                        origin="user",
                        governance_state="governed",
                    )
                    ignored = Taxon(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="ignored_csv",
                        display_name="Ignored",
                        normalized_name="ignored csv",
                        revision=1,
                        sort_order=0,
                        origin="user",
                        governance_state="governed",
                    )
                    mystery_category = Taxon(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="mystery_csv",
                        display_name="Mystery category",
                        normalized_name="mystery csv",
                        revision=1,
                        sort_order=4,
                        origin="user",
                        governance_state="governed",
                    )
                    archived_category = Taxon(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="archived_csv",
                        display_name="Archived",
                        normalized_name="archived csv",
                        revision=1,
                        sort_order=0,
                        origin="user",
                        governance_state="governed",
                        archived_at=base_time,
                    )
                    legacy_category = Taxon(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="legacy_csv",
                        display_name="Legacy",
                        normalized_name="legacy csv",
                        revision=1,
                        sort_order=0,
                        origin="user",
                        governance_state="legacy",
                    )
                    archived_collection = Collection(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        display_name="Finished set",
                        normalized_name="finished set",
                        revision=1,
                        archived_at=base_time,
                    )
                    needs_repair = Tag(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        name="needs-repair",
                        normalized_name="needs-repair",
                    )
                    workshop_tag = Tag(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        name="workshop",
                        normalized_name="workshop",
                    )
                    proposed_tag = Tag(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        name="proposed-tag",
                        normalized_name="proposed-tag",
                    )
                    mystery_tag = Tag(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        name="mystery-tag",
                        normalized_name="mystery-tag",
                    )
                    archive_collection = Collection(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        display_name="Archive set",
                        normalized_name="archive set",
                        revision=1,
                    )
                    workshop_collection = Collection(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        display_name="Workshop set",
                        normalized_name="workshop set",
                        revision=1,
                    )
                    session.add_all(
                        [
                            brand_revision2,
                            length_definition,
                            finish_definition,
                            fragile_definition,
                            inspection_definition,
                            metadata_definition,
                            hardware,
                            spanners,
                            tools,
                            ignored,
                            mystery_category,
                            archived_category,
                            legacy_category,
                            archived_collection,
                            needs_repair,
                            workshop_tag,
                            proposed_tag,
                            mystery_tag,
                            archive_collection,
                            workshop_collection,
                        ]
                    )
                    await session.flush()
                    session.add_all(
                        [
                            NodeFieldValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=item_id,
                                field_key="title",
                                value="Adjustable wrench",
                                source_kind="user",
                                review_state="accepted",
                                is_current=True,
                            ),
                            NodeFieldValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=item_id,
                                field_key="description",
                                value="A metal tool",
                                source_kind="model",
                                review_state="proposed",
                                is_current=True,
                            ),
                            NodeFieldValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=mystery_id,
                                field_key="title",
                                value="Proposed name",
                                source_kind="model",
                                review_state="proposed",
                                is_current=True,
                            ),
                            NodeFieldValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=mystery_id,
                                field_key="description",
                                value="Proposed description",
                                source_kind="model",
                                review_state="proposed",
                                is_current=True,
                            ),
                            NodeAttributeValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=item_id,
                                attribute_definition_id=brand_revision1.id,
                                value="Acme",
                                source_kind="user",
                                review_state="accepted",
                                is_current=True,
                            ),
                            NodeAttributeValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=item_id,
                                attribute_definition_id=brand_revision2.id,
                                value="Proposed brand",
                                source_kind="model",
                                review_state="proposed",
                                is_current=True,
                            ),
                            NodeAttributeValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=item_id,
                                attribute_definition_id=length_definition.id,
                                value=120.5,
                                unit="mm",
                                source_kind="user",
                                review_state="accepted",
                                is_current=True,
                            ),
                            NodeAttributeValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=item_id,
                                attribute_definition_id=finish_definition.id,
                                value="wood",
                                source_kind="model",
                                review_state="proposed",
                                is_current=True,
                            ),
                            NodeAttributeValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=item_id,
                                attribute_definition_id=fragile_definition.id,
                                value=True,
                                source_kind="user",
                                review_state="accepted",
                                is_current=True,
                            ),
                            NodeAttributeValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=item_id,
                                attribute_definition_id=inspection_definition.id,
                                value="2026-01-15",
                                source_kind="user",
                                review_state="accepted",
                                is_current=True,
                            ),
                            NodeAttributeValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=item_id,
                                attribute_definition_id=metadata_definition.id,
                                value={"b": 1, "a": True},
                                source_kind="user",
                                review_state="accepted",
                                is_current=True,
                            ),
                            NodeAttributeValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=item_id,
                                attribute_definition_id=purchase_price.id,
                                value={
                                    "amount": "249.99",
                                    "currency": "PLN",
                                    "basis": "user_provided",
                                },
                                source_kind="user",
                                review_state="accepted",
                                is_current=True,
                            ),
                            NodeTaxonValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=item_id,
                                taxon_id=spanners.id,
                                source_kind="user",
                                review_state="accepted",
                                is_current=True,
                            ),
                            NodeTaxonValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=item_id,
                                taxon_id=tools.id,
                                source_kind="user",
                                review_state="accepted",
                                is_current=True,
                            ),
                            NodeTaxonValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=item_id,
                                taxon_id=ignored.id,
                                source_kind="model",
                                review_state="proposed",
                                is_current=True,
                            ),
                            NodeTaxonValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=mystery_id,
                                taxon_id=mystery_category.id,
                                source_kind="model",
                                review_state="proposed",
                                is_current=True,
                            ),
                            # Accepted, but no longer in use: must not hide the proposal.
                            *(
                                NodeTaxonValue(
                                    id=uuid.uuid7(),
                                    workspace_id=workspace_id,
                                    node_id=mystery_id,
                                    taxon_id=category.id,
                                    source_kind="user",
                                    review_state="accepted",
                                    is_current=True,
                                )
                                for category in (archived_category, legacy_category)
                            ),
                            NodeCollectionMembership(
                                workspace_id=workspace_id,
                                node_id=item_id,
                                collection_id=archived_collection.id,
                            ),
                            NodeTag(
                                workspace_id=workspace_id,
                                node_id=item_id,
                                tag_id=needs_repair.id,
                                source_kind="user",
                                review_state="accepted",
                            ),
                            NodeTag(
                                workspace_id=workspace_id,
                                node_id=item_id,
                                tag_id=workshop_tag.id,
                                source_kind="user",
                                review_state="accepted",
                            ),
                            NodeTag(
                                workspace_id=workspace_id,
                                node_id=item_id,
                                tag_id=proposed_tag.id,
                                source_kind="model",
                                review_state="proposed",
                            ),
                            NodeTag(
                                workspace_id=workspace_id,
                                node_id=mystery_id,
                                tag_id=mystery_tag.id,
                                source_kind="model",
                                review_state="proposed",
                            ),
                            NodeCollectionMembership(
                                workspace_id=workspace_id,
                                node_id=item_id,
                                collection_id=archive_collection.id,
                            ),
                            NodeCollectionMembership(
                                workspace_id=workspace_id,
                                node_id=item_id,
                                collection_id=workshop_collection.id,
                            ),
                        ]
                    )
                    await session.flush()
                    await assign_code(
                        session,
                        workspace_id=workspace_id,
                        node_id=item_id,
                        actor_account_id=account_id,
                        operation_id=uuid.uuid7(),
                        strategy="custom",
                        code="A-11",
                    )
                    await assign_code(
                        session,
                        workspace_id=workspace_id,
                        node_id=item_id,
                        actor_account_id=account_id,
                        operation_id=uuid.uuid7(),
                        strategy="custom",
                        code="A-12",
                    )
                    await session.commit()

                response = await client.get("/api/v1/export/records.csv")
                assert response.status_code == 200, response.text
                assert response.headers["content-type"] == "text/csv; charset=utf-8"
                assert response.headers["cache-control"] == "no-store"
                assert response.headers["x-content-type-options"] == "nosniff"
                assert re.fullmatch(
                    rf'attachment; filename="pandary-{re.escape(slug)}-records-'
                    r'[0-9]{4}-[0-9]{2}-[0-9]{2}\.csv"',
                    response.headers["content-disposition"],
                )
                assert response.content.startswith(b"\xef\xbb\xbf")
                decoded = response.content.decode("utf-8-sig")
                without_crlf = decoded.replace("\r\n", "")
                assert "\n" not in without_crlf
                assert "\r" not in without_crlf
                header, records = _parse_csv(response)
                assert header == [
                    "ID",
                    "Code",
                    "Name",
                    "Kind",
                    "Description",
                    "Place",
                    "Category",
                    "Tags",
                    "Collections",
                    "Length",
                    "Length unit",
                    "Brand",
                    "Finish",
                    "Purchase price",
                    "Purchase price currency",
                    "Fragile",
                    "Inspection date",
                    "Metadata",
                    "Created",
                    "Updated",
                    "Archived",
                    "Unreviewed",
                ]
                by_id = {record["ID"]: record for record in records}
                assert {str(item_id), str(mystery_id), home["id"], workshop["id"]} <= set(by_id)
                assert str(archived_id) not in by_id
                assert str(deleted_id) not in by_id
                assert str(other_node_id) not in by_id
                assert response.content.find(b"Other workspace secret") == -1
                row = by_id[str(item_id)]
                assert row["Code"] == "A-12"
                assert row["Name"] == "Adjustable wrench"
                assert row["Kind"] == "Item"
                assert row["Description"] == "A metal tool"
                assert row["Place"] == "Home > Workshop"
                assert row["Category"] == "Hardware > Spanners; Tools"
                assert row["Tags"] == "needs-repair; workshop"
                assert row["Collections"] == "Archive set; Workshop set"
                assert row["Length"] == "120.5"
                assert row["Length unit"] == "mm"
                assert row["Brand"] == "Acme"
                assert row["Finish"] == "wood"
                assert row["Purchase price"] == "249.99"
                assert row["Purchase price currency"] == "PLN"
                assert row["Fragile"] == "yes"
                assert row["Inspection date"] == "2026-01-15"
                assert row["Metadata"] == json.dumps(
                    json.loads(row["Metadata"]), separators=(",", ":")
                )
                assert json.loads(row["Metadata"]) == {"a": True, "b": 1}
                assert row["Created"].endswith("Z")
                assert row["Updated"].endswith("Z")
                assert row["Archived"] == ""
                assert row["Unreviewed"] == "Description; Finish"
                mystery_row = by_id[str(mystery_id)]
                assert mystery_row["Name"] == "Proposed name"
                assert mystery_row["Description"] == "Proposed description"
                assert mystery_row["Category"] == "Mystery category"
                assert mystery_row["Tags"] == "mystery-tag"
                assert mystery_row["Unreviewed"] == "Name; Description; Category; Tags"

                with_archived = await client.get(
                    "/api/v1/export/records.csv",
                    params={"include_archived": "true"},
                )
                assert with_archived.status_code == 200, with_archived.text
                _, archived_records = _parse_csv(with_archived)
                archived_by_id = {record["ID"]: record for record in archived_records}
                assert str(archived_id) in archived_by_id
                assert archived_by_id[str(archived_id)]["Archived"].endswith("Z")
                assert str(deleted_id) not in archived_by_id
                assert str(other_node_id) not in archived_by_id

                explicit = await client.get(
                    "/api/v1/export/records.csv",
                    params=[("properties", "purchase_price"), ("properties", "length")],
                )
                assert explicit.status_code == 200, explicit.text
                explicit_header, explicit_records = _parse_csv(explicit)
                assert explicit_header == [
                    "ID",
                    "Code",
                    "Name",
                    "Kind",
                    "Description",
                    "Place",
                    "Category",
                    "Tags",
                    "Collections",
                    "Purchase price",
                    "Purchase price currency",
                    "Length",
                    "Length unit",
                    "Created",
                    "Updated",
                    "Archived",
                    "Unreviewed",
                ]
                explicit_by_id = {record["ID"]: record for record in explicit_records}
                assert explicit_by_id[str(item_id)]["Purchase price"] == "249.99"
                assert explicit_by_id[str(item_id)]["Length unit"] == "mm"

                async with app.state.session_factory() as session:
                    audit_events = list(
                        (
                            await session.scalars(
                                select(AuditEvent)
                                .where(
                                    AuditEvent.workspace_id == workspace_id,
                                    AuditEvent.action == "records.exported",
                                )
                                .order_by(AuditEvent.occurred_at, AuditEvent.id)
                            )
                        ).all()
                    )
                assert len(audit_events) == 3
                for event in audit_events:
                    assert event.subject_type == "workspace"
                    assert event.subject_id == workspace_id
                    assert event.actor_account_id == account_id
                    assert set(event.detail) == {"format", "records", "filtered"}
                    assert event.detail["format"] == "csv"
                assert audit_events[0].detail == {
                    "format": "csv",
                    "records": len(records),
                    "filtered": False,
                }
                assert audit_events[1].detail == {
                    "format": "csv",
                    "records": len(archived_records),
                    "filtered": True,
                }
                assert audit_events[2].detail == {
                    "format": "csv",
                    "records": len(explicit_records),
                    "filtered": False,
                }
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_records_csv_matches_catalogue_for_every_filter(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = _app(tmp_path, secret="records-csv-filters-secret")
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, account_id, _slug = await _bootstrap(client)
                house = await _create_node(client, headers, name="House", kind_key="place")
                house_id = uuid.UUID(house["id"])
                garage = await _create_node(
                    client,
                    headers,
                    name="Garage",
                    kind_key="room",
                    parent_id=house_id,
                )
                garage_id = uuid.UUID(garage["id"])
                item_ids: list[uuid.UUID] = []
                for index in range(55):
                    node = await _create_node(
                        client,
                        headers,
                        name=f"Filter {'lamp' if index % 2 == 0 else 'box'} {index:02d}",
                        parent_id=garage_id if index % 2 == 0 else None,
                    )
                    item_ids.append(uuid.UUID(node["id"]))
                archived = await _create_node(client, headers, name="Archived filter record")
                archived_id = uuid.UUID(archived["id"])
                await _archive_node(client, headers, archived)
                deleted = await _create_node(client, headers, name="Deleted filter record")
                deleted_id = uuid.UUID(deleted["id"])
                await _tombstone_node(client, headers, deleted)

                category_id = uuid.uuid7()
                collection_id = uuid.uuid7()
                async with app.state.session_factory() as session:
                    session.add(
                        Taxon(
                            id=category_id,
                            workspace_id=workspace_id,
                            stable_key="filter_category",
                            display_name="Filter category",
                            normalized_name="filter category",
                            revision=1,
                            sort_order=1,
                            origin="user",
                            governance_state="governed",
                        )
                    )
                    session.add(
                        Collection(
                            id=collection_id,
                            workspace_id=workspace_id,
                            display_name="Filter set",
                            normalized_name="filter set",
                            revision=1,
                        )
                    )
                    fragile_tag = Tag(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        name="Fragile",
                        normalized_name="fragile",
                    )
                    workshop_tag = Tag(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        name="Workshop",
                        normalized_name="workshop",
                    )
                    session.add_all([fragile_tag, workshop_tag])
                    await session.flush()
                    # Replace the projected rows with controlled filter attributes.
                    documents = list(
                        (
                            await session.scalars(
                                select(CatalogueDocument).where(
                                    CatalogueDocument.workspace_id == workspace_id,
                                    CatalogueDocument.node_id.in_(item_ids),
                                )
                            )
                        ).all()
                    )
                    assert len(documents) == len(item_ids)
                    for index, node_id in enumerate(item_ids):
                        document = next(row for row in documents if row.node_id == node_id)
                        document.attributes = {
                            "material": "metal" if index % 2 == 0 else "wood",
                            "colour": "red" if index % 3 == 0 else "blue",
                            "condition": "good" if index % 5 == 0 else "poor",
                            "object_type": "tool" if index % 4 == 0 else "other",
                            "quantity": index,
                            "brand": "Acme" if index % 2 == 0 else "Other",
                            "purchase_date": "2026-01-15" if index % 7 == 0 else "2025-01-01",
                        }
                        document.tags = ["Fragile"] if index % 3 == 0 else ["Workshop"]
                        if index % 4 == 0:
                            session.add(
                                NodeTaxonValue(
                                    id=uuid.uuid7(),
                                    workspace_id=workspace_id,
                                    node_id=node_id,
                                    taxon_id=category_id,
                                    source_kind="user",
                                    review_state="accepted",
                                    is_current=True,
                                )
                            )
                        if index % 5 == 0:
                            session.add(
                                NodeCollectionMembership(
                                    workspace_id=workspace_id,
                                    node_id=node_id,
                                    collection_id=collection_id,
                                )
                            )
                        session.add(
                            NodeTag(
                                workspace_id=workspace_id,
                                node_id=node_id,
                                tag_id=fragile_tag.id if index % 3 == 0 else workshop_tag.id,
                                source_kind="user",
                                review_state="accepted",
                            )
                        )
                    needs_review = await session.get(Node, item_ids[0])
                    assert needs_review is not None
                    needs_review.record_state = "needs_review"
                    await session.flush()
                    await assign_code(
                        session,
                        workspace_id=workspace_id,
                        node_id=item_ids[0],
                        actor_account_id=account_id,
                        operation_id=uuid.uuid7(),
                        strategy="custom",
                        code="F-1",
                    )
                    await session.commit()

                filters: list[dict[str, str]] = [
                    {},
                    {"q": "lamp"},
                    {"location_id": str(house_id)},
                    {"category_id": str(category_id)},
                    {"collection_id": str(collection_id)},
                    {"kind": "item"},
                    {"state": "needs_review"},
                    {"material": "metal"},
                    {"colour": "red"},
                    {"condition": "good"},
                    {"tag": "fragile"},
                    {"property_filters": _property("quantity", "gte", 10)},
                    {"property_filters": _property("object_type", "eq", "tool")},
                    {"loose_only": "true"},
                    {"include_archived": "true"},
                    {"code": "F-1"},
                    {"uncategorised": "true"},
                    {"scope": "items"},
                    {"scope": "places"},
                    {"scope": "photos"},
                    {"scope": "notes"},
                ]
                for params in filters:
                    catalogue_ids, pages = await _catalogue_ids(client, params)
                    if not params:
                        assert pages > 1
                    response = await client.get("/api/v1/export/records.csv", params=params)
                    assert response.status_code == 200, (params, response.text)
                    header, records = _parse_csv(response)
                    assert "ID" in header
                    csv_ids = [record["ID"] for record in records]
                    assert csv_ids == catalogue_ids, params
                    assert str(deleted_id) not in csv_ids
                    if params.get("include_archived") != "true":
                        assert str(archived_id) not in csv_ids
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_records_csv_access_errors_and_header_only_result(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = _app(tmp_path, secret="records-csv-access-secret")
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, _account_id, slug = await _bootstrap(client)
                await _add_member(client, headers)
                item = await _create_node(client, headers, name="Access item")

                async with httpx.AsyncClient(transport=transport, base_url="http://test") as member:
                    login = await member.post(
                        "/api/v1/auth/login",
                        json={
                            "email": MEMBER_EMAIL,
                            "password": MEMBER_PASSWORD,
                            "workspace_slug": slug,
                        },
                    )
                    assert login.status_code == 200, login.text
                    allowed = await member.get("/api/v1/export/records.csv")
                    assert allowed.status_code == 200, allowed.text
                    _, records = _parse_csv(allowed)
                    assert item["id"] in {record["ID"] for record in records}

                async with httpx.AsyncClient(
                    transport=transport, base_url="http://test"
                ) as anonymous:
                    unauthenticated = await anonymous.get("/api/v1/export/records.csv")
                    assert unauthenticated.status_code == 401

                integration = await client.post(
                    "/api/v1/integrations",
                    headers=headers,
                    json={"name": "CSV reader", "scopes": ["catalogue:read"]},
                )
                assert integration.status_code == 201, integration.text
                token = integration.json()["access_token"]
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as bearer:
                    refused = await bearer.get(
                        "/api/v1/export/records.csv",
                        headers={"Authorization": f"Bearer {token}"},
                    )
                    assert refused.status_code == 403, refused.text
                    assert refused.json()["detail"]["code"] == "integration_scope_required"

                unknown = await client.get(
                    "/api/v1/export/records.csv",
                    params={"properties": "not_a_property"},
                )
                assert unknown.status_code == 422, unknown.text
                too_many = await client.get(
                    "/api/v1/export/records.csv",
                    params=[("properties", "brand")] * 61,
                )
                assert too_many.status_code == 422, too_many.text

                header_only = await client.get(
                    "/api/v1/export/records.csv",
                    params={"code": "NO-SUCH-CODE"},
                )
                assert header_only.status_code == 200, header_only.text
                header, empty_records = _parse_csv(header_only)
                assert header == [
                    "ID",
                    "Code",
                    "Name",
                    "Kind",
                    "Description",
                    "Place",
                    "Category",
                    "Tags",
                    "Collections",
                    "Created",
                    "Updated",
                    "Archived",
                    "Unreviewed",
                ]
                assert empty_records == []

                searched = await client.get(
                    "/api/v1/export/records.csv",
                    params={"q": "Access"},
                )
                assert searched.status_code == 200, searched.text
                _, searched_records = _parse_csv(searched)
                assert [record["ID"] for record in searched_records] == [item["id"]]

                async with app.state.session_factory() as session:
                    audit_events = list(
                        (
                            await session.scalars(
                                select(AuditEvent)
                                .where(
                                    AuditEvent.workspace_id == workspace_id,
                                    AuditEvent.action == "records.exported",
                                )
                                .order_by(AuditEvent.occurred_at, AuditEvent.id)
                            )
                        ).all()
                    )
                assert len(audit_events) == 3
                assert audit_events[0].detail == {
                    "format": "csv",
                    "records": 1,
                    "filtered": False,
                }
                assert audit_events[1].detail == {
                    "format": "csv",
                    "records": 0,
                    "filtered": True,
                }
                assert audit_events[2].detail == {
                    "format": "csv",
                    "records": 1,
                    "filtered": True,
                }
                assert "Access" not in json.dumps(audit_events[2].detail)
    finally:
        await _truncate()

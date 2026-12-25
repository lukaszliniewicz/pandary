from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AttributeDefinition,
    CatalogueDocument,
    Embedding,
    EmbeddingModelRevision,
    NodeAttributeValue,
    Workspace,
    WorkspaceMember,
)
from pandary.domain.bootstrap import seed_workspace_defaults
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
) -> dict[str, object]:
    response = await client.post(
        "/api/v1/nodes",
        headers={"X-CSRF-Token": csrf},
        json={
            "id": str(uuid.uuid7()),
            "operation_id": str(uuid.uuid7()),
            "kind_key": "item",
            "provisional_name": name,
        },
    )
    assert response.status_code == 201, response.text
    return cast(dict[str, object], response.json())


def _property(unit: str | None = None) -> str:
    item: dict[str, object] = {
        "key": "storage_capacity",
        "operator": "eq",
        "value": 1,
    }
    if unit is not None:
        item["unit"] = unit
    return json.dumps([item])


@pytest.mark.asyncio
async def test_property_units_are_mutated_and_filtered_without_cross_unit_matches(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("property-units-integration-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "property-units@example.test",
                        "password": "a long property units password",
                        "workspace_name": "Property units",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                body = cast(dict[str, Any], bootstrap.json())
                headers = {"X-CSRF-Token": str(body["csrf_token"])}
                workspace_id = uuid.UUID(str(body["workspace"]["id"]))
                owner_id = uuid.UUID(str(body["account"]["id"]))

                definitions = await client.get(
                    "/api/v1/metadata/attribute-definitions",
                    params={"kind_key": "item"},
                )
                assert definitions.status_code == 200, definitions.text
                first_definition = next(
                    row
                    for row in cast(list[dict[str, Any]], definitions.json())
                    if row["key"] == "storage_capacity"
                )
                assert first_definition["value_schema"] == {
                    "minimum": 0,
                    "units": ["GB", "TB"],
                    "default_unit": "GB",
                }
                defaulted_node = await _create_node(client, headers["X-CSRF-Token"], name="GB")
                terabyte_node = await _create_node(client, headers["X-CSRF-Token"], name="TB")
                invalid_unit_node = await _create_node(
                    client,
                    headers["X-CSRF-Token"],
                    name="Invalid unit",
                )

                operation_id = str(uuid.uuid7())
                defaulted = await client.put(
                    f"/api/v1/nodes/{defaulted_node['id']}/attributes/storage_capacity",
                    headers=headers,
                    json={
                        "expected_version": 1,
                        "expected_definition_id": first_definition["id"],
                        "expected_definition_revision": first_definition["revision"],
                        "value": 1,
                        "operation_id": operation_id,
                    },
                )
                assert defaulted.status_code == 200, defaulted.text

                # The digest describes the original request. An omitted unit and
                # an explicit default unit therefore remain distinct requests.
                changed_replay = await client.put(
                    f"/api/v1/nodes/{defaulted_node['id']}/attributes/storage_capacity",
                    headers=headers,
                    json={
                        "expected_version": 1,
                        "expected_definition_id": first_definition["id"],
                        "expected_definition_revision": first_definition["revision"],
                        "value": 1,
                        "unit": "GB",
                        "operation_id": operation_id,
                    },
                )
                assert changed_replay.status_code == 409, changed_replay.text

                terabyte = await client.put(
                    f"/api/v1/nodes/{terabyte_node['id']}/attributes/storage_capacity",
                    headers=headers,
                    json={
                        "expected_version": 1,
                        "expected_definition_id": first_definition["id"],
                        "expected_definition_revision": first_definition["revision"],
                        "value": 1,
                        "unit": "TB",
                    },
                )
                assert terabyte.status_code == 200, terabyte.text

                invalid_mutation = await client.put(
                    f"/api/v1/nodes/{invalid_unit_node['id']}/attributes/storage_capacity",
                    headers=headers,
                    json={
                        "expected_version": 1,
                        "expected_definition_id": first_definition["id"],
                        "expected_definition_revision": first_definition["revision"],
                        "value": 1,
                        "unit": "MiB",
                    },
                )
                assert invalid_mutation.status_code == 422, invalid_mutation.text

                async with app.state.session_factory() as session:
                    stored = list(
                        await session.scalars(
                            select(NodeAttributeValue).where(
                                NodeAttributeValue.workspace_id == workspace_id,
                                NodeAttributeValue.node_id.in_(
                                    [
                                        uuid.UUID(str(defaulted_node["id"])),
                                        uuid.UUID(str(terabyte_node["id"])),
                                    ]
                                ),
                                NodeAttributeValue.is_current.is_(True),
                            )
                        )
                    )
                    units_by_node = {str(value.node_id): value.unit for value in stored}
                    assert units_by_node[str(defaulted_node["id"])] == "GB"
                    assert units_by_node[str(terabyte_node["id"])] == "TB"

                successor = await client.post(
                    f"/api/v1/metadata/attribute-definitions/{first_definition['id']}/revisions",
                    headers=headers,
                    json={"expected_revision": 1, "display_name": "Storage capacity"},
                )
                assert successor.status_code == 201, successor.text
                assert successor.json()["revision"] == 2

                async with app.state.session_factory() as session:
                    foreign_workspace_id = uuid.uuid7()
                    session.add(
                        Workspace(
                            id=foreign_workspace_id,
                            owner_account_id=owner_id,
                            name="Other property units workspace",
                            slug=f"other-property-units-{foreign_workspace_id.hex[:12]}",
                        )
                    )
                    await session.flush()
                    session.add(
                        WorkspaceMember(
                            id=uuid.uuid7(),
                            workspace_id=foreign_workspace_id,
                            account_id=owner_id,
                            role="owner",
                        )
                    )
                    await seed_workspace_defaults(session, foreign_workspace_id)
                    foreign_definition = await session.scalar(
                        select(AttributeDefinition).where(
                            AttributeDefinition.workspace_id == foreign_workspace_id,
                            AttributeDefinition.stable_key == "storage_capacity",
                            AttributeDefinition.retired_at.is_(None),
                        )
                    )
                    assert foreign_definition is not None
                    foreign_definition.value_schema = {
                        "minimum": 0,
                        "units": ["MiB"],
                        "default_unit": "MiB",
                    }
                    await session.commit()

                async def catalogue_results(
                    unit: str | None = None,
                ) -> list[dict[str, Any]]:
                    response = await client.get(
                        "/api/v1/catalogue",
                        params={"property_filters": _property(unit)},
                    )
                    assert response.status_code == 200, response.text
                    return cast(list[dict[str, Any]], response.json()["results"])

                defaulted_id = str(defaulted_node["id"])
                terabyte_id = str(terabyte_node["id"])
                default_results = await catalogue_results()
                gigabyte_results = await catalogue_results("GB")
                terabyte_results = await catalogue_results("TB")
                assert {result["id"] for result in default_results} == {defaulted_id}
                assert {result["id"] for result in gigabyte_results} == {defaulted_id}
                assert {result["id"] for result in terabyte_results} == {terabyte_id}
                for result in default_results + gigabyte_results:
                    assert result["attributes"]["storage_capacity"] == 1
                    assert result["attribute_units"]["storage_capacity"] == "GB"
                for result in terabyte_results:
                    assert result["attributes"]["storage_capacity"] == 1
                    assert result["attribute_units"]["storage_capacity"] == "TB"

                foreign_unit_filter = await client.get(
                    "/api/v1/catalogue",
                    params={"property_filters": _property("MiB")},
                )
                assert foreign_unit_filter.status_code == 422, foreign_unit_filter.text

                invalid_filter = await client.get(
                    "/api/v1/catalogue",
                    params={"property_filters": _property("unknown")},
                )
                assert invalid_filter.status_code == 422, invalid_filter.text

                async with app.state.session_factory() as session:
                    document = await session.scalar(
                        select(CatalogueDocument).where(
                            CatalogueDocument.workspace_id == workspace_id,
                            CatalogueDocument.node_id == uuid.UUID(defaulted_id),
                        )
                    )
                    assert document is not None
                    assert document.attributes["storage_capacity"] == 1

                    revision = EmbeddingModelRevision(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="property-units-semantic-test",
                        revision=1,
                        model_identifier="property-units-test",
                        modality="text",
                        dimensions=3,
                        normalized=True,
                        distance_metric="l2",
                        active_generation=1,
                    )
                    session.add(revision)
                    await session.flush()
                    session.add_all(
                        [
                            Embedding(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                model_revision_id=revision.id,
                                node_id=uuid.UUID(defaulted_id),
                                source_checksum="1" * 64,
                                vector=[1.0, 0.0, 0.0],
                                index_generation=1,
                                is_active=True,
                            ),
                            Embedding(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                model_revision_id=revision.id,
                                node_id=uuid.UUID(terabyte_id),
                                source_checksum="2" * 64,
                                vector=[0.0, 1.0, 0.0],
                                index_generation=1,
                                is_active=True,
                            ),
                        ]
                    )
                    await session.flush()
                    filters = await resolve_property_filters(
                        session,
                        workspace_id=workspace_id,
                        items=parse_property_filters(_property("TB")),
                    )
                    ranks = await semantic_node_ranks(
                        session,
                        revision=revision,
                        vector=[0.0, 0.0, 0.0],
                        limit=10,
                        filters=CatalogueCandidateFilters(property_filters=filters),
                    )
                    assert [rank.node_id for rank in ranks] == [uuid.UUID(terabyte_id)]
    finally:
        await _truncate()

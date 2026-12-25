import os
import uuid
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AttributeDefinition,
    MediaAsset,
    Node,
    NodeAttributeValue,
    NodeDecompositionProposal,
    NodeLineageEvent,
    NodeLineageMember,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    ReviewDecision,
)
from pandary.main import create_app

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


async def _attribute_pin(client: httpx.AsyncClient, key: str) -> dict[str, object]:
    response = await client.get(
        "/api/v1/metadata/attribute-definitions",
        params={"kind_key": "item"},
    )
    assert response.status_code == 200, response.text
    definition = next(row for row in response.json() if row["key"] == key)
    return {
        "expected_definition_id": definition["id"],
        "expected_definition_revision": definition["revision"],
    }


@pytest.mark.asyncio
async def test_model_split_and_quantity_split_share_immutable_evidence(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("multi-item-lineage-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "lineage@example.test",
                        "password": "a long lineage password",
                        "workspace_name": "Workshop",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}

                mixed_node_id = uuid.uuid7()
                mixed_observation_id = uuid.uuid7()
                quantity_node_id = uuid.uuid7()
                quantity_observation_id = uuid.uuid7()
                ingestion = await client.post(
                    "/api/v1/ingestion-batches",
                    headers=headers,
                    json={
                        "client_operation_id": str(uuid.uuid7()),
                        "mode": "manual",
                        "entries": [
                            {
                                "id": str(uuid.uuid7()),
                                "client_entry_id": str(uuid.uuid7()),
                                "node_id": str(mixed_node_id),
                                "observation_id": str(mixed_observation_id),
                                "kind": "note",
                                "provisional_name": "Mixed garage capture",
                                "note": "Three amber glasses and one adjustable wrench",
                            },
                            {
                                "id": str(uuid.uuid7()),
                                "client_entry_id": str(uuid.uuid7()),
                                "node_id": str(quantity_node_id),
                                "observation_id": str(quantity_observation_id),
                                "kind": "note",
                                "provisional_name": "Three matching storage jars",
                                "note": "These are interchangeable",
                                "quantity": 3,
                            },
                        ],
                    },
                )
                assert ingestion.status_code == 201, ingestion.text

                quantity_detail = await client.put(
                    f"/api/v1/nodes/{quantity_node_id}/attributes/colour",
                    headers=headers,
                    json={
                        "expected_version": 1,
                        "value": "green",
                        **await _attribute_pin(client, "colour"),
                    },
                )
                assert quantity_detail.status_code == 200, quantity_detail.text
                assert quantity_detail.json()["version"] == 2

                proposal_id = uuid.uuid7()
                notebook_photo_id = uuid.uuid7()
                wrench_photo_id = uuid.uuid7()
                async with app.state.session_factory() as session:
                    source = await session.get(Node, mixed_node_id)
                    assert source is not None
                    source.record_state = "needs_review"
                    # An accepted source fact on the same key as the glasses proposal.
                    colour = await session.scalar(
                        select(AttributeDefinition).where(
                            AttributeDefinition.workspace_id == workspace_id,
                            AttributeDefinition.stable_key == "colour",
                            AttributeDefinition.retired_at.is_(None),
                        )
                    )
                    assert colour is not None
                    session.add(
                        NodeAttributeValue(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            node_id=mixed_node_id,
                            attribute_definition_id=colour.id,
                            value="brown",
                            normalized_text="brown",
                            source_kind="user",
                            review_state="accepted",
                            is_current=True,
                        )
                    )
                    session.add_all(
                        [
                            MediaAsset(
                                id=notebook_photo_id,
                                workspace_id=workspace_id,
                                sha256="a" * 64,
                                storage_key=f"lineage/{notebook_photo_id}.jpg",
                                mime_type="image/jpeg",
                                byte_size=5,
                                status="available",
                                derivation={},
                            ),
                            MediaAsset(
                                id=wrench_photo_id,
                                workspace_id=workspace_id,
                                sha256="b" * 64,
                                storage_key=f"lineage/{wrench_photo_id}.jpg",
                                mime_type="image/jpeg",
                                byte_size=6,
                                status="available",
                                derivation={},
                            ),
                            ObservationMedia(
                                workspace_id=workspace_id,
                                observation_id=mixed_observation_id,
                                media_asset_id=notebook_photo_id,
                                role="original",
                                position=0,
                            ),
                            ObservationMedia(
                                workspace_id=workspace_id,
                                observation_id=mixed_observation_id,
                                media_asset_id=wrench_photo_id,
                                role="original",
                                position=1,
                            ),
                        ]
                    )
                    session.add(
                        NodeDecompositionProposal(
                            id=proposal_id,
                            workspace_id=workspace_id,
                            node_id=mixed_node_id,
                            evidence_observation_id=mixed_observation_id,
                            items=[
                                {
                                    "title": {
                                        "value": "Vintage drinking glasses",
                                        "confidence": 0.92,
                                    },
                                    "attributes": [
                                        {"key": "colour", "value": "amber"},
                                        {"key": "quantity", "value": 3},
                                    ],
                                    "tags": ["glassware"],
                                    "media_indices": [1],
                                    "media_asset_ids": [str(notebook_photo_id)],
                                },
                                {
                                    "title": "Adjustable wrench",
                                    "attributes": [
                                        {"key": "material", "value": "steel"},
                                        {"key": "quantity", "value": 1},
                                    ],
                                    "tags": ["tools"],
                                    "media_indices": [2],
                                    "media_asset_ids": [str(wrench_photo_id)],
                                },
                            ],
                            confidence=Decimal("0.9000"),
                            source_kind="model",
                            review_state="proposed",
                            validation_report={"issues": []},
                            is_current=True,
                        )
                    )
                    await session.commit()

                inbox = await client.get("/api/v1/review?limit=500")
                assert inbox.status_code == 200, inbox.text
                decomposition = next(
                    value
                    for value in inbox.json()["proposals"]
                    if value["subject_type"] == "decomposition"
                )
                assert decomposition["id"] == str(proposal_id)
                assert decomposition["value_type"] == "item_list"
                assert len(decomposition["value"]) == 2
                assert [item["id"] for item in decomposition["evidence_media"]] == [
                    str(notebook_photo_id),
                    str(wrench_photo_id),
                ]
                unsupported_bulk_accept = await client.post(
                    "/api/v1/review/decisions",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "actions": [
                            {
                                "proposal_id": str(proposal_id),
                                "subject_type": "decomposition",
                                "decision": "accept",
                            }
                        ],
                    },
                )
                assert unsupported_bulk_accept.status_code == 422

                invalid_cover_first = uuid.uuid7()
                invalid_cover_second = uuid.uuid7()
                invalid_cover = await client.post(
                    f"/api/v1/nodes/{mixed_node_id}/split",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": 1,
                        "proposal_id": str(proposal_id),
                        "parts": [
                            {
                                "id": str(invalid_cover_first),
                                "proposal_position": 0,
                                "representative_media_id": str(uuid.uuid7()),
                            },
                            {
                                "id": str(invalid_cover_second),
                                "proposal_position": 1,
                            },
                        ],
                    },
                )
                assert invalid_cover.status_code == 422
                assert (await client.get(f"/api/v1/nodes/{invalid_cover_first}")).status_code == 404
                assert (
                    await client.get(f"/api/v1/nodes/{invalid_cover_second}")
                ).status_code == 404

                glasses_id = uuid.uuid7()
                wrench_id = uuid.uuid7()
                split_key = str(uuid.uuid7())
                split_payload = {
                    "expected_version": 1,
                    "proposal_id": str(proposal_id),
                    "parts": [
                        {
                            "id": str(glasses_id),
                            "proposal_position": 0,
                            "provisional_name": "Three amber vintage glasses",
                            "quantity": 3,
                            "representative_media_id": str(notebook_photo_id),
                        },
                        {
                            "id": str(wrench_id),
                            "proposal_position": 1,
                            "quantity": 1,
                            "representative_media_id": str(wrench_photo_id),
                        },
                    ],
                    "note": "Confirmed two distinct record groups",
                    # Source facts fill what each part's proposal leaves open.
                    "inherit_source_facts": True,
                }
                split = await client.post(
                    f"/api/v1/nodes/{mixed_node_id}/split",
                    headers={**headers, "Idempotency-Key": split_key},
                    json=split_payload,
                )
                assert split.status_code == 200, split.text
                assert split.json()["source_node_ids"] == [str(mixed_node_id)]
                assert split.json()["result_node_ids"] == [str(glasses_id), str(wrench_id)]
                split_replay = await client.post(
                    f"/api/v1/nodes/{mixed_node_id}/split",
                    headers={**headers, "Idempotency-Key": split_key},
                    json=split_payload,
                )
                assert split_replay.status_code == 200, split_replay.text
                assert split_replay.json() == split.json()

                archived_source = await client.get(f"/api/v1/nodes/{mixed_node_id}")
                assert archived_source.status_code == 200
                assert archived_source.json()["record_state"] == "archived"
                assert archived_source.json()["archived_at"] is not None
                assert len(archived_source.json()["lineage_events"]) == 1
                lineage_event = archived_source.json()["lineage_events"][0]
                assert lineage_event["detail"]["result_media_asset_ids"] == {
                    str(glasses_id): [str(notebook_photo_id)],
                    str(wrench_id): [str(wrench_photo_id)],
                }
                members = lineage_event["members"]
                assert {member["node_id"] for member in members} == {
                    str(mixed_node_id),
                    str(glasses_id),
                    str(wrench_id),
                }

                glasses = (await client.get(f"/api/v1/nodes/{glasses_id}")).json()
                wrench = (await client.get(f"/api/v1/nodes/{wrench_id}")).json()
                assert [value["id"] for value in glasses["observations"]] == [
                    str(mixed_observation_id)
                ]
                assert [value["id"] for value in wrench["observations"]] == [
                    str(mixed_observation_id)
                ]
                assert glasses["provisional_name"] == "Three amber vintage glasses"
                assert glasses["representative_media_id"] == str(notebook_photo_id)
                assert wrench["representative_media_id"] == str(wrench_photo_id)
                assert any(
                    value["key"] == "quantity"
                    and value["value"] == 3
                    and value["review_state"] == "accepted"
                    for value in glasses["attributes"]
                )
                assert any(
                    value["key"] == "colour" and value["review_state"] == "proposed"
                    for value in glasses["attributes"]
                )
                assert wrench["provisional_name"] == "Adjustable wrench"
                glasses_colour = next(
                    value for value in glasses["attributes"] if value["key"] == "colour"
                )
                assert (glasses_colour["value"], glasses_colour["source_kind"]) == (
                    "amber",
                    "model",
                )
                wrench_colour = next(
                    value for value in wrench["attributes"] if value["key"] == "colour"
                )
                assert (wrench_colour["value"], wrench_colour["source_kind"]) == (
                    "brown",
                    "lineage",
                )
                assert wrench["record_state"] == "needs_review"

                invalid_first = uuid.uuid7()
                invalid_second = uuid.uuid7()
                invalid_quantity_split = await client.post(
                    f"/api/v1/nodes/{quantity_node_id}/split",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": 2,
                        "inherit_source_facts": True,
                        "parts": [
                            {
                                "id": str(invalid_first),
                                "provisional_name": "Jar one",
                                "quantity": 1,
                            },
                            {
                                "id": str(invalid_second),
                                "provisional_name": "Jar two",
                                "quantity": 1,
                            },
                        ],
                    },
                )
                assert invalid_quantity_split.status_code == 422
                assert (await client.get(f"/api/v1/nodes/{invalid_first}")).status_code == 404
                assert (await client.get(f"/api/v1/nodes/{quantity_node_id}")).json()[
                    "record_state"
                ] != "archived"

                jar_one_id = uuid.uuid7()
                jar_pair_id = uuid.uuid7()
                quantity_split = await client.post(
                    f"/api/v1/nodes/{quantity_node_id}/split",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": 2,
                        "inherit_source_facts": True,
                        "parts": [
                            {
                                "id": str(jar_one_id),
                                "provisional_name": "One green storage jar",
                                "quantity": 1,
                            },
                            {
                                "id": str(jar_pair_id),
                                "provisional_name": "Two green storage jars",
                                "quantity": 2,
                            },
                        ],
                    },
                )
                assert quantity_split.status_code == 200, quantity_split.text
                for result_id, quantity in ((jar_one_id, 1), (jar_pair_id, 2)):
                    detail = (await client.get(f"/api/v1/nodes/{result_id}")).json()
                    attributes = {value["key"]: value for value in detail["attributes"]}
                    assert attributes["quantity"]["value"] == quantity
                    assert attributes["quantity"]["source_kind"] == "user"
                    assert attributes["colour"]["value"] == "green"
                    assert attributes["colour"]["source_kind"] == "lineage"
                    assert detail["observations"][0]["id"] == str(quantity_observation_id)

                remaining = (await client.get("/api/v1/review?limit=500")).json()["proposals"]
                assert str(proposal_id) not in {value["id"] for value in remaining}
                assert str(mixed_node_id) not in {value["node_id"] for value in remaining}
                assert {str(glasses_id), str(wrench_id)} <= {
                    value["node_id"] for value in remaining
                }
                evidence_search = await client.get(
                    "/api/v1/catalogue",
                    params={"q": "amber glasses adjustable wrench"},
                )
                assert evidence_search.status_code == 200, evidence_search.text
                searchable_ids = {value["id"] for value in evidence_search.json()["results"]}
                assert {str(glasses_id), str(wrench_id)} <= searchable_ids
                assert str(mixed_node_id) not in searchable_ids

                async with app.state.session_factory() as session:
                    assert int(await session.scalar(select(func.count(Observation.id))) or 0) == 2
                    original = await session.get(Observation, mixed_observation_id)
                    assert original is not None
                    assert original.node_id == mixed_node_id
                    assert (
                        int(
                            await session.scalar(
                                select(func.count(ObservationNodeLink.node_id)).where(
                                    ObservationNodeLink.observation_id == mixed_observation_id
                                )
                            )
                            or 0
                        )
                        == 3
                    )

                    assert (
                        int(await session.scalar(select(func.count(NodeLineageEvent.id))) or 0) == 2
                    )
                    assert (
                        int(
                            await session.scalar(select(func.count(NodeLineageMember.node_id))) or 0
                        )
                        == 6
                    )
                    decision = await session.scalar(
                        select(ReviewDecision).where(ReviewDecision.subject_id == proposal_id)
                    )
                    assert decision is not None
                    assert decision.decision == "edit"
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_merge_unions_evidence_quantity_and_nonconflicting_metadata(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("multi-item-merge-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "merge@example.test",
                        "password": "a long merge password",
                        "workspace_name": "Merge workshop",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}

                target_id = uuid.uuid7()
                first_source_id = uuid.uuid7()
                second_source_id = uuid.uuid7()
                observation_ids = [uuid.uuid7() for _ in range(3)]
                ingestion = await client.post(
                    "/api/v1/ingestion-batches",
                    headers=headers,
                    json={
                        "client_operation_id": str(uuid.uuid7()),
                        "mode": "manual",
                        "entries": [
                            {
                                "id": str(uuid.uuid7()),
                                "client_entry_id": str(uuid.uuid7()),
                                "node_id": str(target_id),
                                "observation_id": str(observation_ids[0]),
                                "kind": "note",
                                "provisional_name": "Preferred red wrench record",
                                "note": "Keep this record as the merge target",
                                "quantity": 2,
                            },
                            {
                                "id": str(uuid.uuid7()),
                                "client_entry_id": str(uuid.uuid7()),
                                "node_id": str(first_source_id),
                                "observation_id": str(observation_ids[1]),
                                "kind": "note",
                                "provisional_name": "Duplicate blue wrench record",
                                "note": "Duplicate with useful material metadata",
                                "quantity": 3,
                            },
                            {
                                "id": str(uuid.uuid7()),
                                "client_entry_id": str(uuid.uuid7()),
                                "node_id": str(second_source_id),
                                "observation_id": str(observation_ids[2]),
                                "kind": "note",
                                "provisional_name": "Another wrench record",
                                "note": "No explicit quantity means one unit",
                            },
                        ],
                    },
                )
                assert ingestion.status_code == 201, ingestion.text

                target_colour = await client.put(
                    f"/api/v1/nodes/{target_id}/attributes/colour",
                    headers=headers,
                    json={
                        "expected_version": 1,
                        "value": "red",
                        **await _attribute_pin(client, "colour"),
                    },
                )
                assert target_colour.status_code == 200, target_colour.text
                source_colour = await client.put(
                    f"/api/v1/nodes/{first_source_id}/attributes/colour",
                    headers=headers,
                    json={
                        "expected_version": 1,
                        "value": "blue",
                        **await _attribute_pin(client, "colour"),
                    },
                )
                assert source_colour.status_code == 200, source_colour.text
                first_material = await client.put(
                    f"/api/v1/nodes/{first_source_id}/attributes/material",
                    headers=headers,
                    json={
                        "expected_version": 2,
                        "value": "steel",
                        **await _attribute_pin(client, "material"),
                    },
                )
                assert first_material.status_code == 200, first_material.text
                second_material = await client.put(
                    f"/api/v1/nodes/{second_source_id}/attributes/material",
                    headers=headers,
                    json={
                        "expected_version": 1,
                        "value": "steel",
                        **await _attribute_pin(client, "material"),
                    },
                )
                assert second_material.status_code == 200, second_material.text

                stale_merge = await client.post(
                    f"/api/v1/nodes/{target_id}/merge",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": 2,
                        "sources": [
                            {"id": str(first_source_id), "expected_version": 2},
                            {"id": str(second_source_id), "expected_version": 2},
                        ],
                    },
                )
                assert stale_merge.status_code == 409
                assert stale_merge.json()["detail"]["code"] == "version_conflict"
                assert (await client.get(f"/api/v1/nodes/{first_source_id}")).json()[
                    "archived_at"
                ] is None

                merge_key = str(uuid.uuid7())
                merge_payload = {
                    "expected_version": 2,
                    "sources": [
                        {"id": str(first_source_id), "expected_version": 3},
                        {"id": str(second_source_id), "expected_version": 2},
                    ],
                    "combine_quantity": True,
                    "note": "Confirmed these are duplicate wrench records",
                }
                merged = await client.post(
                    f"/api/v1/nodes/{target_id}/merge",
                    headers={**headers, "Idempotency-Key": merge_key},
                    json=merge_payload,
                )
                assert merged.status_code == 200, merged.text
                assert merged.json()["event_type"] == "merge"
                assert merged.json()["target_node_id"] == str(target_id)
                assert merged.json()["result_node_ids"] == [str(target_id)]
                assert merged.json()["source_node_ids"] == [
                    str(first_source_id),
                    str(second_source_id),
                ]
                replay = await client.post(
                    f"/api/v1/nodes/{target_id}/merge",
                    headers={**headers, "Idempotency-Key": merge_key},
                    json=merge_payload,
                )
                assert replay.status_code == 200, replay.text
                assert replay.json() == merged.json()

                target = (await client.get(f"/api/v1/nodes/{target_id}")).json()
                attributes = {value["key"]: value for value in target["attributes"]}
                assert target["version"] == 3
                assert target["provisional_name"] == "Preferred red wrench record"
                assert attributes["quantity"]["value"] == 6
                assert attributes["quantity"]["source_kind"] == "user"
                assert attributes["colour"]["value"] == "red"
                assert attributes["material"]["value"] == "steel"
                assert attributes["material"]["source_kind"] == "lineage"
                assert {value["id"] for value in target["observations"]} == {
                    str(value) for value in observation_ids
                }
                assert len(target["lineage_events"]) == 1
                lineage = target["lineage_events"][0]
                assert lineage["event_type"] == "merge"
                assert [member["role"] for member in lineage["members"]].count("source") == 2
                assert {member["role"] for member in lineage["members"]} == {
                    "source",
                    "target",
                    "result",
                }

                for source_id in (first_source_id, second_source_id):
                    source = (await client.get(f"/api/v1/nodes/{source_id}")).json()
                    assert source["record_state"] == "archived"
                    assert source["archived_at"] is not None

                evidence_search = await client.get(
                    "/api/v1/catalogue",
                    params={"q": "useful material metadata"},
                )
                assert evidence_search.status_code == 200, evidence_search.text
                searchable_ids = {value["id"] for value in evidence_search.json()["results"]}
                assert str(target_id) in searchable_ids
                assert str(first_source_id) not in searchable_ids

                async with app.state.session_factory() as session:
                    event = await session.get(
                        NodeLineageEvent, uuid.UUID(merged.json()["event_id"])
                    )
                    assert event is not None
                    assert event.detail["merged_quantity"] == 6
                    assert event.detail["evidence_links_added"] == 2
                    assert event.detail["carried"]["attributes"] == 1
                    assert any(
                        conflict["value_type"] == "attribute"
                        and conflict["key"] == "colour"
                        and conflict["target"] == "red"
                        for conflict in event.detail["conflicts"]
                    )
                    assert (
                        int(
                            await session.scalar(
                                select(func.count(ObservationNodeLink.node_id)).where(
                                    ObservationNodeLink.node_id == target_id
                                )
                            )
                            or 0
                        )
                        == 3
                    )

                uncounted_source_id = uuid.uuid7()
                uncounted_observation_id = uuid.uuid7()
                extra_ingestion = await client.post(
                    "/api/v1/ingestion-batches",
                    headers=headers,
                    json={
                        "client_operation_id": str(uuid.uuid7()),
                        "mode": "manual",
                        "entries": [
                            {
                                "id": str(uuid.uuid7()),
                                "client_entry_id": str(uuid.uuid7()),
                                "node_id": str(uncounted_source_id),
                                "observation_id": str(uncounted_observation_id),
                                "kind": "note",
                                "provisional_name": "Reference-only duplicate wrench",
                                "note": "Merge the evidence without altering the trusted count",
                                "quantity": 7,
                            }
                        ],
                    },
                )
                assert extra_ingestion.status_code == 201, extra_ingestion.text
                no_quantity_merge = await client.post(
                    f"/api/v1/nodes/{target_id}/merge",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": 3,
                        "sources": [{"id": str(uncounted_source_id), "expected_version": 1}],
                        "combine_quantity": False,
                    },
                )
                assert no_quantity_merge.status_code == 200, no_quantity_merge.text
                target_after_reference_merge = (
                    await client.get(f"/api/v1/nodes/{target_id}")
                ).json()
                final_attributes = {
                    value["key"]: value for value in target_after_reference_merge["attributes"]
                }
                assert target_after_reference_merge["version"] == 4
                assert final_attributes["quantity"]["value"] == 6
                assert str(uncounted_observation_id) in {
                    value["id"] for value in target_after_reference_merge["observations"]
                }
                assert len(target_after_reference_merge["lineage_events"]) == 2
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_merge_preserves_cover_selection_provenance(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("merge-cover-provenance-fixture"),
        )
    )
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            bootstrap = await client.post(
                "/api/v1/auth/bootstrap",
                json={
                    "email": "merge-cover@example.test",
                    "password": "a long merge cover fixture password",
                    "workspace_name": "Merge cover workshop",
                },
            )
            assert bootstrap.status_code == 201, bootstrap.text
            workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])
            headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}
            shared_id, target_cover_id = uuid.uuid7(), uuid.uuid7()
            async with app.state.session_factory() as session:
                for index, media_id in enumerate((shared_id, target_cover_id)):
                    session.add(
                        MediaAsset(
                            id=media_id,
                            workspace_id=workspace_id,
                            sha256=str(index) * 64,
                            storage_key=f"fixture/merge-cover-{index}.jpg",
                            mime_type="image/jpeg",
                            byte_size=100,
                            status="available",
                        )
                    )
                await session.commit()

            cases = [
                (None, "automatic", "automatic", "automatic"),
                (None, "automatic", "unknown", "unknown"),
                (None, "automatic", None, "unknown"),
                (None, "unknown", "manual", "manual"),
                ("automatic", "manual", "manual", "automatic"),
                ("unknown", "manual", "manual", "unknown"),
                ("manual", "automatic", "automatic", "manual"),
            ]
            for target_source, first_source, second_source, expected_source in cases:
                node_ids = [uuid.uuid7() for _ in range(3)]
                observation_ids = [uuid.uuid7() for _ in range(3)]
                ingestion = await client.post(
                    "/api/v1/ingestion-batches",
                    headers=headers,
                    json={
                        "client_operation_id": str(uuid.uuid7()),
                        "mode": "manual",
                        "entries": [
                            {
                                "id": str(uuid.uuid7()),
                                "client_entry_id": str(uuid.uuid7()),
                                "node_id": str(node_id),
                                "observation_id": str(observation_id),
                                "kind": "note",
                                "provisional_name": "Merge provenance fixture",
                            }
                            for node_id, observation_id in zip(
                                node_ids, observation_ids, strict=True
                            )
                        ],
                    },
                )
                assert ingestion.status_code == 201, ingestion.text
                expected_id = target_cover_id if target_source is not None else shared_id
                async with app.state.session_factory() as session:
                    for index, (node_id, source) in enumerate(
                        zip(node_ids, (target_source, first_source, second_source), strict=True)
                    ):
                        node = await session.get(Node, node_id)
                        assert node is not None
                        if index > 0 or target_source is not None:
                            node.representative_media_id = (
                                target_cover_id if index == 0 else shared_id
                            )
                            node.representative_media_source = source
                            session.add(
                                ObservationMedia(
                                    workspace_id=workspace_id,
                                    observation_id=observation_ids[index],
                                    media_asset_id=node.representative_media_id,
                                    role="original",
                                    position=0,
                                )
                            )
                    await session.commit()
                merged = await client.post(
                    f"/api/v1/nodes/{node_ids[0]}/merge",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": 1,
                        "sources": [
                            {"id": str(node_id), "expected_version": 1} for node_id in node_ids[1:]
                        ],
                        "combine_quantity": False,
                    },
                )
                assert merged.status_code == 200, merged.text
                detail = await client.get(f"/api/v1/nodes/{node_ids[0]}")
                assert detail.status_code == 200, detail.text
                assert detail.json()["representative_media_id"] == str(expected_id)
                assert detail.json()["representative_media_source"] == expected_source
                async with app.state.session_factory() as session:
                    node = await session.get(Node, node_ids[0])
                    assert node is not None
                    assert node.representative_media_id == expected_id
                    assert node.representative_media_source == expected_source
                    members = list(
                        (
                            await session.scalars(
                                select(NodeLineageMember).where(
                                    NodeLineageMember.event_id
                                    == uuid.UUID(merged.json()["event_id"])
                                )
                            )
                        ).all()
                    )
                    result = next(member for member in members if member.role == "result")
                    assert result.snapshot["representative_media_source"] == expected_source
                    for member in members:
                        if member.role == "source":
                            index = node_ids.index(member.node_id)
                            expected_snapshot_source = (first_source, second_source)[index - 1]
                            assert member.snapshot["representative_media_source"] == (
                                expected_snapshot_source or "unknown"
                            )
    finally:
        await _truncate()

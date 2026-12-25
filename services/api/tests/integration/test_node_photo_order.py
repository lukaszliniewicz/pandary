"""Photo order is durable per node and leaves evidence provenance untouched."""

import hashlib
import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AuditEvent,
    ChangeEvent,
    MediaAsset,
    Node,
    NodeDecompositionProposal,
    NodeKind,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    OutboxEvent,
    Workspace,
    WorkspaceMember,
)
from pandary.domain.bootstrap import seed_workspace_defaults
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None,
        reason="PANDARY_TEST_DATABASE_URL is not configured",
    ),
]


async def _app(tmp_path: Path) -> FastAPI:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()
    return create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("photo-order-test-secret"),
        )
    )


async def _bootstrap(client: httpx.AsyncClient) -> tuple[dict[str, str], uuid.UUID, uuid.UUID]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": "photo-order@example.test",
            "password": "a long photo order password",
            "workspace_name": "Photo order workshop",
        },
    )
    assert response.status_code == 201, response.text
    body = cast(dict[str, Any], response.json())
    return (
        {"X-CSRF-Token": body["csrf_token"]},
        uuid.UUID(body["workspace"]["id"]),
        uuid.UUID(body["account"]["id"]),
    )


async def _node(client: httpx.AsyncClient, headers: dict[str, str], name: str) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/nodes",
        headers=headers,
        json={
            "id": str(uuid.uuid7()),
            "operation_id": str(uuid.uuid7()),
            "kind_key": "item",
            "provisional_name": name,
        },
    )
    assert response.status_code == 201, response.text
    return cast(dict[str, Any], response.json())


async def _seed_media(
    app: FastAPI,
    *,
    workspace_id: uuid.UUID,
    mime_type: str,
    status: str = "available",
    original_asset_id: uuid.UUID | None = None,
) -> uuid.UUID:
    media_id = uuid.uuid7()
    async with app.state.session_factory() as session:
        session.add(
            MediaAsset(
                id=media_id,
                workspace_id=workspace_id,
                sha256=hashlib.sha256(str(media_id).encode()).hexdigest(),
                storage_key=f"photo-order-test/{media_id}",
                mime_type=mime_type,
                byte_size=64,
                status=status,
                original_asset_id=original_asset_id,
            )
        )
        await session.commit()
    return media_id


async def _seed_observation(
    app: FastAPI,
    *,
    workspace_id: uuid.UUID,
    actor_account_id: uuid.UUID,
    node_id: uuid.UUID,
    media_id: uuid.UUID,
    kind: str,
    received_at: datetime,
    linked_node_ids: tuple[uuid.UUID, ...] | None = None,
    observation_id: uuid.UUID | None = None,
) -> uuid.UUID:
    resolved_observation_id = observation_id or uuid.uuid7()
    async with app.state.session_factory() as session:
        session.add(
            Observation(
                id=resolved_observation_id,
                workspace_id=workspace_id,
                node_id=node_id,
                kind=kind,
                actor_account_id=actor_account_id,
                client_operation_id=uuid.uuid7(),
                received_at=received_at,
            )
        )
        await session.flush()
        session.add(
            ObservationMedia(
                workspace_id=workspace_id,
                observation_id=resolved_observation_id,
                media_asset_id=media_id,
                role="original",
                position=0,
            )
        )
        for linked_node_id in linked_node_ids or (node_id,):
            session.add(
                ObservationNodeLink(
                    workspace_id=workspace_id,
                    observation_id=resolved_observation_id,
                    node_id=linked_node_id,
                    role="origin" if linked_node_id == node_id else "later",
                    source_kind="capture" if linked_node_id == node_id else "user",
                )
            )
        await session.commit()
    return resolved_observation_id


async def _seed_foreign_workspace_node(app: FastAPI, *, owner_id: uuid.UUID) -> uuid.UUID:
    workspace_id = uuid.uuid7()
    node_id = uuid.uuid7()
    async with app.state.session_factory() as session:
        session.add(
            Workspace(
                id=workspace_id,
                owner_account_id=owner_id,
                name="Other photo order workshop",
                slug=f"other-photo-order-{workspace_id.hex}",
            )
        )
        await session.flush()
        session.add(
            WorkspaceMember(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                account_id=owner_id,
                role="owner",
            )
        )
        await seed_workspace_defaults(session, workspace_id)
        kind = await session.scalar(
            select(NodeKind).where(
                NodeKind.workspace_id == workspace_id,
                NodeKind.stable_key == "item",
            )
        )
        assert kind is not None
        session.add(
            Node(
                id=node_id,
                workspace_id=workspace_id,
                kind_id=kind.id,
                created_by_account_id=owner_id,
                record_state="ready",
                version=1,
                properties={},
            )
        )
        await session.commit()
    return node_id


@pytest.mark.asyncio
async def test_photo_order_is_per_node_idempotent_and_evidence_preserving(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            headers, workspace_id, owner_id = await _bootstrap(client)
            node = await _node(client, headers, "Photo order owner")
            node_id = uuid.UUID(node["id"])
            shared_node = await _node(client, headers, "Shared observation node")
            shared_node_id = uuid.UUID(shared_node["id"])
            foreign_node = await _node(client, headers, "Foreign evidence node")
            foreign_node_id = uuid.UUID(foreign_node["id"])

            first_photo = await _seed_media(app, workspace_id=workspace_id, mime_type="image/jpeg")
            second_photo = await _seed_media(app, workspace_id=workspace_id, mime_type="image/jpeg")
            first_observation = uuid.UUID("00000000-0000-7000-8000-000000000001")
            second_observation = uuid.UUID("00000000-0000-7000-8000-000000000002")
            same_received_at = datetime.now(UTC) - timedelta(days=1)
            first_observation_id = await _seed_observation(
                app,
                workspace_id=workspace_id,
                actor_account_id=owner_id,
                node_id=node_id,
                media_id=first_photo,
                kind="photo",
                received_at=same_received_at,
                linked_node_ids=(node_id, shared_node_id),
                observation_id=first_observation,
            )
            second_observation_id = await _seed_observation(
                app,
                workspace_id=workspace_id,
                actor_account_id=owner_id,
                node_id=node_id,
                media_id=second_photo,
                kind="photo",
                received_at=same_received_at,
                linked_node_ids=(node_id, shared_node_id),
                observation_id=second_observation,
            )
            audio_id = await _seed_media(app, workspace_id=workspace_id, mime_type="audio/mpeg")
            await _seed_observation(
                app,
                workspace_id=workspace_id,
                actor_account_id=owner_id,
                node_id=node_id,
                media_id=audio_id,
                kind="audio",
                received_at=same_received_at + timedelta(minutes=1),
            )
            unavailable_id = await _seed_media(
                app,
                workspace_id=workspace_id,
                mime_type="image/jpeg",
                status="deleted",
            )
            await _seed_observation(
                app,
                workspace_id=workspace_id,
                actor_account_id=owner_id,
                node_id=node_id,
                media_id=unavailable_id,
                kind="photo",
                received_at=same_received_at + timedelta(minutes=2),
            )
            unlinked_derived_id = await _seed_media(
                app,
                workspace_id=workspace_id,
                mime_type="image/jpeg",
                original_asset_id=first_photo,
            )
            foreign_photo_id = await _seed_media(
                app, workspace_id=workspace_id, mime_type="image/jpeg"
            )
            await _seed_observation(
                app,
                workspace_id=workspace_id,
                actor_account_id=owner_id,
                node_id=foreign_node_id,
                media_id=foreign_photo_id,
                kind="photo",
                received_at=same_received_at + timedelta(minutes=3),
            )

            shared_default = [str(second_photo), str(first_photo)]
            initial = await client.get(f"/api/v1/nodes/{node_id}")
            assert initial.status_code == 200, initial.text
            assert initial.json()["photo_order"] == shared_default

            linked_derivative_id = await _seed_media(
                app,
                workspace_id=workspace_id,
                mime_type="image/jpeg",
                original_asset_id=first_photo,
            )
            attached_derivative = await client.post(
                f"/api/v1/nodes/{node_id}/evidence",
                headers=headers,
                json={
                    "expected_version": 1,
                    "media_asset_id": str(linked_derivative_id),
                    "client_operation_id": str(uuid.uuid7()),
                },
            )
            assert attached_derivative.status_code == 200, attached_derivative.text
            assert attached_derivative.json()["version"] == 2
            assert linked_derivative_id in {
                uuid.UUID(media["id"])
                for observation in attached_derivative.json()["observations"]
                for media in observation["media"]
            }
            expected_default = [
                str(linked_derivative_id),
                str(second_photo),
                str(first_photo),
            ]
            assert attached_derivative.json()["photo_order"] == expected_default

            cover = await client.put(
                f"/api/v1/nodes/{node_id}/representative-media",
                headers=headers,
                json={
                    "operation_id": str(uuid.uuid7()),
                    "expected_version": 2,
                    "media_asset_id": str(first_photo),
                },
            )
            assert cover.status_code == 200, cover.text
            assert cover.json()["version"] == 3
            assert cover.json()["representative_media_id"] == str(first_photo)

            proposal_id = uuid.uuid7()
            resolved_ids = [str(uuid.uuid7()), str(uuid.uuid7())]
            proposal_items = [
                {
                    "index": index,
                    "resolved_node_id": resolved_id,
                    "media_indices": [1],
                    "media_asset_ids": [str(first_photo)],
                }
                for index, resolved_id in enumerate(resolved_ids)
            ]
            async with app.state.session_factory() as session:
                session.add(
                    NodeDecompositionProposal(
                        id=proposal_id,
                        workspace_id=workspace_id,
                        node_id=node_id,
                        evidence_observation_id=first_observation_id,
                        items=proposal_items,
                        source_kind="model",
                        review_state="proposed",
                        validation_report={},
                    )
                )
                await session.commit()
                initial_positions = {
                    association.media_asset_id: association.position
                    for association in (
                        await session.scalars(
                            select(ObservationMedia).where(
                                ObservationMedia.observation_id.in_(
                                    [first_observation_id, second_observation_id]
                                )
                            )
                        )
                    ).all()
                }

            operation_id = uuid.uuid7()
            order_payload = {
                "operation_id": str(operation_id),
                "expected_version": 3,
                "photo_order": [
                    str(first_photo),
                    str(second_photo),
                    str(linked_derivative_id),
                ],
            }
            ordered = await client.put(
                f"/api/v1/nodes/{node_id}/photo-order",
                headers=headers,
                json=order_payload,
            )
            assert ordered.status_code == 200, ordered.text
            assert ordered.json()["version"] == 4
            assert ordered.json()["photo_order"] == order_payload["photo_order"]
            assert ordered.json()["representative_media_id"] == str(first_photo)
            reloaded = await client.get(f"/api/v1/nodes/{node_id}")
            assert reloaded.status_code == 200
            assert reloaded.json()["photo_order"] == order_payload["photo_order"]

            unchanged = await client.put(
                f"/api/v1/nodes/{node_id}/photo-order",
                headers=headers,
                json={**order_payload, "operation_id": str(uuid.uuid7()), "expected_version": 4},
            )
            assert unchanged.status_code == 200, unchanged.text
            assert unchanged.json()["version"] == 4

            replay = await client.put(
                f"/api/v1/nodes/{node_id}/photo-order",
                headers=headers,
                json=order_payload,
            )
            assert replay.status_code == 200
            assert replay.json() == ordered.json()

            stale = await client.put(
                f"/api/v1/nodes/{node_id}/photo-order",
                headers=headers,
                json={
                    "operation_id": str(uuid.uuid7()),
                    "expected_version": 3,
                    "photo_order": expected_default,
                },
            )
            assert stale.status_code == 409

            for invalid_order in (
                [str(first_photo)],
                [str(first_photo), str(second_photo), str(foreign_photo_id)],
                [str(first_photo), str(second_photo), str(audio_id)],
                [str(first_photo), str(second_photo), str(unlinked_derived_id)],
                [str(first_photo), str(second_photo), str(unavailable_id)],
            ):
                invalid = await client.put(
                    f"/api/v1/nodes/{node_id}/photo-order",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": 4,
                        "photo_order": invalid_order,
                    },
                )
                assert invalid.status_code == 422, invalid.text

            shared_before = await client.get(f"/api/v1/nodes/{shared_node_id}")
            assert shared_before.status_code == 200
            assert shared_before.json()["photo_order"] == shared_default
            shared_order = await client.put(
                f"/api/v1/nodes/{shared_node_id}/photo-order",
                headers=headers,
                json={
                    "operation_id": str(uuid.uuid7()),
                    "expected_version": 1,
                    "photo_order": shared_default,
                },
            )
            assert shared_order.status_code == 200, shared_order.text
            assert shared_order.json()["photo_order"] == shared_default
            still_independent = await client.get(f"/api/v1/nodes/{node_id}")
            assert still_independent.json()["photo_order"] == order_payload["photo_order"]

            hidden_node_id = await _seed_foreign_workspace_node(app, owner_id=owner_id)
            hidden = await client.put(
                f"/api/v1/nodes/{hidden_node_id}/photo-order",
                headers=headers,
                json={
                    "operation_id": str(uuid.uuid7()),
                    "expected_version": 1,
                    "photo_order": [],
                },
            )
            assert hidden.status_code == 404

            new_photo = await _seed_media(app, workspace_id=workspace_id, mime_type="image/jpeg")
            new_observation_id = await _seed_observation(
                app,
                workspace_id=workspace_id,
                actor_account_id=owner_id,
                node_id=node_id,
                media_id=new_photo,
                kind="photo",
                received_at=same_received_at + timedelta(minutes=4),
            )
            appended = await client.get(f"/api/v1/nodes/{node_id}")
            assert appended.status_code == 200
            assert appended.json()["photo_order"] == [
                str(first_photo),
                str(second_photo),
                str(linked_derivative_id),
                str(new_photo),
            ]

            stored_new_photo = await client.put(
                f"/api/v1/nodes/{node_id}/photo-order",
                headers=headers,
                json={
                    "operation_id": str(uuid.uuid7()),
                    "expected_version": 4,
                    "photo_order": [
                        str(first_photo),
                        str(second_photo),
                        str(linked_derivative_id),
                        str(new_photo),
                    ],
                },
            )
            assert stored_new_photo.status_code == 200, stored_new_photo.text
            removed = await client.post(
                f"/api/v1/nodes/{node_id}/evidence/{new_observation_id}/media/{new_photo}/remove",
                headers=headers,
                params={
                    "expected_version": 5,
                    "operation_id": str(uuid.uuid7()),
                },
            )
            assert removed.status_code == 200, removed.text
            assert removed.json()["photo_order"] == [
                str(first_photo),
                str(second_photo),
                str(linked_derivative_id),
            ]

            reset = await client.put(
                f"/api/v1/nodes/{node_id}/photo-order",
                headers=headers,
                json={
                    "operation_id": str(uuid.uuid7()),
                    "expected_version": 6,
                    "photo_order": [],
                },
            )
            assert reset.status_code == 200, reset.text
            assert reset.json()["version"] == 7
            assert reset.json()["photo_order"] == expected_default

            archived = await client.post(
                f"/api/v1/nodes/{node_id}/archive",
                headers=headers,
                params={"expected_version": 7},
            )
            assert archived.status_code == 200, archived.text
            archive_guard = await client.put(
                f"/api/v1/nodes/{node_id}/photo-order",
                headers=headers,
                json={
                    "operation_id": str(uuid.uuid7()),
                    "expected_version": 8,
                    "photo_order": [
                        str(first_photo),
                        str(second_photo),
                        str(linked_derivative_id),
                    ],
                },
            )
            assert archive_guard.status_code == 409

            async with app.state.session_factory() as session:
                assert (
                    await session.scalar(select(Node.photo_order_ids).where(Node.id == node_id))
                    == []
                )
                current_node = await session.get(Node, node_id)
                assert current_node is not None
                assert current_node.version == 8
                assert current_node.representative_media_id == first_photo
                proposal = await session.get(NodeDecompositionProposal, proposal_id)
                assert proposal is not None and proposal.items == proposal_items
                final_positions = {
                    association.media_asset_id: association.position
                    for association in (
                        await session.scalars(
                            select(ObservationMedia).where(
                                ObservationMedia.observation_id.in_(
                                    [first_observation_id, second_observation_id]
                                )
                            )
                        )
                    ).all()
                }
                assert final_positions == initial_positions
                change_count = await session.scalar(
                    select(func.count(ChangeEvent.id)).where(
                        ChangeEvent.workspace_id == workspace_id,
                        ChangeEvent.entity_id == node_id,
                        ChangeEvent.operation_id == operation_id,
                        ChangeEvent.operation == "photo_order_updated",
                    )
                )
                audit_count = await session.scalar(
                    select(func.count(AuditEvent.id)).where(
                        AuditEvent.workspace_id == workspace_id,
                        AuditEvent.subject_id == node_id,
                        AuditEvent.operation_id == operation_id,
                        AuditEvent.action == "node.photo_order_updated",
                    )
                )
                outbox_count = await session.scalar(
                    select(func.count(OutboxEvent.id)).where(
                        OutboxEvent.workspace_id == workspace_id,
                        OutboxEvent.event_key == f"node:{node_id}:project:4",
                    )
                )
                event = await session.scalar(
                    select(ChangeEvent).where(ChangeEvent.operation_id == operation_id)
                )
                assert change_count == audit_count == outbox_count == 1
                assert event is not None and event.changed_fields == {
                    "photo_order": [
                        str(first_photo),
                        str(second_photo),
                        str(linked_derivative_id),
                    ]
                }

            shared_after = await client.get(f"/api/v1/nodes/{shared_node_id}")
            assert shared_after.status_code == 200
            assert shared_after.json()["photo_order"] == shared_default

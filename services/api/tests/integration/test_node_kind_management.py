import json
import os
import uuid
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import AuditEvent, Node, Workspace, WorkspaceMember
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


async def _create_node(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    kind_key: str,
) -> dict[str, object]:
    created = await client.post(
        "/api/v1/nodes",
        headers=headers,
        json={
            "id": str(uuid.uuid7()),
            "operation_id": str(uuid.uuid7()),
            "kind_key": kind_key,
            "provisional_name": "Used field crate",
            "properties": {},
        },
    )
    assert created.status_code == 201, created.text
    return created.json()


@pytest.mark.asyncio
async def test_workspace_place_types_are_versioned_lifecycle_safe_and_audited(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("node-kind-management-integration-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                email = f"place-kinds-{uuid.uuid7()}@example.test"
                password = "a long place type management password"
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": email,
                        "password": password,
                        "workspace_name": "Place type workshop",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}
                workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])
                owner_id = uuid.UUID(bootstrap.json()["account"]["id"])

                active_defaults = await client.get("/api/v1/nodes/kinds")
                assert active_defaults.status_code == 200, active_defaults.text
                assert {kind["key"] for kind in active_defaults.json()} >= {
                    "place",
                    "room",
                    "shelf",
                    "cabinet",
                    "drawer",
                    "box",
                    "item",
                    "book",
                }
                assert all(kind["is_system"] for kind in active_defaults.json())

                created = await client.post(
                    "/api/v1/nodes/kinds",
                    headers=headers,
                    json={
                        "stable_key": "field-crate",
                        "display_name": "Field crate",
                        "icon": "package",
                        "is_structural": True,
                        "suggests_children": True,
                        "usually_portable": True,
                        "label_by_default": True,
                    },
                )
                assert created.status_code == 201, created.text
                custom = created.json()
                assert custom["is_system"] is False
                assert custom["version"] == 1
                custom_id = custom["id"]

                immutable = await client.patch(
                    f"/api/v1/nodes/kinds/{custom_id}",
                    headers=headers,
                    json={"expected_version": 1, "stable_key": "renamed-crate"},
                )
                assert immutable.status_code == 422

                updated = await client.patch(
                    f"/api/v1/nodes/kinds/{custom_id}",
                    headers=headers,
                    json={
                        "expected_version": 1,
                        "display_name": "Field crate and kit",
                        "usually_portable": False,
                    },
                )
                assert updated.status_code == 200, updated.text
                assert updated.json()["key"] == "field-crate"
                assert updated.json()["version"] == 2
                assert updated.json()["usually_portable"] is False

                stale = await client.patch(
                    f"/api/v1/nodes/kinds/{custom_id}",
                    headers=headers,
                    json={"expected_version": 1, "label_by_default": False},
                )
                assert stale.status_code == 409
                assert stale.json()["detail"]["code"] == "version_conflict"
                null_name = await client.patch(
                    f"/api/v1/nodes/kinds/{custom_id}",
                    headers=headers,
                    json={"expected_version": 2, "display_name": None},
                )
                assert null_name.status_code == 422, null_name.text

                # A property shared with this type, to revise after the type is archived.
                shared = await client.post(
                    "/api/v1/metadata/attribute-definitions",
                    headers=headers,
                    json={
                        "stable_key": "crate_capacity",
                        "display_name": "Capacity",
                        "value_type": "text",
                        "value_schema": {},
                        "applicable_kind_keys": ["item", "field-crate"],
                    },
                )
                assert shared.status_code == 201, shared.text

                node = await _create_node(client, headers, kind_key="field-crate")
                archived = await client.post(
                    f"/api/v1/nodes/kinds/{custom_id}/archive",
                    headers=headers,
                    json={"expected_version": 2},
                )
                assert archived.status_code == 200, archived.text
                assert archived.json()["archived_at"] is not None
                # Revising the shared property keeps only the live type (C69-F05), and an
                # invalid schema is a 422, not a 500 (C69-F01).
                revised = await client.post(
                    f"/api/v1/metadata/attribute-definitions/{shared.json()['id']}/revisions",
                    headers=headers,
                    json={"expected_revision": 1, "display_name": "Crate capacity"},
                )
                assert revised.status_code == 201, revised.text
                assert revised.json()["applicable_kind_keys"] == ["item"]
                bad_schema = await client.post(
                    f"/api/v1/metadata/attribute-definitions/{revised.json()['id']}/revisions",
                    headers=headers,
                    json={"expected_revision": 2, "value_schema": {"enum": "not-a-list"}},
                )
                assert bad_schema.status_code == 422, bad_schema.text
                assert archived.json()["version"] == 3

                ordinary_list = await client.get("/api/v1/nodes/kinds")
                assert ordinary_list.status_code == 200
                assert "field-crate" not in {kind["key"] for kind in ordinary_list.json()}
                managed_list = await client.get("/api/v1/nodes/kinds/manage")
                assert managed_list.status_code == 200, managed_list.text
                archived_management = next(
                    kind for kind in managed_list.json() if kind["id"] == custom_id
                )
                assert archived_management["archived_at"] is not None

                cannot_create_archived = await client.post(
                    "/api/v1/nodes",
                    headers=headers,
                    json={
                        "id": str(uuid.uuid7()),
                        "operation_id": str(uuid.uuid7()),
                        "kind_key": "field-crate",
                    },
                )
                assert cannot_create_archived.status_code == 422

                # Archiving a type is a lifecycle change on the type only. The existing
                # record remains intact and continues to project through its exact key.
                node_detail = await client.get(f"/api/v1/nodes/{node['id']}")
                assert node_detail.status_code == 200, node_detail.text
                assert node_detail.json()["kind"]["key"] == "field-crate"
                tree = await client.get("/api/v1/locations/tree")
                assert tree.status_code == 200
                assert node["id"] in {entry["id"] for entry in tree.json()["nodes"]}

                system_kind = next(
                    kind for kind in active_defaults.json() if kind["key"] == "place"
                )
                system_archive = await client.post(
                    f"/api/v1/nodes/kinds/{system_kind['id']}/archive",
                    headers=headers,
                    json={"expected_version": system_kind["version"]},
                )
                assert system_archive.status_code == 409
                assert system_archive.json()["detail"] == "System place types cannot be archived"

                restored = await client.post(
                    f"/api/v1/nodes/kinds/{custom_id}/restore",
                    headers=headers,
                    json={"expected_version": 3},
                )
                assert restored.status_code == 200, restored.text
                assert restored.json()["archived_at"] is None
                assert restored.json()["version"] == 4

                async with app.state.session_factory() as session:
                    kept_node = await session.scalar(
                        select(Node).where(Node.id == uuid.UUID(node["id"]))
                    )
                    assert kept_node is not None
                    audits = list(
                        (
                            await session.scalars(
                                select(AuditEvent)
                                .where(AuditEvent.workspace_id == workspace_id)
                                .where(AuditEvent.subject_id == uuid.UUID(custom_id))
                                .order_by(AuditEvent.occurred_at, AuditEvent.id)
                            )
                        ).all()
                    )
                    assert [audit.action for audit in audits] == [
                        "node_kind.created",
                        "node_kind.updated",
                        "node_kind.archived",
                        "node_kind.restored",
                    ]
                    assert all("settings" not in json.dumps(audit.detail) for audit in audits)

                other_workspace = Workspace(
                    id=uuid.uuid7(),
                    owner_account_id=owner_id,
                    name="Other place type workspace",
                    slug="other-place-type-workspace",
                )
                async with app.state.session_factory() as session:
                    session.add(other_workspace)
                    session.add(
                        WorkspaceMember(
                            id=uuid.uuid7(),
                            workspace_id=other_workspace.id,
                            account_id=owner_id,
                            role="admin",
                        )
                    )
                    await session.commit()
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as other:
                    login = await other.post(
                        "/api/v1/auth/login",
                        json={
                            "email": email,
                            "password": password,
                            "workspace_slug": other_workspace.slug,
                        },
                    )
                    assert login.status_code == 200, login.text
                    other_headers = {"X-CSRF-Token": login.json()["csrf_token"]}
                    administrator_management = await other.get("/api/v1/nodes/kinds/manage")
                    assert administrator_management.status_code == 200, (
                        administrator_management.text
                    )
                    administrator_created = await other.post(
                        "/api/v1/nodes/kinds",
                        headers=other_headers,
                        json={
                            "stable_key": "other-crate",
                            "display_name": "Other workspace crate",
                        },
                    )
                    assert administrator_created.status_code == 201, administrator_created.text
                    foreign_update = await other.patch(
                        f"/api/v1/nodes/kinds/{custom_id}",
                        headers=other_headers,
                        json={"expected_version": 4, "display_name": "Foreign update"},
                    )
                    assert foreign_update.status_code == 404

                member_workspace = Workspace(
                    id=uuid.uuid7(),
                    owner_account_id=owner_id,
                    name="Member place type workspace",
                    slug="member-place-type-workspace",
                )
                async with app.state.session_factory() as session:
                    session.add(member_workspace)
                    session.add(
                        WorkspaceMember(
                            id=uuid.uuid7(),
                            workspace_id=member_workspace.id,
                            account_id=owner_id,
                            role="member",
                        )
                    )
                    await session.commit()
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as member:
                    login = await member.post(
                        "/api/v1/auth/login",
                        json={
                            "email": email,
                            "password": password,
                            "workspace_slug": member_workspace.slug,
                        },
                    )
                    assert login.status_code == 200, login.text
                    member_headers = {"X-CSRF-Token": login.json()["csrf_token"]}
                    assert (await member.get("/api/v1/nodes/kinds/manage")).status_code == 403
                    assert (
                        await member.post(
                            "/api/v1/nodes/kinds",
                            headers=member_headers,
                            json={
                                "stable_key": "member-crate",
                                "display_name": "Member crate",
                            },
                        )
                    ).status_code == 403
    finally:
        await _truncate()

"""Record codes, container capability and code settings through the real stack."""

from __future__ import annotations

import asyncio
import os
import uuid
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import NodeCode, NodeTaxonValue, Taxon, Workspace, WorkspaceMember
from pandary.domain.bootstrap import seed_workspace_defaults
from pandary.domain.record_codes import (
    CodeAssignment,
    RecordCodeError,
    assign_code,
    clear_code,
    resolve_code,
)
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
OWNER_EMAIL = "record-codes@example.test"
OWNER_PASSWORD = "a long record codes test password"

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


def _app(tmp_path: Path, secret: str) -> FastAPI:
    assert DATABASE_URL is not None
    return create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr(secret),
        )
    )


async def _bootstrap(client: httpx.AsyncClient) -> tuple[dict[str, str], dict[str, Any]]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": OWNER_EMAIL,
            "password": OWNER_PASSWORD,
            "workspace_name": "Record codes",
        },
    )
    assert response.status_code == 201, response.text
    body = cast(dict[str, Any], response.json())
    return {"X-CSRF-Token": body["csrf_token"]}, body


async def _create_node(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    name: str,
    kind_key: str = "item",
    parent_id: uuid.UUID | str | None = None,
    holds_items: bool = False,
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
            "holds_items": holds_items,
        },
    )
    assert response.status_code == 201, response.text
    return cast(dict[str, Any], response.json())


async def _assign(
    app: FastAPI,
    *,
    workspace_id: uuid.UUID,
    account_id: uuid.UUID,
    node_id: uuid.UUID | str,
    **kwargs: Any,
) -> CodeAssignment:
    async with app.state.session_factory() as session:
        assignment = await assign_code(
            session,
            workspace_id=workspace_id,
            node_id=uuid.UUID(str(node_id)),
            actor_account_id=account_id,
            operation_id=uuid.uuid7(),
            **kwargs,
        )
        await session.commit()
    return assignment


async def _member_workspace(app: FastAPI, *, owner_id: uuid.UUID) -> Workspace:
    workspace = Workspace(
        id=uuid.uuid7(),
        owner_account_id=owner_id,
        name="Record codes member",
        slug="record-codes-member",
    )
    async with app.state.session_factory() as session:
        session.add(workspace)
        session.add(
            WorkspaceMember(
                id=uuid.uuid7(),
                workspace_id=workspace.id,
                account_id=owner_id,
                role="member",
            )
        )
        await session.flush()
        await seed_workspace_defaults(session, workspace.id)
        await session.commit()
    return workspace


async def _login_workspace(client: httpx.AsyncClient, *, slug: str) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD, "workspace_slug": slug},
    )
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}


@pytest.mark.integration
@pytest.mark.asyncio
async def test_number_and_prefixed_allocation_skip_taken_codes(tmp_path: Path) -> None:
    await _truncate()
    app = _app(tmp_path, "record-codes-allocation-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, bootstrap = await _bootstrap(client)
            workspace_id = uuid.UUID(str(bootstrap["workspace"]["id"]))
            account_id = uuid.UUID(str(bootstrap["account"]["id"]))
            nodes = [
                await _create_node(client, headers, name=f"Numbered {index}") for index in range(3)
            ]

            numbers = [
                await _assign(
                    app,
                    workspace_id=workspace_id,
                    account_id=account_id,
                    node_id=node["id"],
                    strategy="number",
                )
                for node in nodes
            ]
            assert [assignment.code for assignment in numbers] == ["1", "2", "3"]
            assert [assignment.changed for assignment in numbers] == [True, True, True]
            assert [assignment.previous_code for assignment in numbers] == [None, None, None]

            custom = await _create_node(client, headers, name="Custom four")
            taken = await _assign(
                app,
                workspace_id=workspace_id,
                account_id=account_id,
                node_id=custom["id"],
                strategy="custom",
                code="4",
            )
            assert taken.code == "4"
            skipped = await _assign(
                app,
                workspace_id=workspace_id,
                account_id=account_id,
                node_id=(await _create_node(client, headers, name="Numbered five"))["id"],
                strategy="number",
            )
            assert skipped.code == "5"

            box = await _create_node(client, headers, name="A box")
            first_box = await _assign(
                app,
                workspace_id=workspace_id,
                account_id=account_id,
                node_id=box["id"],
                strategy="prefixed",
                prefix="Box",
            )
            second_box = await _assign(
                app,
                workspace_id=workspace_id,
                account_id=account_id,
                node_id=(await _create_node(client, headers, name="Another box"))["id"],
                strategy="prefixed",
                prefix="box",
            )
            container = await _assign(
                app,
                workspace_id=workspace_id,
                account_id=account_id,
                node_id=(await _create_node(client, headers, name="A tub"))["id"],
                strategy="prefixed",
                prefix="container",
            )
            assert first_box.code == "box_1"
            assert second_box.code == "box_2"
            assert container.code == "container_1"
    finally:
        await app.state.db_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_custom_collisions_reactivation_and_former_codes(tmp_path: Path) -> None:
    await _truncate()
    app = _app(tmp_path, "record-codes-custom-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, bootstrap = await _bootstrap(client)
            workspace_id = uuid.UUID(str(bootstrap["workspace"]["id"]))
            account_id = uuid.UUID(str(bootstrap["account"]["id"]))
            first = await _create_node(client, headers, name="First cables")
            second = await _create_node(client, headers, name="Second cables")
            third = await _create_node(client, headers, name="Third cables")

            assignments = [
                await _assign(
                    app,
                    workspace_id=workspace_id,
                    account_id=account_id,
                    node_id=node["id"],
                    strategy="custom",
                    code="spare_cables",
                )
                for node in (first, second, third)
            ]
            assert [assignment.code for assignment in assignments] == [
                "spare_cables",
                "spare_cables2",
                "spare_cables3",
            ]
            assert [assignment.requested_code for assignment in assignments] == [
                "spare_cables",
                "spare_cables",
                "spare_cables",
            ]

            fourth = await _create_node(client, headers, name="Fourth cables")
            with pytest.raises(RecordCodeError) as error:
                await _assign(
                    app,
                    workspace_id=workspace_id,
                    account_id=account_id,
                    node_id=fourth["id"],
                    strategy="custom",
                    code="spare_cables",
                    exact=True,
                )
            assert error.value.code == "code_taken"

            unchanged = await _assign(
                app,
                workspace_id=workspace_id,
                account_id=account_id,
                node_id=first["id"],
                strategy="custom",
                code="Spare Cables",
                if_missing=True,
            )
            assert unchanged.changed is False
            assert unchanged.code == "spare_cables"

            changed = await _assign(
                app,
                workspace_id=workspace_id,
                account_id=account_id,
                node_id=first["id"],
                strategy="custom",
                code="tools_crate",
            )
            assert changed.code == "tools_crate"
            assert changed.previous_code == "spare_cables"
            detail = await client.get(f"/api/v1/nodes/{first['id']}")
            assert detail.status_code == 200, detail.text
            assert detail.json()["code"] == "tools_crate"
            assert detail.json()["former_codes"] == ["spare_cables"]

            async with app.state.session_factory() as session:
                former = await resolve_code(session, workspace_id, "SPARE_CABLES")
                current = await resolve_code(session, workspace_id, "tools_crate")
                missing = await resolve_code(session, workspace_id, "not_a_code!")
            assert former is not None
            assert former.node_id == uuid.UUID(first["id"])
            assert former.current is False
            assert current is not None
            assert current.node_id == uuid.UUID(first["id"])
            assert current.current is True
            assert missing is None

            # A retired code belongs to its record forever: another record walks
            # past it instead of taking it.
            never_reused = await _assign(
                app,
                workspace_id=workspace_id,
                account_id=account_id,
                node_id=fourth["id"],
                strategy="custom",
                code="spare_cables",
            )
            assert never_reused.code == "spare_cables4"
            second_detail = await client.get(f"/api/v1/nodes/{second['id']}")
            assert second_detail.json()["code"] == "spare_cables2"

            # Reassigning a record's own retired code reactivates that row.
            reactivated = await _assign(
                app,
                workspace_id=workspace_id,
                account_id=account_id,
                node_id=first["id"],
                strategy="custom",
                code="spare_cables",
            )
            assert reactivated.code == "spare_cables"
            assert reactivated.previous_code == "tools_crate"
            reactivated_detail = await client.get(f"/api/v1/nodes/{first['id']}")
            assert reactivated_detail.json()["code"] == "spare_cables"
            assert reactivated_detail.json()["former_codes"] == ["tools_crate"]

            async with app.state.session_factory() as session:
                cleared = await clear_code(
                    session,
                    workspace_id=workspace_id,
                    node_id=uuid.UUID(first["id"]),
                )
                await session.commit()
            assert cleared == "spare_cables"
            cleared_detail = await client.get(f"/api/v1/nodes/{first['id']}")
            assert cleared_detail.json()["code"] is None
            assert cleared_detail.json()["former_codes"] == ["spare_cables", "tools_crate"]
    finally:
        await app.state.db_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_concurrent_number_allocation_gives_distinct_numbers(tmp_path: Path) -> None:
    await _truncate()
    app = _app(tmp_path, "record-codes-race-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, bootstrap = await _bootstrap(client)
            workspace_id = uuid.UUID(str(bootstrap["workspace"]["id"]))
            account_id = uuid.UUID(str(bootstrap["account"]["id"]))
            first = await _create_node(client, headers, name="Concurrent one")
            second = await _create_node(client, headers, name="Concurrent two")

            results = await asyncio.gather(
                _assign(
                    app,
                    workspace_id=workspace_id,
                    account_id=account_id,
                    node_id=first["id"],
                    strategy="number",
                ),
                _assign(
                    app,
                    workspace_id=workspace_id,
                    account_id=account_id,
                    node_id=second["id"],
                    strategy="number",
                ),
            )
            assert {assignment.code for assignment in results} == {"1", "2"}
    finally:
        await app.state.db_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_codes_in_detail_search_filters_and_location_tree(tmp_path: Path) -> None:
    await _truncate()
    app = _app(tmp_path, "record-codes-reads-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, bootstrap = await _bootstrap(client)
            workspace_id = uuid.UUID(str(bootstrap["workspace"]["id"]))
            account_id = uuid.UUID(str(bootstrap["account"]["id"]))
            box = await _create_node(client, headers, name="Garage box", kind_key="box")
            # A new Box is a container, so it received the workspace default code.
            assert box["code"] == "1"
            assert box["is_container"] is True
            child = await _create_node(client, headers, name="Cable bag", parent_id=box["id"])
            assert child["code"] is None
            assert child["is_container"] is False
            assigned = await _assign(
                app,
                workspace_id=workspace_id,
                account_id=account_id,
                node_id=child["id"],
                strategy="custom",
                code="cable_bag_7",
            )
            assert assigned.code == "cable_bag_7"

            detail = await client.get(f"/api/v1/nodes/{child['id']}")
            assert detail.status_code == 200, detail.text
            body = detail.json()
            assert body["holds_items"] is False
            assert body["is_container"] is False
            assert body["code"] == "cable_bag_7"
            assert body["former_codes"] == []
            assert [part["code"] for part in body["breadcrumb"]] == ["1", "cable_bag_7"]

            parent_detail = await client.get(f"/api/v1/nodes/{box['id']}")
            assert parent_detail.json()["holds_items"] is False
            assert parent_detail.json()["is_container"] is True

            exact = await client.get("/api/v1/catalogue", params={"q": "cable_bag_7"})
            assert exact.status_code == 200, exact.text
            assert exact.json()["results"][0]["id"] == child["id"]
            assert exact.json()["results"][0]["code"] == "cable_bag_7"
            assert exact.json()["results"][0]["matched_former_code"] is None

            await _assign(
                app,
                workspace_id=workspace_id,
                account_id=account_id,
                node_id=child["id"],
                strategy="custom",
                code="cable_bag_8",
            )
            former = await client.get("/api/v1/catalogue", params={"q": "cable_bag_7"})
            assert former.status_code == 200, former.text
            assert former.json()["results"][0]["id"] == child["id"]
            assert former.json()["results"][0]["code"] == "cable_bag_8"
            assert former.json()["results"][0]["matched_former_code"] == "cable_bag_7"

            by_current_code = await client.get("/api/v1/catalogue", params={"code": "cable_bag_8"})
            assert [row["id"] for row in by_current_code.json()["results"]] == [child["id"]]
            by_former_code = await client.get("/api/v1/catalogue", params={"code": "cable_bag_7"})
            assert [row["id"] for row in by_former_code.json()["results"]] == [child["id"]]
            unresolved = await client.get("/api/v1/catalogue", params={"code": "no_such_code"})
            assert unresolved.status_code == 200, unresolved.text
            assert unresolved.json()["results"] == []
            assert unresolved.json()["has_more"] is False

            async with app.state.session_factory() as session:
                taxon_id = await session.scalar(
                    select(Taxon.id).where(
                        Taxon.workspace_id == workspace_id,
                        Taxon.archived_at.is_(None),
                    )
                )
                assert taxon_id is not None
                session.add(
                    NodeTaxonValue(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        node_id=uuid.UUID(box["id"]),
                        taxon_id=taxon_id,
                        source_kind="user",
                        review_state="accepted",
                        is_current=True,
                    )
                )
                session.add(
                    NodeTaxonValue(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        node_id=uuid.UUID(child["id"]),
                        taxon_id=taxon_id,
                        source_kind="model",
                        review_state="proposed",
                        is_current=True,
                    )
                )
                await session.commit()

            uncategorised = await client.get("/api/v1/catalogue", params={"uncategorised": True})
            assert uncategorised.status_code == 200, uncategorised.text
            uncategorised_ids = {row["id"] for row in uncategorised.json()["results"]}
            assert child["id"] in uncategorised_ids
            assert box["id"] not in uncategorised_ids
            categorised = await client.get("/api/v1/catalogue")
            assert box["id"] in {row["id"] for row in categorised.json()["results"]}

            bag = await _create_node(client, headers, name="Promoted bag", holds_items=True)
            parent_item = await _create_node(client, headers, name="Parent item")
            inside = await _create_node(
                client, headers, name="Inside item", parent_id=parent_item["id"]
            )
            loose = await _create_node(client, headers, name="Loose item")
            assert bag["is_container"] is True
            assert parent_item["is_container"] is False

            tree = await client.get("/api/v1/locations/tree")
            assert tree.status_code == 200, tree.text
            tree_nodes = {node["id"]: node for node in tree.json()["nodes"]}
            assert bag["id"] in tree_nodes
            assert tree_nodes[bag["id"]]["holds_items"] is True
            assert tree_nodes[bag["id"]]["is_container"] is True
            assert parent_item["id"] in tree_nodes
            assert tree_nodes[parent_item["id"]]["direct_child_count"] == 1
            assert tree_nodes[parent_item["id"]]["is_container"] is False
            assert loose["id"] not in tree_nodes

            everything = await client.get("/api/v1/locations/tree", params={"include_items": True})
            assert loose["id"] in {node["id"] for node in everything.json()["nodes"]}
            assert inside["id"] in {node["id"] for node in everything.json()["nodes"]}
    finally:
        await app.state.db_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_code_settings_drive_automatic_assignment_and_print_snapshot(
    tmp_path: Path,
) -> None:
    await _truncate()
    app = _app(tmp_path, "record-codes-settings-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, bootstrap = await _bootstrap(client)
            account_id = uuid.UUID(str(bootstrap["account"]["id"]))
            settings = await client.get("/api/v1/catalogue/code-settings")
            assert settings.status_code == 200, settings.text
            assert settings.json() == {
                "default_style": "number",
                "auto_assign_containers": True,
                "version": 1,
            }

            member_workspace = await _member_workspace(app, owner_id=account_id)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as member:
                member_headers = await _login_workspace(member, slug=member_workspace.slug)
                assert (await member.get("/api/v1/catalogue/code-settings")).status_code == 200
                denied = await member.put(
                    "/api/v1/catalogue/code-settings",
                    headers=member_headers,
                    json={
                        "expected_version": 1,
                        "default_style": "number",
                        "auto_assign_containers": True,
                        "operation_id": str(uuid.uuid7()),
                    },
                )
                assert denied.status_code == 403

            operation_id = uuid.uuid7()
            prefixed = {
                "expected_version": 1,
                "default_style": "prefixed",
                "auto_assign_containers": True,
                "operation_id": str(operation_id),
            }
            updated = await client.put(
                "/api/v1/catalogue/code-settings", headers=headers, json=prefixed
            )
            assert updated.status_code == 200, updated.text
            assert updated.json() == {
                "default_style": "prefixed",
                "auto_assign_containers": True,
                "version": 2,
            }
            replay = await client.put(
                "/api/v1/catalogue/code-settings", headers=headers, json=prefixed
            )
            assert replay.status_code == 200, replay.text
            assert replay.json() == updated.json()
            stale = await client.put(
                "/api/v1/catalogue/code-settings",
                headers=headers,
                json={**prefixed, "operation_id": str(uuid.uuid7())},
            )
            assert stale.status_code == 409

            box = await _create_node(client, headers, name="Prefixed box", kind_key="box")
            assert box["code"] == "box_1"
            item = await _create_node(client, headers, name="Plain item")
            assert item["code"] is None

            disabled = await client.put(
                "/api/v1/catalogue/code-settings",
                headers=headers,
                json={
                    "expected_version": 2,
                    "default_style": "prefixed",
                    "auto_assign_containers": False,
                    "operation_id": str(uuid.uuid7()),
                },
            )
            assert disabled.status_code == 200, disabled.text
            assert disabled.json()["version"] == 3
            assert disabled.json()["auto_assign_containers"] is False
            unassigned = await _create_node(client, headers, name="Uncoded box", kind_key="box")
            assert unassigned["code"] is None

            labelled = await _create_node(
                client, headers, name="Labelled box", kind_key="box", holds_items=True
            )
            assigned = await _assign(
                app,
                workspace_id=uuid.UUID(str(bootstrap["workspace"]["id"])),
                account_id=account_id,
                node_id=labelled["id"],
                strategy="custom",
                code="print_me",
            )
            assert assigned.code == "print_me"
            label = await client.post(
                "/api/v1/labels",
                headers=headers,
                json={"node_id": labelled["id"], "print_mode": "skip"},
            )
            assert label.status_code == 201, label.text
            job = await client.post(
                "/api/v1/print-jobs",
                headers=headers,
                json={
                    "client_operation_id": str(uuid.uuid7()),
                    "label_id": label.json()[0]["id"],
                },
            )
            assert job.status_code == 201, job.text
            assert job.json()["document_snapshot"]["code"] == "print_me"
            assert job.json()["document_snapshot"]["human_code"] == label.json()[0]["human_code"]

            profile = await client.post(
                "/api/v1/printer-profiles",
                headers=headers,
                json={
                    "display_name": "Garage B1",
                    "catalog_model_key": "niimbot_b1",
                    "catalog_media_key": "niimbot_pre_cut_niimbot_b1_b21_50x30mm",
                },
            )
            assert profile.status_code == 201, profile.text
            test_job = await client.post(
                "/api/v1/print-jobs/test",
                headers=headers,
                json={"printer_profile_id": profile.json()["id"]},
            )
            assert test_job.status_code == 201, test_job.text
            assert test_job.json()["document_snapshot"]["code"] is None
    finally:
        await app.state.db_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_repeating_a_taken_custom_code_keeps_the_records_own_suffix(
    tmp_path: Path,
) -> None:
    """The candidate plan uses the record's own current and retired rows."""

    await _truncate()
    app = _app(tmp_path, "record-codes-repeat-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, bootstrap = await _bootstrap(client)
            workspace_id = uuid.UUID(str(bootstrap["workspace"]["id"]))
            account_id = uuid.UUID(str(bootstrap["account"]["id"]))
            first = await _create_node(client, headers, name="First cables")
            second = await _create_node(client, headers, name="Second cables")
            first_code = await _assign(
                app,
                workspace_id=workspace_id,
                account_id=account_id,
                node_id=first["id"],
                strategy="custom",
                code="spare_cables",
            )
            assert first_code.code == "spare_cables"
            second_code = await _assign(
                app,
                workspace_id=workspace_id,
                account_id=account_id,
                node_id=second["id"],
                strategy="custom",
                code="spare_cables",
            )
            assert second_code.code == "spare_cables2"

            repeated = await _assign(
                app,
                workspace_id=workspace_id,
                account_id=account_id,
                node_id=second["id"],
                strategy="custom",
                code="spare_cables",
            )
            assert repeated.changed is False
            assert repeated.code == "spare_cables2"
            assert repeated.previous_code == "spare_cables2"
            detail = await client.get(f"/api/v1/nodes/{second['id']}")
            assert detail.json()["code"] == "spare_cables2"

            # Retire spare_cables2, then ask for the taken base again: the record's
            # own retired suffix is the right answer, not a new suffix.
            await _assign(
                app,
                workspace_id=workspace_id,
                account_id=account_id,
                node_id=second["id"],
                strategy="custom",
                code="tools_crate",
            )
            reactivated = await _assign(
                app,
                workspace_id=workspace_id,
                account_id=account_id,
                node_id=second["id"],
                strategy="custom",
                code="spare_cables",
            )
            assert reactivated.changed is True
            assert reactivated.code == "spare_cables2"
            assert reactivated.previous_code == "tools_crate"
            detail = await client.get(f"/api/v1/nodes/{second['id']}")
            assert detail.json()["code"] == "spare_cables2"
            assert detail.json()["former_codes"] == ["tools_crate"]
    finally:
        await app.state.db_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_two_recodes_of_one_record_serialise_on_the_record(tmp_path: Path) -> None:
    """The record lock, not the code rows, orders concurrent re-codes."""

    await _truncate()
    app = _app(tmp_path, "record-codes-node-lock-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, bootstrap = await _bootstrap(client)
            workspace_id = uuid.UUID(str(bootstrap["workspace"]["id"]))
            account_id = uuid.UUID(str(bootstrap["account"]["id"]))
            node = await _create_node(client, headers, name="Contended record")

            results = await asyncio.gather(
                _assign(
                    app,
                    workspace_id=workspace_id,
                    account_id=account_id,
                    node_id=node["id"],
                    strategy="number",
                ),
                _assign(
                    app,
                    workspace_id=workspace_id,
                    account_id=account_id,
                    node_id=node["id"],
                    strategy="number",
                ),
            )
            assert {assignment.code for assignment in results} == {"1", "2"}
            assert [assignment.changed for assignment in results] == [True, True]

            async with app.state.session_factory() as session:
                current_rows = list(
                    await session.scalars(
                        select(NodeCode).where(
                            NodeCode.workspace_id == workspace_id,
                            NodeCode.node_id == uuid.UUID(node["id"]),
                            NodeCode.state == "current",
                        )
                    )
                )
                retired = list(
                    await session.scalars(
                        select(NodeCode.code).where(
                            NodeCode.workspace_id == workspace_id,
                            NodeCode.node_id == uuid.UUID(node["id"]),
                            NodeCode.state == "retired",
                        )
                    )
                )
            assert len(current_rows) == 1
            assert retired == [results[0].code or results[1].code]
            assert (await client.get(f"/api/v1/nodes/{node['id']}")).json()["code"] == (
                current_rows[0].code
            )
    finally:
        await app.state.db_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_two_first_code_settings_saves_serialise(tmp_path: Path) -> None:
    """A first save materialises the defaults, so the locked read always locks."""

    await _truncate()
    app = _app(tmp_path, "record-codes-settings-race-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, _bootstrap_body = await _bootstrap(client)
            payloads = [
                {
                    "expected_version": 1,
                    "default_style": "prefixed",
                    "auto_assign_containers": True,
                    "operation_id": str(uuid.uuid7()),
                }
                for _ in range(2)
            ]
            responses = await asyncio.gather(
                *(
                    client.put(
                        "/api/v1/catalogue/code-settings",
                        headers={**headers, "Idempotency-Key": payload["operation_id"]},
                        json=payload,
                    )
                    for payload in payloads
                )
            )
            statuses = sorted(response.status_code for response in responses)
            assert statuses == [200, 409], [response.text for response in responses]
            accepted = next(response for response in responses if response.status_code == 200)
            rejected = next(response for response in responses if response.status_code == 409)
            assert accepted.json() == {
                "default_style": "prefixed",
                "auto_assign_containers": True,
                "version": 2,
            }
            assert rejected.json()["detail"]["code"] == "version_conflict"
            settings = await client.get("/api/v1/catalogue/code-settings")
            assert settings.json() == accepted.json()

            by_header_only = await client.put(
                "/api/v1/catalogue/code-settings",
                headers={**headers, "Idempotency-Key": str(uuid.uuid7())},
                json={
                    "expected_version": 2,
                    "default_style": "prefixed",
                    "auto_assign_containers": True,
                },
            )
            assert by_header_only.status_code == 200, by_header_only.text
            assert by_header_only.json()["version"] == 2
    finally:
        await app.state.db_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_exact_code_ranks_first_and_ancestor_codes_do_not_match(tmp_path: Path) -> None:
    """An exact code outranks a fused score, and breadcrumbs search by name only."""

    await _truncate()
    app = _app(tmp_path, "record-codes-rank-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, bootstrap = await _bootstrap(client)
            workspace_id = uuid.UUID(str(bootstrap["workspace"]["id"]))
            account_id = uuid.UUID(str(bootstrap["account"]["id"]))
            box = await _create_node(client, headers, name="Storage box", kind_key="box")
            assigned = await _assign(
                app,
                workspace_id=workspace_id,
                account_id=account_id,
                node_id=box["id"],
                strategy="custom",
                code="12",
            )
            assert assigned.code == "12"
            # Created after the code, so its stored breadcrumb really carries it.
            inside = await _create_node(client, headers, name="Charger", parent_id=box["id"])
            competitor = await _create_node(client, headers, name="12 V adapter")
            breadcrumb = (await client.get(f"/api/v1/nodes/{inside['id']}")).json()["breadcrumb"]
            assert [part["code"] for part in breadcrumb] == ["12", None]

            for mode in ("lexical", "hybrid"):
                found = await client.get(
                    "/api/v1/catalogue", params={"q": "12", "search_mode": mode}
                )
                assert found.status_code == 200, found.text
                ids = [row["id"] for row in found.json()["results"]]
                assert ids[0] == box["id"], (mode, ids)
                assert competitor["id"] in ids
                assert inside["id"] not in ids, (mode, ids)

            # Codes are displayed as "#12", so that is what people type.
            marked = await client.get("/api/v1/catalogue", params={"q": "#12"})
            assert marked.status_code == 200, marked.text
            assert marked.json()["results"][0]["id"] == box["id"]
            by_filter = await client.get("/api/v1/catalogue", params={"code": "#12"})
            assert [row["id"] for row in by_filter.json()["results"]] == [box["id"]]

            # "null" used to reach every record through `"code": null` in the
            # breadcrumb JSON text.
            polluted = await client.get("/api/v1/catalogue", params={"q": "null"})
            assert polluted.status_code == 200, polluted.text
            rows = {row["id"]: row["match_reasons"] for row in polluted.json()["results"]}
            assert box["id"] not in rows, rows.get(box["id"])
            assert inside["id"] not in rows, rows.get(inside["id"])
            assert competitor["id"] not in rows, rows.get(competitor["id"])
    finally:
        await app.state.db_engine.dispose()

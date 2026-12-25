import asyncio
import os
import uuid
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

import pandary.api.category_packs as category_packs_api
from pandary.config import Settings
from pandary.db.models import (
    AuditEvent,
    CategoryPackInstallation,
    NodeReclassificationSet,
    NodeTaxonValue,
    Taxon,
    Workspace,
    WorkspaceMember,
)
from pandary.domain.bootstrap import seed_workspace_defaults
from pandary.domain.category_packs import category_pack_category_id, category_pack_manifest
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
OWNER_EMAIL = "category-packs@example.test"
OWNER_PASSWORD = "a long category packs test password"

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


async def _bootstrap(client: httpx.AsyncClient) -> tuple[dict[str, str], dict[str, Any]]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": OWNER_EMAIL,
            "password": OWNER_PASSWORD,
            "workspace_name": "Category pack acceptance",
        },
    )
    assert response.status_code == 201, response.text
    body = cast(dict[str, Any], response.json())
    return {"X-CSRF-Token": body["csrf_token"]}, body


async def _login_workspace(
    client: httpx.AsyncClient,
    *,
    workspace_slug: str,
) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/login",
        json={
            "email": OWNER_EMAIL,
            "password": OWNER_PASSWORD,
            "workspace_slug": workspace_slug,
        },
    )
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}


async def _workspace(
    app: FastAPI,
    *,
    owner_id: uuid.UUID,
    role: str,
    suffix: str,
) -> Workspace:
    session_factory = app.state.session_factory
    workspace = Workspace(
        id=uuid.uuid7(),
        owner_account_id=owner_id,
        name=f"Category packs {suffix}",
        slug=f"category-packs-{suffix}",
    )
    async with session_factory() as session:
        session.add(workspace)
        session.add(
            WorkspaceMember(
                id=uuid.uuid7(),
                workspace_id=workspace.id,
                account_id=owner_id,
                role=role,
            )
        )
        await session.flush()
        await seed_workspace_defaults(session, workspace.id)
        await session.commit()
    return workspace


async def _household_pack(client: httpx.AsyncClient) -> dict[str, object]:
    response = await client.get("/api/v1/metadata/category-packs")
    assert response.status_code == 200, response.text
    return next(pack for pack in response.json() if pack["key"] == "household")


def _import_payload(pack: dict[str, object], operation_id: uuid.UUID) -> dict[str, str]:
    return {
        "manifest_revision": str(pack["manifest_revision"]),
        "manifest_digest": str(pack["manifest_digest"]),
        "operation_id": str(operation_id),
    }


async def _import_household(
    client: httpx.AsyncClient,
    *,
    headers: dict[str, str],
    pack: dict[str, object] | None = None,
    operation_id: uuid.UUID | None = None,
) -> httpx.Response:
    resolved_pack = pack or await _household_pack(client)
    resolved_operation_id = operation_id or uuid.uuid7()
    return await client.post(
        "/api/v1/metadata/category-packs/household/import",
        headers={**headers, "Idempotency-Key": str(resolved_operation_id)},
        json=_import_payload(resolved_pack, resolved_operation_id),
    )


async def _workspace_pack_counts(app: FastAPI, workspace_id: uuid.UUID) -> tuple[int, int, int]:
    session_factory = app.state.session_factory
    async with session_factory() as session:
        installations = int(
            await session.scalar(
                select(func.count(CategoryPackInstallation.id)).where(
                    CategoryPackInstallation.workspace_id == workspace_id
                )
            )
            or 0
        )
        audits = int(
            await session.scalar(
                select(func.count(AuditEvent.id)).where(
                    AuditEvent.workspace_id == workspace_id,
                    AuditEvent.action == "category_pack.imported",
                )
            )
            or 0
        )
        categories = int(
            await session.scalar(
                select(func.count(Taxon.id)).where(
                    Taxon.workspace_id == workspace_id,
                    Taxon.stable_key.like("pack-household-%"),
                )
            )
            or 0
        )
    return installations, audits, categories


@pytest.mark.asyncio
async def test_category_pack_import_is_pinned_atomic_and_idempotent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("category-pack-integration-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, bootstrap = await _bootstrap(client)
                packs = await client.get("/api/v1/metadata/category-packs")
                assert packs.status_code == 200, packs.text
                assert len(packs.json()) == 8
                household = next(pack for pack in packs.json() if pack["key"] == "household")
                assert household["description"] == "Useful everyday household categories."
                preview = await client.get("/api/v1/metadata/category-packs/household/preview")
                assert preview.status_code == 200, preview.text
                assert preview.json()["can_import"] is True
                assert preview.json()["description"] == household["description"]
                assert {entry["action"] for entry in preview.json()["entries"]} == {"create"}

                operation_id = uuid.uuid7()
                request_headers = {**headers, "Idempotency-Key": str(operation_id)}
                payload = {
                    "manifest_revision": household["manifest_revision"],
                    "manifest_digest": household["manifest_digest"],
                    "operation_id": str(operation_id),
                }
                missing_header = await client.post(
                    "/api/v1/metadata/category-packs/household/import",
                    headers=headers,
                    json=payload,
                )
                assert missing_header.status_code == 422, missing_header.text
                malformed_header = await client.post(
                    "/api/v1/metadata/category-packs/household/import",
                    headers={**headers, "Idempotency-Key": "not-a-uuid"},
                    json=payload,
                )
                assert malformed_header.status_code == 422, malformed_header.text
                mismatched_operation_id = uuid.uuid7()
                mismatched_header = await client.post(
                    "/api/v1/metadata/category-packs/household/import",
                    headers={**headers, "Idempotency-Key": str(mismatched_operation_id)},
                    json=payload,
                )
                assert mismatched_header.status_code == 422, mismatched_header.text
                imported = await client.post(
                    "/api/v1/metadata/category-packs/household/import",
                    headers=request_headers,
                    json=payload,
                )
                assert imported.status_code == 200, imported.text
                body = imported.json()
                assert body["outcome"] == "imported"
                assert body["installed"] is True
                assert body["description"] == household["description"]
                assert len(body["created_category_ids"]) == 8
                assert {entry["action"] for entry in body["entries"]} == {"noop"}
                assert body["noop_category_ids"] == []
                original_manifest = category_pack_manifest("household")
                assert original_manifest is not None
                changed_manifest = replace(original_manifest, revision="2")
                monkeypatch.setattr(
                    category_packs_api,
                    "category_pack_manifest",
                    lambda key: changed_manifest if key == "household" else None,
                )
                replay = await client.post(
                    "/api/v1/metadata/category-packs/household/import",
                    headers=request_headers,
                    json=payload,
                )
                assert replay.status_code == 200, replay.text
                assert replay.json() == body
                monkeypatch.undo()
                no_op_preview = await client.get(
                    "/api/v1/metadata/category-packs/household/preview"
                )
                assert {entry["action"] for entry in no_op_preview.json()["entries"]} == {"noop"}

                stale_operation_id = uuid.uuid7()
                wrong = await client.post(
                    "/api/v1/metadata/category-packs/household/import",
                    headers={**headers, "Idempotency-Key": str(stale_operation_id)},
                    json={
                        **payload,
                        "operation_id": str(stale_operation_id),
                        "manifest_digest": "0" * 64,
                    },
                )
                assert wrong.status_code == 409, wrong.text

                workspace_id = uuid.UUID(str(bootstrap["workspace"]["id"]))
                async with app.state.session_factory() as session:
                    installation_count = int(
                        await session.scalar(
                            select(func.count(CategoryPackInstallation.id)).where(
                                CategoryPackInstallation.workspace_id == workspace_id,
                                CategoryPackInstallation.pack_key == "household",
                            )
                        )
                        or 0
                    )
                    audit_count = int(
                        await session.scalar(
                            select(func.count(AuditEvent.id)).where(
                                AuditEvent.workspace_id == workspace_id,
                                AuditEvent.action == "category_pack.imported",
                            )
                        )
                        or 0
                    )
                    imported_count = int(
                        await session.scalar(
                            select(func.count(Taxon.id)).where(
                                Taxon.workspace_id == workspace_id,
                                Taxon.stable_key.like("pack-household-%"),
                            )
                        )
                        or 0
                    )
                assert (installation_count, audit_count, imported_count) == (1, 1, 8)
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_category_pack_roles_allow_owner_admin_and_deny_member(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("category-pack-roles-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as owner:
                owner_headers, bootstrap = await _bootstrap(owner)
                assert (await owner.get("/api/v1/metadata/category-packs")).status_code == 200
                owner_id = uuid.UUID(str(bootstrap["account"]["id"]))
                member_workspace = await _workspace(
                    app, owner_id=owner_id, role="member", suffix="member"
                )
                admin_workspace = await _workspace(
                    app, owner_id=owner_id, role="admin", suffix="admin"
                )
                owner_pack = await _household_pack(owner)
                assert (
                    await _import_household(owner, headers=owner_headers, pack=owner_pack)
                ).status_code == 200

            async with httpx.AsyncClient(transport=transport, base_url="http://test") as member:
                member_headers = await _login_workspace(
                    member, workspace_slug=member_workspace.slug
                )
                assert (await member.get("/api/v1/metadata/category-packs")).status_code == 403
                assert (
                    await member.get("/api/v1/metadata/category-packs/household/preview")
                ).status_code == 403
                member_operation = uuid.uuid7()
                assert (
                    await member.post(
                        "/api/v1/metadata/category-packs/household/import",
                        headers={**member_headers, "Idempotency-Key": str(member_operation)},
                        json=_import_payload(owner_pack, member_operation),
                    )
                ).status_code == 403

            async with httpx.AsyncClient(transport=transport, base_url="http://test") as admin:
                admin_headers = await _login_workspace(admin, workspace_slug=admin_workspace.slug)
                admin_packs = await admin.get("/api/v1/metadata/category-packs")
                assert admin_packs.status_code == 200, admin_packs.text
                admin_preview = await admin.get("/api/v1/metadata/category-packs/household/preview")
                assert admin_preview.status_code == 200, admin_preview.text
                assert (await _import_household(admin, headers=admin_headers)).status_code == 200
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_category_pack_reuses_compatible_external_category_unchanged(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("category-pack-reuse-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, bootstrap = await _bootstrap(client)
                workspace_id = uuid.UUID(str(bootstrap["workspace"]["id"]))
                manifest = category_pack_manifest("household")
                assert manifest is not None
                spec = manifest.entries[0]
                external_id = uuid.uuid7()
                async with app.state.session_factory() as session:
                    root = await session.scalar(
                        select(Taxon).where(
                            Taxon.workspace_id == workspace_id, Taxon.stable_key == "household"
                        )
                    )
                    assert root is not None
                    external = Taxon(
                        id=external_id,
                        workspace_id=workspace_id,
                        parent_id=root.id,
                        stable_key=spec.stable_key,
                        display_name=spec.display_name,
                        normalized_name=spec.display_name.casefold(),
                        sort_order=777,
                        origin="user",
                        governance_state="governed",
                    )
                    session.add(external)
                    await session.commit()
                response = await _import_household(client, headers=headers)
                assert response.status_code == 200, response.text
                body = response.json()
                assert body["created_category_ids"] and len(body["created_category_ids"]) == 7
                assert body["reused_category_ids"] == [str(external_id)]
                async with app.state.session_factory() as session:
                    unchanged = await session.get(Taxon, external_id)
                    assert unchanged is not None
                    assert (
                        unchanged.id,
                        unchanged.origin,
                        unchanged.revision,
                        unchanged.sort_order,
                        unchanged.display_name,
                        unchanged.parent_id,
                    ) == (external_id, "user", 1, 777, spec.display_name, root.id)
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_category_pack_manifest_conflicts_are_atomic(tmp_path: Path) -> None:
    """Changed managed rows and user collisions never partially import a pack."""

    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("category-pack-conflicts-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as owner:
                _headers, bootstrap = await _bootstrap(owner)
                owner_id = uuid.UUID(str(bootstrap["account"]["id"]))
            for scenario in ("renamed", "reparented", "archived", "legacy", "sibling"):
                workspace = await _workspace(
                    app, owner_id=owner_id, role="owner", suffix=f"conflict-{scenario}"
                )
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    headers = await _login_workspace(client, workspace_slug=workspace.slug)
                    if scenario != "sibling":
                        imported = await _import_household(client, headers=headers)
                        assert imported.status_code == 200, imported.text
                    async with app.state.session_factory() as session:
                        managed = await session.scalar(
                            select(Taxon).where(
                                Taxon.workspace_id == workspace.id,
                                Taxon.stable_key == "pack-household-cleaning",
                            )
                        )
                        root = await session.scalar(
                            select(Taxon).where(
                                Taxon.workspace_id == workspace.id,
                                Taxon.stable_key == "household",
                            )
                        )
                        assert root is not None
                        if scenario == "sibling":
                            session.add(
                                Taxon(
                                    id=uuid.uuid7(),
                                    workspace_id=workspace.id,
                                    parent_id=root.id,
                                    stable_key="user-cleaning",
                                    display_name="Cleaning",
                                    normalized_name="cleaning",
                                    sort_order=999,
                                    origin="user",
                                    governance_state="governed",
                                )
                            )
                        else:
                            assert managed is not None
                            if scenario == "renamed":
                                managed.display_name = "Changed cleaning"
                                managed.normalized_name = "changed cleaning"
                            elif scenario == "reparented":
                                parent = Taxon(
                                    id=uuid.uuid7(),
                                    workspace_id=workspace.id,
                                    stable_key="user-other-parent",
                                    display_name="Other parent",
                                    normalized_name="other parent",
                                    sort_order=999,
                                    origin="user",
                                    governance_state="governed",
                                )
                                session.add(parent)
                                await session.flush()
                                managed.parent_id = parent.id
                            elif scenario == "archived":
                                managed.archived_at = datetime.now(UTC)
                            else:
                                managed.governance_state = "legacy"
                                managed.origin = "legacy"
                        await session.commit()
                    before = await _workspace_pack_counts(app, workspace.id)
                    conflict = await _import_household(client, headers=headers)
                    assert conflict.status_code == 409, conflict.text
                    detail = conflict.json()["detail"]
                    assert detail["message"] == "Category pack conflicts with this workspace"
                    assert detail["conflicts"]
                    assert await _workspace_pack_counts(app, workspace.id) == before
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_category_pack_anchor_conflicts_and_active_anchor_flexibility(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("category-pack-anchors-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as owner:
                _headers, bootstrap = await _bootstrap(owner)
                owner_id = uuid.UUID(str(bootstrap["account"]["id"]))
            for scenario in ("missing", "archived", "legacy"):
                workspace = await _workspace(
                    app, owner_id=owner_id, role="owner", suffix=f"anchor-{scenario}"
                )
                async with app.state.session_factory() as session:
                    root = await session.scalar(
                        select(Taxon).where(
                            Taxon.workspace_id == workspace.id, Taxon.stable_key == "household"
                        )
                    )
                    assert root is not None
                    if scenario == "missing":
                        await session.delete(root)
                    elif scenario == "archived":
                        root.archived_at = datetime.now(UTC)
                    else:
                        root.governance_state = "legacy"
                        root.origin = "legacy"
                    await session.commit()
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                    headers = await _login_workspace(client, workspace_slug=workspace.slug)
                    conflict = await _import_household(client, headers=headers)
                    assert conflict.status_code == 409, conflict.text
                    assert conflict.json()["detail"]["conflicts"]
                assert await _workspace_pack_counts(app, workspace.id) == (0, 0, 0)

            flexible = await _workspace(
                app, owner_id=owner_id, role="owner", suffix="anchor-flexible"
            )
            async with app.state.session_factory() as session:
                root = await session.scalar(
                    select(Taxon).where(
                        Taxon.workspace_id == flexible.id, Taxon.stable_key == "household"
                    )
                )
                assert root is not None
                parent = Taxon(
                    id=uuid.uuid7(),
                    workspace_id=flexible.id,
                    stable_key="user-renamed-anchor-parent",
                    display_name="Personal grouping",
                    normalized_name="personal grouping",
                    sort_order=100,
                    origin="user",
                    governance_state="governed",
                )
                session.add(parent)
                await session.flush()
                root.display_name = "Home things"
                root.normalized_name = "home things"
                root.parent_id = parent.id
                snapshot = (
                    root.id,
                    root.parent_id,
                    root.display_name,
                    root.normalized_name,
                    root.revision,
                )
                await session.commit()
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers = await _login_workspace(client, workspace_slug=flexible.slug)
                imported = await _import_household(client, headers=headers)
                assert imported.status_code == 200, imported.text
            async with app.state.session_factory() as session:
                root_after = await session.get(Taxon, snapshot[0])
                assert root_after is not None
                assert (
                    root_after.id,
                    root_after.parent_id,
                    root_after.display_name,
                    root_after.normalized_name,
                    root_after.revision,
                ) == snapshot
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_category_pack_update_adds_only_new_categories_and_records_manifest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("category-pack-update-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, bootstrap = await _bootstrap(client)
                workspace_id = uuid.UUID(str(bootstrap["workspace"]["id"]))
                shipped = category_pack_manifest("household")
                assert shipped is not None
                old_manifest = replace(
                    shipped,
                    revision="0",
                    entries=shipped.entries[:-1],
                )
                monkeypatch.setattr(
                    category_packs_api,
                    "category_pack_manifest",
                    lambda key: old_manifest if key == "household" else None,
                )
                initial_operation = uuid.uuid7()
                imported = await client.post(
                    "/api/v1/metadata/category-packs/household/import",
                    headers={**headers, "Idempotency-Key": str(initial_operation)},
                    json={
                        "manifest_revision": old_manifest.revision,
                        "manifest_digest": old_manifest.digest,
                        "operation_id": str(initial_operation),
                    },
                )
                assert imported.status_code == 200, imported.text
                assert len(imported.json()["created_category_ids"]) == 7
                monkeypatch.undo()
                async with app.state.session_factory() as session:
                    cleaning = await session.scalar(
                        select(Taxon).where(
                            Taxon.workspace_id == workspace_id,
                            Taxon.stable_key == "pack-household-cleaning",
                        )
                    )
                    bedding = await session.scalar(
                        select(Taxon).where(
                            Taxon.workspace_id == workspace_id,
                            Taxon.stable_key == "pack-household-bedding",
                        )
                    )
                    assert cleaning is not None and bedding is not None
                    cleaning.display_name = "Renamed cleaning"
                    cleaning.normalized_name = "renamed cleaning"
                    cleaning.revision += 1
                    bedding.archived_at = datetime.now(UTC)
                    await session.commit()

                dry_operation = uuid.uuid7()
                preview = await client.post(
                    "/api/v1/metadata/category-packs/household/update",
                    headers={**headers, "Idempotency-Key": str(dry_operation)},
                    json={
                        "manifest_revision": shipped.revision,
                        "manifest_digest": shipped.digest,
                        "operation_id": str(dry_operation),
                        "dry_run": True,
                    },
                )
                assert preview.status_code == 200, preview.text
                preview_body = preview.json()
                assert preview_body["dry_run"] is True
                assert preview_body["applied"] is False
                assert preview_body["installed"] is True
                assert [entry["stable_key"] for entry in preview_body["added"]] == [
                    "pack-household-home-maintenance"
                ]
                left = {
                    entry["stable_key"]: entry["reason"] for entry in preview_body["left_alone"]
                }
                assert left["pack-household-cleaning"] == "manifest_identity_changed"
                assert left["pack-household-bedding"] == "archived_stable_key"
                assert left["pack-household-bathroom"] == "already_present"
                async with app.state.session_factory() as session:
                    new_category = await session.scalar(
                        select(Taxon).where(
                            Taxon.workspace_id == workspace_id,
                            Taxon.stable_key == "pack-household-home-maintenance",
                        )
                    )
                    assert new_category is None
                    installation = await session.scalar(
                        select(CategoryPackInstallation).where(
                            CategoryPackInstallation.workspace_id == workspace_id,
                            CategoryPackInstallation.pack_key == "household",
                        )
                    )
                    assert installation is not None
                    assert installation.manifest_revision == old_manifest.revision

                real_operation = uuid.uuid7()
                updated = await client.post(
                    "/api/v1/metadata/category-packs/household/update",
                    headers={**headers, "Idempotency-Key": str(real_operation)},
                    json={
                        "manifest_revision": shipped.revision,
                        "manifest_digest": shipped.digest,
                        "operation_id": str(real_operation),
                        "dry_run": False,
                    },
                )
                assert updated.status_code == 200, updated.text
                updated_body = updated.json()
                assert updated_body["applied"] is True
                assert [entry["stable_key"] for entry in updated_body["added"]] == [
                    "pack-household-home-maintenance"
                ]
                assert updated_body["installation"]["manifest_revision"] == shipped.revision
                assert updated_body["installation"]["manifest_digest"] == shipped.digest
                replay = await client.post(
                    "/api/v1/metadata/category-packs/household/update",
                    headers={**headers, "Idempotency-Key": str(real_operation)},
                    json={
                        "manifest_revision": shipped.revision,
                        "manifest_digest": shipped.digest,
                        "operation_id": str(real_operation),
                        "dry_run": False,
                    },
                )
                assert replay.status_code == 200, replay.text
                assert replay.json() == updated_body
                async with app.state.session_factory() as session:
                    new_category = await session.scalar(
                        select(Taxon).where(
                            Taxon.workspace_id == workspace_id,
                            Taxon.stable_key == "pack-household-home-maintenance",
                        )
                    )
                    cleaning = await session.scalar(
                        select(Taxon).where(
                            Taxon.workspace_id == workspace_id,
                            Taxon.stable_key == "pack-household-cleaning",
                        )
                    )
                    bedding = await session.scalar(
                        select(Taxon).where(
                            Taxon.workspace_id == workspace_id,
                            Taxon.stable_key == "pack-household-bedding",
                        )
                    )
                    assert new_category is not None
                    assert new_category.id == category_pack_category_id(
                        workspace_id, shipped, "pack-household-home-maintenance"
                    )
                    assert cleaning is not None
                    assert cleaning.display_name == "Renamed cleaning"
                    assert bedding is not None and bedding.archived_at is not None
                    audit = await session.scalar(
                        select(AuditEvent.id).where(
                            AuditEvent.workspace_id == workspace_id,
                            AuditEvent.action == "category_pack.updated",
                        )
                    )
                    assert audit is not None

                after_preview = await client.get(
                    "/api/v1/metadata/category-packs/household/preview"
                )
                assert after_preview.status_code == 200, after_preview.text
                assert not any(
                    conflict["reason"] == "installed_manifest_mismatch"
                    for conflict in after_preview.json()["conflicts"]
                )
                packs = await client.get("/api/v1/metadata/category-packs")
                household = next(pack for pack in packs.json() if pack["key"] == "household")
                assert household["installation"]["manifest_revision"] == shipped.revision

                not_installed_operation = uuid.uuid7()
                not_installed = await client.post(
                    "/api/v1/metadata/category-packs/tools/update",
                    headers={**headers, "Idempotency-Key": str(not_installed_operation)},
                    json={
                        "operation_id": str(not_installed_operation),
                        "dry_run": True,
                    },
                )
                assert not_installed.status_code == 409, not_installed.text
                assert not_installed.json()["detail"]["code"] == "category_pack_state_conflict"
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_category_pack_remove_and_reinstall_restores_only_pack_removals(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("category-pack-remove-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, bootstrap = await _bootstrap(client)
                workspace_id = uuid.UUID(str(bootstrap["workspace"]["id"]))
                pack = await _household_pack(client)
                assert (
                    await _import_household(client, headers=headers, pack=pack)
                ).status_code == 200
                node = await client.post(
                    "/api/v1/nodes",
                    headers=headers,
                    json={
                        "id": str(uuid.uuid7()),
                        "operation_id": str(uuid.uuid7()),
                        "kind_key": "item",
                        "provisional_name": "Category pack usage",
                    },
                )
                assert node.status_code == 201, node.text
                async with app.state.session_factory() as session:
                    by_key = {
                        category.stable_key: category
                        for category in (
                            await session.scalars(
                                select(Taxon).where(Taxon.workspace_id == workspace_id)
                            )
                        ).all()
                    }
                cleaning_id = str(by_key["pack-household-cleaning"].id)
                bedding_id = str(by_key["pack-household-bedding"].id)
                laundry_id = str(by_key["pack-household-laundry"].id)
                assigned = await client.put(
                    f"/api/v1/nodes/{node.json()['id']}/taxons/{cleaning_id}",
                    headers=headers,
                    json={"expected_version": node.json()["version"]},
                )
                assert assigned.status_code == 200, assigned.text
                custom_child = await client.post(
                    "/api/v1/metadata/categories",
                    headers=headers,
                    json={
                        "parent_id": bedding_id,
                        "stable_key": "user-bedding-child",
                        "display_name": "Pillowcases",
                    },
                )
                assert custom_child.status_code == 201, custom_child.text
                archived_laundry = await client.post(
                    f"/api/v1/metadata/categories/{laundry_id}/archive",
                    headers=headers,
                    json={"expected_revision": 1},
                )
                assert archived_laundry.status_code == 200, archived_laundry.text
                async with app.state.session_factory() as session:
                    laundry = await session.get(Taxon, uuid.UUID(laundry_id))
                    assert laundry is not None
                    original_laundry_archive_id = laundry.archive_operation_id
                    assert original_laundry_archive_id is not None

                dry_operation = uuid.uuid7()
                preview = await client.post(
                    "/api/v1/metadata/category-packs/household/remove",
                    headers={**headers, "Idempotency-Key": str(dry_operation)},
                    json={"operation_id": str(dry_operation), "dry_run": True},
                )
                assert preview.status_code == 200, preview.text
                preview_body = preview.json()
                assert preview_body["dry_run"] is True
                assert preview_body["applied"] is False
                assert preview_body["installed"] is True
                archived_keys = {entry["stable_key"] for entry in preview_body["archived"]}
                assert archived_keys == {
                    "pack-household-bathroom",
                    "pack-household-furniture",
                    "pack-household-decor",
                    "pack-household-storage",
                    "pack-household-home-maintenance",
                }
                kept = {entry["stable_key"]: entry for entry in preview_body["kept"]}
                assert kept["pack-household-cleaning"]["reason"] == "in_use"
                assert kept["pack-household-cleaning"]["count"] == 1
                assert kept["pack-household-bedding"]["reason"] == "active_subcategory"
                assert kept["pack-household-bedding"]["count"] == 1
                assert kept["pack-household-laundry"]["reason"] == "already_archived"
                async with app.state.session_factory() as session:
                    still_active = await session.scalars(
                        select(Taxon).where(
                            Taxon.workspace_id == workspace_id,
                            Taxon.stable_key.in_(archived_keys),
                            Taxon.archived_at.is_(None),
                        )
                    )
                    assert len(list(still_active)) == len(archived_keys)

                real_operation = uuid.uuid7()
                removed = await client.post(
                    "/api/v1/metadata/category-packs/household/remove",
                    headers={**headers, "Idempotency-Key": str(real_operation)},
                    json={"operation_id": str(real_operation), "dry_run": False},
                )
                assert removed.status_code == 200, removed.text
                removed_body = removed.json()
                assert removed_body["applied"] is True
                assert removed_body["installed"] is False
                assert removed_body["installation"] is None
                async with app.state.session_factory() as session:
                    archived_rows = {
                        category.stable_key: category
                        for category in (
                            await session.scalars(
                                select(Taxon).where(
                                    Taxon.workspace_id == workspace_id,
                                    Taxon.stable_key.in_(archived_keys),
                                )
                            )
                        ).all()
                    }
                    assert all(row.archived_at is not None for row in archived_rows.values())
                    laundry = await session.get(Taxon, uuid.UUID(laundry_id))
                    assert laundry is not None
                    assert laundry.archived_at is not None
                    assert laundry.archive_operation_id == original_laundry_archive_id
                packs = await client.get("/api/v1/metadata/category-packs")
                household = next(pack for pack in packs.json() if pack["key"] == "household")
                assert household["installation"] is None
                reinstall_preview = await client.get(
                    "/api/v1/metadata/category-packs/household/preview"
                )
                assert reinstall_preview.status_code == 200, reinstall_preview.text
                assert reinstall_preview.json()["can_import"] is True
                actions = {
                    entry["stable_key"]: entry["action"]
                    for entry in reinstall_preview.json()["entries"]
                }
                assert {key for key, action in actions.items() if action == "restore"} == (
                    archived_keys
                )
                assert actions["pack-household-laundry"] == "leave_archived"
                assert actions["pack-household-cleaning"] == "reuse"

                reinstall_operation = uuid.uuid7()
                reinstalled = await _import_household(
                    client,
                    headers=headers,
                    pack=pack,
                    operation_id=reinstall_operation,
                )
                assert reinstalled.status_code == 200, reinstalled.text
                reinstalled_body = reinstalled.json()
                assert reinstalled_body["outcome"] == "imported"
                assert set(reinstalled_body["restored_category_ids"]) == {
                    str(by_key[key].id) for key in archived_keys
                }
                assert reinstalled_body["left_archived_category_ids"] == [laundry_id]
                async with app.state.session_factory() as session:
                    restored_rows = list(
                        await session.scalars(
                            select(Taxon).where(
                                Taxon.workspace_id == workspace_id,
                                Taxon.stable_key.in_(archived_keys),
                            )
                        )
                    )
                    assert all(row.archived_at is None for row in restored_rows)
                    laundry = await session.get(Taxon, uuid.UUID(laundry_id))
                    assert laundry is not None
                    assert laundry.archived_at is not None
                    assert laundry.archive_operation_id == original_laundry_archive_id
                packs_after = await client.get("/api/v1/metadata/category-packs")
                household_after = next(
                    pack for pack in packs_after.json() if pack["key"] == "household"
                )
                assert household_after["installation"] is not None
                assert (
                    household_after["installation"]["manifest_revision"]
                    == pack["manifest_revision"]
                )
                remove_operation = uuid.uuid7()
                remove_again = await client.post(
                    "/api/v1/metadata/category-packs/tools/remove",
                    headers={**headers, "Idempotency-Key": str(remove_operation)},
                    json={"operation_id": str(remove_operation), "dry_run": True},
                )
                assert remove_again.status_code == 409, remove_again.text
                assert remove_again.json()["detail"]["code"] == "category_pack_state_conflict"
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_category_pack_remove_keeps_what_views_and_corrections_need_and_applies_only_its_plan(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("category-pack-indirect-use-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, bootstrap = await _bootstrap(client)
                workspace_id = uuid.UUID(str(bootstrap["workspace"]["id"]))
                pack = await _household_pack(client)
                assert (
                    await _import_household(client, headers=headers, pack=pack)
                ).status_code == 200
                categories = {
                    category["stable_key"]: category
                    for category in (await client.get("/api/v1/metadata/categories")).json()
                }

                async def remove(**body: object) -> httpx.Response:
                    operation_id = str(uuid.uuid7())
                    return await client.post(
                        "/api/v1/metadata/category-packs/household/remove",
                        headers={**headers, "Idempotency-Key": operation_id},
                        json={"operation_id": operation_id, **body},
                    )

                before = await remove(dry_run=True)
                assert before.status_code == 200, before.text
                view = await client.post(
                    "/api/v1/catalogue/views",
                    headers=headers,
                    json={
                        "name": "Laundry",
                        "query": {"category_id": categories["pack-household-laundry"]["id"]},
                    },
                )
                assert view.status_code == 201, view.text
                changed = await remove(dry_run=False, plan_digest=before.json()["plan_digest"])
                assert changed.status_code == 409, changed.text
                assert changed.json()["detail"]["code"] == "category_pack_plan_changed"

                async with app.state.session_factory() as session:
                    # Only the pending candidate matters here, not the run it came from.
                    await session.execute(text("SET LOCAL session_replication_role = replica"))
                    session.add(
                        NodeReclassificationSet(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            node_id=uuid.uuid7(),
                            source_observation_id=uuid.uuid7(),
                            processing_run_id=uuid.uuid7(),
                            profile_revision_id=uuid.uuid7(),
                            requested_by_account_id=uuid.uuid7(),
                            idempotency_key="pending-correction",
                            state="proposed",
                            evidence_manifest={},
                            baseline_node_version=1,
                            baseline_snapshot={},
                            baseline_digest="0" * 64,
                            candidate_snapshot={
                                "categories": [
                                    {"category_id": categories["pack-household-decor"]["id"]}
                                ]
                            },
                            validation_report={},
                            resolution={},
                        )
                    )
                    await session.commit()

                shown = (await remove(dry_run=True)).json()
                kept = {entry["stable_key"]: entry["reason"] for entry in shown["kept"]}
                assert kept == {
                    "pack-household-laundry": "in_saved_view",
                    "pack-household-decor": "in_proposed_correction",
                }
                applied = await remove(dry_run=False, plan_digest=shown["plan_digest"])
                assert applied.status_code == 200, applied.text
                assert applied.json()["archived"] == shown["archived"]
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_category_pack_can_be_imported_again_after_its_parent_was_archived(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("category-pack-archived-parent-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, _ = await _bootstrap(client)
                packs = (await client.get("/api/v1/metadata/category-packs")).json()
                pack = next(value for value in packs if value["key"] == "documents")

                async def change(path: str, **body: object) -> httpx.Response:
                    operation_id = uuid.uuid7()
                    return await client.post(
                        f"/api/v1/metadata/category-packs/documents/{path}",
                        headers={**headers, "Idempotency-Key": str(operation_id)},
                        json={**_import_payload(pack, operation_id), **body},
                    )

                assert (await change("import")).status_code == 200
                root = next(
                    category
                    for category in (await client.get("/api/v1/metadata/categories")).json()
                    if category["stable_key"] == "pack-documents-documents"
                )
                archived = await client.post(
                    f"/api/v1/metadata/categories/{root['id']}/archive",
                    headers=headers,
                    json={"expected_revision": root["revision"]},
                )
                assert archived.status_code == 200, archived.text
                removed = await change("remove")
                assert removed.status_code == 200, removed.text
                assert removed.json()["archived"] == []

                preview = (
                    await client.get("/api/v1/metadata/category-packs/documents/preview")
                ).json()
                assert preview["can_import"] is True, preview["conflicts"]
                assert {entry["action"] for entry in preview["entries"]} == {"leave_archived"}
                again = await change("import")
                assert again.status_code == 200, again.text
                assert again.json()["restored_category_ids"] == []
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_category_pack_remove_keeps_parent_for_pack_child_and_checks_roles_and_workspace(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("category-pack-remove-parent-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, bootstrap = await _bootstrap(client)
                workspace_id = uuid.UUID(str(bootstrap["workspace"]["id"]))
                owner_id = uuid.UUID(str(bootstrap["account"]["id"]))
                packs = await client.get("/api/v1/metadata/category-packs")
                documents_pack = next(pack for pack in packs.json() if pack["key"] == "documents")
                operation_id = uuid.uuid7()
                imported = await client.post(
                    "/api/v1/metadata/category-packs/documents/import",
                    headers={**headers, "Idempotency-Key": str(operation_id)},
                    json=_import_payload(documents_pack, operation_id),
                )
                assert imported.status_code == 200, imported.text
                async with app.state.session_factory() as session:
                    by_key = {
                        category.stable_key: category
                        for category in (
                            await session.scalars(
                                select(Taxon).where(Taxon.workspace_id == workspace_id)
                            )
                        ).all()
                    }
                bills_id = str(by_key["pack-documents-bills"].id)
                node = await client.post(
                    "/api/v1/nodes",
                    headers=headers,
                    json={
                        "id": str(uuid.uuid7()),
                        "operation_id": str(uuid.uuid7()),
                        "kind_key": "item",
                        "provisional_name": "Document pack usage",
                    },
                )
                assert node.status_code == 201, node.text
                assigned = await client.put(
                    f"/api/v1/nodes/{node.json()['id']}/taxons/{bills_id}",
                    headers=headers,
                    json={"expected_version": node.json()["version"]},
                )
                assert assigned.status_code == 200, assigned.text
                dry_operation = uuid.uuid7()
                preview = await client.post(
                    "/api/v1/metadata/category-packs/documents/remove",
                    headers={**headers, "Idempotency-Key": str(dry_operation)},
                    json={"operation_id": str(dry_operation), "dry_run": True},
                )
                assert preview.status_code == 200, preview.text
                kept = {entry["stable_key"]: entry for entry in preview.json()["kept"]}
                assert kept["pack-documents-bills"]["reason"] == "in_use"
                assert kept["pack-documents-bills"]["count"] == 1
                assert kept["pack-documents-documents"]["reason"] == "active_subcategory"
                assert kept["pack-documents-documents"]["count"] == 1
                assert len(preview.json()["archived"]) == 8

                member_workspace = await _workspace(
                    app, owner_id=owner_id, role="member", suffix="remove-member"
                )
                other_workspace = await _workspace(
                    app, owner_id=owner_id, role="owner", suffix="remove-other"
                )
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as member:
                member_headers = await _login_workspace(
                    member, workspace_slug=member_workspace.slug
                )
                for path, payload in (
                    (
                        "/api/v1/metadata/category-packs/documents/update",
                        {"operation_id": str(uuid.uuid7()), "dry_run": True},
                    ),
                    (
                        "/api/v1/metadata/category-packs/documents/remove",
                        {"operation_id": str(uuid.uuid7()), "dry_run": True},
                    ),
                ):
                    op = uuid.UUID(payload["operation_id"])
                    response = await member.post(
                        path,
                        headers={**member_headers, "Idempotency-Key": str(op)},
                        json=payload,
                    )
                    assert response.status_code == 403, response.text
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as other:
                other_headers = await _login_workspace(other, workspace_slug=other_workspace.slug)
                other_packs = await other.get("/api/v1/metadata/category-packs")
                other_documents = next(
                    pack for pack in other_packs.json() if pack["key"] == "documents"
                )
                assert other_documents["installation"] is None
                other_preview = await other.get("/api/v1/metadata/category-packs/documents/preview")
                assert other_preview.status_code == 200, other_preview.text
                assert other_preview.json()["installed"] is False
                other_operation = uuid.uuid7()
                foreign_remove = await other.post(
                    "/api/v1/metadata/category-packs/documents/remove",
                    headers={**other_headers, "Idempotency-Key": str(other_operation)},
                    json={"operation_id": str(other_operation), "dry_run": True},
                )
                assert foreign_remove.status_code == 409, foreign_remove.text
                assert foreign_remove.json()["detail"]["code"] == "category_pack_state_conflict"
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_category_pack_remove_and_update_roles_allow_admin(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("category-pack-admin-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as owner:
                _headers, bootstrap = await _bootstrap(owner)
                owner_id = uuid.UUID(str(bootstrap["account"]["id"]))
                admin_workspace = await _workspace(
                    app, owner_id=owner_id, role="admin", suffix="admin-ops"
                )
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as admin:
                admin_headers = await _login_workspace(admin, workspace_slug=admin_workspace.slug)
                pack = await _household_pack(admin)
                assert (
                    await _import_household(admin, headers=admin_headers, pack=pack)
                ).status_code == 200
                remove_operation = uuid.uuid7()
                removed = await admin.post(
                    "/api/v1/metadata/category-packs/household/remove",
                    headers={**admin_headers, "Idempotency-Key": str(remove_operation)},
                    json={"operation_id": str(remove_operation), "dry_run": False},
                )
                assert removed.status_code == 200, removed.text
                reinstall = await _import_household(admin, headers=admin_headers, pack=pack)
                assert reinstall.status_code == 200, reinstall.text
                update_operation = uuid.uuid7()
                updated = await admin.post(
                    "/api/v1/metadata/category-packs/household/update",
                    headers={**admin_headers, "Idempotency-Key": str(update_operation)},
                    json={
                        "operation_id": str(update_operation),
                        "dry_run": True,
                    },
                )
                assert updated.status_code == 200, updated.text
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_category_pack_workspace_isolation_concurrency_and_assignment(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("category-pack-concurrency-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with (
                httpx.AsyncClient(transport=transport, base_url="http://test") as first,
                httpx.AsyncClient(transport=transport, base_url="http://test") as second,
            ):
                first_headers, bootstrap = await _bootstrap(first)
                workspace_id = uuid.UUID(str(bootstrap["workspace"]["id"]))
                second_headers = await _login_workspace(
                    second, workspace_slug=str(bootstrap["workspace"]["slug"])
                )
                pack = await _household_pack(first)
                responses = await asyncio.gather(
                    _import_household(first, headers=first_headers, pack=pack),
                    _import_household(second, headers=second_headers, pack=pack),
                )
                assert {response.status_code for response in responses} == {200}
                assert {response.json()["outcome"] for response in responses} == {
                    "imported",
                    "noop",
                }
                assert await _workspace_pack_counts(app, workspace_id) == (1, 1, 8)
                imported = next(
                    response.json()
                    for response in responses
                    if response.json()["outcome"] == "imported"
                )
                category_id = imported["created_category_ids"][0]
                node_id = uuid.uuid7()
                node = await first.post(
                    "/api/v1/nodes",
                    headers=first_headers,
                    json={
                        "id": str(node_id),
                        "operation_id": str(uuid.uuid7()),
                        "kind_key": "item",
                        "provisional_name": "Imported category evidence",
                    },
                )
                assert node.status_code == 201, node.text
                assigned = await first.put(
                    f"/api/v1/nodes/{node_id}/taxons/{category_id}",
                    headers=first_headers,
                    json={"expected_version": node.json()["version"]},
                )
                assert assigned.status_code == 200, assigned.text
                found = await first.get("/api/v1/catalogue", params={"category_id": category_id})
                assert found.status_code == 200, found.text
                assert str(node_id) in {row["id"] for row in found.json()["results"]}
                async with app.state.session_factory() as session:
                    imported_category = await session.get(Taxon, uuid.UUID(category_id))
                    assert imported_category is not None
                    assert imported_category.origin == "user"
                    assignment = await session.scalar(
                        select(NodeTaxonValue).where(
                            NodeTaxonValue.workspace_id == workspace_id,
                            NodeTaxonValue.node_id == node_id,
                            NodeTaxonValue.taxon_id == uuid.UUID(category_id),
                            NodeTaxonValue.is_current.is_(True),
                        )
                    )
                    assert assignment is not None
                    assert assignment.source_kind == "user"

                owner_id = uuid.UUID(str(bootstrap["account"]["id"]))
                other_workspace = await _workspace(
                    app, owner_id=owner_id, role="owner", suffix="isolation"
                )
                assert await _workspace_pack_counts(app, other_workspace.id) == (0, 0, 0)
                manifest = category_pack_manifest("household")
                assert manifest is not None
                assert uuid.UUID(category_id) != category_pack_category_id(
                    other_workspace.id, manifest, manifest.entries[0].stable_key
                )
    finally:
        await _truncate()

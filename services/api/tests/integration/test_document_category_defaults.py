"""Document category defaults across bootstrap and an older-workspace pack import."""

from __future__ import annotations

import os
import uuid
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
    CategoryPackInstallation,
    NodeKind,
    Taxon,
    TaxonAttribute,
    Workspace,
    WorkspaceMember,
)
from pandary.domain.category_packs import category_pack_manifest
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
OWNER_EMAIL = "document-categories@example.test"
OWNER_PASSWORD = "document category test password"
ROOT_KEY = "pack-documents-documents"
INVOICE_KEY = "pack-documents-invoices"
ROOT_FIELDS = {"document_date", "issuer", "reference"}
INVOICE_FIELDS = {"invoice_number", "due_date", "total", "currency"}

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None or os.environ.get("PANDARY_DISPOSABLE_DATABASE") != "yes",
        reason="A marked disposable Pandary database is required",
    ),
]


async def _truncate() -> None:
    assert DATABASE_URL is not None
    assert os.environ.get("PANDARY_DISPOSABLE_DATABASE") == "yes"
    assert os.environ.get("PANDARY_DATABASE_URL") == DATABASE_URL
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
            "workspace_name": "Document category defaults",
        },
    )
    assert response.status_code == 201, response.text
    body = cast(dict[str, Any], response.json())
    return {"X-CSRF-Token": body["csrf_token"]}, body


async def _old_workspace(
    app: FastAPI,
    *,
    owner_id: uuid.UUID,
    slug: str,
    reused_custom_root: bool = False,
) -> tuple[uuid.UUID, uuid.UUID | None]:
    """Only rows an old workspace needs to sign in and import a pack."""
    workspace_id = uuid.uuid7()
    root_id = uuid.uuid7() if reused_custom_root else None
    async with app.state.session_factory() as session:
        session.add(
            Workspace(
                id=workspace_id,
                owner_account_id=owner_id,
                name=f"Old document workspace {slug}",
                slug=f"old-documents-{slug}",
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
        session.add(
            NodeKind(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                stable_key="document",
                display_name="Document",
                is_system=True,
            )
        )
        if root_id is not None:
            session.add(
                Taxon(
                    id=root_id,
                    workspace_id=workspace_id,
                    stable_key=ROOT_KEY,
                    display_name="Documents",
                    normalized_name="documents",
                    revision=2,
                    origin="user",
                    governance_state="governed",
                )
            )
        await session.commit()
    return workspace_id, root_id


async def _login(client: httpx.AsyncClient, slug: str) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/login",
        json={
            "email": OWNER_EMAIL,
            "password": OWNER_PASSWORD,
            "workspace_slug": f"old-documents-{slug}",
        },
    )
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}


async def _properties(client: httpx.AsyncClient, category_id: uuid.UUID) -> dict[str, Any]:
    response = await client.get(f"/api/v1/metadata/categories/{category_id}/properties")
    assert response.status_code == 200, response.text
    return cast(dict[str, Any], response.json())


async def _document_pack(client: httpx.AsyncClient) -> dict[str, Any]:
    response = await client.get("/api/v1/metadata/category-packs")
    assert response.status_code == 200, response.text
    return next(pack for pack in response.json() if pack["key"] == "documents")


async def _import_documents(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    pack: dict[str, Any],
    operation_id: uuid.UUID,
) -> httpx.Response:
    return await client.post(
        "/api/v1/metadata/category-packs/documents/import",
        headers={**headers, "Idempotency-Key": str(operation_id)},
        json={
            "manifest_revision": pack["manifest_revision"],
            "manifest_digest": pack["manifest_digest"],
            "operation_id": str(operation_id),
        },
    )


async def _pack_counts(app: FastAPI, workspace_id: uuid.UUID) -> tuple[int, int, int]:
    async with app.state.session_factory() as session:
        installations = int(
            await session.scalar(
                select(func.count(CategoryPackInstallation.id)).where(
                    CategoryPackInstallation.workspace_id == workspace_id,
                    CategoryPackInstallation.pack_key == "documents",
                )
            )
            or 0
        )
        categories = int(
            await session.scalar(
                select(func.count(Taxon.id)).where(
                    Taxon.workspace_id == workspace_id,
                    Taxon.stable_key.like("pack-documents-%"),
                )
            )
            or 0
        )
        links = int(
            await session.scalar(
                select(func.count(TaxonAttribute.taxon_id)).where(
                    TaxonAttribute.workspace_id == workspace_id
                )
            )
            or 0
        )
    return installations, categories, links


@pytest.mark.asyncio
async def test_new_workspace_bootstrap_seeds_document_categories_and_properties(
    tmp_path: Path,
) -> None:
    await _truncate()
    assert DATABASE_URL is not None
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("document-category-bootstrap-secret"),
        )
    )
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            _headers, bootstrap = await _bootstrap(client)
            workspace_id = uuid.UUID(str(bootstrap["workspace"]["id"]))
            manifest = category_pack_manifest("documents")
            assert manifest is not None and len(manifest.entries) == 10
            async with app.state.session_factory() as session:
                kind = await session.scalar(
                    select(NodeKind).where(
                        NodeKind.workspace_id == workspace_id,
                        NodeKind.stable_key == "document",
                    )
                )
                assert kind is not None and kind.is_system is True
                categories = list(
                    await session.scalars(
                        select(Taxon).where(
                            Taxon.workspace_id == workspace_id,
                            Taxon.stable_key.like("pack-documents-%"),
                        )
                    )
                )
                assert {category.stable_key for category in categories} == {
                    entry.stable_key for entry in manifest.entries
                }
                by_key = {category.stable_key: category for category in categories}
                root = by_key[ROOT_KEY]
                assert root.parent_id is None and root.origin == "seed"
                assert (
                    len([category for category in categories if category.parent_id == root.id]) == 9
                )
            root_properties = await _properties(client, root.id)
            assert {field["key"] for field in root_properties["properties"]} == ROOT_FIELDS
            invoice_properties = await _properties(client, by_key[INVOICE_KEY].id)
            properties = {field["key"]: field for field in invoice_properties["properties"]}
            assert set(properties) == ROOT_FIELDS | INVOICE_FIELDS
            assert {properties[key]["from_category_id"] for key in ROOT_FIELDS} == {str(root.id)}
            assert {properties[key]["from_category_id"] for key in INVOICE_FIELDS} == {
                str(by_key[INVOICE_KEY].id)
            }
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_old_workspace_document_pack_import_only_seeds_fresh_category_policies(
    tmp_path: Path,
) -> None:
    await _truncate()
    assert DATABASE_URL is not None
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("document-category-import-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as owner:
                _headers, bootstrap = await _bootstrap(owner)
                owner_id = uuid.UUID(str(bootstrap["account"]["id"]))
                pack = await _document_pack(owner)
                fresh_workspace_id, _ = await _old_workspace(app, owner_id=owner_id, slug="fresh")
                custom_workspace_id, custom_root_id = await _old_workspace(
                    app, owner_id=owner_id, slug="custom", reused_custom_root=True
                )
                assert custom_root_id is not None

            async with httpx.AsyncClient(transport=transport, base_url="http://test") as fresh:
                headers = await _login(fresh, "fresh")
                preview = await fresh.get("/api/v1/metadata/category-packs/documents/preview")
                assert preview.status_code == 200, preview.text
                assert preview.json()["can_import"] is True
                assert {entry["action"] for entry in preview.json()["entries"]} == {"create"}
                operation_id = uuid.uuid7()
                imported = await _import_documents(fresh, headers, pack, operation_id)
                assert imported.status_code == 200, imported.text
                assert len(imported.json()["created_category_ids"]) == 10
                assert await _pack_counts(app, fresh_workspace_id) == (1, 10, 11)
                async with app.state.session_factory() as session:
                    root = await session.scalar(
                        select(Taxon).where(
                            Taxon.workspace_id == fresh_workspace_id,
                            Taxon.stable_key == ROOT_KEY,
                        )
                    )
                    invoice = await session.scalar(
                        select(Taxon).where(
                            Taxon.workspace_id == fresh_workspace_id,
                            Taxon.stable_key == INVOICE_KEY,
                        )
                    )
                    assert root is not None and invoice is not None
                assert {
                    field["key"] for field in (await _properties(fresh, root.id))["properties"]
                } == ROOT_FIELDS
                assert {
                    field["key"] for field in (await _properties(fresh, invoice.id))["properties"]
                } == ROOT_FIELDS | INVOICE_FIELDS
                replay = await _import_documents(fresh, headers, pack, operation_id)
                assert replay.status_code == 200 and replay.json() == imported.json()
                no_op = await _import_documents(fresh, headers, pack, uuid.uuid7())
                assert no_op.status_code == 200 and no_op.json()["outcome"] == "noop"
                assert await _pack_counts(app, fresh_workspace_id) == (1, 10, 11)

            async with httpx.AsyncClient(transport=transport, base_url="http://test") as custom:
                headers = await _login(custom, "custom")
                before = await _properties(custom, custom_root_id)
                assert before["category_revision"] == 2 and before["properties"] == []
                preview = await custom.get("/api/v1/metadata/category-packs/documents/preview")
                assert preview.status_code == 200, preview.text
                actions = {
                    entry["stable_key"]: entry["action"] for entry in preview.json()["entries"]
                }
                assert actions[ROOT_KEY] == "reuse"
                assert set(actions.values()) == {"reuse", "create"}
                imported = await _import_documents(custom, headers, pack, uuid.uuid7())
                assert imported.status_code == 200, imported.text
                assert imported.json()["reused_category_ids"] == [str(custom_root_id)]
                assert len(imported.json()["created_category_ids"]) == 9
                assert await _properties(custom, custom_root_id) == before
                assert await _pack_counts(app, custom_workspace_id) == (1, 10, 8)
    finally:
        await _truncate()

"""Disposable PostgreSQL acceptance for captured document evidence and review."""

from __future__ import annotations

import asyncio
import hashlib
import io
import os
import sys
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import HTTPException
from PIL import Image
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    ChangeEvent,
    DocumentRevision,
    MediaAsset,
    Node,
    ObservationMedia,
    ObservationNodeLink,
    ProcessingProfile,
    ProcessingProfileRevision,
    ProcessingRun,
    ProcessingStageRevision,
    StageRun,
)
from pandary.db.revision import EXPECTED_DATABASE_REVISION
from pandary.documents.contracts import DocumentPayload
from pandary.documents.service import (
    persist_model_revision,
    source_digest,
    source_manifest_for_node,
)
from pandary.domain.operations import enqueue_outbox
from pandary.domain.projection import project_catalogue_node
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
DISPOSABLE_DATABASE = os.environ.get("PANDARY_DISPOSABLE_DATABASE") == "yes"
_ROOT = Path(__file__).resolve().parents[4]
FIXTURE_PASSWORD = "document workflow fixture password"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None or not DISPOSABLE_DATABASE,
        reason="a marked disposable PANDARY_TEST_DATABASE_URL is required",
    ),
]


async def _new_app(tmp_path: Path, *, secret: str) -> Any:
    assert DATABASE_URL is not None and DISPOSABLE_DATABASE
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
            secret_key=SecretStr(secret),
        )
    )


async def _bootstrap(
    client: httpx.AsyncClient, *, email: str, workspace_name: str
) -> tuple[dict[str, str], uuid.UUID, uuid.UUID, str]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": email,
            "password": FIXTURE_PASSWORD,
            "workspace_name": workspace_name,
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


def _png(index: int) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (16, 12), (index * 30, 60, 120)).save(buffer, format="PNG")
    return buffer.getvalue()


async def _upload(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    data: bytes,
    *,
    ingestion_entry_id: uuid.UUID | None = None,
) -> uuid.UUID:
    created = await client.post(
        "/api/v1/media/uploads",
        headers=headers,
        json={
            "client_upload_id": str(uuid.uuid7()),
            "ingestion_entry_id": (
                str(ingestion_entry_id) if ingestion_entry_id is not None else None
            ),
            "expected_sha256": hashlib.sha256(data).hexdigest(),
            "expected_size": len(data),
            "mime_type": "image/png",
        },
    )
    assert created.status_code == 201, created.text
    committed = await client.put(
        f"/api/v1/media/uploads/{created.json()['id']}",
        headers={**headers, "Content-Type": "application/octet-stream"},
        content=data,
    )
    assert committed.status_code == 200, committed.text
    return uuid.UUID(committed.json()["media"]["id"])


async def _capture_images(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    name: str,
    count: int = 2,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, list[uuid.UUID], list[bytes]]:
    entry_id = uuid.uuid7()
    observation_id = uuid.uuid7()
    node_id = uuid.uuid7()
    batch = await client.post(
        "/api/v1/ingestion-batches",
        headers=headers,
        json={
            "id": str(uuid.uuid7()),
            "client_operation_id": str(uuid.uuid7()),
            "mode": "loose_item",
            "processing_intent": "none",
            "entries": [
                {
                    "id": str(entry_id),
                    "client_entry_id": str(uuid.uuid7()),
                    "node_id": str(node_id),
                    "observation_id": str(observation_id),
                    "kind": "photo",
                    "node_kind_key": "item",
                    "provisional_name": name,
                    "expected_upload_count": count,
                }
            ],
        },
    )
    assert batch.status_code == 201, batch.text
    assert batch.json()["entries"][0]["node_id"] == str(node_id)
    originals = [_png(index + 1) for index in range(count)]
    media_ids = [
        await _upload(client, headers, data, ingestion_entry_id=entry_id) for data in originals
    ]
    return node_id, entry_id, observation_id, media_ids, originals


async def _seed_processing_profile(
    app: Any, *, workspace_id: uuid.UUID
) -> tuple[uuid.UUID, uuid.UUID]:
    async with app.state.session_factory() as session:
        profile = ProcessingProfile(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            stable_key=f"document-workflow-{uuid.uuid7()}",
            display_name="Document workflow fixture",
        )
        session.add(profile)
        await session.flush()
        revision = ProcessingProfileRevision(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            profile_id=profile.id,
            revision=1,
            execution_mode="passive",
            execution_policy="unified",
        )
        session.add(revision)
        await session.flush()
        stage = ProcessingStageRevision(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            profile_revision_id=revision.id,
            stable_key="document-extraction",
            position=0,
            prompt_revision="fixture-v1",
            schema_revision="fixture-v1",
        )
        session.add(stage)
        await session.commit()
        return revision.id, stage.id


async def _new_processing_run(
    app: Any,
    *,
    workspace_id: uuid.UUID,
    account_id: uuid.UUID,
    observation_id: uuid.UUID,
    profile_revision_id: uuid.UUID,
    stage_revision_id: uuid.UUID,
) -> tuple[uuid.UUID, uuid.UUID]:
    run_id = uuid.uuid7()
    stage_run_id = uuid.uuid7()
    async with app.state.session_factory() as session:
        session.add(
            ProcessingRun(
                id=run_id,
                workspace_id=workspace_id,
                profile_revision_id=profile_revision_id,
                observation_id=observation_id,
                requested_by_account_id=account_id,
                idempotency_key=f"document-workflow-{uuid.uuid7()}",
                state="needs_review",
                input_manifest={},
            )
        )
        await session.flush()
        session.add(
            StageRun(
                id=stage_run_id,
                workspace_id=workspace_id,
                processing_run_id=run_id,
                stage_revision_id=stage_revision_id,
                attempt=1,
                state="needs_review",
                idempotency_key=f"document-stage-{uuid.uuid7()}",
            )
        )
        await session.commit()
    return run_id, stage_run_id


def _payload(
    manifest: list[dict[str, object]],
    *,
    first_html: str | None = None,
    second_html: str | None = None,
    total: str = "1234.50",
) -> dict[str, object]:
    page_ids = [str(page["page_id"]) for page in manifest]
    pages: list[dict[str, object]] = []
    for index, page_id in enumerate(page_ids):
        if index == 0:
            html = first_html or (
                "<h1>Invoice Café</h1>"
                "<table><caption>Line items</caption><thead><tr>"
                "<th>Item</th><th>Amount</th></tr></thead><tbody><tr>"
                '<td colspan="2" rowspan="2">Merged stainless steel</td>'
                "</tr></tbody></table>"
                "<script>hidden-script-marker</script>"
                '<img src="https://invalid.example/private" onerror="bad()">'
                '<a href="javascript:bad()" style="color:red">unsafe link</a>'
            )
        elif index == 1:
            html = second_html or "<p>Later page: latepageinvoicezebra — résumé.</p>"
        else:
            html = f"<p>Additional page {index + 1}</p>"
        pages.append(
            {
                "page_id": page_id,
                "status": "readable",
                "html": html,
                "uncertainties": [],
            }
        )
    request_body = {
        "schema": "pandary.document.v1",
        "pages": pages,
        "metadata": {
            "total": {"value": total, "source_page_ids": [page_ids[-1]]},
            "reference": {"value": "INV-0042", "source_page_ids": [page_ids[0]]},
        },
    }
    return DocumentPayload.model_validate(request_body).model_dump(mode="json", by_alias=True)


async def _persist_model_run(
    app: Any,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    run_id: uuid.UUID,
    stage_run_id: uuid.UUID,
    manifest: list[dict[str, object]],
    payload: dict[str, object],
) -> uuid.UUID:
    expected_digest = source_digest(manifest)
    async with app.state.session_factory() as session:
        prior = await session.scalar(
            select(DocumentRevision.id).where(
                DocumentRevision.workspace_id == workspace_id,
                DocumentRevision.processing_run_id == run_id,
            )
        )
        revision = await persist_model_revision(
            session,
            workspace_id,
            node_id,
            run_id,
            stage_run_id,
            manifest,
            payload,
            expected_digest,
        )
        revision_id = revision.id
        if prior is None:
            node = await session.scalar(
                select(Node)
                .where(Node.workspace_id == workspace_id, Node.id == node_id)
                .with_for_update()
            )
            assert node is not None
            node.version += 1
            node.record_state = "needs_review"
            operation_id = uuid.uuid7()
            session.add(
                ChangeEvent(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    entity_type="node",
                    entity_id=node.id,
                    operation="document_revision_proposed",
                    entity_version=node.version,
                    changed_fields={"processing_run_id": str(run_id)},
                    operation_id=operation_id,
                )
            )
            enqueue_outbox(
                session,
                workspace_id=workspace_id,
                event_key=f"node:{node.id}:document:{run_id}:project:{node.version}",
                topic="catalogue.project",
                aggregate_type="node",
                aggregate_id=node.id,
                payload={"node_id": str(node.id), "source_version": node.version},
                priority=20,
            )
            await session.flush()
            await project_catalogue_node(
                session,
                workspace_id=workspace_id,
                node_id=node.id,
                source_version=node.version,
            )
        await session.commit()
        return revision_id


async def _manifest(
    app: Any, *, workspace_id: uuid.UUID, node_id: uuid.UUID
) -> list[dict[str, object]]:
    async with app.state.session_factory() as session:
        return await source_manifest_for_node(session, workspace_id, node_id)


async def _revision_count(app: Any, *, workspace_id: uuid.UUID, node_id: uuid.UUID) -> int:
    async with app.state.session_factory() as session:
        return int(
            await session.scalar(
                select(func.count(DocumentRevision.id)).where(
                    DocumentRevision.workspace_id == workspace_id,
                    DocumentRevision.node_id == node_id,
                )
            )
            or 0
        )


@pytest.mark.asyncio
async def test_document_capture_review_export_and_search_preserve_original_bytes(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None and DISPOSABLE_DATABASE
    app = await _new_app(tmp_path, secret="document-capture-review-secret")
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        headers, workspace_id, account_id, _slug = await _bootstrap(
            client, email="document-capture@example.test", workspace_name="Document capture"
        )
        node_id, _entry_id, observation_id, media_ids, original_bytes = await _capture_images(
            client, headers, name="Captured invoice"
        )
        profile_revision_id, stage_revision_id = await _seed_processing_profile(
            app, workspace_id=workspace_id
        )
        run_id, stage_run_id = await _new_processing_run(
            app,
            workspace_id=workspace_id,
            account_id=account_id,
            observation_id=observation_id,
            profile_revision_id=profile_revision_id,
            stage_revision_id=stage_revision_id,
        )
        manifest = await _manifest(app, workspace_id=workspace_id, node_id=node_id)
        assert [str(page["media_asset_id"]) for page in manifest] == [
            str(media_id) for media_id in media_ids
        ]
        assert len(manifest) == 2
        revision_id = await _persist_model_run(
            app,
            workspace_id=workspace_id,
            node_id=node_id,
            run_id=run_id,
            stage_run_id=stage_run_id,
            manifest=manifest,
            payload=_payload(manifest),
        )

        detail = await client.get(f"/api/v1/nodes/{node_id}")
        assert detail.status_code == 200, detail.text
        document = detail.json()["document"]
        assert document["current"]["id"] == str(revision_id)
        assert document["current"]["review_state"] == "proposed"
        assert document["current"]["is_current"] is True
        assert document["current"]["metadata"]["total"]["value"] == "1234.50"
        assert document["current"]["metadata"]["reference"]["value"] == "INV-0042"
        assert "Café" in document["current"]["plain_text"]
        assert "latepageinvoicezebra" in document["current"]["plain_text"]
        assert [
            {key: value for key, value in page.items() if value is not None}
            for page in document["current"]["source_manifest"]
        ] == manifest

        inbox = await client.get("/api/v1/review", params={"node_id": str(node_id)})
        assert inbox.status_code == 200, inbox.text
        assert any(
            proposal["subject_type"] == "document"
            and proposal["value"]["revision_id"] == str(revision_id)
            for proposal in inbox.json()["proposals"]
        )
        accepted = await client.post(
            f"/api/v1/review/{revision_id}/decide",
            headers=headers,
            json={
                "operation_id": str(uuid.uuid7()),
                "subject_type": "document",
                "decision": "accept",
            },
        )
        assert accepted.status_code == 200, accepted.text
        accepted_body = accepted.json()
        assert accepted_body["kind"]["key"] == "document"
        assert accepted_body["document"]["current"]["id"] == str(revision_id)
        assert accepted_body["document"]["current"]["review_state"] == "accepted"
        assert accepted_body["document"]["current"]["is_current"] is True

        search = await client.get("/api/v1/catalogue", params={"q": "latepageinvoicezebra"})
        assert search.status_code == 200, search.text
        assert str(node_id) in {result["id"] for result in search.json()["results"]}

        exported = await client.get(
            f"/api/v1/nodes/{node_id}/document-revisions/{revision_id}/export",
            params={"format": "html"},
        )
        assert exported.status_code == 200, exported.text
        assert exported.headers["X-Content-Type-Options"] == "nosniff"
        exported_html = exported.text.casefold()
        assert "<table" in exported_html and 'colspan="2"' in exported_html
        assert 'rowspan="2"' in exported_html
        for unsafe_marker in (
            "<script",
            "hidden-script-marker",
            "<img",
            "https://invalid.example",
            "onerror=",
            "href=",
            "javascript:",
            "style=",
        ):
            assert unsafe_marker not in exported_html

        for media_id, original in zip(media_ids, original_bytes, strict=True):
            raw = await client.get(f"/api/v1/media/assets/{media_id}")
            assert raw.status_code == 200, raw.text
            assert raw.content == original

        async with app.state.session_factory() as session:
            origin = await session.scalar(
                select(ObservationNodeLink).where(
                    ObservationNodeLink.workspace_id == workspace_id,
                    ObservationNodeLink.observation_id == observation_id,
                    ObservationNodeLink.node_id == node_id,
                )
            )
            attached_originals = list(
                (
                    await session.scalars(
                        select(ObservationMedia).where(
                            ObservationMedia.workspace_id == workspace_id,
                            ObservationMedia.observation_id == observation_id,
                        )
                    )
                ).all()
            )
            assert origin is not None
            assert (origin.role, origin.source_kind) == ("origin", "capture")
            assert {media.media_asset_id for media in attached_originals} == set(media_ids)


@pytest.mark.asyncio
async def test_document_correction_idempotency_and_new_model_proposal_do_not_replace_edited(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None and DISPOSABLE_DATABASE
    app = await _new_app(tmp_path, secret="document-correction-idempotency-secret")
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        headers, workspace_id, account_id, _slug = await _bootstrap(
            client, email="document-correction@example.test", workspace_name="Document edits"
        )
        node_id, _entry_id, observation_id, _media_ids, _originals = await _capture_images(
            client, headers, name="Invoice correction fixture"
        )
        profile_revision_id, stage_revision_id = await _seed_processing_profile(
            app, workspace_id=workspace_id
        )
        manifest = await _manifest(app, workspace_id=workspace_id, node_id=node_id)
        run_id, stage_run_id = await _new_processing_run(
            app,
            workspace_id=workspace_id,
            account_id=account_id,
            observation_id=observation_id,
            profile_revision_id=profile_revision_id,
            stage_revision_id=stage_revision_id,
        )
        first_revision_id = await _persist_model_run(
            app,
            workspace_id=workspace_id,
            node_id=node_id,
            run_id=run_id,
            stage_run_id=stage_run_id,
            manifest=manifest,
            payload=_payload(
                manifest,
                first_html="<p>oldqzxvplumepacket for correction</p>",
                second_html="<p>Original second page.</p>",
            ),
        )
        accepted = await client.post(
            f"/api/v1/review/{first_revision_id}/decide",
            headers=headers,
            json={
                "operation_id": str(uuid.uuid7()),
                "subject_type": "document",
                "decision": "accept",
            },
        )
        assert accepted.status_code == 200, accepted.text
        expected_version = accepted.json()["version"]
        corrected_payload = _payload(
            manifest,
            first_html="<p>Corrected invoice content.</p>",
            second_html="<h2>editedlatepagetoken — édition vérifiée.</h2>",
            total="1240.00",
        )
        operation_id = uuid.uuid7()
        correction_request = {
            "operation_id": str(operation_id),
            "expected_version": expected_version,
            "source_revision_id": str(first_revision_id),
            "payload": corrected_payload,
        }
        corrected = await client.post(
            f"/api/v1/nodes/{node_id}/document-revisions",
            headers=headers,
            json=correction_request,
        )
        assert corrected.status_code == 201, corrected.text
        corrected_body = corrected.json()
        corrected_id = corrected_body["id"]
        assert corrected_body["review_state"] == "edited"
        assert corrected_body["source_kind"] == "user"
        assert corrected_body["is_current"] is True

        replay = await client.post(
            f"/api/v1/nodes/{node_id}/document-revisions",
            headers=headers,
            json=correction_request,
        )
        assert replay.status_code == 201, replay.text
        assert replay.json() == corrected_body
        assert await _revision_count(app, workspace_id=workspace_id, node_id=node_id) == 2

        stale_correction = await client.post(
            f"/api/v1/nodes/{node_id}/document-revisions",
            headers=headers,
            json={
                **correction_request,
                "operation_id": str(uuid.uuid7()),
                "expected_version": expected_version,
            },
        )
        assert stale_correction.status_code == 409, stale_correction.text
        assert await _revision_count(app, workspace_id=workspace_id, node_id=node_id) == 2
        after_stale = await client.get(f"/api/v1/nodes/{node_id}")
        assert after_stale.status_code == 200, after_stale.text
        assert after_stale.json()["version"] == expected_version + 1
        assert after_stale.json()["document"]["current"]["id"] == corrected_id

        second_run_id, second_stage_run_id = await _new_processing_run(
            app,
            workspace_id=workspace_id,
            account_id=account_id,
            observation_id=observation_id,
            profile_revision_id=profile_revision_id,
            stage_revision_id=stage_revision_id,
        )
        model_payload = _payload(
            manifest,
            first_html="<p>newmodelproposaluniqueword</p>",
            second_html="<p>Unreviewed model page token.</p>",
        )
        proposal_id = await _persist_model_run(
            app,
            workspace_id=workspace_id,
            node_id=node_id,
            run_id=second_run_id,
            stage_run_id=second_stage_run_id,
            manifest=manifest,
            payload=model_payload,
        )
        replayed_proposal_id = await _persist_model_run(
            app,
            workspace_id=workspace_id,
            node_id=node_id,
            run_id=second_run_id,
            stage_run_id=second_stage_run_id,
            manifest=manifest,
            payload=model_payload,
        )
        assert replayed_proposal_id == proposal_id
        assert await _revision_count(app, workspace_id=workspace_id, node_id=node_id) == 3

        pending = await client.get(f"/api/v1/nodes/{node_id}/document-revisions")
        assert pending.status_code == 200, pending.text
        view = pending.json()
        assert view["current"]["id"] == corrected_id
        assert view["current"]["review_state"] == "edited"
        model_proposal = next(
            revision for revision in view["pending_revisions"] if revision["id"] == str(proposal_id)
        )
        assert model_proposal["review_state"] == "proposed"
        assert model_proposal["is_current"] is False

        rejected = await client.post(
            f"/api/v1/review/{proposal_id}/decide",
            headers=headers,
            json={
                "operation_id": str(uuid.uuid7()),
                "subject_type": "document",
                "decision": "reject",
            },
        )
        assert rejected.status_code == 200, rejected.text
        assert rejected.json()["document"]["current"]["id"] == corrected_id
        assert rejected.json()["document"]["current"]["review_state"] == "edited"
        assert await _revision_count(app, workspace_id=workspace_id, node_id=node_id) == 3

        old_search = await client.get("/api/v1/catalogue", params={"q": "oldqzxvplumepacket"})
        assert old_search.status_code == 200, old_search.text
        assert str(node_id) not in {item["id"] for item in old_search.json()["results"]}
        edited_search = await client.get("/api/v1/catalogue", params={"q": "editedlatepagetoken"})
        assert edited_search.status_code == 200, edited_search.text
        assert str(node_id) in {item["id"] for item in edited_search.json()["results"]}


@pytest.mark.asyncio
async def test_document_cross_workspace_revocation_and_frozen_source_rejections(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None and DISPOSABLE_DATABASE
    app = await _new_app(tmp_path, secret="document-source-isolation-secret")
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://test") as owner,
            httpx.AsyncClient(transport=transport, base_url="http://test") as foreign,
            httpx.AsyncClient(transport=transport, base_url="http://test") as member,
        ):
            owner_headers, workspace_id, account_id, workspace_slug = await _bootstrap(
                owner, email="document-owner@example.test", workspace_name="Document owner"
            )
            node_id, _entry_id, observation_id, media_ids, _originals = await _capture_images(
                owner, owner_headers, name="Frozen source fixture"
            )
            profile_revision_id, stage_revision_id = await _seed_processing_profile(
                app, workspace_id=workspace_id
            )
            frozen_manifest = await _manifest(app, workspace_id=workspace_id, node_id=node_id)
            original_run_id, original_stage_run_id = await _new_processing_run(
                app,
                workspace_id=workspace_id,
                account_id=account_id,
                observation_id=observation_id,
                profile_revision_id=profile_revision_id,
                stage_revision_id=stage_revision_id,
            )
            original_revision_id = await _persist_model_run(
                app,
                workspace_id=workspace_id,
                node_id=node_id,
                run_id=original_run_id,
                stage_run_id=original_stage_run_id,
                manifest=frozen_manifest,
                payload=_payload(frozen_manifest),
            )
            accepted = await owner.post(
                f"/api/v1/review/{original_revision_id}/decide",
                headers=owner_headers,
                json={
                    "operation_id": str(uuid.uuid7()),
                    "subject_type": "document",
                    "decision": "accept",
                },
            )
            assert accepted.status_code == 200, accepted.text

            foreign_workspace = await owner.post(
                "/api/v1/identity/workspaces",
                headers=owner_headers,
                json={"name": "Foreign document workspace", "slug": "foreign-document"},
            )
            assert foreign_workspace.status_code == 201, foreign_workspace.text
            foreign_login = await foreign.post(
                "/api/v1/auth/login",
                json={
                    "email": "document-owner@example.test",
                    "password": FIXTURE_PASSWORD,
                    "workspace_slug": foreign_workspace.json()["slug"],
                    "client_kind": "web",
                },
            )
            assert foreign_login.status_code == 200, foreign_login.text
            foreign_headers = {"X-CSRF-Token": foreign_login.json()["csrf_token"]}
            foreign_workspace_id = uuid.UUID(foreign_login.json()["workspace"]["id"])
            (
                foreign_node_id,
                _foreign_entry,
                _foreign_observation_id,
                _foreign_media,
                _bytes,
            ) = await _capture_images(
                foreign, foreign_headers, name="Foreign source fixture", count=1
            )
            foreign_manifest = await _manifest(
                app, workspace_id=foreign_workspace_id, node_id=foreign_node_id
            )
            foreign_detail = await foreign.get(f"/api/v1/nodes/{node_id}/document-revisions")
            assert foreign_detail.status_code == 404
            assert await _revision_count(app, workspace_id=workspace_id, node_id=node_id) == 1

            foreign_run_id, foreign_stage_run_id = await _new_processing_run(
                app,
                workspace_id=workspace_id,
                account_id=account_id,
                observation_id=observation_id,
                profile_revision_id=profile_revision_id,
                stage_revision_id=stage_revision_id,
            )
            async with app.state.session_factory() as session:
                with pytest.raises(HTTPException) as cross_workspace_source:
                    await persist_model_revision(
                        session,
                        workspace_id,
                        node_id,
                        foreign_run_id,
                        foreign_stage_run_id,
                        foreign_manifest,
                        _payload(foreign_manifest),
                        source_digest(foreign_manifest),
                    )
                assert cross_workspace_source.value.status_code == 409
                await session.rollback()
            assert await _revision_count(app, workspace_id=workspace_id, node_id=node_id) == 1

            member_created = await owner.post(
                "/api/v1/identity/members",
                headers=owner_headers,
                json={
                    "email": "document-member@example.test",
                    "temporary_password": "document member fixture password",
                    "role": "member",
                    "must_change_password": False,
                },
            )
            assert member_created.status_code == 201, member_created.text
            member_login = await member.post(
                "/api/v1/auth/login",
                json={
                    "email": "document-member@example.test",
                    "password": "document member fixture password",
                    "workspace_slug": workspace_slug,
                    "client_kind": "web",
                },
            )
            assert member_login.status_code == 200, member_login.text
            revoked = await owner.patch(
                f"/api/v1/identity/members/{member_created.json()['id']}",
                headers=owner_headers,
                json={"expected_version": member_created.json()["version"], "active": False},
            )
            assert revoked.status_code == 200, revoked.text
            forbidden = await member.get(f"/api/v1/nodes/{node_id}/document-revisions")
            assert forbidden.status_code == 401
            assert await _revision_count(app, workspace_id=workspace_id, node_id=node_id) == 1

            append_run_id, append_stage_run_id = await _new_processing_run(
                app,
                workspace_id=workspace_id,
                account_id=account_id,
                observation_id=observation_id,
                profile_revision_id=profile_revision_id,
                stage_revision_id=stage_revision_id,
            )
            appended_bytes = _png(9)
            appended_media_id = await _upload(owner, owner_headers, appended_bytes)
            current_detail = await owner.get(f"/api/v1/nodes/{node_id}")
            assert current_detail.status_code == 200, current_detail.text
            attached = await owner.post(
                f"/api/v1/nodes/{node_id}/evidence",
                headers=owner_headers,
                json={
                    "expected_version": current_detail.json()["version"],
                    "media_asset_id": str(appended_media_id),
                    "client_operation_id": str(uuid.uuid7()),
                },
            )
            assert attached.status_code == 200, attached.text
            with pytest.raises(HTTPException) as appended_source:
                await _persist_model_run(
                    app,
                    workspace_id=workspace_id,
                    node_id=node_id,
                    run_id=append_run_id,
                    stage_run_id=append_stage_run_id,
                    manifest=frozen_manifest,
                    payload=_payload(frozen_manifest),
                )
            assert appended_source.value.status_code == 409
            assert await _revision_count(app, workspace_id=workspace_id, node_id=node_id) == 1

            post_append_manifest = await _manifest(app, workspace_id=workspace_id, node_id=node_id)
            assert len(post_append_manifest) == 3
            order_before_reorder = [uuid.UUID(item) for item in attached.json()["photo_order"]]
            assert set(order_before_reorder) == {
                uuid.UUID(str(page["media_asset_id"])) for page in post_append_manifest
            }
            reorder_run_id, reorder_stage_run_id = await _new_processing_run(
                app,
                workspace_id=workspace_id,
                account_id=account_id,
                observation_id=observation_id,
                profile_revision_id=profile_revision_id,
                stage_revision_id=stage_revision_id,
            )
            reordered = await owner.put(
                f"/api/v1/nodes/{node_id}/photo-order",
                headers=owner_headers,
                json={
                    "operation_id": str(uuid.uuid7()),
                    "expected_version": attached.json()["version"],
                    "photo_order": [str(media_id) for media_id in reversed(order_before_reorder)],
                },
            )
            assert reordered.status_code == 200, reordered.text
            with pytest.raises(HTTPException) as reordered_source:
                await _persist_model_run(
                    app,
                    workspace_id=workspace_id,
                    node_id=node_id,
                    run_id=reorder_run_id,
                    stage_run_id=reorder_stage_run_id,
                    manifest=post_append_manifest,
                    payload=_payload(post_append_manifest),
                )
            assert reordered_source.value.status_code == 409
            assert await _revision_count(app, workspace_id=workspace_id, node_id=node_id) == 1

            async with app.state.session_factory() as session:
                older = await session.scalar(
                    select(DocumentRevision).where(
                        DocumentRevision.workspace_id == workspace_id,
                        DocumentRevision.node_id == node_id,
                        DocumentRevision.id == original_revision_id,
                    )
                )
                assert older is not None
                assert older.review_state == "accepted" and older.is_current is True
                assert older.source_manifest == frozen_manifest
                origin = await session.scalar(
                    select(ObservationNodeLink).where(
                        ObservationNodeLink.workspace_id == workspace_id,
                        ObservationNodeLink.observation_id == observation_id,
                        ObservationNodeLink.node_id == node_id,
                    )
                )
                later_link = await session.scalar(
                    select(ObservationNodeLink).where(
                        ObservationNodeLink.workspace_id == workspace_id,
                        ObservationNodeLink.node_id == node_id,
                        ObservationNodeLink.role == "later",
                    )
                )
                original_media_rows = list(
                    (
                        await session.scalars(
                            select(ObservationMedia).where(
                                ObservationMedia.workspace_id == workspace_id,
                                ObservationMedia.observation_id == observation_id,
                            )
                        )
                    ).all()
                )
                assert origin is not None
                assert (origin.role, origin.source_kind) == ("origin", "capture")
                assert later_link is not None and later_link.source_kind == "user"
                assert {row.media_asset_id for row in original_media_rows} == set(media_ids)
                assert (
                    await session.scalar(
                        select(func.count(MediaAsset.id)).where(
                            MediaAsset.workspace_id == workspace_id,
                            MediaAsset.id == appended_media_id,
                            MediaAsset.status == "available",
                        )
                    )
                    == 1
                )


@pytest.mark.asyncio
async def test_large_document_lexical_fallback_preserves_body_and_query_semantics(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None and DISPOSABLE_DATABASE
    app = await _new_app(tmp_path, secret="document-large-lexical-secret")
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        headers, workspace_id, account_id, _slug = await _bootstrap(
            client, email="large-document@example.test", workspace_name="Large document"
        )
        node_id, _entry_id, observation_id, media_ids, originals = await _capture_images(
            client, headers, name="Large lexical document", count=6
        )
        assert len(media_ids) == len(originals) == 6
        profile_revision_id, stage_revision_id = await _seed_processing_profile(
            app, workspace_id=workspace_id
        )
        run_id, stage_run_id = await _new_processing_run(
            app,
            workspace_id=workspace_id,
            account_id=account_id,
            observation_id=observation_id,
            profile_revision_id=profile_revision_id,
            stage_revision_id=stage_revision_id,
        )
        manifest = await _manifest(app, workspace_id=workspace_id, node_id=node_id)
        assert len(manifest) == 6
        words = [f"word{number}" for number in range(1, 100_001)]
        html_pages = [
            "<p>" + " ".join(words[start : start + 16_667]) + "</p>"
            for start in range(0, len(words), 16_667)
        ]
        assert len(html_pages) == 6
        assert all(len(html) < 200_000 for html in html_pages)
        payload = DocumentPayload.model_validate(
            {
                "schema": "pandary.document.v1",
                "pages": [
                    {
                        "page_id": str(source["page_id"]),
                        "status": "readable",
                        "html": html,
                        "uncertainties": [],
                    }
                    for source, html in zip(manifest, html_pages, strict=True)
                ],
                "metadata": {},
            }
        ).model_dump(mode="json", by_alias=True)
        revision_id = await _persist_model_run(
            app,
            workspace_id=workspace_id,
            node_id=node_id,
            run_id=run_id,
            stage_run_id=stage_run_id,
            manifest=manifest,
            payload=payload,
        )
        detail = await client.get(f"/api/v1/nodes/{node_id}")
        assert detail.status_code == 200, detail.text
        current = detail.json()["document"]["current"]
        assert current["id"] == str(revision_id)
        assert "word100000" in current["plain_text"]
        assert "word100000" in current["pages"][-1]["plain_text"]
        full = await client.get(f"/api/v1/nodes/{node_id}/document-revisions/{revision_id}")
        assert full.status_code == 200, full.text
        assert "word100000" in full.json()["pages"][-1]["plain_text"]

        async with app.state.session_factory() as session:
            projected = (
                await session.execute(
                    text(
                        "SELECT evidence_text, search_vector_truncated "
                        "FROM catalogue_documents WHERE workspace_id = :workspace_id "
                        "AND node_id = :node_id"
                    ),
                    {"workspace_id": workspace_id, "node_id": node_id},
                )
            ).one()
            assert projected.search_vector_truncated is True
            assert "word100000" in projected.evidence_text
            parity = (
                await session.execute(
                    text(
                        """
                        WITH samples(body, query) AS (VALUES
                            ('alpha beta', 'alpha beta'),
                            ('alpha beta', 'alpha gamma'),
                            ('alpha beta', 'alpha OR gamma'),
                            ('alpha beta', '-gamma'),
                            ('alpha beta', '-alpha'),
                            ('alpha beta', '"alpha beta"'),
                            ('alpha gamma beta', '"alpha beta"'),
                            ('state-of-the-art alpha', '"state of the art"'),
                            ('https://example.test/path?id=2 owner@example.test',
                             'https://example.test/path?id=2'),
                            ('owner@example.test alpha', 'owner@example.test'),
                            ('O''Brien''s invoice alpha', 'O''Brien''s'),
                            ('Łódź café résumé 中文字', 'Łódź café'),
                            ('Łódź café résumé 中文字', '中文字'),
                            ('alpha', ''),
                            ('invoice-123 2026-10-10', 'invoice-123'),
                            ('invoice-123 2026-10-10', '2026-10-10')
                        )
                        SELECT count(*) AS cases, count(*) FILTER (WHERE
                            (to_tsvector('simple', body) @@
                             websearch_to_tsquery('simple', query))
                            IS DISTINCT FROM pandary_large_text_matches(
                                body, websearch_to_tsquery('simple', query))
                        ) AS mismatches FROM samples
                        """
                    )
                )
            ).one()
            assert (parity.cases, parity.mismatches) == (16, 0)

        for query, expected in (
            ("word100000", True),
            ("word1 word100000", True),
            ("missingtoken OR word100000", True),
            ("word100000 -word1", False),
            ("missingtoken", False),
        ):
            response = await client.get("/api/v1/catalogue", params={"q": query})
            assert response.status_code == 200, response.text
            assert (str(node_id) in {row["id"] for row in response.json()["results"]}) is expected

        assert os.environ.get("PANDARY_DATABASE_URL") == DATABASE_URL
        downgrade = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "alembic",
            "-c",
            "services/api/alembic.ini",
            "downgrade",
            "b6e8f0d3c215",
            cwd=_ROOT,
            env=os.environ.copy(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _stdout, stderr = await asyncio.wait_for(downgrade.communicate(), timeout=120)
        except TimeoutError:
            downgrade.kill()
            await downgrade.communicate()
            pytest.fail("Large lexical projection downgrade guard timed out")
        assert downgrade.returncode != 0
        assert b"Large lexical projections have retained data" in stderr
        assert b"backup restore" in stderr
        async with app.state.session_factory() as session:
            # The refused downgrade leaves the schema at the deployed head.
            assert (
                await session.scalar(text("SELECT version_num FROM alembic_version"))
                == EXPECTED_DATABASE_REVISION
            )
            retained = (
                await session.execute(
                    text(
                        "SELECT evidence_text, search_vector_truncated "
                        "FROM catalogue_documents WHERE workspace_id = :workspace_id "
                        "AND node_id = :node_id"
                    ),
                    {"workspace_id": workspace_id, "node_id": node_id},
                )
            ).one()
            assert retained.search_vector_truncated is True
            assert "word100000" in retained.evidence_text
            old_revision = await session.get(DocumentRevision, revision_id)
            assert old_revision is not None
            assert "word100000" in old_revision.plain_text

        accepted = await client.post(
            f"/api/v1/review/{revision_id}/decide",
            headers=headers,
            json={
                "operation_id": str(uuid.uuid7()),
                "subject_type": "document",
                "decision": "accept",
            },
        )
        assert accepted.status_code == 200, accepted.text
        corrected_payload = DocumentPayload.model_validate(
            {
                "schema": "pandary.document.v1",
                "pages": [
                    {
                        "page_id": str(source["page_id"]),
                        "status": "readable",
                        "html": "<p>shortcorrectedword</p>"
                        if index == 0
                        else "<p>Reviewed page</p>",
                        "uncertainties": [],
                    }
                    for index, source in enumerate(manifest)
                ],
                "metadata": {},
            }
        ).model_dump(mode="json", by_alias=True)
        corrected = await client.post(
            f"/api/v1/nodes/{node_id}/document-revisions",
            headers=headers,
            json={
                "operation_id": str(uuid.uuid7()),
                "expected_version": accepted.json()["version"],
                "source_revision_id": str(revision_id),
                "payload": corrected_payload,
            },
        )
        assert corrected.status_code == 201, corrected.text
        assert corrected.json()["review_state"] == "edited"
        async with app.state.session_factory() as session:
            projected = (
                await session.execute(
                    text(
                        "SELECT evidence_text, search_vector_truncated, "
                        "search_vector @@ websearch_to_tsquery('simple', 'shortcorrectedword') "
                        "AS normal_vector_match "
                        "FROM catalogue_documents WHERE workspace_id = :workspace_id "
                        "AND node_id = :node_id"
                    ),
                    {"workspace_id": workspace_id, "node_id": node_id},
                )
            ).one()
            assert projected.search_vector_truncated is False
            assert projected.normal_vector_match is True
            assert "shortcorrectedword" in projected.evidence_text
            assert "word100000" not in projected.evidence_text
            old_revision = await session.get(DocumentRevision, revision_id)
            assert old_revision is not None
            assert "word100000" in old_revision.plain_text
        short_search = await client.get("/api/v1/catalogue", params={"q": "shortcorrectedword"})
        assert short_search.status_code == 200, short_search.text
        assert str(node_id) in {row["id"] for row in short_search.json()["results"]}
        stale_search = await client.get("/api/v1/catalogue", params={"q": "word100000"})
        assert stale_search.status_code == 200, stale_search.text
        assert str(node_id) not in {row["id"] for row in stale_search.json()["results"]}

        history_downgrade = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "alembic",
            "-c",
            "services/api/alembic.ini",
            "downgrade",
            "b6e8f0d3c215",
            cwd=_ROOT,
            env=os.environ.copy(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _stdout, stderr = await asyncio.wait_for(history_downgrade.communicate(), timeout=120)
        except TimeoutError:
            history_downgrade.kill()
            await history_downgrade.communicate()
            pytest.fail("Retained document history downgrade guard timed out")
        assert history_downgrade.returncode != 0
        assert b"Retained large document history requires a backup restore" in stderr
        async with app.state.session_factory() as session:
            # The refused downgrade leaves the schema at the deployed head.
            assert (
                await session.scalar(text("SELECT version_num FROM alembic_version"))
                == EXPECTED_DATABASE_REVISION
            )
            retained = await session.get(DocumentRevision, revision_id)
            assert retained is not None
            assert "word100000" in retained.plain_text
            current_projected = (
                await session.execute(
                    text(
                        "SELECT evidence_text, search_vector_truncated, "
                        "search_vector @@ websearch_to_tsquery('simple', 'shortcorrectedword') "
                        "AS normal_vector_match "
                        "FROM catalogue_documents WHERE workspace_id = :workspace_id "
                        "AND node_id = :node_id"
                    ),
                    {"workspace_id": workspace_id, "node_id": node_id},
                )
            ).one()
            assert current_projected.search_vector_truncated is False
            assert current_projected.normal_vector_match is True
            assert "shortcorrectedword" in current_projected.evidence_text
            assert "word100000" not in current_projected.evidence_text

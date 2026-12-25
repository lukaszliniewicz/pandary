"""PostgreSQL acceptance for permanent erasure.

Builds one record that has everything, erases it through the real API, and
then searches every text, JSON and byte column of every table for a marker
that was written into its title, note, document, transcript, file name and
property.  It also checks that a sibling record and another workspace are
untouched, that files are removed only by the worker, and that the upload race
is closed.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import ARRAY, LargeBinary, String, Text, func, insert, select, text, update
from sqlalchemy import cast as sql_cast
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.sql.sqltypes import TypeEngine

from pandary.config import Settings
from pandary.db.base import Base
from pandary.db.models import (
    Artifact,
    AuditEvent,
    BookEdition,
    BookWork,
    ChangeEvent,
    Collection,
    ContainmentEvent,
    DocumentRevision,
    Embedding,
    EmbeddingModelRevision,
    EmbeddingProjectionBuild,
    EmbeddingProjectionBuildNode,
    Erasure,
    ErasureJob,
    ExternalEvidenceArtifact,
    IdempotencyRecord,
    IngestionBatch,
    IngestionEntry,
    Label,
    MediaAsset,
    ModelEndpoint,
    Node,
    NodeAttributeValue,
    NodeBookBinding,
    NodeCode,
    NodeCollectionMembership,
    NodeFieldValue,
    NodeKind,
    NodeLineageEvent,
    NodeLineageMember,
    NodeReclassificationSet,
    NodeTag,
    NodeTombstone,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    OutboxEvent,
    PassiveWorkItem,
    PrintAttempt,
    PrintJob,
    ProcessingProfile,
    ProcessingProfileRevision,
    ProcessingRun,
    ProcessingRunCommand,
    ProcessingRunLease,
    ProcessingStageRevision,
    ProviderConnection,
    ProviderInvocation,
    RecordCodeCounter,
    ReviewDecision,
    SavedView,
    ShareLink,
    StageRun,
    Tag,
    ToolDefinitionRevision,
    ToolPolicyRevision,
    ToolRun,
    TranscriptionJob,
    TranscriptionSetting,
    UploadSession,
    Workspace,
)
from pandary.domain.erasure import erase_nodes
from pandary.domain.erasure_jobs import run_erasure_job_once
from pandary.domain.erasure_plan import build_erasure_plan
from pandary.main import create_app
from pandary.media.erasure import (
    LedgerEntry,
    append_ledger_entry,
    finish_erasure,
    finish_stale_erasures,
    ledger_path,
    read_ledger,
)
from pandary.media.storage import content_addressed_storage_key, safe_media_path
from pandary.media.sweep import (
    candidate_files,
    queue_automatic_erasures,
    release_deferred_media,
    sweep_orphaned_media,
)
from pandary.smoke import pending_erasure_report
from pandary.smoke import run as smoke_report

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
MARKER = "ZQXMARKER42"
SIBLING_TEXT = "sibling record text that must survive"
SECRET = "erasure-integration-secret"
OWNER_EMAIL = "owner@erasure.example.test"
OWNER_PASSWORD = "erasure integration owner password"

#: Marker locations that are deliberately kept.  Every entry must occur, so
#: the list cannot rot into an excuse that no longer matches reality.
ALLOWED_KEPT_MARKERS: dict[tuple[str, str], str] = {
    ("book_editions", "title"): "shared bibliographic authority outlives a binding",
    ("book_works", "canonical_title"): "shared bibliographic authority outlives a binding",
    ("collections", "display_name"): "a person's collection stays after its last record goes",
    ("collections", "normalized_name"): "derived from the same kept collection name",
    ("node_codes", "code"): "a retired code stays so it can never be reissued",
    ("node_codes", "code_key"): "a retired code key stays so it can never be reissued",
    ("saved_views", "query"): "a person's saved search is workspace-wide",
}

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


def _settings(tmp_path: Path) -> Settings:
    assert DATABASE_URL is not None
    media_root = tmp_path / "media"
    media_root.mkdir(parents=True, exist_ok=True)
    return Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=media_root,
        secret_key=SecretStr(SECRET),
    )


@asynccontextmanager
async def _running(settings: Settings) -> AsyncIterator[FastAPI]:
    await _truncate()
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        yield app


@asynccontextmanager
async def _client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app, client=("198.51.100.61", 40_000))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def _bootstrap(client: httpx.AsyncClient) -> tuple[dict[str, str], dict[str, Any]]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": OWNER_EMAIL,
            "password": OWNER_PASSWORD,
            "workspace_name": "Erasure",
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
    parent_id: str | None = None,
) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/nodes",
        headers=headers,
        json={
            "id": str(uuid.uuid7()),
            "operation_id": str(uuid.uuid7()),
            "kind_key": "item",
            "provisional_name": name,
            "parent_id": parent_id,
        },
    )
    assert response.status_code == 201, response.text
    return cast(dict[str, Any], response.json())


def _write_media(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    media_root: Path,
    content: bytes,
    mime_type: str,
    namespace: str = "originals",
    original: MediaAsset | None = None,
    derivation_key: str | None = None,
) -> MediaAsset:
    sha256 = hashlib.sha256(content).hexdigest()
    storage_key = content_addressed_storage_key(
        workspace_id=workspace_id, namespace=namespace, sha256=sha256
    )
    path = safe_media_path(media_root, storage_key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    asset = MediaAsset(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        sha256=sha256,
        storage_key=storage_key,
        mime_type=mime_type,
        byte_size=len(content),
        status="available",
        original_asset_id=original.id if original is not None else None,
        derivation_key=derivation_key,
        derivation={} if derivation_key is None else {"profile": "crop"},
        available_at=datetime.now(UTC),
    )
    session.add(asset)
    return asset


async def _build_rich_record(
    app: FastAPI,
    *,
    target_id: uuid.UUID,
    sibling_id: uuid.UUID,
    workspace_id: uuid.UUID,
    account_id: uuid.UUID,
    media_root: Path,
) -> dict[str, Any]:
    """Insert every kind of dependent row the erasure must handle."""

    now = datetime.now(UTC)
    facts: dict[str, Any] = {}
    async with app.state.session_factory() as session, session.begin():
        target = await session.get(Node, target_id)
        assert target is not None
        target.description = f"{MARKER} description"
        target.properties = {"brand": MARKER, "serial": "123"}

        original = _write_media(
            session,
            workspace_id=workspace_id,
            media_root=media_root,
            content=f"{MARKER} photo bytes".encode(),
            mime_type="image/jpeg",
        )
        await session.flush()
        derivative = _write_media(
            session,
            workspace_id=workspace_id,
            media_root=media_root,
            content=f"{MARKER} derivative bytes".encode(),
            mime_type="image/webp",
            namespace="derivatives",
            original=original,
            derivation_key="crop-v1",
        )
        audio = _write_media(
            session,
            workspace_id=workspace_id,
            media_root=media_root,
            content=f"{MARKER} recording bytes".encode(),
            mime_type="audio/webm",
        )
        shared = _write_media(
            session,
            workspace_id=workspace_id,
            media_root=media_root,
            content=b"shared split photo",
            mime_type="image/jpeg",
        )
        await session.flush()
        facts.update(
            original=original.storage_key,
            derivative=derivative.storage_key,
            audio=audio.storage_key,
            shared=shared.storage_key,
        )
        target.representative_media_id = derivative.id
        target.representative_media_source = "manual"

        photo = Observation(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            node_id=target.id,
            kind="photo",
            raw_user_text=f"{MARKER} note on the photo",
            actor_account_id=account_id,
            client_operation_id=uuid.uuid7(),
            received_at=now,
            source_metadata={"file_name": f"{MARKER}.jpg"},
        )
        session.add(photo)
        await session.flush()
        session.add(
            ObservationMedia(
                workspace_id=workspace_id,
                observation_id=photo.id,
                media_asset_id=original.id,
                role="original",
                position=0,
            )
        )
        session.add(
            ObservationMedia(
                workspace_id=workspace_id,
                observation_id=photo.id,
                media_asset_id=shared.id,
                role="original",
                position=1,
            )
        )
        session.add(
            ObservationNodeLink(
                workspace_id=workspace_id,
                observation_id=photo.id,
                node_id=target.id,
                role="origin",
                source_kind="capture",
            )
        )
        note = Observation(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            node_id=target.id,
            kind="note",
            raw_user_text=f"{MARKER} a spoken note",
            actor_account_id=account_id,
            client_operation_id=uuid.uuid7(),
            received_at=now,
        )
        recording = Observation(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            node_id=target.id,
            kind="audio",
            raw_user_text=f"{MARKER} recording",
            actor_account_id=account_id,
            client_operation_id=uuid.uuid7(),
            received_at=now,
        )
        session.add_all([note, recording])
        await session.flush()
        session.add(
            ObservationMedia(
                workspace_id=workspace_id,
                observation_id=recording.id,
                media_asset_id=audio.id,
                role="original",
                position=0,
            )
        )
        session.add(
            TranscriptionJob(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=target.id,
                observation_id=recording.id,
                media_asset_id=audio.id,
                provider_mode="local",
                model_id="test-asr",
                config_snapshot={},
                state="succeeded",
                transcript_text=f"{MARKER} transcript",
                completed_at=now,
            )
        )
        facts.update(photo_observation=photo.id, note_observation=note.id)

        first_revision = DocumentRevision(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            node_id=target.id,
            source_kind="user",
            review_state="edited",
            is_current=False,
            completeness="partial",
            source_digest="a" * 64,
            recipe="test",
            source_manifest=[{"page": 1}],
            metadata_={"title": MARKER},
            pages=[{"page": 1, "html": f"<p>{MARKER} page one</p>"}],
            plain_text=f"{MARKER} first revision",
            created_by_account_id=account_id,
        )
        session.add(first_revision)
        await session.flush()
        second_revision = DocumentRevision(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            node_id=target.id,
            supersedes_id=first_revision.id,
            source_kind="user",
            review_state="edited",
            is_current=True,
            completeness="complete",
            source_digest="b" * 64,
            recipe="test",
            source_manifest=[{"page": 1}],
            metadata_={},
            pages=[{"page": 1, "html": f"<p>{MARKER} page two</p>"}],
            plain_text=f"{MARKER} second revision",
            created_by_account_id=account_id,
        )
        session.add(second_revision)
        await session.flush()
        facts.update(document_revisions=[first_revision.id, second_revision.id])

        tag = Tag(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            name=f"{MARKER} tag",
            normalized_name=f"{MARKER.casefold()} tag",
        )
        session.add(tag)
        await session.flush()
        session.add(
            NodeTag(
                workspace_id=workspace_id,
                node_id=target.id,
                tag_id=tag.id,
                source_kind="user",
                review_state="accepted",
            )
        )

        session.add(
            ShareLink(
                workspace_id=workspace_id,
                node_id=target.id,
                created_by_account_id=account_id,
                token_hash=b"s" * 32,
                include_description=True,
                include_book=False,
                photo_ids=[original.id],
                property_keys=[MARKER],
                expires_at=now + timedelta(days=7),
            )
        )

        definition = await session.scalar(
            text(
                "SELECT id FROM attribute_definitions "
                "WHERE workspace_id = :workspace AND stable_key = 'brand'"
            ).bindparams(workspace=workspace_id)
        )
        assert definition is not None
        attribute = NodeAttributeValue(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            node_id=target.id,
            attribute_definition_id=definition,
            value=f"{MARKER} attribute",
            normalized_text=f"{MARKER} attribute",
            source_kind="user",
            review_state="accepted",
            is_current=True,
        )
        field_value = NodeFieldValue(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            node_id=target.id,
            field_key="title",
            value=f"{MARKER} field",
            source_kind="user",
            review_state="accepted",
            is_current=True,
        )
        session.add_all([attribute, field_value])
        await session.flush()
        facts.update(field_value=field_value.id, attribute_value=attribute.id)

        token = uuid.uuid4()
        label = Label(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            node_id=target.id,
            token=token,
            human_code="TEST-LABEL-1",
            payload_version=2,
            template_revision="standard-v2",
            marking_method="printed",
            status="active",
        )
        session.add(label)
        await session.flush()
        retired_code = NodeCode(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            node_id=target.id,
            code=f"{MARKER}-CODE",
            code_key=f"{MARKER.casefold()}-code",
            state="retired",
            strategy="custom",
            assigned_at=now,
            retired_at=now,
        )
        current_code = NodeCode(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            node_id=target.id,
            code="item_7",
            code_key="item_7",
            state="current",
            strategy="prefixed",
            prefix_key="item",
            number=7,
            assigned_at=now,
        )
        session.add_all([retired_code, current_code])
        session.add(
            RecordCodeCounter(
                workspace_id=workspace_id,
                prefix_key="item",
                next_value=3,
            )
        )
        print_job = PrintJob(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            label_id=label.id,
            created_by_account_id=account_id,
            client_operation_id=uuid.uuid7(),
            kind="label",
            copies=1,
            state="printed",
            document_snapshot={"name": f"{MARKER} printed label", "text": MARKER},
            content_sha256="b" * 64,
            last_error_code="printer_failed",
            last_error_detail=f"{MARKER} printer said no",
            printed_at=now,
        )
        session.add(print_job)
        await session.flush()
        session.add(
            PrintAttempt(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                job_id=print_job.id,
                sequence=1,
                state="failed",
                driver_key="test-driver",
                driver_version="1",
                started_at=now,
                finished_at=now,
                completion_confidence="none",
                error_detail=f"{MARKER} driver error",
                diagnostics={"rendered": f"{MARKER} diagnostics"},
            )
        )
        facts.update(
            label=label.id,
            label_code=label.human_code,
            current_code=current_code.id,
            print_job=print_job.id,
        )

        profile = ProcessingProfile(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            stable_key="erasure-test",
            display_name="Erasure test",
        )
        session.add(profile)
        await session.flush()
        profile_revision = ProcessingProfileRevision(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            profile_id=profile.id,
            revision=1,
            execution_mode="provider",
            execution_policy="unified",
            decomposition_policy="off",
            lifecycle_state="active",
        )
        session.add(profile_revision)
        await session.flush()
        stage_revision = ProcessingStageRevision(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            profile_revision_id=profile_revision.id,
            stable_key="extract",
            position=0,
            prompt_revision="1",
            schema_revision="1",
        )
        session.add(stage_revision)
        await session.flush()
        run = ProcessingRun(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            profile_revision_id=profile_revision.id,
            observation_id=photo.id,
            requested_by_account_id=account_id,
            idempotency_key=f"run-{uuid.uuid4()}",
            state="succeeded",
            input_manifest={
                "source": "node_process",
                "target_node_id": str(target.id),
                "context_note": f"{MARKER} processing note",
            },
            completed_at=now,
        )
        session.add(run)
        await session.flush()
        stage = StageRun(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            processing_run_id=run.id,
            stage_revision_id=stage_revision.id,
            attempt=1,
            retry_generation=0,
            state="succeeded",
            idempotency_key=f"stage-{uuid.uuid4()}",
            completed_at=now,
        )
        session.add(stage)
        await session.flush()
        session.add(
            Artifact(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                stage_run_id=stage.id,
                artifact_type="extraction",
                revision=1,
                content={"text": f"{MARKER} artifact"},
                content_checksum="c" * 64,
                schema_revision="1",
                is_valid=True,
            )
        )
        facts.update(processing_run=run.id, stage_run=stage.id)
        connection = ProviderConnection(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            provider_type="test",
            display_name="Erasure provider",
            auth_strategy="none",
        )
        endpoint = ModelEndpoint(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            connection_id=connection.id,
            provider_model_id="test-model",
            display_alias="erasure-test",
            revision=1,
            api_dialect="openai",
            lifecycle_state="active",
        )
        session.add(connection)
        await session.flush()
        session.add(endpoint)
        await session.flush()
        session.add(
            ProviderInvocation(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                connection_id=connection.id,
                endpoint_id=endpoint.id,
                stage_run_id=stage.id,
                purpose="extract",
                state="failed",
                reserved_input_tokens=1,
                reserved_output_tokens=1,
                reserved_total_tokens=2,
                failure_detail=f"{MARKER} provider failure",
                reserved_at=now,
                expires_at=now + timedelta(hours=1),
            )
        )
        session.add(
            PassiveWorkItem(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                run_id=run.id,
                stage_run_id=stage.id,
                state="pending",
                packet={"text": f"{MARKER} passive packet"},
            )
        )
        session.add(
            ProcessingRunCommand(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                processing_run_id=run.id,
                command_type="cancel",
                requested_by_account_id=account_id,
                reason=f"{MARKER} cancel reason",
            )
        )
        session.add(
            ProcessingRunLease(
                workspace_id=workspace_id,
                processing_run_id=run.id,
                owner_id=uuid.uuid4(),
                acquired_at=now,
                heartbeat_at=now,
                lease_until=now + timedelta(minutes=5),
            )
        )

        definition_revision = ToolDefinitionRevision(
            id=uuid.uuid7(),
            stable_name="erasure-test-tool",
            revision=1,
            description="test",
            input_schema={},
            output_schema={},
            privacy_class="private",
            adapter_requirements={},
        )
        policy_revision = ToolPolicyRevision(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            stable_key="erasure-test-policy",
            revision=1,
            display_name="Erasure test policy",
        )
        session.add_all([definition_revision, policy_revision])
        await session.flush()
        tool_run = ToolRun(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            stage_run_id=stage.id,
            tool_definition_revision_id=definition_revision.id,
            policy_revision_id=policy_revision.id,
            idempotency_key=f"tool-{uuid.uuid4()}",
            state="succeeded",
            arguments_redacted={"query": f"{MARKER} arguments"},
            arguments_hash=b"hash",
            completed_at=now,
        )
        session.add(tool_run)
        await session.flush()
        session.add(
            ExternalEvidenceArtifact(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                tool_run_id=tool_run.id,
                source_adapter="test",
                retrieved_at=now,
                content_checksum="d" * 64,
                normalized_result={"text": f"{MARKER} evidence"},
                retention_class="short",
            )
        )
        facts.update(tool_run=tool_run.id)

        model_revision = EmbeddingModelRevision(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            stable_key="test-embedding",
            revision=1,
            model_identifier="test",
            modality="text",
            dimensions=3,
            distance_metric="cosine",
            active_generation=1,
        )
        session.add(model_revision)
        await session.flush()
        session.add(
            Embedding(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                model_revision_id=model_revision.id,
                node_id=target.id,
                source_checksum="e" * 64,
                vector=[0.1, 0.2, 0.3],
                index_generation=1,
            )
        )

        lineage = NodeLineageEvent(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            operation_id=uuid.uuid7(),
            event_type="split",
            actor_account_id=account_id,
            occurred_at=now,
            detail={
                "source_node_ids": [str(target.id)],
                "target_node_id": str(sibling_id),
                "note": f"{MARKER} lineage note",
            },
        )
        session.add(lineage)
        await session.flush()
        session.add_all(
            [
                NodeLineageMember(
                    workspace_id=workspace_id,
                    event_id=lineage.id,
                    node_id=target.id,
                    role="source",
                    position=0,
                    snapshot={
                        "title": f"{MARKER} lineage title",
                        "representative_media_id": str(shared.id),
                    },
                ),
                NodeLineageMember(
                    workspace_id=workspace_id,
                    event_id=lineage.id,
                    node_id=sibling_id,
                    role="result",
                    position=0,
                    snapshot={
                        "title": SIBLING_TEXT,
                        "representative_media_id": str(shared.id),
                    },
                ),
            ]
        )

        batch = IngestionBatch(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            client_operation_id=uuid.uuid7(),
            created_by_account_id=account_id,
            mode="single",
            status="accepted",
            title=f"{MARKER} batch",
            manifest={
                "request_hash": "0" * 64,
                "entry_count": 1,
                "processing_intent": "none",
                "note": f"{MARKER} manifest",
            },
        )
        session.add(batch)
        await session.flush()
        session.add(
            IngestionEntry(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                batch_id=batch.id,
                client_entry_id=uuid.uuid7(),
                position=0,
                entry_type="photo",
                status="accepted",
                node_id=target.id,
                note=f"{MARKER} entry note",
                source_manifest={"file_name": f"{MARKER}.jpg"},
                error_detail=f"{MARKER} entry error",
            )
        )

        channel_id = uuid.uuid7()
        session.add(
            OutboxEvent(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                event_key=f"notification.send:{channel_id}:{uuid.uuid4()}",
                topic="notification.send",
                aggregate_type="notification_channel",
                aggregate_id=channel_id,
                payload={
                    "channel_id": str(channel_id),
                    "kind": "processing_failed",
                    "count": 1,
                    "items": [
                        {
                            "record_id": str(target.id),
                            "name": f"{MARKER} queued notification",
                            "reason": "processing_failed",
                            "date": now.date().isoformat(),
                        }
                    ],
                },
                state="pending",
                last_error=f"{MARKER} delivery error",
            )
        )
        session.add(
            IdempotencyRecord(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                scope_key="workspace:node-tombstone",
                idempotency_key=str(uuid.uuid4()),
                http_method="POST",
                request_path=f"/api/v1/nodes/{target.id}/tombstone",
                request_hash=b"request",
                state="completed",
                response_status=200,
                response_body={"name": f"{MARKER} receipt"},
                expires_at=now + timedelta(days=1),
            )
        )
        session.add(
            AuditEvent(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                actor_account_id=account_id,
                action="node.updated",
                subject_type="node",
                subject_id=target.id,
                detail={"name": f"{MARKER} audit"},
                occurred_at=now,
            )
        )
        session.add(
            ContainmentEvent(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=target.id,
                actor_account_id=account_id,
                node_version=1,
                occurred_at=now,
                reason=f"{MARKER} moved here",
            )
        )
        session.add(
            ChangeEvent(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                entity_type="node",
                entity_id=target.id,
                operation="updated",
                entity_version=1,
                changed_fields={"name": f"{MARKER} changed"},
            )
        )
        session.add(
            ReviewDecision(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                subject_type="field",
                subject_id=field_value.id,
                decision="accept",
                reviewer_account_id=account_id,
                before_value=f"{MARKER} before",
                after_value=f"{MARKER} after",
                note=f"{MARKER} review note",
                decided_at=now,
            )
        )

        # The reclassification envelope stays for history, so its own run is
        # pinned by a RESTRICT key and must survive the erasure.
        sibling_observation = Observation(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            node_id=sibling_id,
            kind="note",
            raw_user_text="sibling evidence",
            actor_account_id=account_id,
            client_operation_id=uuid.uuid7(),
            received_at=now,
        )
        # This one belongs to the erased record but is pinned by the kept
        # reclassification row: its row stays, its captured text must not.
        pinned_observation = Observation(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            node_id=target.id,
            kind="note",
            raw_user_text=f"{MARKER} pinned evidence",
            barcode_value=f"{MARKER} barcode",
            source_metadata={"file_name": f"{MARKER} pinned.jpg"},
            actor_account_id=account_id,
            client_operation_id=uuid.uuid7(),
            received_at=now,
        )
        session.add_all([sibling_observation, pinned_observation])
        await session.flush()
        pinned_run = ProcessingRun(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            profile_revision_id=profile_revision.id,
            requested_by_account_id=account_id,
            idempotency_key=f"pinned-{uuid.uuid4()}",
            state="succeeded",
            input_manifest={
                "source": "node_reclassification",
                "target_node_id": str(target.id),
            },
            completed_at=now,
        )
        session.add(pinned_run)
        await session.flush()
        session.add(
            NodeReclassificationSet(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=target.id,
                source_observation_id=pinned_observation.id,
                processing_run_id=pinned_run.id,
                profile_revision_id=profile_revision.id,
                requested_by_account_id=account_id,
                idempotency_key=f"reclassification-{uuid.uuid4()}",
                state="proposed",
                correction_note=f"{MARKER} correction",
                evidence_manifest={"quote": f"{MARKER} evidence"},
                baseline_node_version=1,
                baseline_snapshot={"title": f"{MARKER} baseline"},
                baseline_digest="f" * 64,
                candidate_snapshot={"title": f"{MARKER} candidate"},
                validation_report={"issue": f"{MARKER} validation"},
                failure_detail=f"{MARKER} failure",
                resolution={"note": f"{MARKER} resolution"},
            )
        )

        # A collection is a person's own grouping and stays even when its last
        # record goes; a saved search is the same kind of workspace-wide intent.
        collection = Collection(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            display_name=f"{MARKER} collection",
            normalized_name=f"{MARKER.casefold()} collection",
        )
        session.add(collection)
        await session.flush()
        session.add(
            NodeCollectionMembership(
                workspace_id=workspace_id,
                node_id=target.id,
                collection_id=collection.id,
            )
        )
        session.add(
            SavedView(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                name="erasure marker view",
                normalized_name=f"erasure marker view {uuid.uuid4()}",
                query={"search": MARKER},
            )
        )

        # Shared bibliographic authority outlives the binding that pointed at it.
        work = BookWork(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            canonical_title=f"{MARKER} work",
        )
        edition = BookEdition(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            work_id=work.id,
            title=f"{MARKER} edition",
        )
        session.add(work)
        await session.flush()
        session.add(edition)
        await session.flush()
        session.add(
            NodeBookBinding(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=target.id,
                edition_id=edition.id,
                source_kind="user",
                review_state="accepted",
                is_current=True,
            )
        )

        build = EmbeddingProjectionBuild(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            model_revision_id=model_revision.id,
            generation=1,
            operation="rebuild",
            status="serving",
        )
        session.add(build)
        await session.flush()
        session.add(
            EmbeddingProjectionBuildNode(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                build_id=build.id,
                node_id=target.id,
                source_version=target.version,
                status="completed",
            )
        )
    return facts


def _searchable(column_type: TypeEngine[Any]) -> bool:
    return isinstance(
        column_type,
        (String, Text, JSONB, LargeBinary, ARRAY, TSVECTOR),
    )


async def _marker_locations(session: AsyncSession, marker: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    pattern = f"%{marker}%"
    for table in Base.metadata.sorted_tables:
        for column in table.columns:
            if not _searchable(column.type):
                continue
            if isinstance(column.type, LargeBinary):
                expression = func.encode(column, "escape")
            else:
                expression = sql_cast(column, Text)
            count = await session.scalar(
                select(func.count()).select_from(table).where(expression.ilike(pattern))
            )
            if count:
                found.append((table.name, column.name))
    return found


async def _preview(
    client: httpx.AsyncClient, headers: dict[str, str], body: dict[str, object]
) -> dict[str, Any]:
    response = await client.post("/api/v1/trash/erasure-preview", headers=headers, json=body)
    assert response.status_code == 200, response.text
    return cast(dict[str, Any], response.json())


async def _tombstone(
    client: httpx.AsyncClient, headers: dict[str, str], node_id: uuid.UUID, version: int
) -> None:
    response = await client.post(
        f"/api/v1/nodes/{node_id}/tombstone?expected_version={version}",
        headers=headers,
    )
    assert response.status_code == 200, response.text


async def test_erasing_a_record_with_everything_leaves_no_marker(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        target = await _create_node(client, headers, name=f"{MARKER} record")
        sibling = await _create_node(client, headers, name=SIBLING_TEXT)
        target_id = uuid.UUID(target["id"])
        sibling_id = uuid.UUID(sibling["id"])

        async with app.state.session_factory() as session:
            workspace_id = cast(uuid.UUID, await session.scalar(select(Workspace.id)))
            account_id = cast(
                uuid.UUID,
                await session.scalar(text("SELECT account_id FROM workspace_members LIMIT 1")),
            )
        facts = await _build_rich_record(
            app,
            target_id=target_id,
            sibling_id=sibling_id,
            workspace_id=workspace_id,
            account_id=account_id,
            media_root=settings.media_root,
        )
        async with app.state.session_factory() as session, session.begin():
            other_workspace = Workspace(
                id=uuid.uuid7(),
                owner_account_id=account_id,
                name="Other workspace",
                slug=f"other-{uuid.uuid4().hex[:8]}",
            )
            session.add(other_workspace)
            await session.flush()
            other_kind = NodeKind(
                id=uuid.uuid7(),
                workspace_id=other_workspace.id,
                stable_key="item",
                display_name="Item",
            )
            session.add(other_kind)
            await session.flush()
            other_node = Node(
                id=uuid.uuid7(),
                workspace_id=other_workspace.id,
                kind_id=other_kind.id,
                created_by_account_id=account_id,
                provisional_name="other workspace record",
                properties={"keep": "me"},
            )
            session.add(other_node)
            await session.flush()
            other_media = MediaAsset(
                id=uuid.uuid7(),
                workspace_id=other_workspace.id,
                sha256="9" * 64,
                storage_key=f"workspaces/{other_workspace.id}/originals/99/{'9' * 64}",
                mime_type="image/jpeg",
                byte_size=9,
                status="available",
            )
            session.add(other_media)
            other_workspace_id = other_workspace.id

        async def _other_state() -> dict[str, object]:
            async with app.state.session_factory() as session:
                return {
                    "nodes": (
                        await session.execute(
                            select(
                                Node.id,
                                Node.provisional_name,
                                Node.version,
                                Node.properties,
                                Node.deleted_at,
                                Node.purged_at,
                            )
                            .where(Node.workspace_id == other_workspace_id)
                            .order_by(Node.id)
                        )
                    ).all(),
                    "media": (
                        await session.execute(
                            select(
                                MediaAsset.id,
                                MediaAsset.storage_key,
                                MediaAsset.status,
                                MediaAsset.updated_at,
                            )
                            .where(MediaAsset.workspace_id == other_workspace_id)
                            .order_by(MediaAsset.id)
                        )
                    ).all(),
                }

        other_before = await _other_state()
        async with app.state.session_factory() as session:
            sibling_before = (
                await session.execute(
                    select(Node.parent_id, Node.version, Node.provisional_name).where(
                        Node.id == sibling_id
                    )
                )
            ).one()

        await _tombstone(client, headers, target_id, int(target["version"]))
        preview = await _preview(client, headers, {"node_ids": [str(target_id)]})
        assert preview["records"] == 1
        assert preview["photos"] >= 1
        assert preview["notes"] >= 2
        assert preview["documents"] == 2
        assert preview["bytes"] > 0
        assert len(preview["digest"]) == 64

        response = await client.post(
            "/api/v1/trash/erasures",
            headers=headers,
            json={"node_ids": [str(target_id)], "digest": preview["digest"]},
        )
        assert response.status_code == 200, response.text
        started = response.json()
        assert started["records"] == 1
        erasure_id = uuid.UUID(started["erasure_id"])

        # The marker is gone from every searchable column of every table.
        async with app.state.session_factory() as session:
            leaks = set(await _marker_locations(session, MARKER))
            assert leaks <= set(ALLOWED_KEPT_MARKERS), leaks - set(ALLOWED_KEPT_MARKERS)
            assert set(ALLOWED_KEPT_MARKERS) <= leaks, set(ALLOWED_KEPT_MARKERS) - leaks
            shell = await session.get(Node, target_id)
            assert shell is not None
            assert shell.purged_at is not None
            assert shell.provisional_name is None
            purged_event = await session.scalar(
                select(ChangeEvent).where(
                    ChangeEvent.entity_type == "node",
                    ChangeEvent.entity_id == target_id,
                    ChangeEvent.operation == "purged",
                )
            )
            assert purged_event is not None
            assert purged_event.changed_fields == {}
            purge_audit = await session.scalar(
                select(AuditEvent).where(
                    AuditEvent.action == "node.purged",
                    AuditEvent.subject_id == erasure_id,
                )
            )
            assert purge_audit is not None
            assert purge_audit.detail["node_ids"] == [str(target_id)]
            assert purge_audit.detail["records"] == 1
            assert MARKER not in json.dumps(purge_audit.detail)
            assert await session.scalar(select(func.count(ShareLink.id))) == 0
            kept_label = await session.get(Label, facts["label"])
            assert kept_label is not None
            assert kept_label.node_id is None
            assert kept_label.status == "revoked"
            kept_code = await session.get(NodeCode, facts["current_code"])
            assert kept_code is not None
            assert kept_code.state == "retired"
            counter = await session.scalar(
                select(RecordCodeCounter).where(
                    RecordCodeCounter.workspace_id == workspace_id,
                    RecordCodeCounter.prefix_key == "item",
                )
            )
            assert counter is not None and counter.next_value >= 8
            printed = await session.get(PrintJob, facts["print_job"])
            assert printed is not None
            assert printed.document_snapshot == {}
            assert printed.last_error_detail is None
            sibling_after = (
                await session.execute(
                    select(Node.parent_id, Node.version, Node.provisional_name).where(
                        Node.id == sibling_id
                    )
                )
            ).one()
            assert sibling_after == sibling_before
            shared = await session.scalar(
                select(MediaAsset.id).where(MediaAsset.storage_key == facts["shared"])
            )
            assert shared is not None
            assert await session.get(Erasure, erasure_id) is not None
            erasure = await session.get(Erasure, erasure_id)
            assert erasure is not None and erasure.state == "pending"
            assert erasure.media_keys

        assert await _other_state() == other_before

        # A stop between commit and worker leaves the files; the worker removes
        # them, appends one ledger line and forgets the keys.
        for key in facts.values():
            if isinstance(key, str) and key.startswith("workspaces/"):
                assert safe_media_path(settings.media_root, key).is_file()
        async with app.state.session_factory() as session:
            await finish_erasure(
                session,
                media_root=settings.media_root,
                erasure_id=erasure_id,
            )
            await session.commit()
        async with app.state.session_factory() as session:
            erasure = await session.get(Erasure, erasure_id)
            assert erasure is not None
            assert erasure.state == "finished"
            assert erasure.media_keys == []
        for key in facts.values():
            if isinstance(key, str) and key.startswith("workspaces/"):
                if key == facts["shared"]:
                    assert safe_media_path(settings.media_root, key).is_file()
                else:
                    assert not safe_media_path(settings.media_root, key).exists()
        ledger = read_ledger(ledger_path(settings.media_root))
        assert [entry.erasure_id for entry in ledger.entries] == [erasure_id]
        assert MARKER not in ledger_path(settings.media_root).read_text(encoding="utf-8")

        # A second run over the same record does nothing.
        second_preview = await _preview(client, headers, {"node_ids": [str(target_id)]})
        assert second_preview["records"] == 0
        second = await client.post(
            "/api/v1/trash/erasures",
            headers=headers,
            json={"node_ids": [str(target_id)], "digest": second_preview["digest"]},
        )
        assert second.status_code == 200, second.text
        assert second.json()["records"] == 0

        # A restore of a purged record is refused.
        restore = await client.post(
            f"/api/v1/nodes/{target_id}/restore-deleted?expected_version=999",
            headers=headers,
        )
        assert restore.status_code in {409, 404}

        # A read answers as if it never existed, and Trash leaves it out.
        assert (await client.get(f"/api/v1/nodes/{target_id}", headers=headers)).status_code == 404
        trash = await client.get("/api/v1/nodes/deleted", headers=headers)
        assert trash.status_code == 200
        assert all(item["node_id"] != str(target_id) for item in trash.json()["items"])


async def test_restore_between_preview_and_erasure_is_refused(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        target = await _create_node(client, headers, name=f"{MARKER} restored before erasure")
        target_id = uuid.UUID(target["id"])
        await _tombstone(client, headers, target_id, int(target["version"]))
        preview = await _preview(client, headers, {"node_ids": [str(target_id)]})

        tombstoned = await client.get(f"/api/v1/nodes/{target_id}", headers=headers)
        assert tombstoned.status_code == 404
        restore = await client.post(
            f"/api/v1/nodes/{target_id}/restore-deleted?expected_version={target['version'] + 1}",
            headers=headers,
        )
        assert restore.status_code == 200, restore.text

        stale = await client.post(
            "/api/v1/trash/erasures",
            headers=headers,
            json={"node_ids": [str(target_id)], "digest": preview["digest"]},
        )
        assert stale.status_code == 409, stale.text
        assert stale.json()["detail"]["code"] == "erasure_preview_changed"


async def test_upload_of_the_same_bytes_waits_for_erasure(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with app.state.session_factory() as session, session.begin():
            from pandary.db.models import Account

            owner = Account(
                id=uuid.uuid7(),
                email="race@example.test",
                normalized_email="race@example.test",
                password_hash="unusable",
            )
            session.add(owner)
            await session.flush()
            workspace = Workspace(
                id=uuid.uuid7(),
                owner_account_id=owner.id,
                name="Race",
                slug=f"race-{uuid.uuid4().hex[:8]}",
            )
            session.add(workspace)
            await session.flush()
            workspace_id = workspace.id

            content = b"race bytes"
            sha256 = hashlib.sha256(content).hexdigest()
            storage_key = content_addressed_storage_key(
                workspace_id=workspace_id, namespace="originals", sha256=sha256
            )
            path = safe_media_path(settings.media_root, storage_key)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            erasure = Erasure(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_ids=[],
                media_keys=[storage_key],
                state="pending",
            )
            session.add(erasure)
            erasure_id = erasure.id

        removed = asyncio.Event()
        release = asyncio.Event()
        upload_finished = asyncio.Event()

        async def erase() -> None:
            async with app.state.session_factory() as session:
                await finish_erasure(
                    session,
                    media_root=settings.media_root,
                    erasure_id=erasure_id,
                )
                removed.set()
                await release.wait()
                await session.commit()

        async def upload() -> None:
            async with app.state.session_factory() as session:
                # The uploader takes the same lock before publishing its row.
                from pandary.media.erasure import lock_media_writers

                await lock_media_writers(session, storage_key=storage_key)
                path.write_bytes(content)
                session.add(
                    MediaAsset(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        sha256=sha256,
                        storage_key=storage_key,
                        mime_type="image/jpeg",
                        byte_size=len(content),
                        status="available",
                    )
                )
                await session.commit()
                upload_finished.set()

        erasure_task = asyncio.create_task(erase())
        await removed.wait()
        upload_task = asyncio.create_task(upload())
        await asyncio.sleep(0.3)
        assert not upload_finished.is_set(), "upload must wait for the erasure lock"
        release.set()
        await erasure_task
        await asyncio.wait_for(upload_task, timeout=10)
        assert path.is_file()
        async with app.state.session_factory() as session:
            assert (
                await session.scalar(
                    select(MediaAsset.id).where(MediaAsset.storage_key == storage_key)
                )
                is not None
            )


async def test_restore_replays_the_ledger_over_a_live_record(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        parent = await _create_node(client, headers, name="parent that stays")
        target = await _create_node(
            client, headers, name=f"{MARKER} restored record", parent_id=parent["id"]
        )
        target_id = uuid.UUID(target["id"])
        parent_id = uuid.UUID(parent["id"])
        child = await _create_node(
            client, headers, name="child that stays", parent_id=str(target_id)
        )
        child_id = uuid.UUID(child["id"])
        async with app.state.session_factory() as session:
            workspace_id = cast(uuid.UUID, await session.scalar(select(Workspace.id)))

        # An older backup would still show the record live. Simulate that copy:
        # a ledger names it, but the database has it live again.
        erasure_id = uuid.uuid7()
        ledger = tmp_path / "restore-ledger.jsonl"
        await append_ledger_entry(
            ledger,
            LedgerEntry(
                erasure_id=erasure_id,
                workspace_id=workspace_id,
                at=datetime.now(UTC),
                node_ids=(target_id,),
            ),
        )
        assert parent_id != target_id
        assert child_id != target_id
        # Replay the same erasure code the admin command uses.
        from pandary.administration.erasures import execute_erasures

        arguments = type("Args", (), {"erasure_command": "apply", "ledger": str(ledger)})()
        async with app.state.session_factory() as session:
            result = await execute_erasures(session, arguments)  # type: ignore[arg-type]
        assert result["repeated"] == 1
        async with app.state.session_factory() as session:
            shell = await session.get(Node, target_id)
            assert shell is not None and shell.purged_at is not None
            moved = await session.get(Node, child_id)
            assert moved is not None
            assert moved.parent_id == parent_id
            event = await session.scalar(
                select(ContainmentEvent).where(
                    ContainmentEvent.node_id == child_id,
                    ContainmentEvent.reason == "parent erased",
                )
            )
            assert event is not None
            assert event.new_parent_id == parent_id


async def test_append_only_guards_allow_exactly_one_marked_blank(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        node = await _create_node(client, headers, name="guarded record")
        node_id = uuid.UUID(node["id"])
        async with app.state.session_factory() as session:
            workspace_id = cast(uuid.UUID, await session.scalar(select(Workspace.id)))
            account_id = cast(
                uuid.UUID,
                await session.scalar(text("SELECT account_id FROM workspace_members LIMIT 1")),
            )

        async def seed() -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
            async with app.state.session_factory() as session, session.begin():
                audit = AuditEvent(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    action="node.updated",
                    subject_type="node",
                    subject_id=node_id,
                    detail={"name": "kept"},
                    occurred_at=datetime.now(UTC),
                )
                containment = ContainmentEvent(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    node_id=node_id,
                    actor_account_id=account_id,
                    node_version=1,
                    occurred_at=datetime.now(UTC),
                    reason="kept",
                )
                change = ChangeEvent(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    entity_type="node",
                    entity_id=node_id,
                    operation="updated",
                    changed_fields={"name": "kept"},
                )
                session.add_all([audit, containment, change])
                return audit.id, containment.id, change.id

        from sqlalchemy.exc import DBAPIError

        async def attempt(sql: str, parameters: dict[str, object], *, erasure: str | None) -> None:
            async with app.state.session_factory() as session:
                if erasure is not None:
                    await session.execute(
                        text("SELECT set_config('pandary.erasure', :value, true)"),
                        {"value": erasure},
                    )
                await session.execute(text(sql), parameters)
                await session.commit()

        audit_id, containment_id, change_id = await seed()
        cases = [
            (
                "UPDATE audit_events SET detail = '{}'::jsonb WHERE id = :id",
                {"id": audit_id},
                None,
            ),
            (
                "UPDATE audit_events SET detail = '{}'::jsonb WHERE id = :id",
                {"id": audit_id},
                "off",
            ),
            (
                "UPDATE audit_events SET detail = '{\"leak\": 1}'::jsonb WHERE id = :id",
                {"id": audit_id},
                "on",
            ),
            (
                "UPDATE audit_events SET detail = '{}'::jsonb, action = 'changed' WHERE id = :id",
                {"id": audit_id},
                "on",
            ),
            (
                "DELETE FROM audit_events WHERE id = :id",
                {"id": audit_id},
                "on",
            ),
            (
                "UPDATE containment_events SET reason = NULL WHERE id = :id",
                {"id": containment_id},
                None,
            ),
            (
                "UPDATE containment_events SET reason = 'still here' WHERE id = :id",
                {"id": containment_id},
                "on",
            ),
            (
                "DELETE FROM containment_events WHERE id = :id",
                {"id": containment_id},
                "on",
            ),
            (
                (
                    "UPDATE change_events SET changed_fields = '{}'::jsonb, "
                    "operation = 'x' WHERE id = :id"
                ),
                {"id": change_id},
                "on",
            ),
            (
                "DELETE FROM change_events WHERE id = :id",
                {"id": change_id},
                "on",
            ),
        ]
        for sql, parameters, erasure in cases:
            with pytest.raises(DBAPIError):
                await attempt(sql, parameters, erasure=erasure)

        # The marked blanks, and the existing commit_seq/cursor_id exception, pass.
        await attempt(
            "UPDATE audit_events SET detail = '{}'::jsonb WHERE id = :id",
            {"id": audit_id},
            erasure="on",
        )
        await attempt(
            "UPDATE containment_events SET reason = NULL WHERE id = :id",
            {"id": containment_id},
            erasure="on",
        )
        await attempt(
            "UPDATE change_events SET changed_fields = '{}'::jsonb WHERE id = :id",
            {"id": change_id},
            erasure="on",
        )
        await attempt(
            "UPDATE change_events SET commit_seq = commit_seq WHERE id = :id",
            {"id": change_id},
            erasure=None,
        )
        async with app.state.session_factory() as session:
            assert (
                await session.scalar(select(AuditEvent.detail).where(AuditEvent.id == audit_id))
                == {}
            )
            assert (
                await session.scalar(
                    select(ContainmentEvent.reason).where(ContainmentEvent.id == containment_id)
                )
                is None
            )


async def test_whole_trash_job_runs_batch_by_batch(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        nodes = [
            await _create_node(client, headers, name=f"job record {index}") for index in range(3)
        ]
        for node in nodes:
            await _tombstone(client, headers, uuid.UUID(node["id"]), int(node["version"]))

        preview = await _preview(client, headers, {"all": True})
        assert preview["records"] == 3
        started = await client.post(
            "/api/v1/trash/erasures",
            headers=headers,
            json={"all": True, "digest": preview["digest"]},
        )
        assert started.status_code == 202, started.text
        job_id = uuid.UUID(started.json()["job_id"])

        current = await client.get("/api/v1/trash/erasures/current", headers=headers)
        assert current.status_code == 200
        assert current.json() == {
            "state": "queued",
            "done": 0,
            "total": 3,
            "blocked": 0,
        }

        async with app.state.session_factory() as session:
            workspace_id = cast(uuid.UUID, await session.scalar(select(Workspace.id)))
        async with app.state.session_factory() as session:
            still_active = await run_erasure_job_once(
                session, workspace_id=workspace_id, job_id=job_id
            )
            await session.commit()
        assert still_active is False

        current = await client.get("/api/v1/trash/erasures/current", headers=headers)
        assert current.json() is None
        async with app.state.session_factory() as session:
            job = await session.get(ErasureJob, job_id)
            assert job is not None
            assert job.state == "completed"
            assert job.done == job.total == 3
            for node in nodes:
                shell = await session.get(Node, uuid.UUID(node["id"]))
                assert shell is not None and shell.purged_at is not None
            erasures = list(
                (await session.scalars(select(Erasure).where(Erasure.job_id == job_id))).all()
            )
            assert len(erasures) == 1
            assert len(erasures[0].node_ids) == 3


async def test_auto_empty_queues_only_due_records(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        due = await _create_node(client, headers, name="due record")
        recent = await _create_node(client, headers, name="recent record")
        await _tombstone(client, headers, uuid.UUID(due["id"]), int(due["version"]))
        await _tombstone(client, headers, uuid.UUID(recent["id"]), int(recent["version"]))
        async with app.state.session_factory() as session, session.begin():
            workspace = await session.scalar(select(Workspace))
            assert workspace is not None
            workspace.trash_auto_empty = True
            tombstone = await session.scalar(
                select(NodeTombstone).where(NodeTombstone.node_id == uuid.UUID(due["id"]))
            )
            assert tombstone is not None
            tombstone.deleted_at = datetime.now(UTC) - timedelta(days=40)
            tombstone.purge_after = datetime.now(UTC) - timedelta(hours=1)

        async with app.state.session_factory() as session, session.begin():
            queued = await queue_automatic_erasures(session)
        assert len(queued) == 1
        async with app.state.session_factory() as session, session.begin():
            job = await session.get(ErasureJob, queued[0])
            assert job is not None
            assert job.source == "automatic"
            assert job.total == 1
            # A second pass does not queue the same workspace twice.
            assert await queue_automatic_erasures(session) == []


async def test_sweep_never_follows_links_and_stops_on_an_empty_database(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        # A truly empty database plus an old file must stop the sweep.
        old_file = (
            settings.media_root / "workspaces" / str(uuid.uuid4()) / "originals" / "aa" / ("a" * 64)
        )
        old_file.parent.mkdir(parents=True)
        old_file.write_bytes(b"orphan")
        past = (datetime.now(UTC) - timedelta(days=30)).timestamp()
        os.utime(old_file, (past, past))
        result = await sweep_orphaned_media(
            app.state.session_factory, media_root=settings.media_root, limit=10
        )
        assert result.stopped_on_empty_database is True
        assert result.removed == 0
        assert old_file.is_file()

        # With one referenced row the sweep may run: it removes the old orphan,
        # keeps the referenced file, the fresh file and the symlink.
        outside = tmp_path / "outside.txt"
        outside.write_text("must stay", encoding="utf-8")
        link = settings.media_root / "workspaces" / "link" / "originals"
        link.parent.mkdir(parents=True)
        link.symlink_to(tmp_path)
        fresh_file = (
            settings.media_root / "workspaces" / str(uuid.uuid4()) / "originals" / "bb" / ("b" * 64)
        )
        fresh_file.parent.mkdir(parents=True)
        fresh_file.write_bytes(b"fresh")
        async with app.state.session_factory() as session, session.begin():
            owner = await session.scalar(select(Workspace.owner_account_id).limit(1))
            if owner is None:
                from pandary.db.models import Account

                account = Account(
                    id=uuid.uuid7(),
                    email="sweep@example.test",
                    normalized_email="sweep@example.test",
                    password_hash="unusable",
                )
                session.add(account)
                await session.flush()
                owner = account.id
            workspace = Workspace(
                id=uuid.uuid7(),
                owner_account_id=owner,
                name="Sweep",
                slug=f"sweep-{uuid.uuid4().hex[:8]}",
            )
            session.add(workspace)
            await session.flush()
            referenced_key = f"workspaces/{workspace.id}/originals/cc/{'c' * 64}"
            referenced_file = safe_media_path(settings.media_root, referenced_key)
            referenced_file.parent.mkdir(parents=True)
            referenced_file.write_bytes(b"referenced")
            os.utime(referenced_file, (past, past))
            session.add(
                MediaAsset(
                    id=uuid.uuid7(),
                    workspace_id=workspace.id,
                    sha256="c" * 64,
                    storage_key=referenced_key,
                    mime_type="image/jpeg",
                    byte_size=10,
                    status="available",
                )
            )
        orphan = (
            settings.media_root / "workspaces" / str(workspace.id) / "originals" / "zz" / ("z" * 64)
        )
        orphan.parent.mkdir(parents=True)
        orphan.write_bytes(b"orphan")
        os.utime(orphan, (past, past))
        result = await sweep_orphaned_media(
            app.state.session_factory, media_root=settings.media_root, limit=10
        )
        assert result.stopped_on_empty_database is False
        assert result.removed == 1
        # A folder of a workspace this database does not know is never touched.
        assert old_file.is_file()
        assert not orphan.exists()
        assert referenced_file.is_file()
        assert fresh_file.is_file()
        assert link.is_symlink()
        assert outside.read_text(encoding="utf-8") == "must stay"


async def test_trash_settings_and_the_batch_limit(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)

        current = await client.get("/api/v1/trash/settings", headers=headers)
        assert current.status_code == 200
        assert current.json() == {
            "auto_empty": False,
            "grace_days": settings.node_tombstone_grace_days,
        }
        changed = await client.put(
            "/api/v1/trash/settings",
            headers=headers,
            json={"auto_empty": True},
        )
        assert changed.status_code == 200, changed.text
        assert changed.json()["auto_empty"] is True
        async with app.state.session_factory() as session:
            workspace = await session.scalar(select(Workspace))
            assert workspace is not None and workspace.trash_auto_empty is True
            event = await session.scalar(
                select(AuditEvent).where(AuditEvent.action == "workspace.trash_auto_empty_changed")
            )
            assert event is not None
            assert event.detail == {"auto_empty": True}

        live = await _create_node(client, headers, name="still live")
        refused = await client.post(
            "/api/v1/trash/erasure-preview",
            headers=headers,
            json={"node_ids": [live["id"]]},
        )
        assert refused.status_code == 409

        too_many = [str(uuid.uuid4()) for _ in range(101)]
        refused = await client.post(
            "/api/v1/trash/erasure-preview",
            headers=headers,
            json={"node_ids": too_many},
        )
        assert refused.status_code == 422
        refused = await client.post(
            "/api/v1/trash/erasures",
            headers=headers,
            json={"node_ids": too_many, "digest": "0" * 64},
        )
        assert refused.status_code == 422


async def test_worker_dispatches_erasure_events(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        from pandary.db.models import Account
        from pandary.worker import _handle_event

        key = f"workspaces/{uuid.uuid4()}/originals/aa/{'a' * 64}"
        path = safe_media_path(settings.media_root, key)
        path.parent.mkdir(parents=True)
        path.write_bytes(b"bytes")
        async with app.state.session_factory() as session, session.begin():
            owner = Account(
                id=uuid.uuid7(),
                email="worker@example.test",
                normalized_email="worker@example.test",
                password_hash="unusable",
            )
            session.add(owner)
            await session.flush()
            workspace = Workspace(
                id=uuid.UUID(key.split("/")[1]),
                owner_account_id=owner.id,
                name="Worker",
                slug=f"worker-{uuid.uuid4().hex[:8]}",
            )
            session.add(workspace)
            await session.flush()
            erasure = Erasure(
                id=uuid.uuid7(),
                workspace_id=workspace.id,
                node_ids=[],
                media_keys=[key],
                state="pending",
            )
            session.add(erasure)
            job = ErasureJob(
                id=uuid.uuid7(),
                workspace_id=workspace.id,
                source="manual",
                state="queued",
                planned=[{"id": str(uuid.uuid4()), "version": 1}],
                done=0,
                total=1,
            )
            session.add(job)
            erasure_id, job_id, workspace_id = erasure.id, job.id, workspace.id

        async with app.state.session_factory() as session:
            await _handle_event(
                session,
                OutboxEvent(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    event_key=f"test-finish-{uuid.uuid4()}",
                    topic="erasure.finish",
                    aggregate_type="erasure",
                    aggregate_id=erasure_id,
                    payload={"erasure_id": str(erasure_id)},
                ),
                runtime_settings=settings,
            )
            await session.commit()
        async with app.state.session_factory() as session:
            erasure = await session.get(Erasure, erasure_id)
            assert erasure is not None and erasure.state == "finished"
        assert not path.exists()

        async with app.state.session_factory() as session:
            await _handle_event(
                session,
                OutboxEvent(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    event_key=f"test-run-{uuid.uuid4()}",
                    topic="erasure.run",
                    aggregate_type="erasure_job",
                    aggregate_id=job_id,
                    payload={"job_id": str(job_id)},
                ),
                runtime_settings=settings,
            )
            await session.commit()
        async with app.state.session_factory() as session:
            job = await session.get(ErasureJob, job_id)
            assert job is not None
            assert job.state == "completed"
            assert job.done == 1


async def test_whole_trash_erases_more_than_one_batch(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        async with app.state.session_factory() as session, session.begin():
            workspace_id = cast(uuid.UUID, await session.scalar(select(Workspace.id)))
            account_id = cast(
                uuid.UUID,
                await session.scalar(text("SELECT account_id FROM workspace_members LIMIT 1")),
            )
            kind_id = cast(
                uuid.UUID,
                await session.scalar(select(NodeKind.id).where(NodeKind.stable_key == "item")),
            )
            now = datetime.now(UTC)
            for _ in range(105):
                node = Node(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    kind_id=kind_id,
                    created_by_account_id=account_id,
                    provisional_name="batch record",
                    record_state="captured",
                    deleted_at=now,
                )
                session.add(node)
                await session.flush()
                session.add(
                    NodeTombstone(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        node_id=node.id,
                        state="active",
                        deleted_at=now,
                        deletion_version=node.version,
                        purge_after=now + timedelta(days=30),
                        deletion_operation_id=uuid.uuid7(),
                    )
                )

        preview = await _preview(client, headers, {"all": True})
        assert preview["records"] == 105
        started = await client.post(
            "/api/v1/trash/erasures",
            headers=headers,
            json={"all": True, "digest": preview["digest"]},
        )
        assert started.status_code == 202, started.text
        job_id = uuid.UUID(started.json()["job_id"])
        for _ in range(3):
            async with app.state.session_factory() as session:
                active = await run_erasure_job_once(
                    session, workspace_id=workspace_id, job_id=job_id
                )
                await session.commit()
            if not active:
                break
        async with app.state.session_factory() as session:
            job = await session.get(ErasureJob, job_id)
            assert job is not None
            assert job.state == "completed"
            assert job.done == job.total == 105
            remaining = await session.scalar(
                select(func.count(Node.id)).where(
                    Node.workspace_id == workspace_id,
                    Node.purged_at.is_(None),
                )
            )
            assert remaining == 0
            batches = await session.scalar(
                select(func.count(Erasure.id)).where(Erasure.job_id == job_id)
            )
            assert batches == 2


def _jpeg(colour: tuple[int, int, int], *, size: tuple[int, int] = (24, 24)) -> bytes:
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", size, colour).save(buffer, format="JPEG")
    return buffer.getvalue()


async def _upload_media(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    content: bytes,
    mime_type: str,
    *,
    ingestion_entry_id: uuid.UUID | None = None,
) -> uuid.UUID:
    manifest = await client.post(
        "/api/v1/media/uploads",
        headers=headers,
        json={
            "client_upload_id": str(uuid.uuid7()),
            "ingestion_entry_id": (
                str(ingestion_entry_id) if ingestion_entry_id is not None else None
            ),
            "expected_sha256": hashlib.sha256(content).hexdigest(),
            "expected_size": len(content),
            "mime_type": mime_type,
        },
    )
    assert manifest.status_code == 201, manifest.text
    upload = manifest.json()
    completed = await client.put(
        f"/api/v1/media/uploads/{upload['id']}",
        headers={**headers, "Content-Type": mime_type},
        content=content,
    )
    assert completed.status_code == 200, completed.text
    media = completed.json()["media"]
    assert media is not None
    return uuid.UUID(media["id"])


async def _drain_outbox(
    app: FastAPI,
    *,
    workspace_id: uuid.UUID,
    settings: Settings,
    topics: set[str],
) -> int:
    from pandary.worker import _handle_event

    async with app.state.session_factory() as session:
        event_ids = list(
            (
                await session.scalars(
                    select(OutboxEvent.id)
                    .where(
                        OutboxEvent.workspace_id == workspace_id,
                        OutboxEvent.topic.in_(topics),
                        OutboxEvent.state.in_(("pending", "retry_wait")),
                    )
                    .order_by(OutboxEvent.created_at, OutboxEvent.id)
                )
            ).all()
        )
    for event_id in event_ids:
        async with app.state.session_factory() as session:
            event = await session.get(OutboxEvent, event_id)
            if event is None:
                continue
            await _handle_event(session, event, runtime_settings=settings)
            await session.commit()
    return len(event_ids)


async def test_http_capture_then_erasure_removes_every_byte(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        # The web app creates the ingestion batch first, then uploads each file
        # against its entry id.
        batch = await client.post(
            "/api/v1/ingestion-batches",
            headers=headers,
            json={
                "processing_intent": "none",
                "mode": "loose_item",
                "title": f"{MARKER} web batch",
                "entries": [
                    {
                        "kind": "photo",
                        "node_kind_key": "item",
                        "provisional_name": f"{MARKER} captured",
                        "note": f"{MARKER} capture note",
                        "expected_upload_count": 2,
                        "media_asset_ids": [],
                    }
                ],
            },
        )
        assert batch.status_code == 201, batch.text
        entry = batch.json()["entries"][0]
        node_id = uuid.UUID(entry["node_id"])
        web_photo_one = await _upload_media(
            client,
            headers,
            _jpeg((10, 20, 30)),
            "image/jpeg",
            ingestion_entry_id=uuid.UUID(entry["id"]),
        )
        web_photo_two = await _upload_media(
            client,
            headers,
            _jpeg((40, 50, 60)),
            "image/jpeg",
            ingestion_entry_id=uuid.UUID(entry["id"]),
        )

        # The phone uses a bearer session, uploads without an entry, then
        # appends the finished media to the record.
        login = await client.post(
            "/api/v1/auth/login",
            json={
                "email": OWNER_EMAIL,
                "password": OWNER_PASSWORD,
                "client_kind": "mobile",
                "device": {
                    "id": str(uuid.uuid7()),
                    "display_name": "Erasure phone",
                    "platform": "android",
                    "app_version": "erasure-integration",
                    "api_version": "v1",
                },
            },
        )
        assert login.status_code == 200, login.text
        bearer = {"Authorization": f"Bearer {login.json()['access_token']}"}
        phone_photo = await _upload_media(client, bearer, _jpeg((70, 80, 90)), "image/jpeg")
        recording = await _upload_media(
            client,
            bearer,
            b"\x1aE\xdf\xa3" + b"\x00" * 64,
            "audio/webm",
        )
        detail = await client.get(f"/api/v1/nodes/{node_id}", headers=bearer)
        assert detail.status_code == 200, detail.text
        version = int(detail.json()["version"])
        appended_photo = await client.post(
            f"/api/v1/nodes/{node_id}/evidence",
            headers=bearer,
            json={
                "expected_version": version,
                "media_asset_id": str(phone_photo),
                "client_operation_id": str(uuid.uuid7()),
                "raw_user_text": f"{MARKER} added photo",
            },
        )
        assert appended_photo.status_code == 200, appended_photo.text
        version = int(appended_photo.json()["version"])
        appended_recording = await client.post(
            f"/api/v1/nodes/{node_id}/evidence",
            headers=bearer,
            json={
                "expected_version": version,
                "media_asset_id": str(recording),
                "client_operation_id": str(uuid.uuid7()),
                "raw_user_text": f"{MARKER} added recording",
            },
        )
        assert appended_recording.status_code == 200, appended_recording.text
        version = int(appended_recording.json()["version"])

        # A variant read queues the derivative work; the worker events then run.
        for media_id in (web_photo_one, web_photo_two, phone_photo):
            read = await client.get(
                f"/api/v1/media/assets/{media_id}?variant=preview", headers=headers
            )
            assert read.status_code == 200, read.text
        async with app.state.session_factory() as session:
            workspace_id = cast(uuid.UUID, await session.scalar(select(Workspace.id)))
        await _drain_outbox(
            app,
            workspace_id=workspace_id,
            settings=settings,
            topics={"media.derive_image"},
        )

        async with app.state.session_factory() as session:
            media_rows = (
                await session.execute(
                    select(MediaAsset.storage_key, MediaAsset.byte_size).where(
                        MediaAsset.workspace_id == workspace_id
                    )
                )
            ).all()
            derivative_count = await session.scalar(
                select(func.count(MediaAsset.id)).where(
                    MediaAsset.workspace_id == workspace_id,
                    MediaAsset.original_asset_id.is_not(None),
                )
            )
        assert derivative_count and derivative_count > 0, "no derivative was produced"
        expected_bytes = sum(dict(media_rows).values())
        expected_originals = [key for key, _size in media_rows if "/originals/" in key]
        assert len(expected_originals) == 4

        await _tombstone(client, headers, node_id, version)
        preview = await _preview(client, headers, {"node_ids": [str(node_id)]})
        assert preview["records"] == 1
        assert preview["photos"] == 3
        assert preview["notes"] == 1
        assert preview["bytes"] == expected_bytes

        started = await client.post(
            "/api/v1/trash/erasures",
            headers=headers,
            json={"node_ids": [str(node_id)], "digest": preview["digest"]},
        )
        assert started.status_code == 200, started.text
        await _drain_outbox(
            app,
            workspace_id=workspace_id,
            settings=settings,
            topics={"erasure.finish"},
        )

        for key, _size in media_rows:
            assert not safe_media_path(settings.media_root, key).exists(), key
        remaining = list(candidate_files(settings.media_root))
        assert remaining == [], remaining


async def test_upload_session_protects_only_until_its_bytes_are_attached(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        erased = await _create_node(client, headers, name="upload owner")
        sibling = await _create_node(client, headers, name="upload sibling")
        erased_id = uuid.UUID(erased["id"])
        sibling_id = uuid.UUID(sibling["id"])

        now = datetime.now(UTC)
        async with app.state.session_factory() as session, session.begin():
            workspace_id = cast(uuid.UUID, await session.scalar(select(Workspace.id)))
            account_id = cast(
                uuid.UUID,
                await session.scalar(text("SELECT account_id FROM workspace_members LIMIT 1")),
            )
            batch = IngestionBatch(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                client_operation_id=uuid.uuid7(),
                created_by_account_id=account_id,
                mode="single",
                status="accepted",
            )
            session.add(batch)
            await session.flush()
            erased_entry = IngestionEntry(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                batch_id=batch.id,
                client_entry_id=uuid.uuid7(),
                position=0,
                entry_type="photo",
                status="accepted",
                node_id=erased_id,
            )
            sibling_entry = IngestionEntry(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                batch_id=batch.id,
                client_entry_id=uuid.uuid7(),
                position=1,
                entry_type="photo",
                status="accepted",
                node_id=sibling_id,
            )
            session.add_all([erased_entry, sibling_entry])
            media = MediaAsset(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                sha256="8" * 64,
                storage_key=f"workspaces/{workspace_id}/originals/88/{'8' * 64}",
                mime_type="image/jpeg",
                byte_size=8,
                status="available",
            )
            session.add(media)
            await session.flush()
            upload = UploadSession(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                client_upload_id=uuid.uuid7(),
                media_asset_id=media.id,
                expected_sha256=media.sha256,
                expected_size=media.byte_size,
                committed_size=media.byte_size,
                mime_type=media.mime_type,
                temporary_storage_key=f"staging/{workspace_id}/{uuid.uuid4()}.part",
                status="committed",
                expires_at=now + timedelta(hours=1),
                committed_at=now,
            )
            session.add(upload)
            node = await session.get(Node, erased_id)
            assert node is not None
            node.deleted_at = now
            node.representative_media_id = media.id
            node.representative_media_source = "manual"
            session.add(
                NodeTombstone(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    node_id=erased_id,
                    state="active",
                    deleted_at=now,
                    deletion_version=node.version,
                    purge_after=now + timedelta(days=30),
                    deletion_operation_id=uuid.uuid7(),
                )
            )
            media_id, upload_id = media.id, upload.id
            erased_entry_id, sibling_entry_id = erased_entry.id, sibling_entry.id

        async def _media_ids() -> tuple[uuid.UUID, ...]:
            async with app.state.session_factory() as session:
                plan = await build_erasure_plan(
                    session,
                    workspace_id=workspace_id,
                    node_ids=[erased_id],
                    now=datetime.now(UTC),
                )
            return plan.media_ids

        # An unattached, unexpired upload is still on its way in.
        assert media_id not in await _media_ids()

        async def _set_upload(**values: object) -> None:
            async with app.state.session_factory() as session, session.begin():
                upload = await session.get(UploadSession, upload_id)
                assert upload is not None
                for name, value in values.items():
                    setattr(upload, name, value)

        # An entry of a surviving record still expects it.
        await _set_upload(ingestion_entry_id=sibling_entry_id)
        assert media_id not in await _media_ids()
        # An entry of the erased record does not.
        await _set_upload(ingestion_entry_id=erased_entry_id)
        assert media_id in await _media_ids()
        # An expired session is history.
        await _set_upload(ingestion_entry_id=None, expires_at=now - timedelta(hours=1))
        assert media_id in await _media_ids()
        await _set_upload(expires_at=now + timedelta(hours=1))

        async with app.state.session_factory() as session, session.begin():
            observation = Observation(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=erased_id,
                kind="photo",
                actor_account_id=account_id,
                client_operation_id=uuid.uuid7(),
                received_at=now,
            )
            session.add(observation)
            await session.flush()
            session.add(
                ObservationMedia(
                    workspace_id=workspace_id,
                    observation_id=observation.id,
                    media_asset_id=media_id,
                    role="original",
                    position=0,
                )
            )
        # Attached to the erased record itself: it goes with the record.
        assert media_id in await _media_ids()

        async with app.state.session_factory() as session, session.begin():
            sibling_observation = Observation(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=sibling_id,
                kind="photo",
                actor_account_id=account_id,
                client_operation_id=uuid.uuid7(),
                received_at=now,
            )
            session.add(sibling_observation)
            await session.flush()
            session.add(
                ObservationMedia(
                    workspace_id=workspace_id,
                    observation_id=sibling_observation.id,
                    media_asset_id=media_id,
                    role="original",
                    position=1,
                )
            )
        # A surviving record uses it, so it stays.
        assert media_id not in await _media_ids()


async def test_maintenance_finishes_stale_erasure_file_cleanup(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with app.state.session_factory() as session, session.begin():
            from pandary.db.models import Account

            owner = Account(
                id=uuid.uuid7(),
                email="stale@example.test",
                normalized_email="stale@example.test",
                password_hash="unusable",
            )
            session.add(owner)
            await session.flush()
            workspace = Workspace(
                id=uuid.uuid7(),
                owner_account_id=owner.id,
                name="Stale",
                slug=f"stale-{uuid.uuid4().hex[:8]}",
            )
            session.add(workspace)
            await session.flush()
            workspace_id = workspace.id
            now = datetime.now(UTC)
            keys: dict[str, str] = {}
            for name, sha, age in (
                ("old", "a" * 64, timedelta(hours=2)),
                ("new", "b" * 64, timedelta()),
            ):
                key = f"workspaces/{workspace_id}/originals/{sha[:2]}/{sha}"
                path = safe_media_path(settings.media_root, key)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"x")
                keys[name] = key
                session.add(
                    Erasure(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        node_ids=[],
                        media_keys=[key],
                        state="pending",
                        created_at=now - age,
                    )
                )
        async with app.state.session_factory() as session:
            finished = await finish_stale_erasures(
                app.state.session_factory,
                media_root=settings.media_root,
                now=datetime.now(UTC),
            )
            report = await pending_erasure_report(await session.connection())
        assert finished == 1
        assert report == {"pending": 1, "pending_older_than_a_day": 0}
        assert not safe_media_path(settings.media_root, keys["old"]).exists()
        assert safe_media_path(settings.media_root, keys["new"]).exists()
        async with app.state.session_factory() as session, session.begin():
            fresh = await session.scalar(select(Erasure).where(Erasure.state == "pending"))
            assert fresh is not None
            fresh.created_at = datetime.now(UTC) - timedelta(days=2)
        async with app.state.session_factory() as session:
            report = await pending_erasure_report(await session.connection())
        assert report == {"pending": 1, "pending_older_than_a_day": 1}


class _Queue:
    """The few answers that doctor asks of Valkey."""

    @classmethod
    def from_url(cls, _url: str) -> _Queue:
        return cls()

    async def ping(self) -> bool:
        return True

    async def xlen(self, _stream: str) -> int:
        return 0

    async def xinfo_groups(self, _stream: str) -> list[dict[str, object]]:
        return [{"name": "pandary-workers", "pending": 0, "lag": 0, "consumers": 1}]

    async def aclose(self) -> None:
        return None


async def test_doctor_reports_pending_deletions_and_files_held_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    monkeypatch.setattr("pandary.smoke.get_settings", lambda: settings)
    monkeypatch.setattr("pandary.smoke.Redis", _Queue)
    async with _running(settings) as app, _client(app) as client:
        await _bootstrap(client)
        async with app.state.session_factory() as session, session.begin():
            workspace_id = (await session.scalars(select(Workspace.id))).one()
            session.add(
                Erasure(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    node_ids=[],
                    media_keys=[],
                    state="pending",
                    created_at=datetime.now(UTC) - timedelta(days=2),
                )
            )

        report = await smoke_report()

    assert report["postgres"] == report["valkey"] == report["media"] == "ok"
    assert report["erasure_pending"] == 1
    assert report["erasure_pending_older_than_a_day"] == 1
    assert report["media_files_held_back"] == 0


async def test_sweep_does_not_lock_a_large_referenced_tree(tmp_path: Path) -> None:
    """The old per-file locking would exhaust PostgreSQL's lock table here."""

    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with app.state.session_factory() as session, session.begin():
            from pandary.db.models import Account

            owner = Account(
                id=uuid.uuid7(),
                email="sweep-tree@example.test",
                normalized_email="sweep-tree@example.test",
                password_hash="unusable",
            )
            session.add(owner)
            await session.flush()
            workspace = Workspace(
                id=uuid.uuid7(),
                owner_account_id=owner.id,
                name="Sweep tree",
                slug=f"sweep-tree-{uuid.uuid4().hex[:8]}",
            )
            session.add(workspace)
            await session.flush()
            workspace_id = workspace.id
            past = (datetime.now(UTC) - timedelta(days=30)).timestamp()
            rows = []
            for index in range(3_300):
                sha = f"{index:064x}"
                key = f"workspaces/{workspace_id}/originals/{sha[:2]}/{sha}"
                path = safe_media_path(settings.media_root, key)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"x")
                os.utime(path, (past, past))
                rows.append(
                    {
                        "id": uuid.uuid7(),
                        "workspace_id": workspace_id,
                        "sha256": sha,
                        "storage_key": key,
                        "mime_type": "image/jpeg",
                        "byte_size": 1,
                        "status": "available",
                        "derivation": {},
                    }
                )
            await session.execute(insert(MediaAsset), rows)
        orphan_key = f"workspaces/{workspace_id}/originals/zz/{'z' * 64}"
        orphan = safe_media_path(settings.media_root, orphan_key)
        orphan.parent.mkdir(parents=True, exist_ok=True)
        orphan.write_bytes(b"orphan")
        os.utime(orphan, (past, past))

        async with app.state.session_factory() as session:
            result = await sweep_orphaned_media(
                app.state.session_factory,
                media_root=settings.media_root,
                limit=10,
            )
        assert result.removed == 1
        assert result.referenced == 3_300
        assert not orphan.exists()


async def test_erasure_batch_is_fast_on_a_large_database(tmp_path: Path) -> None:
    """Measure one 100-record batch against big idempotency, outbox and change tables."""

    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        await _bootstrap(client)
        async with app.state.session_factory() as session, session.begin():
            workspace_id = cast(uuid.UUID, await session.scalar(select(Workspace.id)))
            account_id = cast(
                uuid.UUID,
                await session.scalar(text("SELECT account_id FROM workspace_members LIMIT 1")),
            )
            kind_id = cast(
                uuid.UUID,
                await session.scalar(select(NodeKind.id).where(NodeKind.stable_key == "item")),
            )
            now = datetime.now(UTC)
            node_ids = [uuid.uuid7() for _ in range(100)]
            session.add_all(
                [
                    Node(
                        id=node_id,
                        workspace_id=workspace_id,
                        kind_id=kind_id,
                        created_by_account_id=account_id,
                        provisional_name="perf record",
                        record_state="captured",
                        deleted_at=now,
                    )
                    for node_id in node_ids
                ]
            )
            await session.flush()
            session.add_all(
                [
                    NodeTombstone(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        node_id=node_id,
                        state="active",
                        deleted_at=now,
                        deletion_version=1,
                        purge_after=now + timedelta(days=30),
                        deletion_operation_id=uuid.uuid7(),
                    )
                    for node_id in node_ids
                ]
            )
            for start in range(0, 50_000, 5_000):
                await session.execute(
                    insert(OutboxEvent),
                    [
                        {
                            "id": uuid.uuid7(),
                            "workspace_id": workspace_id,
                            "event_key": f"perf-outbox-{index}",
                            "topic": "notification.send" if index % 2 else "catalogue.project",
                            "aggregate_type": "node",
                            "aggregate_id": (
                                node_ids[index % 100] if index < 100 else uuid.uuid4()
                            ),
                            "payload": {
                                "items": [
                                    {
                                        "record_id": str(
                                            node_ids[index % 100] if index < 100 else uuid.uuid4()
                                        ),
                                        "name": f"queued {index}",
                                    }
                                ]
                            },
                            "state": "completed",
                        }
                        for index in range(start, start + 5_000)
                    ],
                )
                await session.execute(
                    insert(IdempotencyRecord),
                    [
                        {
                            "id": uuid.uuid7(),
                            "workspace_id": workspace_id,
                            "scope_key": "workspace:perf",
                            "idempotency_key": f"perf-idempotency-{index}",
                            "http_method": "POST",
                            "request_path": (
                                f"/api/v1/nodes/{node_ids[index % 100]}"
                                if index < 100
                                else f"/api/v1/nodes/{uuid.uuid4()}"
                            ),
                            "request_hash": b"hash",
                            "state": "completed",
                            "response_status": 200,
                            "response_body": {"name": f"receipt {index}"},
                            "resource_id": (node_ids[index % 100] if index < 100 else uuid.uuid4()),
                            "expires_at": now + timedelta(days=1),
                        }
                        for index in range(start, start + 5_000)
                    ],
                )
            # The deferred commit stamp would turn 200,000 seeded rows into
            # 200,000 updates; this transaction is test data, not production.
            await session.execute(text("SET LOCAL session_replication_role = 'replica'"))
            for start in range(0, 200_000, 10_000):
                await session.execute(
                    insert(ChangeEvent),
                    [
                        {
                            "id": uuid.uuid7(),
                            "workspace_id": workspace_id,
                            "entity_type": "node",
                            "entity_id": (node_ids[index % 100] if index < 100 else uuid.uuid4()),
                            "operation": "updated",
                            "changed_fields": {"name": f"changed {index}"},
                        }
                        for index in range(start, start + 10_000)
                    ],
                )

        async with app.state.session_factory() as session:
            started = time.monotonic()
            await erase_nodes(
                session,
                workspace_id=workspace_id,
                actor_account_id=account_id,
                node_ids=node_ids,
            )
            await session.commit()
            elapsed = time.monotonic() - started
        print(f"ERASURE_BATCH_SECONDS={elapsed:.3f}")
        assert elapsed < 5.0, f"one batch took {elapsed:.3f}s"


async def test_large_trash_preview_and_job_restart(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        async with app.state.session_factory() as session, session.begin():
            workspace_id = cast(uuid.UUID, await session.scalar(select(Workspace.id)))
            account_id = cast(
                uuid.UUID,
                await session.scalar(text("SELECT account_id FROM workspace_members LIMIT 1")),
            )
            kind_id = cast(
                uuid.UUID,
                await session.scalar(select(NodeKind.id).where(NodeKind.stable_key == "item")),
            )
            now = datetime.now(UTC)
            node_ids = [uuid.uuid7() for _ in range(5_000)]
            await session.execute(
                insert(Node),
                [
                    {
                        "id": node_id,
                        "workspace_id": workspace_id,
                        "kind_id": kind_id,
                        "created_by_account_id": account_id,
                        "provisional_name": "large trash record",
                        "record_state": "captured",
                        "deleted_at": now,
                    }
                    for node_id in node_ids
                ],
            )
            await session.execute(
                insert(NodeTombstone),
                [
                    {
                        "id": uuid.uuid7(),
                        "workspace_id": workspace_id,
                        "node_id": node_id,
                        "state": "active",
                        "deleted_at": now,
                        "deletion_version": 1,
                        "purge_after": now + timedelta(days=30),
                        "deletion_operation_id": uuid.uuid7(),
                    }
                    for node_id in node_ids
                ],
            )
            # 5,000 observations and 20,000 media rows, made in SQL: the old
            # per-id parameters would eventually exceed PostgreSQL's limit.
            parameters = {
                "ws": workspace_id,
                "account": account_id,
                "ids": node_ids,
            }
            await session.execute(
                text(
                    "INSERT INTO observations (id, workspace_id, node_id, kind, "
                    "actor_account_id, client_operation_id, received_at) "
                    "SELECT gen_random_uuid(), :ws, id, 'photo', :account, "
                    "gen_random_uuid(), now() FROM nodes "
                    "WHERE workspace_id = :ws AND id = ANY(CAST(:ids AS uuid[]))"
                ),
                parameters,
            )
            await session.execute(
                text(
                    "CREATE TEMP TABLE scale_media AS "
                    "SELECT gen_random_uuid() AS mid, i FROM generate_series(1, 20000) i"
                )
            )
            await session.execute(
                text(
                    "INSERT INTO media_assets (id, workspace_id, sha256, storage_key, "
                    "mime_type, byte_size, status, derivation) "
                    "SELECT mid, :ws, md5(mid::text) || md5(mid::text || 'x'), "
                    "'workspaces/' || CAST(:ws AS text) || '/originals/' || "
                    "left(md5(mid::text), 2) || '/' || md5(mid::text) || md5(mid::text || 'x'), "
                    "'image/jpeg', 1000, 'available', '{}' FROM scale_media"
                ),
                parameters,
            )
            await session.execute(
                text(
                    "INSERT INTO observation_media "
                    "(workspace_id, observation_id, media_asset_id, role, position) "
                    "SELECT :ws, o.oid, m.mid, 'original', m.pos FROM "
                    "(SELECT id AS oid, row_number() OVER (ORDER BY id) AS rn "
                    " FROM observations WHERE workspace_id = :ws) o JOIN "
                    "(SELECT mid, ((i - 1) / 4) + 1 AS rn, (i - 1) % 4 AS pos "
                    " FROM scale_media) m ON m.rn = o.rn"
                ),
                parameters,
            )

        started = time.monotonic()
        preview = await _preview(client, headers, {"all": True})
        elapsed = time.monotonic() - started
        print(f"LARGE_TRASH_PREVIEW_SECONDS={elapsed:.3f}")
        assert preview["records"] == 5_000
        assert preview["photos"] == 20_000
        assert elapsed < 10.0, f"the whole-Trash preview took {elapsed:.3f}s"

        started_job = await client.post(
            "/api/v1/trash/erasures",
            headers=headers,
            json={"all": True, "digest": preview["digest"]},
        )
        assert started_job.status_code == 202, started_job.text
        job_id = uuid.UUID(started_job.json()["job_id"])

        # Each call is a fresh session, as a restarted worker would have.
        async with app.state.session_factory() as session:
            assert await run_erasure_job_once(session, workspace_id=workspace_id, job_id=job_id)
            await session.commit()
        async with app.state.session_factory() as session:
            job = await session.get(ErasureJob, job_id)
            assert job is not None and job.done == 100
        async with app.state.session_factory() as session:
            assert await run_erasure_job_once(session, workspace_id=workspace_id, job_id=job_id)
            await session.commit()
        async with app.state.session_factory() as session:
            job = await session.get(ErasureJob, job_id)
            assert job is not None
            assert job.state == "running"
            assert job.done == 200
        current = await client.get("/api/v1/trash/erasures/current", headers=headers)
        assert current.json() == {
            "state": "running",
            "done": 200,
            "total": 5_000,
            "blocked": 0,
        }


async def test_concurrent_append_waits_and_gets_a_clean_conflict(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        erased = await _create_node(client, headers, name="owner of the photo")
        survivor = await _create_node(client, headers, name="wants the photo")
        erased_id = uuid.UUID(erased["id"])
        survivor_id = uuid.UUID(survivor["id"])
        media_id = await _upload_media(client, headers, _jpeg((1, 2, 3)), "image/jpeg")
        attach = await client.post(
            f"/api/v1/nodes/{erased_id}/evidence",
            headers=headers,
            json={
                "expected_version": int(erased["version"]),
                "media_asset_id": str(media_id),
                "client_operation_id": str(uuid.uuid7()),
                "raw_user_text": "photo",
            },
        )
        assert attach.status_code == 200, attach.text
        await _tombstone(client, headers, erased_id, int(attach.json()["version"]))
        preview = await _preview(client, headers, {"node_ids": [str(erased_id)]})

        async with app.state.session_factory() as session:
            workspace_id = cast(uuid.UUID, await session.scalar(select(Workspace.id)))
            account_id = cast(
                uuid.UUID,
                await session.scalar(text("SELECT account_id FROM workspace_members LIMIT 1")),
            )

        import pandary.domain.erasure as erasure_module

        real_delete = erasure_module._delete_record_content
        reached = asyncio.Event()
        release = asyncio.Event()

        async def gated(*args: object, **kwargs: object):
            reached.set()
            await release.wait()
            return await real_delete(*args, **kwargs)

        erasure_module._delete_record_content = gated
        try:

            async def erase() -> None:
                async with app.state.session_factory() as session:
                    await erase_nodes(
                        session,
                        workspace_id=workspace_id,
                        actor_account_id=account_id,
                        node_ids=[erased_id],
                        digest=preview["digest"],
                    )
                    await session.commit()

            erase_task = asyncio.create_task(erase())
            await asyncio.wait_for(reached.wait(), timeout=10)
            version = (await client.get(f"/api/v1/nodes/{survivor_id}", headers=headers)).json()[
                "version"
            ]

            async def append() -> httpx.Response:
                return await client.post(
                    f"/api/v1/nodes/{survivor_id}/evidence",
                    headers=headers,
                    json={
                        "expected_version": version,
                        "media_asset_id": str(media_id),
                        "client_operation_id": str(uuid.uuid7()),
                        "raw_user_text": "taken by another record",
                    },
                )

            append_task = asyncio.create_task(append())
            await asyncio.sleep(0.3)
            assert not append_task.done(), "the append must wait for the erasure locks"
            release.set()
            await asyncio.wait_for(erase_task, timeout=20)
            appended = await asyncio.wait_for(append_task, timeout=20)
        finally:
            erasure_module._delete_record_content = real_delete

        assert appended.status_code == 409, appended.text
        assert appended.json()["detail"]["code"] == "media_not_found"


async def test_nested_trash_is_emptied_leaves_first_and_counts_blocked(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        box = await _create_node(client, headers, name="box")
        child = await _create_node(client, headers, name="child", parent_id=box["id"])
        holder = await _create_node(client, headers, name="holder")
        live_child = await _create_node(client, headers, name="live child", parent_id=holder["id"])
        for node in (child, box):
            await _tombstone(client, headers, uuid.UUID(node["id"]), int(node["version"]))
        # A restored or odd copy can have a tombstoned parent with a live child.
        async with app.state.session_factory() as session, session.begin():
            now = datetime.now(UTC)
            held = await session.get(Node, uuid.UUID(holder["id"]))
            assert held is not None
            held.deleted_at = now
            session.add(
                NodeTombstone(
                    id=uuid.uuid7(),
                    workspace_id=held.workspace_id,
                    node_id=held.id,
                    state="active",
                    deleted_at=now,
                    deletion_version=held.version,
                    purge_after=now + timedelta(days=30),
                    deletion_operation_id=uuid.uuid7(),
                )
            )

        preview = await _preview(client, headers, {"all": True})
        assert preview["records"] == 2
        assert preview["blocked"] == 1
        started = await client.post(
            "/api/v1/trash/erasures",
            headers=headers,
            json={"all": True, "digest": preview["digest"]},
        )
        assert started.status_code == 202, started.text
        job_id = uuid.UUID(started.json()["job_id"])
        async with app.state.session_factory() as session:
            workspace_id = cast(uuid.UUID, await session.scalar(select(Workspace.id)))
        for _ in range(4):
            async with app.state.session_factory() as session:
                active = await run_erasure_job_once(
                    session, workspace_id=workspace_id, job_id=job_id
                )
                await session.commit()
            if not active:
                break
        async with app.state.session_factory() as session:
            box_row = await session.get(Node, uuid.UUID(box["id"]))
            child_row = await session.get(Node, uuid.UUID(child["id"]))
            holder_row = await session.get(Node, uuid.UUID(holder["id"]))
            live_row = await session.get(Node, uuid.UUID(live_child["id"]))
            assert box_row is not None and box_row.purged_at is not None
            assert child_row is not None and child_row.purged_at is not None
            assert holder_row is not None and holder_row.purged_at is None
            assert live_row is not None and live_row.purged_at is None

        explicit = await client.post(
            "/api/v1/trash/erasure-preview",
            headers=headers,
            json={"node_ids": [holder["id"]]},
        )
        assert explicit.status_code == 409


async def test_a_lost_run_event_is_requeued_three_times_then_fails(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        node = await _create_node(client, headers, name="stuck record")
        await _tombstone(client, headers, uuid.UUID(node["id"]), int(node["version"]))
        async with app.state.session_factory() as session, session.begin():
            workspace_id = cast(uuid.UUID, await session.scalar(select(Workspace.id)))
            old = datetime.now(UTC) - timedelta(hours=2)
            job = ErasureJob(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                source="manual",
                state="running",
                planned=[],
                done=0,
                total=1,
                created_at=old,
                updated_at=old,
            )
            session.add(job)
            await session.flush()
            session.add(
                OutboxEvent(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    event_key=f"lost-{job.id}",
                    topic="erasure.run",
                    aggregate_type="erasure_job",
                    aggregate_id=job.id,
                    payload={"job_id": str(job.id)},
                    state="dead_letter",
                )
            )
            job_id = job.id
        from pandary.domain.erasure_jobs import recover_stuck_erasure_jobs

        for expected_retries in (1, 2, 3):
            async with app.state.session_factory() as session, session.begin():
                assert await recover_stuck_erasure_jobs(session) == [job_id]
            async with app.state.session_factory() as session:
                job = await session.get(ErasureJob, job_id)
                assert job is not None
                assert job.run_retries == expected_retries
            # Lose the new event too and age the job again.
            async with app.state.session_factory() as session, session.begin():
                await session.execute(
                    update(OutboxEvent)
                    .where(
                        OutboxEvent.aggregate_id == job_id,
                        OutboxEvent.topic == "erasure.run",
                        OutboxEvent.state.not_in(("completed", "dead_letter")),
                    )
                    .values(state="dead_letter")
                )
                await session.execute(
                    update(ErasureJob)
                    .where(ErasureJob.id == job_id)
                    .values(updated_at=datetime.now(UTC) - timedelta(hours=2))
                )
        async with app.state.session_factory() as session, session.begin():
            assert await recover_stuck_erasure_jobs(session) == [job_id]
        async with app.state.session_factory() as session:
            job = await session.get(ErasureJob, job_id)
            assert job is not None
            assert job.state == "failed"


async def test_sweep_skips_a_workspace_with_a_suspicious_ratio(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    import logging

    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with app.state.session_factory() as session, session.begin():
            from pandary.db.models import Account

            owner = Account(
                id=uuid.uuid7(),
                email="ratio@example.test",
                normalized_email="ratio@example.test",
                password_hash="unusable",
            )
            session.add(owner)
            await session.flush()
            suspicious = Workspace(
                id=uuid.uuid7(),
                owner_account_id=owner.id,
                name="Suspicious",
                slug=f"suspicious-{uuid.uuid4().hex[:8]}",
            )
            healthy = Workspace(
                id=uuid.uuid7(),
                owner_account_id=owner.id,
                name="Healthy",
                slug=f"healthy-{uuid.uuid4().hex[:8]}",
            )
            session.add_all([suspicious, healthy])
            await session.flush()
            past = (datetime.now(UTC) - timedelta(days=30)).timestamp()
            # A crash leaves a few files; six of seven look like another database.
            for workspace, orphan_count in ((suspicious, 6), (healthy, 5)):
                referenced_key = f"workspaces/{workspace.id}/originals/cc/{uuid.uuid4().hex[:64]}"
                referenced = safe_media_path(settings.media_root, referenced_key)
                referenced.parent.mkdir(parents=True, exist_ok=True)
                referenced.write_bytes(b"r")
                session.add(
                    MediaAsset(
                        id=uuid.uuid7(),
                        workspace_id=workspace.id,
                        sha256=uuid.uuid4().hex + uuid.uuid4().hex,
                        storage_key=referenced_key,
                        mime_type="image/jpeg",
                        byte_size=1,
                        status="available",
                    )
                )
                for index in range(orphan_count):
                    orphan = (
                        settings.media_root
                        / "workspaces"
                        / str(workspace.id)
                        / "originals"
                        / "zz"
                        / f"{index:064x}"
                    )
                    orphan.parent.mkdir(parents=True, exist_ok=True)
                    orphan.write_bytes(b"o")
                    os.utime(orphan, (past, past))
            suspicious_id = suspicious.id
        with caplog.at_level(logging.ERROR, logger="pandary.media.sweep"):
            result = await sweep_orphaned_media(
                app.state.session_factory,
                media_root=settings.media_root,
                limit=100,
            )
        assert (result.removed, result.held_back) == (5, 6)
        assert str(suspicious_id) in caplog.text
        assert "workspace_skipped" in caplog.text
        kept = list(
            (settings.media_root / "workspaces" / str(suspicious_id) / "originals" / "zz").iterdir()
        )
        assert len(kept) == 6


async def _erase_and_finish(
    app: FastAPI,
    client: httpx.AsyncClient,
    headers: dict[str, str],
    settings: Settings,
    ids: list[uuid.UUID],
) -> None:
    preview = await _preview(client, headers, {"node_ids": [str(value) for value in ids]})
    response = await client.post(
        "/api/v1/trash/erasures",
        headers=headers,
        json={"node_ids": [str(value) for value in ids], "digest": preview["digest"]},
    )
    assert response.status_code == 200, response.text
    async with app.state.session_factory() as session:
        workspace_id = cast(uuid.UUID, await session.scalar(select(Workspace.id)))
    await _drain_outbox(
        app, workspace_id=workspace_id, settings=settings, topics={"erasure.finish"}
    )


async def test_erasing_a_split_family_one_by_one_leaves_nothing(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        source = await _create_node(client, headers, name="split source")
        source_id = uuid.UUID(source["id"])
        first = await _upload_media(client, headers, _jpeg((200, 0, 0)), "image/jpeg")
        second = await _upload_media(client, headers, _jpeg((0, 200, 0)), "image/jpeg")
        version = int(source["version"])
        for media, note in ((first, f"{MARKER} first"), (second, f"{MARKER} second")):
            attached = await client.post(
                f"/api/v1/nodes/{source_id}/evidence",
                headers=headers,
                json={
                    "expected_version": version,
                    "media_asset_id": str(media),
                    "client_operation_id": str(uuid.uuid7()),
                    "raw_user_text": note,
                },
            )
            assert attached.status_code == 200, attached.text
            version = int(attached.json()["version"])
        left, right = uuid.uuid7(), uuid.uuid7()
        split = await client.post(
            f"/api/v1/nodes/{source_id}/split",
            headers=headers,
            json={
                "operation_id": str(uuid.uuid7()),
                "expected_version": version,
                "inherit_source_facts": False,
                "note": f"{MARKER} split note",
                "parts": [
                    {
                        "id": str(left),
                        "provisional_name": "left",
                        "media_asset_ids": [str(first)],
                    },
                    {
                        "id": str(right),
                        "provisional_name": "right",
                        "media_asset_ids": [str(second)],
                    },
                ],
            },
        )
        assert split.status_code == 200, split.text

        for order in ([source_id], [left], [right]):
            for node_id in order:
                detail = await client.get(f"/api/v1/nodes/{node_id}", headers=headers)
                assert detail.status_code == 200, detail.text
                await _tombstone(client, headers, node_id, int(detail.json()["version"]))
            await _erase_and_finish(app, client, headers, settings, order)

        async with app.state.session_factory() as session:
            assert await session.scalar(select(func.count(Observation.id))) == 0
            assert await session.scalar(select(func.count(MediaAsset.id))) == 0
        assert list(candidate_files(settings.media_root)) == []


async def test_erasing_a_merge_family_leaves_nothing(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        target = await _create_node(client, headers, name="merge target")
        source = await _create_node(client, headers, name="merge source")
        target_id, source_id = uuid.UUID(target["id"]), uuid.UUID(source["id"])
        media = await _upload_media(client, headers, _jpeg((3, 3, 3)), "image/jpeg")
        attached = await client.post(
            f"/api/v1/nodes/{source_id}/evidence",
            headers=headers,
            json={
                "expected_version": int(source["version"]),
                "media_asset_id": str(media),
                "client_operation_id": str(uuid.uuid7()),
                "raw_user_text": f"{MARKER} merged evidence",
            },
        )
        assert attached.status_code == 200, attached.text
        merged = await client.post(
            f"/api/v1/nodes/{target_id}/merge",
            headers=headers,
            json={
                "expected_version": int(target["version"]),
                "operation_id": str(uuid.uuid7()),
                "note": f"{MARKER} merge note",
                "sources": [
                    {
                        "id": str(source_id),
                        "expected_version": int(attached.json()["version"]),
                    }
                ],
            },
        )
        assert merged.status_code == 200, merged.text

        for node_id in (source_id, target_id):
            detail = await client.get(f"/api/v1/nodes/{node_id}", headers=headers)
            assert detail.status_code == 200, detail.text
            await _tombstone(client, headers, node_id, int(detail.json()["version"]))
            await _erase_and_finish(app, client, headers, settings, [node_id])

        async with app.state.session_factory() as session:
            assert await session.scalar(select(func.count(Observation.id))) == 0
            assert await session.scalar(select(func.count(MediaAsset.id))) == 0
        assert list(candidate_files(settings.media_root)) == []


async def test_erasing_one_split_member_keeps_the_survivor_useful(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        source = await _create_node(client, headers, name="crop source")
        source_id = uuid.UUID(source["id"])
        media = await _upload_media(client, headers, _jpeg((90, 40, 10)), "image/jpeg")
        attached = await client.post(
            f"/api/v1/nodes/{source_id}/evidence",
            headers=headers,
            json={
                "expected_version": int(source["version"]),
                "media_asset_id": str(media),
                "client_operation_id": str(uuid.uuid7()),
                "raw_user_text": "crop me",
            },
        )
        assert attached.status_code == 200, attached.text
        left, right = uuid.uuid7(), uuid.uuid7()

        def crop(x: float) -> dict[str, object]:
            return {
                "source_media_id": str(media),
                "coordinate_space": "normalized_orientation_v1",
                "rect": {"x": x, "y": 0.0, "width": 0.5, "height": 1.0},
            }

        split = await client.post(
            f"/api/v1/nodes/{source_id}/split",
            headers=headers,
            json={
                "operation_id": str(uuid.uuid7()),
                "expected_version": int(attached.json()["version"]),
                "inherit_source_facts": False,
                "parts": [
                    {"id": str(left), "provisional_name": "left", "crop": crop(0.0)},
                    {"id": str(right), "provisional_name": "right", "crop": crop(0.5)},
                ],
            },
        )
        assert split.status_code == 200, split.text

        from pandary.worker import _handle_event

        async with app.state.session_factory() as session:
            events = list(
                (
                    await session.scalars(
                        select(OutboxEvent).where(OutboxEvent.topic == "media.derive_crop")
                    )
                ).all()
            )
            left_event = next(
                event for event in events if event.payload["result_node_id"] == str(left)
            )
            right_event = next(
                event for event in events if event.payload["result_node_id"] == str(right)
            )
            left_event_id, right_event_id = left_event.id, right_event.id
        async with app.state.session_factory() as session:
            await _handle_event(
                session, await session.get(OutboxEvent, left_event_id), runtime_settings=settings
            )
            await session.commit()

        source_now = (await client.get(f"/api/v1/nodes/{source_id}", headers=headers)).json()
        await _tombstone(client, headers, source_id, int(source_now["version"]))
        await _erase_and_finish(app, client, headers, settings, [source_id])
        async with app.state.session_factory() as session:
            event = await session.scalar(select(NodeLineageEvent))
            assert event is not None
            # The survivor keeps the details that identify its cover and its
            # queued crop; only entries about the erased record go.
            assert str(left) in event.detail["crop_intents"]
            assert str(left) in event.detail["crop_apply_conditions"]
            assert event.detail.get("note") is None

        async with app.state.session_factory() as session:
            await _handle_event(
                session,
                await session.get(OutboxEvent, right_event_id),
                runtime_settings=settings,
            )
            await session.commit()

        # A second split member still has both of its photos in image search.
        async with app.state.session_factory() as session:
            workspace_id = cast(uuid.UUID, await session.scalar(select(Workspace.id)))
        from pandary.search.embeddings import _owned_image_assets

        async def owned(node_id: uuid.UUID) -> list[uuid.UUID]:
            async with app.state.session_factory() as session:
                return [
                    row.id
                    for row in await _owned_image_assets(
                        session,
                        workspace_id=workspace_id,
                        node_id=node_id,
                        representative_media_id=None,
                        limit=9,
                    )
                ]

        before_owned = await owned(left)
        assert len(before_owned) == 1
        right_detail = await client.get(f"/api/v1/nodes/{right}", headers=headers)
        await _tombstone(client, headers, right, int(right_detail.json()["version"]))
        await _erase_and_finish(app, client, headers, settings, [right])
        assert await owned(left) == before_owned


async def test_a_pinned_reclassification_run_keeps_no_ai_content(tmp_path: Path) -> None:
    import importlib.util
    import sys

    from pandary.worker import _handle_event

    helper_path = Path(__file__).with_name("test_reclassification_generation.py")
    spec = importlib.util.spec_from_file_location("reclassification_helper", helper_path)
    assert spec is not None and spec.loader is not None
    helper = importlib.util.module_from_spec(spec)
    sys.modules["reclassification_helper"] = helper
    spec.loader.exec_module(helper)

    marker = "QZMARK77"
    settings = _settings(tmp_path)

    def provider(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "title": f"{marker} model title",
                                        "description": f"{marker} model description",
                                        "attributes": [],
                                        "categories": [],
                                        "tags": [],
                                    }
                                )
                            }
                        }
                    ],
                    "usage": {"total_tokens": 21},
                },
            )
        return httpx.Response(404)

    async with (
        _running(settings) as app,
        _client(app) as client,
        httpx.AsyncClient(transport=httpx.MockTransport(provider)) as external,
    ):
        headers, workspace_id, _account = await helper._bootstrap(client)
        node_id, observation_id = await helper._capture(client, headers=headers)
        async with app.state.session_factory() as session:
            await helper._seed_single_stage_capture_default(session, workspace_id=workspace_id)
            node = await session.get(Node, node_id)
            assert node is not None
            node.record_state = "ready"
            await session.commit()
        requested = await client.post(
            f"/api/v1/nodes/{node_id}/reclassifications",
            headers=headers,
            json={
                "idempotency_key": "round-two",
                "observation_id": str(observation_id),
                "correction_note": f"{marker} my correction note",
            },
        )
        assert requested.status_code == 201, requested.text
        run_id = uuid.UUID(requested.json()["processing_run_id"])
        async with app.state.session_factory() as session:
            event = await session.scalar(
                select(OutboxEvent).where(
                    OutboxEvent.topic == "processing.run",
                    OutboxEvent.aggregate_id == run_id,
                )
            )
            assert event is not None
            await _handle_event(session, event, client=external, runtime_settings=settings)
            await session.commit()

        detail = await client.get(f"/api/v1/nodes/{node_id}", headers=headers)
        await _tombstone(client, headers, node_id, int(detail.json()["version"]))
        await _erase_and_finish(app, client, headers, settings, [node_id])

        async with app.state.session_factory() as session:
            assert await _marker_locations(session, marker) == []
            run = await session.get(ProcessingRun, run_id)
            assert run is not None, "the reclassification set still needs the run row"
            assert run.input_manifest == {}
            stages = await session.scalar(
                select(func.count(StageRun.id)).where(StageRun.processing_run_id == run_id)
            )
            assert stages == 0
        run_read = await client.get(f"/api/v1/processing-runs/{run_id}", headers=headers)
        assert run_read.status_code == 200, run_read.text
        assert marker not in run_read.text


async def test_a_second_upload_keeps_media_until_maintenance_releases_it(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        node = await _create_node(client, headers, name="deduplicated upload")
        node_id = uuid.UUID(node["id"])
        content = _jpeg((11, 22, 33))
        media_id = await _upload_media(client, headers, content, "image/jpeg")
        attached = await client.post(
            f"/api/v1/nodes/{node_id}/evidence",
            headers=headers,
            json={
                "expected_version": int(node["version"]),
                "media_asset_id": str(media_id),
                "client_operation_id": str(uuid.uuid7()),
                "raw_user_text": "photo",
            },
        )
        assert attached.status_code == 200, attached.text
        # A second upload of the same bytes is on its way in, so it still
        # protects the shared file even though one attachment exists.
        second = await client.post(
            "/api/v1/media/uploads",
            headers=headers,
            json={
                "client_upload_id": str(uuid.uuid7()),
                "ingestion_entry_id": None,
                "expected_sha256": hashlib.sha256(content).hexdigest(),
                "expected_size": len(content),
                "mime_type": "image/jpeg",
            },
        )
        assert second.status_code == 201, second.text
        assert second.json()["media"]["id"] == str(media_id)

        await _tombstone(client, headers, node_id, int(attached.json()["version"]))
        preview = await _preview(client, headers, {"node_ids": [str(node_id)]})
        await _erase_and_finish(app, client, headers, settings, [node_id])

        async with app.state.session_factory() as session:
            kept = await session.get(MediaAsset, media_id)
            assert kept is not None, "the second upload still expects these bytes"
            erasure = await session.scalar(
                select(Erasure).order_by(Erasure.created_at.desc(), Erasure.id.desc()).limit(1)
            )
            assert erasure is not None
            assert kept.storage_key in erasure.kept_media_keys
            await session.execute(
                update(UploadSession)
                .where(UploadSession.media_asset_id == media_id)
                .values(expires_at=datetime.now(UTC) - timedelta(hours=1))
            )
            await session.commit()

        async with app.state.session_factory() as session:
            released = await release_deferred_media(
                app.state.session_factory,
                media_root=settings.media_root,
                now=datetime.now(UTC),
            )
        assert released == 1
        async with app.state.session_factory() as session:
            assert await session.get(MediaAsset, media_id) is None
        assert not safe_media_path(settings.media_root, kept.storage_key).exists()
        assert preview["records"] == 1


async def test_an_upload_whose_media_is_erased_becomes_expired(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        node = await _create_node(client, headers, name="upload owner")
        node_id = uuid.UUID(node["id"])
        content = _jpeg((44, 55, 66))
        media_id = await _upload_media(client, headers, content, "image/jpeg")
        attached = await client.post(
            f"/api/v1/nodes/{node_id}/evidence",
            headers=headers,
            json={
                "expected_version": int(node["version"]),
                "media_asset_id": str(media_id),
                "client_operation_id": str(uuid.uuid7()),
                "raw_user_text": "photo",
            },
        )
        assert attached.status_code == 200, attached.text
        await _tombstone(client, headers, node_id, int(attached.json()["version"]))
        await _erase_and_finish(app, client, headers, settings, [node_id])

        async with app.state.session_factory() as session:
            upload = await session.scalar(
                select(UploadSession).where(UploadSession.media_asset_id == media_id)
            )
            if upload is None:
                upload = await session.scalar(
                    select(UploadSession).order_by(UploadSession.created_at.desc())
                )
            assert upload is not None
            assert upload.status == "expired"
            upload_id = upload.id

        control = await client.post(
            "/api/v1/media/uploads",
            headers=headers,
            json={
                "client_upload_id": str(uuid.uuid7()),
                "ingestion_entry_id": None,
                "expected_sha256": hashlib.sha256(b"control").hexdigest(),
                "expected_size": 7,
                "mime_type": "image/jpeg",
            },
        )
        assert control.status_code == 201, control.text
        control_id = control.json()["id"]
        async with app.state.session_factory() as session, session.begin():
            row = await session.get(UploadSession, uuid.UUID(control_id))
            assert row is not None
            row.status = "expired"
            row.expires_at = datetime.now(UTC) - timedelta(hours=1)

        erased_put = await client.put(
            f"/api/v1/media/uploads/{upload_id}",
            headers={**headers, "Content-Type": "image/jpeg"},
            content=content,
        )
        control_put = await client.put(
            f"/api/v1/media/uploads/{control_id}",
            headers={**headers, "Content-Type": "image/jpeg"},
            content=b"control",
        )
        assert erased_put.status_code == control_put.status_code == 409
        assert erased_put.json()["detail"] == control_put.json()["detail"]


async def test_removed_evidence_is_erased(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        node = await _create_node(client, headers, name="removed photo owner")
        node_id = uuid.UUID(node["id"])
        media = await _upload_media(client, headers, _jpeg((7, 8, 9)), "image/jpeg")
        attached = await client.post(
            f"/api/v1/nodes/{node_id}/evidence",
            headers=headers,
            json={
                "expected_version": int(node["version"]),
                "media_asset_id": str(media),
                "client_operation_id": str(uuid.uuid7()),
                "raw_user_text": "photo",
            },
        )
        assert attached.status_code == 200, attached.text
        detail = attached.json()
        observation_id = detail["observations"][0]["id"]
        removed = await client.post(
            f"/api/v1/nodes/{node_id}/evidence/{observation_id}/media/{media}/remove"
            f"?expected_version={detail['version']}&operation_id={uuid.uuid7()}",
            headers=headers,
        )
        assert removed.status_code == 200, removed.text

        await _tombstone(client, headers, node_id, int(removed.json()["version"]))
        await _erase_and_finish(app, client, headers, settings, [node_id])

        async with app.state.session_factory() as session:
            assert await session.get(MediaAsset, media) is None
        assert list(candidate_files(settings.media_root)) == []


async def test_receipts_of_other_requests_keep_no_erased_text(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        batch_body = {
            "processing_intent": "none",
            "mode": "loose_item",
            "title": f"{MARKER} receipt batch",
            "client_operation_id": str(uuid.uuid7()),
            "entries": [
                {
                    "kind": "photo",
                    "node_kind_key": "item",
                    "provisional_name": f"{MARKER} receipt record",
                    "note": f"{MARKER} receipt note",
                    "expected_upload_count": 0,
                    "media_asset_ids": [],
                }
            ],
        }
        batch = await client.post(
            "/api/v1/ingestion-batches",
            headers={**headers, "Idempotency-Key": str(uuid.uuid7())},
            json=batch_body,
        )
        assert batch.status_code == 201, batch.text
        node_id = uuid.UUID(batch.json()["entries"][0]["node_id"])

        command_operation = uuid.uuid7()
        command_body = {
            "operation_id": str(command_operation),
            "dry_run": False,
            "commands": [{"op": "rename", "node": str(node_id), "name": f"{MARKER} renamed"}],
        }
        command = await client.post(
            "/api/v1/catalogue/commands",
            headers={**headers, "Idempotency-Key": str(command_operation)},
            json=command_body,
        )
        assert command.status_code == 200, command.text

        detail = await client.get(f"/api/v1/nodes/{node_id}", headers=headers)
        await _tombstone(client, headers, node_id, int(detail.json()["version"]))
        await _erase_and_finish(app, client, headers, settings, [node_id])

        async with app.state.session_factory() as session:
            receipts = list(
                (
                    await session.scalars(
                        select(IdempotencyRecord).where(
                            IdempotencyRecord.request_path.in_(
                                ("/api/v1/ingestion-batches", "/api/v1/catalogue/commands")
                            )
                        )
                    )
                ).all()
            )
            assert len(receipts) == 2
            assert all(MARKER not in json.dumps(receipt.response_body) for receipt in receipts)


async def test_replaying_a_blanked_create_or_tombstone_answers_410(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        create_body = {
            "id": str(uuid.uuid7()),
            "operation_id": str(uuid.uuid7()),
            "kind_key": "item",
            "provisional_name": f"{MARKER} replayed create",
            "parent_id": None,
        }
        created = await client.post("/api/v1/nodes", headers=headers, json=create_body)
        assert created.status_code == 201, created.text
        node_id = uuid.UUID(created.json()["id"])
        tombstone_key = str(uuid.uuid7())
        tombstone = await client.post(
            f"/api/v1/nodes/{node_id}/tombstone?expected_version={created.json()['version']}",
            headers={**headers, "Idempotency-Key": tombstone_key},
        )
        assert tombstone.status_code == 200, tombstone.text
        tombstone_request_version = created.json()["version"]
        preview = await _preview(client, headers, {"node_ids": [str(node_id)]})
        erased = await client.post(
            "/api/v1/trash/erasures",
            headers=headers,
            json={"node_ids": [str(node_id)], "digest": preview["digest"]},
        )
        assert erased.status_code == 200, erased.text

        replay_create = await client.post("/api/v1/nodes", headers=headers, json=create_body)
        replay_tombstone = await client.post(
            f"/api/v1/nodes/{node_id}/tombstone?expected_version={tombstone_request_version}",
            headers={**headers, "Idempotency-Key": tombstone_key},
        )
        for replay in (replay_create, replay_tombstone):
            assert replay.status_code == 410, replay.text
            assert replay.json()["detail"]["code"] == "deleted_for_good"


async def test_settings_route_refuses_a_phone(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        await _bootstrap(client)
        login = await client.post(
            "/api/v1/auth/login",
            json={
                "email": OWNER_EMAIL,
                "password": OWNER_PASSWORD,
                "client_kind": "mobile",
                "device": {
                    "id": str(uuid.uuid7()),
                    "display_name": "Settings phone",
                    "platform": "android",
                    "app_version": "1",
                    "api_version": "v1",
                },
            },
        )
        assert login.status_code == 200, login.text
        bearer = {"Authorization": f"Bearer {login.json()['access_token']}"}
        refused = await client.put(
            "/api/v1/trash/settings", headers=bearer, json={"auto_empty": True}
        )
        assert refused.status_code == 403


async def test_a_shared_recording_keeps_its_transcript(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        source = await _create_node(client, headers, name="recording source")
        source_id = uuid.UUID(source["id"])
        async with app.state.session_factory() as session, session.begin():
            workspace_id = cast(uuid.UUID, await session.scalar(select(Workspace.id)))
            session.add(
                TranscriptionSetting(workspace_id=workspace_id, mode="local", model_id="asr")
            )
        recording = await _upload_media(
            client, headers, b"\x1aE\xdf\xa3" + b"\x07" * 64, "audio/webm"
        )
        attached = await client.post(
            f"/api/v1/nodes/{source_id}/evidence",
            headers=headers,
            json={
                "expected_version": int(source["version"]),
                "media_asset_id": str(recording),
                "client_operation_id": str(uuid.uuid7()),
                "raw_user_text": "spoken",
            },
        )
        assert attached.status_code == 200, attached.text
        async with app.state.session_factory() as session, session.begin():
            job = await session.scalar(select(TranscriptionJob))
            assert job is not None
            job.state = "succeeded"
            job.transcript_text = "the shared transcript"
            job_id = job.id
        left, right = uuid.uuid7(), uuid.uuid7()
        split = await client.post(
            f"/api/v1/nodes/{source_id}/split",
            headers=headers,
            json={
                "operation_id": str(uuid.uuid7()),
                "expected_version": int(attached.json()["version"]),
                "inherit_source_facts": False,
                "parts": [
                    {"id": str(left), "provisional_name": "left"},
                    {"id": str(right), "provisional_name": "right"},
                ],
            },
        )
        assert split.status_code == 200, split.text
        source_now = await client.get(f"/api/v1/nodes/{source_id}", headers=headers)
        await _tombstone(client, headers, source_id, int(source_now.json()["version"]))
        await _erase_and_finish(app, client, headers, settings, [source_id])

        async with app.state.session_factory() as session:
            job = await session.get(TranscriptionJob, job_id)
            assert job is not None, "a surviving split member still uses the recording"
            assert job.transcript_text == "the shared transcript"
        for part in (left, right):
            part_now = await client.get(f"/api/v1/nodes/{part}", headers=headers)
            await _tombstone(client, headers, part, int(part_now.json()["version"]))
            await _erase_and_finish(app, client, headers, settings, [part])
        async with app.state.session_factory() as session:
            assert await session.scalar(select(func.count(TranscriptionJob.id))) == 0


async def _new(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    name: str,
    *,
    parent: uuid.UUID | None = None,
) -> uuid.UUID:
    node = await _create_node(
        client, headers, name=name, parent_id=None if parent is None else str(parent)
    )
    return uuid.UUID(node["id"])


async def _version(client: httpx.AsyncClient, headers: dict[str, str], node_id: uuid.UUID) -> int:
    detail = await client.get(f"/api/v1/nodes/{node_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    return int(detail.json()["version"])


async def _attach(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    node_id: uuid.UUID,
    media_id: uuid.UUID,
    note: str = "photo",
) -> httpx.Response:
    return await client.post(
        f"/api/v1/nodes/{node_id}/evidence",
        headers=headers,
        json={
            "expected_version": await _version(client, headers, node_id),
            "media_asset_id": str(media_id),
            "client_operation_id": str(uuid.uuid7()),
            "raw_user_text": note,
        },
    )


async def _trash(client: httpx.AsyncClient, headers: dict[str, str], *ids: uuid.UUID) -> None:
    for node_id in ids:
        await _tombstone(client, headers, node_id, await _version(client, headers, node_id))


async def _erase(
    client: httpx.AsyncClient, headers: dict[str, str], *ids: uuid.UUID
) -> httpx.Response:
    selection = {"node_ids": [str(value) for value in ids]}
    preview = await _preview(client, headers, selection)
    return await client.post(
        "/api/v1/trash/erasures", headers=headers, json={**selection, "digest": preview["digest"]}
    )


async def _empty_trash(
    app: FastAPI, client: httpx.AsyncClient, headers: dict[str, str], settings: Settings
) -> tuple[dict[str, Any], ErasureJob]:
    preview = await _preview(client, headers, {"all": True})
    started = await client.post(
        "/api/v1/trash/erasures", headers=headers, json={"all": True, "digest": preview["digest"]}
    )
    assert started.status_code == 202, started.text
    async with app.state.session_factory() as session:
        workspace_id = cast(uuid.UUID, await session.scalar(select(Workspace.id)))
    for topic in ("erasure.run", "erasure.finish"):
        await _drain_outbox(app, workspace_id=workspace_id, settings=settings, topics={topic})
    async with app.state.session_factory() as session:
        job = await session.get(ErasureJob, uuid.UUID(started.json()["job_id"]))
    assert job is not None
    return preview, job


async def _left(app: FastAPI, settings: Settings) -> tuple[int, int, int]:
    """Observations, media rows and files that are still there."""

    async with app.state.session_factory() as session:
        return (
            int(await session.scalar(select(func.count(Observation.id))) or 0),
            int(await session.scalar(select(func.count(MediaAsset.id))) or 0),
            len(list(candidate_files(settings.media_root))),
        )


async def _split_in_two(
    client: httpx.AsyncClient, headers: dict[str, str], source_id: uuid.UUID
) -> tuple[uuid.UUID, uuid.UUID]:
    left, right = uuid.uuid7(), uuid.uuid7()
    split = await client.post(
        f"/api/v1/nodes/{source_id}/split",
        headers=headers,
        json={
            "operation_id": str(uuid.uuid7()),
            "expected_version": await _version(client, headers, source_id),
            "inherit_source_facts": False,
            "parts": [
                {"id": str(left), "provisional_name": "left"},
                {"id": str(right), "provisional_name": "right"},
            ],
        },
    )
    assert split.status_code == 200, split.text
    return left, right


async def test_a_split_part_in_the_trash_does_not_keep_other_records(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        left, _right = await _split_in_two(client, headers, await _new(client, headers, "whole"))
        for shade in range(3):
            other = await _new(client, headers, f"unrelated {shade}")
            photo = await _upload_media(client, headers, _jpeg((shade * 60, 10, 10)), "image/jpeg")
            assert (await _attach(client, headers, other, photo)).status_code == 200
            await _trash(client, headers, other)
        await _trash(client, headers, left)

        preview, job = await _empty_trash(app, client, headers, settings)

        assert (preview["photos"], preview["kept_shared"]) == (3, 0)
        assert (job.state, job.done) == ("completed", 4)
        assert await _left(app, settings) == (0, 0, 0)


async def test_two_deletions_at_once_do_not_leave_what_they_share(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        for shade in range(6):
            photo = await _upload_media(client, headers, _jpeg((shade * 40, 20, 20)), "image/jpeg")
            pair = [await _new(client, headers, name) for name in ("one", "other")]
            for node_id in pair:
                assert (await _attach(client, headers, node_id, photo)).status_code == 200
            async with app.state.session_factory() as session, session.begin():
                await session.execute(
                    update(UploadSession).values(expires_at=datetime.now(UTC) - timedelta(hours=1))
                )
            await _trash(client, headers, *pair)

            answers = await asyncio.gather(*(_erase(client, headers, value) for value in pair))

            # The loser is told that the Trash changed, and can simply try again.
            for node_id, answer in zip(pair, answers, strict=True):
                assert answer.status_code in {200, 409}, answer.text
                if answer.status_code == 409:
                    assert (await _erase(client, headers, node_id)).status_code == 200
        _preview_body, _job = await _empty_trash(app, client, headers, settings)
        assert await _left(app, settings) == (0, 0, 0)


async def test_a_reclassified_recording_and_its_shared_photo_can_be_deleted(
    tmp_path: Path,
) -> None:
    helper = _reclassification_helper()
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, workspace_id, _account_id = await helper._bootstrap(client)
        node_id, _observation_id = await helper._capture(client, headers=headers)
        photo = await _upload_media(client, headers, _jpeg((9, 9, 9)), "image/jpeg")
        recording = await _upload_media(
            client, headers, b"\x1aE\xdf\xa3" + b"\x07" * 64, "audio/webm"
        )
        evidence_id = uuid.uuid7()
        added = await client.post(
            f"/api/v1/nodes/{node_id}/observations",
            headers=headers,
            json={
                "observation_id": str(evidence_id),
                "client_operation_id": str(uuid.uuid7()),
                "raw_user_text": "spoken",
                "media_asset_ids": [str(photo), str(recording)],
                "captured_at": None,
            },
        )
        assert added.status_code == 200, added.text
        async with app.state.session_factory() as session:
            await helper._seed_single_stage_capture_default(session, workspace_id=workspace_id)
            node = await session.get(Node, node_id)
            assert node is not None
            node.record_state = "ready"
            session.add(
                TranscriptionJob(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    node_id=node_id,
                    observation_id=evidence_id,
                    media_asset_id=recording,
                    provider_mode="local",
                    model_id="asr",
                    state="succeeded",
                    transcript_text=MARKER,
                )
            )
            await session.commit()
        reclassified = await client.post(
            f"/api/v1/nodes/{node_id}/reclassifications",
            headers=headers,
            json={
                "idempotency_key": "again",
                "observation_id": str(evidence_id),
                "correction_note": "wrong kind",
            },
        )
        assert reclassified.status_code == 201, reclassified.text
        other = await _new(client, headers, "same photo")
        assert (await _attach(client, headers, other, photo)).status_code == 200
        async with app.state.session_factory() as session, session.begin():
            await session.execute(
                update(UploadSession).values(expires_at=datetime.now(UTC) - timedelta(hours=1))
            )

        for value in (node_id, other):
            await _trash(client, headers, value)
            _preview_body, job = await _empty_trash(app, client, headers, settings)
            assert (job.state, job.failure_code) == ("completed", None)

        async with app.state.session_factory() as session:
            assert await session.scalar(select(func.count(TranscriptionJob.id))) == 0
        _observations, media, files = await _left(app, settings)
        assert (media, files) == (0, 0)


def _reclassification_helper() -> Any:
    import importlib.util

    path = Path(__file__).with_name("test_reclassification_generation.py")
    spec = importlib.util.spec_from_file_location("reclassification_helper", path)
    assert spec is not None and spec.loader is not None
    helper = importlib.util.module_from_spec(spec)
    sys.modules["reclassification_helper"] = helper
    spec.loader.exec_module(helper)
    return helper


@pytest.mark.parametrize("earlier", ["its upload expired", "it was removed before"])
async def test_a_new_upload_of_a_deleted_photo_can_still_be_attached(
    tmp_path: Path, earlier: str
) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        first, second = [await _new(client, headers, name) for name in ("first", "second")]
        content = _jpeg((40, 50, 60))
        photo = await _upload_media(client, headers, content, "image/jpeg")
        attached = await _attach(client, headers, first, photo)
        assert attached.status_code == 200, attached.text
        if earlier == "its upload expired":
            async with app.state.session_factory() as session, session.begin():
                await session.execute(
                    update(UploadSession).values(expires_at=datetime.now(UTC) - timedelta(hours=1))
                )
        else:
            observation_id = attached.json()["observations"][0]["id"]
            removed = await client.post(
                f"/api/v1/nodes/{first}/evidence/{observation_id}/media/{photo}/remove",
                headers=headers,
                params={
                    "expected_version": attached.json()["version"],
                    "operation_id": str(uuid.uuid7()),
                },
            )
            assert removed.status_code == 200, removed.text
        assert await _upload_media(client, headers, content, "image/jpeg") == photo

        await _trash(client, headers, first)
        await _erase_and_finish(app, client, headers, settings, [first])

        late = await _attach(client, headers, second, photo)
        assert late.status_code == 200, late.text


async def test_boxes_around_a_restored_record_stay_and_the_rest_goes(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        outer = await _new(client, headers, "outer")
        inner = await _new(client, headers, "inner", parent=outer)
        item = await _new(client, headers, "item", parent=inner)
        unrelated = await _new(client, headers, "unrelated")
        await _trash(client, headers, item, inner, outer, unrelated)
        async with app.state.session_factory() as session:
            node = await session.get(Node, item)
            assert node is not None
        restored = await client.post(
            f"/api/v1/nodes/{item}/restore-deleted?expected_version={node.version}",
            headers={**headers, "Idempotency-Key": str(uuid.uuid7())},
        )
        assert restored.status_code == 200, restored.text

        preview, job = await _empty_trash(app, client, headers, settings)

        assert (preview["records"], preview["blocked"]) == (1, 2)
        assert (job.state, job.done, job.blocked) == ("completed", 1, 2)
        async with app.state.session_factory() as session:
            node = await session.get(Node, unrelated)
            assert node is not None and node.purged_at is not None

        # Emptying by itself finds nothing to do, instead of a job every hour.
        async with app.state.session_factory() as session, session.begin():
            await session.execute(update(Workspace).values(trash_auto_empty=True))
            await session.execute(
                update(NodeTombstone).values(
                    deleted_at=datetime.now(UTC) - timedelta(days=40),
                    purge_after=datetime.now(UTC) - timedelta(days=1),
                )
            )
            assert await queue_automatic_erasures(session) == []


async def test_a_part_and_the_thing_around_it_can_be_erased(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        sensor = await _new(client, headers, "sensor")
        broken = await _new(client, headers, "broken board")
        reused = await _new(client, headers, "reused board")

        async def move(node: uuid.UUID, to: uuid.UUID | None, as_part: bool) -> None:
            command = {
                "op": "move",
                "node": str(node),
                "to": str(to) if to else None,
                "as_part": as_part,
            }
            response = await client.post(
                "/api/v1/catalogue/commands",
                headers=headers,
                json={"operation_id": str(uuid.uuid7()), "commands": [command]},
            )
            assert response.status_code == 200, response.text

        async def read(path: str) -> dict[str, Any]:
            response = await client.get(f"/api/v1/nodes/{path}")
            assert response.status_code == 200, response.text
            return response.json()

        await move(broken, sensor, True)
        await move(reused, sensor, True)
        await move(reused, None, False)

        # The thing forgets a part that is gone for good.
        await _trash(client, headers, broken)
        await _empty_trash(app, client, headers, settings)
        parts = await read(f"{sensor}/parts")
        assert [part["title"] for part in (*parts["parts"], *parts["earlier"])] == ["reused board"]

        # And a part outlives the thing it was in.
        await _trash(client, headers, sensor)
        await _empty_trash(app, client, headers, settings)
        board = await read(str(reused))
        assert (board["is_part"], board["parent_id"], board["had_parts"]) == (False, None, False)


async def test_a_held_photo_goes_with_the_renditions_made_meanwhile(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, body = await _bootstrap(client)
        workspace_id = uuid.UUID(body["workspace"]["id"])
        node_id = await _new(client, headers, "photographed")
        content = _jpeg((70, 80, 90), size=(1600, 1200))
        photo = await _upload_media(client, headers, content, "image/jpeg")
        assert (await _attach(client, headers, node_id, photo)).status_code == 200
        assert await _upload_media(client, headers, content, "image/jpeg") == photo
        await _trash(client, headers, node_id)
        await _erase_and_finish(app, client, headers, settings, [node_id])
        await _drain_outbox(
            app, workspace_id=workspace_id, settings=settings, topics={"media.derive_image"}
        )
        _observations, media, _files = await _left(app, settings)
        assert media > 1, "the photo has renditions again"

        released = await release_deferred_media(
            app.state.session_factory,
            media_root=settings.media_root,
            now=datetime.now(UTC) + timedelta(days=3),
        )

        assert released == media
        assert await _left(app, settings) == (0, 0, 0)


async def test_requests_about_a_surviving_record_still_answer(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        box = await _new(client, headers, f"{MARKER} box")
        create_cup = {
            "id": str(uuid.uuid7()),
            "operation_id": str(uuid.uuid7()),
            "kind_key": "item",
            "provisional_name": "cup",
            "parent_id": str(box),
        }
        entry = {
            "kind": "photo",
            "node_kind_key": "item",
            "expected_upload_count": 0,
            "media_asset_ids": [],
            "captured_at": datetime.now(UTC).isoformat(),
        }
        capture_two = {
            "id": str(uuid.uuid7()),
            "client_operation_id": str(uuid.uuid7()),
            "processing_intent": "none",
            "mode": "loose_item",
            "title": "two",
            "entries": [
                {
                    **entry,
                    **{
                        key: str(uuid.uuid7())
                        for key in ("id", "node_id", "observation_id", "client_entry_id")
                    },
                    "provisional_name": name,
                    "note": name,
                }
                for name in (f"{MARKER} one", "two")
            ],
        }
        requests = (("/api/v1/nodes", create_cup), ("/api/v1/ingestion-batches", capture_two))
        for path, request in requests:
            answer = await client.post(path, headers=headers, json=request)
            assert answer.status_code == 201, answer.text
        cup = uuid.UUID(str(create_cup["id"]))
        moved = await client.post(
            f"/api/v1/nodes/{cup}/move",
            headers=headers,
            json={
                "expected_version": await _version(client, headers, cup),
                "operation_id": str(uuid.uuid7()),
                "new_parent_id": None,
            },
        )
        assert moved.status_code == 200, moved.text
        entries = cast(list[dict[str, Any]], capture_two["entries"])
        first = uuid.UUID(entries[0]["node_id"])
        await _trash(client, headers, box, first)
        assert (await _erase(client, headers, box, first)).status_code == 200

        for path, request in requests:
            again = await client.post(path, headers=headers, json=request)
            assert again.status_code == 201, again.text
            assert MARKER not in again.text
            assert request["id"] == again.json()["id"]
        repeated = again.json()["entries"]
        assert [row["client_entry_id"] for row in repeated] == [
            row["client_entry_id"] for row in entries
        ]
        assert [row["provisional_name"] for row in repeated] == [None, "two"]


async def test_no_stored_answer_quotes_an_erased_record(tmp_path: Path) -> None:
    helper = _reclassification_helper()
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, workspace_id, _account_id = await helper._bootstrap(client)
        node_id, observation_id = await helper._capture(client, headers=headers)
        cup = await _new(client, headers, "cup")

        async def command(*commands: dict[str, object]) -> httpx.Response:
            operation = str(uuid.uuid7())
            return await client.post(
                "/api/v1/catalogue/commands",
                headers={**headers, "Idempotency-Key": operation},
                json={"operation_id": operation, "dry_run": False, "commands": list(commands)},
            )

        # The summary of the cup's own command names the box it went into.
        into = await command(
            {"op": "rename", "node": str(node_id), "name": f"{MARKER} box"},
            {"op": "set_container", "node": str(node_id), "value": True},
            {"op": "move", "node": str(cup), "to": str(node_id), "reason": None},
        )
        assert into.status_code == 200 and MARKER in into.text, into.text
        out = await command({"op": "move", "node": str(cup), "to": None, "reason": None})
        assert out.status_code == 200, out.text

        # A retried run answers with the note somebody wrote for the model.
        async with app.state.session_factory() as session:
            await helper._seed_single_stage_capture_default(session, workspace_id=workspace_id)
            node = await session.get(Node, node_id)
            assert node is not None
            node.record_state = "ready"
            await session.commit()
        reclassified = await client.post(
            f"/api/v1/nodes/{node_id}/reclassifications",
            headers=headers,
            json={
                "idempotency_key": "again",
                "observation_id": str(observation_id),
                "correction_note": f"{MARKER} correction",
            },
        )
        assert reclassified.status_code == 201, reclassified.text
        run_id = reclassified.json()["processing_run_id"]
        async with app.state.session_factory() as session, session.begin():
            await session.execute(
                update(ProcessingRun)
                .where(ProcessingRun.id == uuid.UUID(run_id))
                .values(state="failed_permanent", completed_at=datetime.now(UTC))
            )
        retried = await client.post(
            f"/api/v1/processing-runs/{run_id}/retry",
            headers={**headers, "Idempotency-Key": str(uuid.uuid7())},
        )
        assert retried.status_code < 300 and MARKER in retried.text, retried.text

        # Any other kind of answer, with the record named only deep inside.
        async with app.state.session_factory() as session, session.begin():
            session.add(
                IdempotencyRecord(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    scope_key="passive",
                    idempotency_key=str(uuid.uuid7()),
                    http_method="POST",
                    request_path="/api/v1/passive-work/batch/claim",
                    request_hash=b"hash",
                    state="completed",
                    response_status=200,
                    response_body={
                        "items": [
                            {
                                "id": str(uuid.uuid7()),
                                "packet": {"prompt": MARKER, "record": {"ref": str(node_id)}},
                            }
                        ]
                    },
                    resource_type="passive_batch_claim",
                    resource_id=uuid.uuid7(),
                    expires_at=datetime.now(UTC) + timedelta(hours=1),
                )
            )

        await _trash(client, headers, node_id)
        await _erase_and_finish(app, client, headers, settings, [node_id])

        async with app.state.session_factory() as session:
            assert await _marker_locations(session, MARKER) == []


async def test_starting_an_upload_of_a_photo_being_deleted_asks_to_try_again() -> None:
    from sqlalchemy.exc import IntegrityError
    from starlette.requests import Request

    from pandary.api.integrity import integrity_error_handler

    class _Violation(Exception):
        sqlstate = "23503"
        diag = SimpleNamespace(
            constraint_name=next(
                str(constraint.name)
                for constraint in UploadSession.metadata.tables[
                    "upload_sessions"
                ].foreign_key_constraints
                if constraint.referred_table.name == "media_assets"
            )
        )

    response = await integrity_error_handler(
        Request({"type": "http", "method": "POST", "path": "/", "headers": []}),
        IntegrityError("insert", {}, _Violation()),
    )
    assert response.status_code == 503
    assert json.loads(bytes(response.body))["detail"]["code"] == "concurrent_change"

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    DocumentRevision,
    ProcessingProfile,
    ProcessingProfileRevision,
    ProcessingRun,
    ProcessingStageRevision,
    StageRun,
)
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]


async def _truncate() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_focus_inbox_counts_pending_document_revisions_without_loading_bodies(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("focus-document-counts-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "focus-documents@example.test",
                        "password": "a long focus documents password",
                        "workspace_name": "Focus documents",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                body = bootstrap.json()
                headers = {"X-CSRF-Token": body["csrf_token"]}
                workspace_id = uuid.UUID(body["workspace"]["id"])
                account_id = uuid.UUID(body["account"]["id"])
                node_id = uuid.uuid7()
                captured = await client.post(
                    "/api/v1/ingestion-batches",
                    headers=headers,
                    json={
                        "id": str(uuid.uuid7()),
                        "client_operation_id": str(uuid.uuid7()),
                        "mode": "loose_item",
                        "processing_intent": "none",
                        "entries": [
                            {
                                "id": str(uuid.uuid7()),
                                "client_entry_id": str(uuid.uuid7()),
                                "node_id": str(node_id),
                                "observation_id": str(uuid.uuid7()),
                                "kind": "photo",
                                "node_kind_key": "item",
                                "provisional_name": "Document count record",
                                "captured_at": datetime.now(UTC).isoformat(),
                                "expected_upload_count": 0,
                            }
                        ],
                    },
                )
                assert captured.status_code == 201, captured.text

                older_revision_id = uuid.uuid7()
                latest_revision_id = uuid.uuid7()
                base_time = datetime(2026, 1, 1, tzinfo=UTC)
                async with app.state.session_factory() as session:
                    profile = ProcessingProfile(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key=f"focus-documents-{uuid.uuid7()}",
                        display_name="Focus documents profile",
                    )
                    session.add(profile)
                    await session.flush()
                    profile_revision = ProcessingProfileRevision(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        profile_id=profile.id,
                        revision=1,
                        execution_mode="passive",
                        execution_policy="unified",
                    )
                    session.add(profile_revision)
                    await session.flush()
                    stage_revision = ProcessingStageRevision(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        profile_revision_id=profile_revision.id,
                        stable_key="catalogue",
                        position=0,
                        prompt_revision="fixture",
                        schema_revision="fixture",
                    )
                    session.add(stage_revision)
                    await session.flush()
                    for index, (revision_id, created_at) in enumerate(
                        (
                            (older_revision_id, base_time),
                            (latest_revision_id, base_time + timedelta(minutes=1)),
                        )
                    ):
                        run = ProcessingRun(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            profile_revision_id=profile_revision.id,
                            requested_by_account_id=account_id,
                            idempotency_key=f"focus-documents-run-{uuid.uuid7()}",
                            state="needs_review",
                            input_manifest={},
                        )
                        session.add(run)
                        await session.flush()
                        stage_run = StageRun(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            processing_run_id=run.id,
                            stage_revision_id=stage_revision.id,
                            attempt=1,
                            state="needs_review",
                            idempotency_key=f"focus-documents-stage-{uuid.uuid7()}",
                        )
                        session.add(stage_run)
                        await session.flush()
                        session.add(
                            DocumentRevision(
                                id=revision_id,
                                workspace_id=workspace_id,
                                node_id=node_id,
                                stage_run_id=stage_run.id,
                                processing_run_id=run.id,
                                created_by_account_id=None,
                                source_kind="model",
                                review_state="proposed",
                                is_current=False,
                                completeness="complete",
                                source_digest=f"{index + 1:064d}",
                                recipe="focus-documents-fixture",
                                source_manifest=[{"page_id": f"page-{index}"}],
                                metadata_={},
                                pages=[
                                    {
                                        "page_id": f"page-{index}",
                                        "status": "readable",
                                        "html": "<p>" + ("body " * 1_000) + "</p>",
                                    }
                                ],
                                plain_text="large extracted body " * 1_000,
                                created_at=created_at,
                            )
                        )
                        await session.flush()
                    await session.commit()

                statements: list[str] = []

                def capture(
                    _connection: object,
                    _cursor: object,
                    statement: str,
                    _parameters: object,
                    _context: object,
                    _executemany: object,
                ) -> None:
                    statements.append(statement)

                engine = app.state.db_engine.sync_engine
                event.listen(engine, "before_cursor_execute", capture)
                try:
                    inbox = await client.get(
                        "/api/v1/review/focus",
                        params={"filter": "all_editable", "limit": 10},
                    )
                finally:
                    event.remove(engine, "before_cursor_execute", capture)
                assert inbox.status_code == 200, inbox.text
                slide = next(
                    item for item in inbox.json()["slides"] if item["node_id"] == str(node_id)
                )
                assert slide["pending_document_revision_count"] == 2
                assert slide["latest_document_revision_id"] == str(latest_revision_id)
                document_queries = [
                    statement for statement in statements if "document_revisions" in statement
                ]
                assert document_queries
                assert all("plain_text" not in statement for statement in document_queries)
                assert all("pages" not in statement for statement in document_queries)
    finally:
        await _truncate()

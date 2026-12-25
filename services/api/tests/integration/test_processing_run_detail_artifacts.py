from __future__ import annotations

import os
import uuid
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    Artifact,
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
async def test_run_detail_loads_all_stage_artifacts_in_one_query(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("processing-detail-artifacts-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "run-artifacts@example.test",
                        "password": "a long run artifacts password",
                        "workspace_name": "Run artifacts",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                body = bootstrap.json()
                workspace_id = uuid.UUID(body["workspace"]["id"])
                account_id = uuid.UUID(body["account"]["id"])
                async with app.state.session_factory() as session:
                    profile = ProcessingProfile(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key=f"run-artifacts-{uuid.uuid7()}",
                        display_name="Run artifacts profile",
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
                    run = ProcessingRun(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        profile_revision_id=profile_revision.id,
                        requested_by_account_id=account_id,
                        idempotency_key=f"run-artifacts-{uuid.uuid7()}",
                        state="needs_review",
                        input_manifest={},
                    )
                    session.add(run)
                    await session.flush()
                    for attempt in (1, 2):
                        stage_run = StageRun(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            processing_run_id=run.id,
                            stage_revision_id=stage_revision.id,
                            attempt=attempt,
                            state="succeeded",
                            idempotency_key=f"run-artifacts-stage-{uuid.uuid7()}",
                        )
                        session.add(stage_run)
                        await session.flush()
                        session.add(
                            Artifact(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                stage_run_id=stage_run.id,
                                artifact_type="classification",
                                revision=1,
                                content={"attempt": attempt},
                                content_checksum="a" * 64,
                                schema_revision="fixture-v1",
                                is_valid=True,
                                validation_report={},
                            )
                        )
                    await session.commit()
                    run_id = run.id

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
                    response = await client.get(f"/api/v1/processing-runs/{run_id}")
                finally:
                    event.remove(engine, "before_cursor_execute", capture)
                assert response.status_code == 200, response.text
                stages = response.json()["stages"]
                assert [stage["artifacts"][0]["content"] for stage in stages] == [
                    {"attempt": 1},
                    {"attempt": 2},
                ]
                artifact_queries = [
                    statement for statement in statements if "FROM artifacts" in statement
                ]
                assert len(artifact_queries) == 1
    finally:
        await _truncate()

"""Disposable PostgreSQL acceptance for later evidence on an existing box."""

import os
import uuid
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    Account,
    Node,
    NodeFieldValue,
    Observation,
    ProcessingProfile,
    ProcessingProfileRevision,
    ProcessingRun,
    ProcessingStageRevision,
    StageRun,
)
from pandary.db.models.bibliography import NodeBookBinding
from pandary.main import create_app
from pandary.processing.engine import StageProposal, _apply_proposals
from pandary.processing.proposals import normalize_model_proposal

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]

IMAGE = [{"mime_type": "image/jpeg"}]


@pytest.mark.asyncio
async def test_a_suggested_box_name_survives_later_photos_and_books(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    database = create_async_engine(DATABASE_URL)
    try:
        async with database.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await database.dispose()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("container-evidence-integration-secret"),
        )
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        bootstrap = await client.post(
            "/api/v1/auth/bootstrap",
            json={
                "email": "container-evidence@example.test",
                "password": "container evidence fixture password",
                "workspace_name": "Container evidence fixture",
            },
        )
        assert bootstrap.status_code == 201, bootstrap.text
        workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])
        created = await client.post(
            "/api/v1/nodes",
            headers={"X-CSRF-Token": bootstrap.json()["csrf_token"]},
            json={"id": str(uuid.uuid7()), "operation_id": str(uuid.uuid7()), "kind_key": "box"},
        )
        assert created.status_code == 201, created.text
        box_id = uuid.UUID(created.json()["id"])

        async with app.state.session_factory() as session:
            account_id = await session.scalar(
                select(Account.id).where(Account.email == "container-evidence@example.test")
            )
            assert account_id is not None
            profile = ProcessingProfile(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                stable_key=f"container-evidence-{uuid.uuid7()}",
                display_name="Container evidence fixture",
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
                stable_key="catalogue",
                position=0,
                prompt_revision="fixture",
                schema_revision="fixture",
            )
            session.add(stage)
            await session.flush()

            async def apply(content: dict[str, object]) -> list[str]:
                observation = Observation(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    node_id=box_id,
                    kind="photo",
                    actor_account_id=account_id,
                    client_operation_id=uuid.uuid7(),
                )
                session.add(observation)
                await session.flush()
                run = ProcessingRun(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    profile_revision_id=revision.id,
                    observation_id=observation.id,
                    requested_by_account_id=account_id,
                    idempotency_key=f"container-evidence-{uuid.uuid7()}",
                    state="running",
                    input_manifest={},
                )
                session.add(run)
                await session.flush()
                stage_run = StageRun(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    processing_run_id=run.id,
                    stage_revision_id=stage.id,
                    attempt=1,
                    state="running",
                    idempotency_key=f"container-stage-{uuid.uuid7()}",
                )
                session.add(stage_run)
                await session.flush()
                proposal = normalize_model_proposal(content, media_manifest=IMAGE)
                _, issues = await _apply_proposals(
                    session,
                    run=run,
                    proposals=[StageProposal(stage_run, proposal, IMAGE, [])],
                    allow_decomposition=False,
                )
                return issues

            async def current_title() -> tuple[object, str] | None:
                row = (
                    await session.execute(
                        select(NodeFieldValue.value, NodeFieldValue.review_state).where(
                            NodeFieldValue.node_id == box_id,
                            NodeFieldValue.field_key == "title",
                            NodeFieldValue.is_current.is_(True),
                        )
                    )
                ).one_or_none()
                return None if row is None else (row[0], row[1])

            box = await session.get(Node, box_id)
            assert box is not None and not (box.provisional_name or "").strip()
            # A box still being captured is classified as usual and gets a suggestion.
            box.record_state = "captured"
            await session.flush()
            await apply({"title": "Blue crate"})
            assert await current_title() == ("Blue crate", "proposed")

            # Once it is in use, a later photo shows the box itself: the suggested
            # name stays, and book details read off its contents bind nothing.
            box.record_state = "ready"
            await session.flush()
            issues = await apply(
                {
                    "title": "Green crate",
                    "description": "A blue plastic crate with a lid.",
                    "book": {"title": "The Left Hand of Darkness"},
                    "items": [
                        {"title": "Paperback", "media_indices": [1]},
                        {"title": "Cable", "media_indices": [1]},
                    ],
                }
            )
            assert await current_title() == ("Blue crate", "proposed")
            assert "Kept the name of this place or container; no title was proposed" in issues
            assert "Kept this place or container as it is; no book details were proposed" in issues
            assert "Kept this place or container whole; separate items were not split out" in issues
            assert (
                await session.scalar(
                    select(NodeBookBinding.id).where(NodeBookBinding.node_id == box_id)
                )
                is None
            )
            # The photo may still describe it.
            description = await session.scalar(
                select(NodeFieldValue.value).where(
                    NodeFieldValue.node_id == box_id,
                    NodeFieldValue.field_key == "description",
                    NodeFieldValue.is_current.is_(True),
                )
            )
            assert description == "A blue plastic crate with a lid."

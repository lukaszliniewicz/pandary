"""Disposable PostgreSQL acceptance for photo-derived book proposals."""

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
    AttributeDefinition,
    NodeAttributeValue,
    Observation,
    ProcessingProfile,
    ProcessingProfileRevision,
    ProcessingRun,
    ProcessingStageRevision,
    StageRun,
)
from pandary.db.models.bibliography import (
    BookEdition,
    BookEditionContributor,
    BookIdentifier,
    ExternalMetadataAssertion,
    NodeBookBinding,
)
from pandary.main import create_app
from pandary.processing.attribute_contracts import snapshot_attribute_definitions
from pandary.processing.engine import StageProposal, _apply_proposals
from pandary.processing.passive import prepare_work_item
from pandary.processing.prompts import catalogue_proposal_schema
from pandary.processing.proposals import normalize_model_proposal

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]


@pytest.mark.asyncio
async def test_photo_book_proposal_replay_review_protection_and_frozen_attribute(
    tmp_path: Path,
) -> None:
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
            secret_key=SecretStr("book-capture-integration-secret"),
        )
    )
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            bootstrap = await client.post(
                "/api/v1/auth/bootstrap",
                json={
                    "email": "book-capture@example.test",
                    "password": "book capture fixture password",
                    "workspace_name": "Book capture fixture",
                },
            )
            assert bootstrap.status_code == 201, bootstrap.text
            workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])
            response = await client.post(
                "/api/v1/nodes",
                headers={"X-CSRF-Token": bootstrap.json()["csrf_token"]},
                json={
                    "id": str(uuid.uuid7()),
                    "operation_id": str(uuid.uuid7()),
                    "kind_key": "item",
                    "provisional_name": "Photographed book",
                },
            )
            assert response.status_code == 201, response.text
            node_id = uuid.UUID(response.json()["id"])
            async with app.state.session_factory() as session:
                account_id = await session.scalar(
                    select(Account.id).where(Account.email == "book-capture@example.test")
                )
                assert account_id is not None
                observation = Observation(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    node_id=node_id,
                    kind="photo",
                    actor_account_id=account_id,
                    client_operation_id=uuid.uuid7(),
                )
                profile = ProcessingProfile(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    stable_key=f"book-capture-{uuid.uuid7()}",
                    display_name="Book fixture",
                )
                session.add_all([observation, profile])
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
                run = ProcessingRun(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    profile_revision_id=revision.id,
                    observation_id=observation.id,
                    requested_by_account_id=account_id,
                    idempotency_key=f"book-capture-{uuid.uuid7()}",
                    state="running",
                    input_manifest={},
                )
                session.add_all([stage, run])
                await session.flush()
                stage_run = StageRun(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    processing_run_id=run.id,
                    stage_revision_id=stage.id,
                    attempt=1,
                    state="running",
                    idempotency_key=f"book-stage-{uuid.uuid7()}",
                )
                session.add(stage_run)
                await session.flush()
                quantity = await session.scalar(
                    select(AttributeDefinition).where(
                        AttributeDefinition.workspace_id == workspace_id,
                        AttributeDefinition.stable_key == "quantity",
                        AttributeDefinition.retired_at.is_(None),
                    )
                )
                assert quantity is not None
                frozen = snapshot_attribute_definitions([quantity])
                frozen[0]["revision"] -= 1
                proposal = normalize_model_proposal(
                    {
                        "attributes": [{"key": "quantity", "value": 2}],
                        "book": {
                            "title": "The Left Hand of Darkness",
                            "publication_date_text": "1969",
                            "contributors": [
                                {"name": "Editor One", "role": "editor"},
                                {"name": "Translator Two", "role": "translator"},
                            ],
                            "identifiers": [{"scheme": "isbn_13", "value": "9780441478125"}],
                        },
                    },
                    allowed_output_fields=frozenset({"attributes", "book"}),
                    media_manifest=[{"mime_type": "image/jpeg"}],
                )
                stage_proposal = StageProposal(
                    stage_run, proposal, [{"mime_type": "image/jpeg"}], frozen
                )
                applied, issues = await _apply_proposals(
                    session, run=run, proposals=[stage_proposal], allow_decomposition=False
                )
                assert applied == 1
                assert "Ignored stale attribute definition: quantity" in issues
                assert (
                    await session.scalar(
                        select(NodeAttributeValue.id).where(
                            NodeAttributeValue.node_id == node_id,
                            NodeAttributeValue.attribute_definition_id == quantity.id,
                        )
                    )
                    is None
                )
                binding = await session.scalar(
                    select(NodeBookBinding).where(
                        NodeBookBinding.node_id == node_id, NodeBookBinding.is_current.is_(True)
                    )
                )
                assert binding is not None and binding.review_state == "proposed"
                edition = await session.get(BookEdition, binding.edition_id)
                assert edition is not None and edition.publication_date_text == "1969"
                roles = list(
                    await session.scalars(
                        select(BookEditionContributor.role)
                        .where(BookEditionContributor.edition_id == edition.id)
                        .order_by(BookEditionContributor.position)
                    )
                )
                assert roles == ["editor", "translator"]
                isbn = await session.scalar(
                    select(BookIdentifier.normalized_value).where(
                        BookIdentifier.edition_id == edition.id
                    )
                )
                assert isbn == "9780441478125"
                assert (
                    await session.scalar(
                        select(ExternalMetadataAssertion.id).where(
                            ExternalMetadataAssertion.subject_id == edition.id,
                            ExternalMetadataAssertion.field_path == "publication_date_text",
                        )
                    )
                    is not None
                )
                replay_applied, _ = await _apply_proposals(
                    session, run=run, proposals=[stage_proposal], allow_decomposition=False
                )
                assert replay_applied == 0
                binding.review_state = "accepted"
                next_stage = StageRun(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    processing_run_id=run.id,
                    stage_revision_id=stage.id,
                    attempt=2,
                    state="running",
                    idempotency_key=f"book-stage-{uuid.uuid7()}",
                )
                session.add(next_stage)
                await session.flush()
                later_applied, later_issues = await _apply_proposals(
                    session,
                    run=run,
                    proposals=[
                        StageProposal(next_stage, proposal, [{"mime_type": "image/jpeg"}], frozen)
                    ],
                    allow_decomposition=False,
                )
                assert later_applied == 0
                assert "Existing reviewed book binding preserved" in later_issues
                assert binding.is_current and binding.review_state == "accepted"
                run.state = "waiting_external"
                next_stage.state = "waiting_external"
                packet = {
                    "instruction": "Book fixture",
                    "response_schema": catalogue_proposal_schema(
                        allowed_output_fields=frozenset({"attributes", "book"}),
                        media_manifest=[{"mime_type": "image/jpeg"}],
                        attribute_definitions=snapshot_attribute_definitions([quantity]),
                    ),
                }
                item = await prepare_work_item(
                    session, run=run, stage_run=next_stage, packet=packet
                )
                item_id = item.id
                await session.commit()
            claim = await client.post(
                "/api/v1/passive-work/claim",
                headers={"X-CSRF-Token": bootstrap.json()["csrf_token"]},
                json={"client_id": "book-capture-fixture"},
            )
            assert claim.status_code == 200, claim.text
            token = claim.json()["claim_token"]
            submit_path = f"/api/v1/passive-work/{item_id}/submit"
            rejected = await client.post(
                submit_path,
                headers={"X-CSRF-Token": bootstrap.json()["csrf_token"]},
                json={
                    "claim_token": token,
                    "result": {
                        "attributes": [{"key": "quantity", "value": "two"}],
                    },
                },
            )
            assert rejected.status_code == 422
            detail = await client.get(f"/api/v1/passive-work/{item_id}")
            assert detail.status_code == 200 and detail.json()["state"] == "claimed"
            accepted = await client.post(
                submit_path,
                headers={"X-CSRF-Token": bootstrap.json()["csrf_token"]},
                json={"claim_token": token, "result": {"book": {"title": "A Book"}}},
            )
            assert accepted.status_code == 200, accepted.text
    finally:
        database = create_async_engine(DATABASE_URL)
        try:
            async with database.begin() as connection:
                await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
        finally:
            await database.dispose()

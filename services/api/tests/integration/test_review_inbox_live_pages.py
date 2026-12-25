from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AttributeDefinition,
    BookEdition,
    DocumentRevision,
    Node,
    NodeAttributeValue,
    NodeBookBinding,
    NodeDecompositionProposal,
    NodeFieldValue,
    NodeKind,
    NodeTag,
    NodeTaxonValue,
    Observation,
    ProcessingProfile,
    ProcessingProfileRevision,
    ProcessingRun,
    ProcessingStageRevision,
    StageRun,
    Tag,
    Taxon,
    Workspace,
)
from pandary.domain.tags import tag_proposal_id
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


async def _bootstrap(client: httpx.AsyncClient) -> tuple[dict[str, str], uuid.UUID]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": "review-pages@example.test",
            "password": "a long review pages password",
            "workspace_name": "Review pages",
        },
    )
    assert response.status_code == 201, response.text
    body = cast(dict[str, Any], response.json())
    return {"X-CSRF-Token": body["csrf_token"]}, uuid.UUID(body["workspace"]["id"])


@pytest.mark.asyncio
async def test_review_inbox_pages_stay_full_when_archived_and_deleted_proposals_interleave(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("review-pages-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                _, workspace_id = await _bootstrap(client)
                async with app.state.session_factory() as session:
                    workspace = await session.get(Workspace, workspace_id)
                    assert workspace is not None
                    account_id = workspace.owner_account_id
                    kind = await session.scalar(
                        select(NodeKind).where(
                            NodeKind.workspace_id == workspace_id,
                            NodeKind.stable_key == "item",
                        )
                    )
                    definition = await session.scalar(
                        select(AttributeDefinition).where(
                            AttributeDefinition.workspace_id == workspace_id
                        )
                    )
                    assert kind is not None and definition is not None
                    taxon = Taxon(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="review-page-category",
                        display_name="Review page category",
                        normalized_name="review page category",
                        origin="user",
                        governance_state="governed",
                    )
                    tag = Tag(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        name="review-page-tag",
                        normalized_name="review-page-tag",
                    )
                    edition = BookEdition(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        title="Review page edition",
                    )
                    session.add_all([taxon, tag, edition])
                    await session.flush()
                    profile = ProcessingProfile(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key=f"review-pages-{uuid.uuid7()}",
                        display_name="Review pages profile",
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

                    live_nodes = [
                        Node(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            kind_id=kind.id,
                            created_by_account_id=account_id,
                            provisional_name=f"Live node {index}",
                        )
                        for index in range(10)
                    ]
                    archived_nodes = [
                        Node(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            kind_id=kind.id,
                            created_by_account_id=account_id,
                            provisional_name=f"Archived node {index}",
                            archived_at=datetime.now(UTC),
                        )
                        for index in range(5)
                    ]
                    deleted_nodes = [
                        Node(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            kind_id=kind.id,
                            created_by_account_id=account_id,
                            provisional_name=f"Deleted node {index}",
                            deleted_at=datetime.now(UTC),
                        )
                        for index in range(5)
                    ]
                    session.add_all(live_nodes + archived_nodes + deleted_nodes)
                    await session.flush()

                    base_time = datetime(2025, 1, 1, tzinfo=UTC)
                    live_proposal_ids: set[uuid.UUID] = set()
                    dead_proposal_ids: set[uuid.UUID] = set()

                    async def add_document_proposal(node_id: uuid.UUID) -> uuid.UUID:
                        run = ProcessingRun(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            profile_revision_id=profile_revision.id,
                            requested_by_account_id=account_id,
                            idempotency_key=f"review-pages-run-{uuid.uuid7()}",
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
                            idempotency_key=f"review-pages-stage-{uuid.uuid7()}",
                        )
                        session.add(stage_run)
                        await session.flush()
                        revision = DocumentRevision(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            node_id=node_id,
                            stage_run_id=stage_run.id,
                            processing_run_id=run.id,
                            created_by_account_id=None,
                            source_kind="model",
                            review_state="proposed",
                            is_current=False,
                            completeness="complete",
                            source_digest="a" * 64,
                            recipe="review-pages-fixture",
                            source_manifest=[{"page_id": "page-1"}],
                            metadata_={},
                            pages=[
                                {
                                    "page_id": "page-1",
                                    "status": "readable",
                                    "html": "<p>page</p>",
                                }
                            ],
                            plain_text="Review page document",
                        )
                        session.add(revision)
                        await session.flush()
                        return revision.id

                    live_proposal_ids.add(await add_document_proposal(live_nodes[0].id))
                    dead_proposal_ids.add(await add_document_proposal(archived_nodes[0].id))

                    # 25 live proposals across 10 live nodes (field, attribute,
                    # taxon, tag, book and decomposition subjects).
                    for index in range(25):
                        target = live_nodes[index % len(live_nodes)]
                        confidence = Decimal("0.40") + Decimal(index % 5) * Decimal("0.05")
                        created_at = base_time + timedelta(minutes=index)
                        if index % 5 == 0:
                            row = NodeFieldValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=target.id,
                                field_key=f"live_field_{index}",
                                value=f"Live value {index}",
                                source_kind="model",
                                confidence=confidence,
                                review_state="proposed",
                                is_current=True,
                                created_at=created_at,
                            )
                            session.add(row)
                            live_proposal_ids.add(row.id)
                        elif index % 5 == 1:
                            live_definition = AttributeDefinition(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                stable_key=f"live-attr-{index}",
                                display_name=f"Live attribute {index}",
                                value_type="text",
                            )
                            session.add(live_definition)
                            await session.flush()
                            row = NodeAttributeValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=target.id,
                                attribute_definition_id=live_definition.id,
                                value=f"attr-{index}",
                                source_kind="model",
                                confidence=confidence,
                                review_state="proposed",
                                is_current=True,
                                created_at=created_at,
                            )
                            session.add(row)
                            live_proposal_ids.add(row.id)
                        elif index % 5 == 2:
                            live_taxon = Taxon(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                stable_key=f"live-taxon-{index}",
                                display_name=f"Live taxon {index}",
                                normalized_name=f"live taxon {index}",
                                origin="user",
                                governance_state="governed",
                            )
                            session.add(live_taxon)
                            await session.flush()
                            row = NodeTaxonValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=target.id,
                                taxon_id=live_taxon.id,
                                source_kind="model",
                                confidence=confidence,
                                review_state="proposed",
                                is_current=True,
                                created_at=created_at,
                            )
                            session.add(row)
                            live_proposal_ids.add(row.id)
                        elif index % 5 == 3:
                            # Each tag proposal needs a distinct node/tag pair.
                            tag_row = Tag(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                name=f"live-tag-{index}",
                                normalized_name=f"live-tag-{index}",
                            )
                            session.add(tag_row)
                            await session.flush()
                            session.add(
                                NodeTag(
                                    workspace_id=workspace_id,
                                    node_id=target.id,
                                    tag_id=tag_row.id,
                                    source_kind="model",
                                    review_state="proposed",
                                )
                            )
                            live_proposal_ids.add(tag_proposal_id(target.id, tag_row.id))
                        elif index % 5 == 4:
                            if index == 4:
                                row = NodeBookBinding(
                                    id=uuid.uuid7(),
                                    workspace_id=workspace_id,
                                    node_id=target.id,
                                    edition_id=edition.id,
                                    source_kind="model",
                                    confidence=confidence,
                                    review_state="proposed",
                                    is_current=True,
                                    created_at=created_at,
                                )
                                session.add(row)
                                live_proposal_ids.add(row.id)
                            else:
                                observation = Observation(
                                    id=uuid.uuid7(),
                                    workspace_id=workspace_id,
                                    node_id=target.id,
                                    kind="note",
                                    raw_user_text="Split evidence",
                                    actor_account_id=account_id,
                                    client_operation_id=uuid.uuid7(),
                                )
                                session.add(observation)
                                await session.flush()
                                row = NodeDecompositionProposal(
                                    id=uuid.uuid7(),
                                    workspace_id=workspace_id,
                                    node_id=target.id,
                                    evidence_observation_id=observation.id,
                                    items=[{"title": "Part one"}, {"title": "Part two"}],
                                    confidence=confidence,
                                    source_kind="model",
                                    review_state="proposed",
                                    validation_report={"issues": []},
                                    is_current=True,
                                    created_at=created_at,
                                )
                                session.add(row)
                                live_proposal_ids.add(row.id)

                    # 35 proposals on archived or deleted records with sort keys
                    # both before and after the live ones.
                    dead_nodes = archived_nodes + deleted_nodes
                    for index in range(35):
                        target = dead_nodes[index % len(dead_nodes)]
                        confidence = Decimal("0.05") if index % 2 == 0 else Decimal("0.95")
                        created_at = base_time + timedelta(minutes=index)
                        row = NodeFieldValue(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            node_id=target.id,
                            field_key=f"dead_field_{index}",
                            value=f"Dead value {index}",
                            source_kind="model",
                            confidence=confidence,
                            review_state="proposed",
                            is_current=True,
                            created_at=created_at,
                        )
                        session.add(row)
                        dead_proposal_ids.add(row.id)
                    # One of every other source on archived/deleted records too.
                    for offset, target in enumerate(dead_nodes[:4]):
                        confidence = Decimal("0.05") if offset % 2 == 0 else Decimal("0.95")
                        attribute_row = NodeAttributeValue(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            node_id=target.id,
                            attribute_definition_id=definition.id,
                            value=f"dead-attr-{offset}",
                            source_kind="model",
                            confidence=confidence,
                            review_state="proposed",
                            is_current=True,
                        )
                        session.add(attribute_row)
                        dead_proposal_ids.add(attribute_row.id)
                        taxon_row = NodeTaxonValue(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            node_id=target.id,
                            taxon_id=taxon.id,
                            source_kind="model",
                            confidence=confidence,
                            review_state="proposed",
                            is_current=True,
                        )
                        session.add(taxon_row)
                        dead_proposal_ids.add(taxon_row.id)
                        dead_tag = Tag(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            name=f"dead-tag-{offset}",
                            normalized_name=f"dead-tag-{offset}",
                        )
                        session.add(dead_tag)
                        await session.flush()
                        session.add(
                            NodeTag(
                                workspace_id=workspace_id,
                                node_id=target.id,
                                tag_id=dead_tag.id,
                                source_kind="model",
                                review_state="proposed",
                            )
                        )
                        dead_proposal_ids.add(tag_proposal_id(target.id, dead_tag.id))
                        dead_observation = Observation(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            node_id=target.id,
                            kind="note",
                            raw_user_text="Dead split evidence",
                            actor_account_id=account_id,
                            client_operation_id=uuid.uuid7(),
                        )
                        session.add(dead_observation)
                        await session.flush()
                        decomposition_row = NodeDecompositionProposal(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            node_id=target.id,
                            evidence_observation_id=dead_observation.id,
                            items=[{"title": "Dead part one"}, {"title": "Dead part two"}],
                            confidence=confidence,
                            source_kind="model",
                            review_state="proposed",
                            validation_report={"issues": []},
                            is_current=True,
                        )
                        session.add(decomposition_row)
                        dead_proposal_ids.add(decomposition_row.id)
                    dead_book = NodeBookBinding(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        node_id=dead_nodes[0].id,
                        edition_id=edition.id,
                        source_kind="model",
                        confidence=Decimal("0.05"),
                        review_state="proposed",
                        is_current=True,
                    )
                    session.add(dead_book)
                    dead_proposal_ids.add(dead_book.id)
                    await session.commit()

                seen_ids: list[uuid.UUID] = []
                pages: list[dict[str, Any]] = []
                cursor: str | None = None
                while True:
                    params: dict[str, str | int] = {"limit": 10}
                    if cursor is not None:
                        params["cursor"] = cursor
                    response = await client.get("/api/v1/review", params=params)
                    assert response.status_code == 200, response.text
                    body = cast(dict[str, Any], response.json())
                    pages.append(body)
                    page_ids = [uuid.UUID(proposal["id"]) for proposal in body["proposals"]]
                    assert not (set(page_ids) & dead_proposal_ids)
                    seen_ids.extend(page_ids)
                    if not body["has_more"]:
                        break
                    cursor = body["next_cursor"]
                    assert cursor is not None

                assert len(seen_ids) == len(set(seen_ids)) == 26
                assert set(seen_ids) == live_proposal_ids
                assert len(pages) == 3
                assert [len(page["proposals"]) for page in pages] == [10, 10, 6]
                assert [page["has_more"] for page in pages] == [True, True, False]
                assert all(page["pending_count"] == 26 for page in pages)
                assert all(page["affected_record_count"] == 10 for page in pages)
    finally:
        await _truncate()

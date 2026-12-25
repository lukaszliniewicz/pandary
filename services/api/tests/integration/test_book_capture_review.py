"""Disposable PostgreSQL review acceptance for proposed book editions."""

import os
import uuid
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.books.proposals import persist_proposed_book
from pandary.books.review import proposed_edition_details
from pandary.config import Settings
from pandary.db.models import (
    Account,
    Node,
    NodeKind,
    Observation,
    ProcessingProfile,
    ProcessingProfileRevision,
    ProcessingRun,
    ProcessingStageRevision,
    StageRun,
)
from pandary.db.models.bibliography import (
    BookContributor,
    BookEditionContributor,
    BookIdentifier,
    ExternalMetadataAssertion,
    NodeBookBinding,
)
from pandary.main import create_app
from pandary.processing.book_contract import BookProposal

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]


async def _node(client: httpx.AsyncClient, csrf: str, kind: str) -> uuid.UUID:
    response = await client.post(
        "/api/v1/nodes",
        headers={"X-CSRF-Token": csrf},
        json={
            "id": str(uuid.uuid7()),
            "operation_id": str(uuid.uuid7()),
            "kind_key": kind,
            "provisional_name": f"Captured {kind}",
        },
    )
    assert response.status_code == 201, response.text
    return uuid.UUID(response.json()["id"])


@pytest.mark.asyncio
async def test_book_review_details_transitions_and_targeted_inbox(tmp_path: Path) -> None:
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
            secret_key=SecretStr("book-capture-review-secret"),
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
                    "email": "book-review@example.test",
                    "password": "book review fixture password",
                    "workspace_name": "Book review fixture",
                },
            )
            assert bootstrap.status_code == 201, bootstrap.text
            csrf = bootstrap.json()["csrf_token"]
            headers = {"X-CSRF-Token": csrf}
            workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])
            accepted_node = await _node(client, csrf, "item")
            rejected_node = await _node(client, csrf, "item")
            edited_node = await _node(client, csrf, "item")
            manual_node = await _node(client, csrf, "item")
            place_node = await _node(client, csrf, "place")
            async with app.state.session_factory() as session:
                account_id = await session.scalar(
                    select(Account.id).where(Account.email == "book-review@example.test")
                )
                assert account_id is not None
                profile = ProcessingProfile(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    stable_key=f"book-review-{uuid.uuid7()}",
                    display_name="Book review fixture",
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
                binding_ids: dict[uuid.UUID, uuid.UUID] = {}
                edition_ids: dict[uuid.UUID, uuid.UUID] = {}
                for node_id, title in (
                    (accepted_node, "The Left Hand of Darkness"),
                    (rejected_node, "Rejected Book"),
                    (edited_node, "Incorrect Edition"),
                    (place_node, "Misclassified Place"),
                ):
                    observation = Observation(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        node_id=node_id,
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
                        idempotency_key=f"book-review-{uuid.uuid7()}",
                        state="needs_review",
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
                        state="needs_review",
                        idempotency_key=f"book-review-stage-{uuid.uuid7()}",
                    )
                    session.add(stage_run)
                    await session.flush()
                    proposal = BookProposal.model_validate(
                        {
                            "title": title,
                            "subtitle": "A Subtitle",
                            "publisher": "Ace",
                            "publication_date_text": "1969",
                            "languages": ["en"],
                            "page_count": 304,
                            "edition_statement": "First edition",
                            "physical_format": "Paperback",
                            "series": "Hainish",
                            "contributors": [
                                {"name": "Editor One", "role": "editor"},
                                {
                                    "name": "Translator Two",
                                    "role": "translator",
                                    "credited_as": "T. Two",
                                },
                            ],
                            "identifiers": [{"scheme": "isbn_13", "value": "9780441478125"}],
                        }
                    )
                    issues: list[str] = []
                    assert (
                        await persist_proposed_book(
                            session,
                            workspace_id=workspace_id,
                            node_id=node_id,
                            stage_run_id=stage_run.id,
                            observation_id=observation.id,
                            proposal=proposal,
                            issues=issues,
                        )
                        == 1
                    )
                    assert not issues
                    binding = await session.scalar(
                        select(NodeBookBinding).where(
                            NodeBookBinding.workspace_id == workspace_id,
                            NodeBookBinding.node_id == node_id,
                            NodeBookBinding.is_current.is_(True),
                        )
                    )
                    assert binding is not None
                    binding_ids[node_id] = binding.id
                    edition_ids[node_id] = binding.edition_id
                await session.commit()

            targeted = await client.get(
                "/api/v1/review",
                params=[
                    ("node_ids", str(accepted_node)),
                    ("node_ids", str(rejected_node)),
                    ("limit", "1"),
                ],
            )
            assert targeted.status_code == 200, targeted.text
            assert targeted.json()["affected_record_count"] == 2
            assert len(targeted.json()["proposals"]) == 1
            wrong = await client.get("/api/v1/review", params={"node_id": str(manual_node)})
            assert wrong.status_code == 200 and wrong.json()["affected_record_count"] == 0
            conflict = await client.get(
                "/api/v1/review",
                params=[
                    ("node_id", str(accepted_node)),
                    ("node_ids", str(rejected_node)),
                ],
            )
            assert conflict.status_code == 422
            inbox = await client.get("/api/v1/review", params={"node_id": str(accepted_node)})
            assert inbox.status_code == 200, inbox.text
            book = next(p for p in inbox.json()["proposals"] if p["subject_type"] == "book_binding")
            value = book["value"]
            assert value["edition_id"] == str(edition_ids[accepted_node])
            assert value["publication_date_text"] == "1969"
            assert value["page_count"] == 304 and value["series"] == "Hainish"
            assert value["contributors"] == [
                {"name": "Editor One", "role": "editor", "credited_as": None},
                {"name": "Translator Two", "role": "translator", "credited_as": "T. Two"},
            ]
            assert value["identifiers"] == [{"scheme": "isbn_13", "value": "9780441478125"}]
            accepted = await client.post(
                f"/api/v1/review/{binding_ids[accepted_node]}/decide",
                headers=headers,
                json={"subject_type": "book_binding", "decision": "accept"},
            )
            assert accepted.status_code == 200, accepted.text
            rejected = await client.post(
                f"/api/v1/review/{binding_ids[rejected_node]}/decide",
                headers=headers,
                json={"subject_type": "book_binding", "decision": "reject"},
            )
            assert rejected.status_code == 200, rejected.text
            edited = await client.post(
                f"/api/v1/review/{binding_ids[edited_node]}/decide",
                headers=headers,
                json={
                    "subject_type": "book_binding",
                    "decision": "edit",
                    "edited_value": {"edition_id": str(edition_ids[accepted_node])},
                },
            )
            assert edited.status_code == 200, edited.text
            pending_attach = await client.post(
                f"/api/v1/nodes/{place_node}/book-binding",
                headers=headers,
                json={"edition_id": str(edition_ids[place_node]), "expected_node_version": 1},
            )
            assert pending_attach.status_code == 200
            assert pending_attach.json()["review_state"] == "proposed"
            blocked = await client.post(
                f"/api/v1/review/{binding_ids[place_node]}/decide",
                headers=headers,
                json={"subject_type": "book_binding", "decision": "accept"},
            )
            assert blocked.status_code == 409
            async with app.state.session_factory() as session:
                book_kind_id = await session.scalar(
                    select(NodeKind.id).where(
                        NodeKind.workspace_id == workspace_id, NodeKind.stable_key == "book"
                    )
                )
                assert (await session.get(Node, accepted_node)).kind_id == book_kind_id
                assert (await session.get(Node, rejected_node)).kind_id != book_kind_id
                assert (await session.get(Node, edited_node)).kind_id == book_kind_id
                assert (await session.get(Node, place_node)).kind_id != book_kind_id
                for node_id, state in (
                    (accepted_node, "accepted"),
                    (rejected_node, "rejected"),
                    (edited_node, "superseded"),
                ):
                    identifier = await session.scalar(
                        select(BookIdentifier).where(
                            BookIdentifier.workspace_id == workspace_id,
                            BookIdentifier.edition_id == edition_ids[node_id],
                        )
                    )
                    assertion = await session.scalar(
                        select(ExternalMetadataAssertion).where(
                            ExternalMetadataAssertion.workspace_id == workspace_id,
                            ExternalMetadataAssertion.subject_id == edition_ids[node_id],
                            ExternalMetadataAssertion.field_path == "title",
                        )
                    )
                    assert identifier is not None and identifier.review_state == state
                    assert assertion is not None and assertion.review_state == state
                assert (
                    await proposed_edition_details(
                        session,
                        workspace_id=uuid.uuid7(),
                        edition_ids=set(edition_ids.values()),
                    )
                    == {}
                )
            manual = await client.post(
                f"/api/v1/nodes/{manual_node}/book-binding",
                headers=headers,
                json={
                    "edition_id": str(edition_ids[accepted_node]),
                    "expected_node_version": 1,
                },
            )
            assert manual.status_code == 200, manual.text
            async with app.state.session_factory() as session:
                assert (await session.get(Node, manual_node)).kind_id == book_kind_id
    finally:
        database = create_async_engine(DATABASE_URL)
        try:
            async with database.begin() as connection:
                await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
        finally:
            await database.dispose()


@pytest.mark.asyncio
async def test_proposed_books_reuse_a_workspace_contributor_by_normalised_name(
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
            secret_key=SecretStr("book-contributor-fixture-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):  # noqa: SIM117
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "book-contributor@example.test",
                        "password": "book contributor fixture password",
                        "workspace_name": "Book contributor fixture",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                csrf = bootstrap.json()["csrf_token"]
                workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])
                node_ids = [
                    await _node(client, csrf, "item"),
                    await _node(client, csrf, "item"),
                ]
                async with app.state.session_factory() as session:
                    account_id = await session.scalar(
                        select(Account.id).where(Account.email == "book-contributor@example.test")
                    )
                    assert account_id is not None
                    profile = ProcessingProfile(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key=f"contributor-fixture-{uuid.uuid7()}",
                        display_name="Contributor fixture",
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
                    for node_id, author_name, title in (
                        (node_ids[0], "Ursula K. Le Guin", "The Left Hand of Darkness"),
                        (node_ids[1], "ursula k. le guin", "The Dispossessed"),
                    ):
                        observation = Observation(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            node_id=node_id,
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
                            idempotency_key=f"contributor-fixture-{uuid.uuid7()}",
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
                            idempotency_key=f"contributor-stage-{uuid.uuid7()}",
                        )
                        session.add(stage_run)
                        await session.flush()
                        proposal = BookProposal.model_validate(
                            {
                                "title": title,
                                "contributors": [{"name": author_name, "role": "author"}],
                            }
                        )
                        applied = await persist_proposed_book(
                            session,
                            workspace_id=workspace_id,
                            node_id=node_id,
                            stage_run_id=stage_run.id,
                            observation_id=observation.id,
                            proposal=proposal,
                            issues=[],
                        )
                        assert applied == 1
                    await session.commit()

                    contributors = list(
                        await session.scalars(
                            select(BookContributor).where(
                                BookContributor.workspace_id == workspace_id
                            )
                        )
                    )
                    assert [contributor.display_name for contributor in contributors] == [
                        "Ursula K. Le Guin"
                    ]
                    links = list(
                        await session.scalars(
                            select(BookEditionContributor).where(
                                BookEditionContributor.workspace_id == workspace_id
                            )
                        )
                    )
                    assert len(links) == 2
                    assert {link.contributor_id for link in links} == {contributors[0].id}
    finally:
        database = create_async_engine(DATABASE_URL)
        try:
            async with database.begin() as connection:
                await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
        finally:
            await database.dispose()

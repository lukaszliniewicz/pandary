"""Populated, exclusively scheduled document migration acceptance.

This test rewinds the schema from the current head to before the document migrations
and back. It needs an empty disposable database to itself, so it carries the
``migration_slot`` marker and runs only with ``PANDARY_MIGRATION_SLOT=yes``;
``scripts/verify-postgres.sh`` gives it a pass of its own before the other integration
tests. Fixture rows are written with frozen SQL rather than the ORM, because the ORM
follows the current head while these rows belong to historical schemas.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

_TEST_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
_PREVIOUS = "f4c8d1e7a203"
_DOCUMENTS = "a5d7e9c2b104"
_SUCCESSORS = "b6e8f0d3c215"
_ROOT = Path(__file__).resolve().parents[4]

pytestmark = [
    pytest.mark.integration,
    pytest.mark.migration_slot,
    pytest.mark.skipif(
        _TEST_URL is None
        or os.environ.get("PANDARY_DISPOSABLE_DATABASE") != "yes"
        or os.environ.get("PANDARY_MIGRATION_SLOT") != "yes",
        reason="An exclusive, marked disposable migration-slot database is required",
    ),
]


async def _run_alembic(action: str, target: str, *, expected_failure: bytes | None = None) -> None:
    """Run one migration command without exposing the database URL or logs."""
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "alembic",
        "-c",
        "services/api/alembic.ini",
        action,
        target,
        cwd=_ROOT,
        env=os.environ.copy(),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=120)
    except TimeoutError:
        process.kill()
        await process.communicate()
        pytest.fail(f"Alembic {action} {target} timed out")
    if expected_failure is not None:
        assert process.returncode != 0, "Downgrade unexpectedly succeeded with retained data"
        assert expected_failure in stderr, (
            "Downgrade failed for a reason other than the expected retained-data guard"
        )
        assert b"backup restore" in stderr
    else:
        assert process.returncode == 0, f"Alembic {action} {target} failed"


async def _revision() -> str:
    assert _TEST_URL is not None
    engine = create_async_engine(_TEST_URL)
    try:
        async with engine.connect() as connection:
            result = await connection.scalar(text("SELECT version_num FROM alembic_version"))
            assert isinstance(result, str)
            return result
    finally:
        await engine.dispose()


async def _insert(connection: AsyncConnection, table: str, row: dict[str, object]) -> None:
    """Insert one fixture row by explicit columns, so later schema additions never reach it."""
    values = ", ".join(
        f"CAST(:{column} AS jsonb)" if isinstance(value, dict | list) else f":{column}"
        for column, value in row.items()
    )
    await connection.execute(
        text(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({values})"),
        {
            column: json.dumps(value) if isinstance(value, dict | list) else value
            for column, value in row.items()
        },
    )


async def _seed_previous_schema() -> dict[str, uuid.UUID]:
    """Write a capture profile as it existed before the document migrations."""
    assert _TEST_URL is not None
    engine = create_async_engine(_TEST_URL)
    ids = {
        name: uuid.uuid7()
        for name in (
            "account",
            "workspace",
            "custom_workspace",
            "custom_kind",
            "connection",
            "endpoint",
            "role",
            "role_revision",
            "vision_task",
            "profile",
            "original",
            "vision_stage",
            "pinned_run",
        )
    }
    rows: list[tuple[str, dict[str, object]]] = [
        (
            "accounts",
            {
                "id": ids["account"],
                "email": "document-migration@example.test",
                "normalized_email": "document-migration@example.test",
                "password_hash": "fixture-only",
            },
        ),
        (
            "workspaces",
            {
                "id": ids["workspace"],
                "owner_account_id": ids["account"],
                "name": "Document migration source",
                "slug": f"document-migration-{ids['workspace'].hex[:12]}",
            },
        ),
        (
            "workspaces",
            {
                "id": ids["custom_workspace"],
                "owner_account_id": ids["account"],
                "name": "Existing custom kind",
                "slug": f"custom-document-{ids['custom_workspace'].hex[:12]}",
            },
        ),
        (
            "node_kinds",
            {
                "id": ids["custom_kind"],
                "workspace_id": ids["custom_workspace"],
                "stable_key": "document",
                "display_name": "Custom document",
                "is_system": False,
            },
        ),
        (
            "provider_connections",
            {
                "id": ids["connection"],
                "workspace_id": ids["workspace"],
                "provider_type": "openai_compatible",
                "display_name": "Migration fixture provider",
                "auth_strategy": "none",
                "lifecycle_state": "active",
                "timeout_seconds": 60,
                "concurrency_limit": 1,
            },
        ),
        (
            "model_endpoints",
            {
                "id": ids["endpoint"],
                "workspace_id": ids["workspace"],
                "connection_id": ids["connection"],
                "provider_model_id": "fixture-vision",
                "display_alias": "Fixture vision",
                "revision": 1,
                "api_dialect": "openai_chat",
                "lifecycle_state": "active",
            },
        ),
        (
            "model_roles",
            {
                "id": ids["role"],
                "workspace_id": ids["workspace"],
                "stable_key": "fixture_vision",
                "display_name": "Fixture vision",
            },
        ),
        (
            "model_role_revisions",
            {
                "id": ids["role_revision"],
                "workspace_id": ids["workspace"],
                "role_id": ids["role"],
                "revision": 1,
                "primary_endpoint_id": ids["endpoint"],
                "lifecycle_state": "active",
            },
        ),
        (
            "task_contract_revisions",
            {
                "id": ids["vision_task"],
                "workspace_id": ids["workspace"],
                "stable_key": "visual_identification",
                "revision": 1,
                "display_name": "Visual identification",
                "capability_requirements": {"all_of": {"input.image": True}},
                "privacy_class": "private",
            },
        ),
        (
            "processing_profiles",
            {
                "id": ids["profile"],
                "workspace_id": ids["workspace"],
                "stable_key": "fixture_capture",
                "display_name": "Fixture capture",
                "is_capture_default": True,
            },
        ),
        (
            "processing_profile_revisions",
            {
                "id": ids["original"],
                "workspace_id": ids["workspace"],
                "profile_id": ids["profile"],
                "revision": 1,
                "execution_mode": "provider",
                "execution_policy": "adaptive",
                "decomposition_policy": "suggest",
                "lifecycle_state": "active",
                "resource_policy": {"legacy_fixture": True},
                "activated_at": datetime.now(UTC),
            },
        ),
        (
            "processing_stage_revisions",
            {
                "id": ids["vision_stage"],
                "workspace_id": ids["workspace"],
                "profile_revision_id": ids["original"],
                "role_revision_id": ids["role_revision"],
                "stable_key": "catalogue",
                "position": 0,
                "reasoning_preset": "balanced",
                "prompt_revision": "fixture-v1",
                "schema_revision": "fixture-v1",
                "timeout_seconds": 45,
                "maximum_attempts": 2,
                "stage_policy": {"fixture": "preserved"},
            },
        ),
        (
            "stage_tasks",
            {
                "workspace_id": ids["workspace"],
                "stage_revision_id": ids["vision_stage"],
                "task_contract_revision_id": ids["vision_task"],
                "position": 0,
            },
        ),
        (
            "processing_runs",
            {
                "id": ids["pinned_run"],
                "workspace_id": ids["workspace"],
                "profile_revision_id": ids["original"],
                "requested_by_account_id": ids["account"],
                "idempotency_key": "pre-document-pinned",
                "state": "succeeded",
                "priority": 100,
                "input_manifest": {"source": "node_process"},
            },
        ),
    ]
    try:
        async with engine.begin() as connection:
            for table, row in rows:
                await _insert(connection, table, row)
    finally:
        await engine.dispose()
    return ids


async def _assert_upgraded(ids: dict[str, uuid.UUID]) -> uuid.UUID:
    assert _TEST_URL is not None
    successor_id = uuid.uuid5(uuid.NAMESPACE_URL, f"pandary:document-successor:{ids['original']}")
    copied_stage_id = uuid.uuid5(successor_id, str(ids["vision_stage"]))
    document_stage_id = uuid.uuid5(successor_id, "document_extract")
    engine = create_async_engine(_TEST_URL)
    try:
        async with engine.connect() as connection:
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version"))
                == _SUCCESSORS
            )
            kinds = (
                await connection.execute(
                    text(
                        "SELECT workspace_id, id, is_system, display_name FROM node_kinds "
                        "WHERE stable_key = 'document' AND workspace_id IN (:source, :custom)"
                    ),
                    {"source": ids["workspace"], "custom": ids["custom_workspace"]},
                )
            ).all()
            assert len(kinds) == 2
            by_workspace = {row.workspace_id: row for row in kinds}
            assert by_workspace[ids["workspace"]].is_system is True
            assert by_workspace[ids["custom_workspace"]].id == ids["custom_kind"]
            assert by_workspace[ids["custom_workspace"]].is_system is False
            assert by_workspace[ids["custom_workspace"]].display_name == "Custom document"
            task_rows = (
                await connection.execute(
                    text(
                        "SELECT workspace_id, id FROM task_contract_revisions "
                        "WHERE stable_key = 'document_extract' "
                        "AND workspace_id IN (:source, :custom)"
                    ),
                    {"source": ids["workspace"], "custom": ids["custom_workspace"]},
                )
            ).all()
            assert {row.workspace_id for row in task_rows} == {
                ids["workspace"],
                ids["custom_workspace"],
            }
            assert len(task_rows) == 2
            document_task_id = next(
                row.id for row in task_rows if row.workspace_id == ids["workspace"]
            )
            versions = (
                await connection.execute(
                    text(
                        "SELECT id, revision, lifecycle_state, resource_policy "
                        "FROM processing_profile_revisions WHERE profile_id = :profile "
                        "ORDER BY revision"
                    ),
                    {"profile": ids["profile"]},
                )
            ).all()
            assert [(row.id, row.revision, row.lifecycle_state) for row in versions] == [
                (ids["original"], 1, "retired"),
                (successor_id, 2, "active"),
            ]
            assert versions[0].resource_policy == {"legacy_fixture": True}
            assert versions[1].resource_policy["document_support"] is True
            successor_policy = versions[1].resource_policy
            assert successor_policy["document_capture_upgrade"] == str(ids["original"])
            assert (
                await connection.scalar(
                    text("SELECT profile_revision_id FROM processing_runs WHERE id = :run"),
                    {"run": ids["pinned_run"]},
                )
                == ids["original"]
            )
            stages = (
                await connection.execute(
                    text(
                        "SELECT id, stable_key, position, role_revision_id, prompt_revision, "
                        "schema_revision, timeout_seconds, maximum_attempts, stage_policy "
                        "FROM processing_stage_revisions WHERE profile_revision_id = :revision "
                        "ORDER BY position"
                    ),
                    {"revision": successor_id},
                )
            ).all()
            assert [(row.id, row.stable_key, row.position) for row in stages] == [
                (copied_stage_id, "catalogue", 0),
                (document_stage_id, "document_extract", 1),
            ]
            assert stages[0].role_revision_id == ids["role_revision"]
            assert stages[0].prompt_revision == "fixture-v1"
            assert stages[0].schema_revision == "v2-documents"
            assert stages[0].timeout_seconds == 45
            assert stages[0].maximum_attempts == 2
            assert stages[0].stage_policy == {"fixture": "preserved"}
            assert stages[1].role_revision_id == ids["role_revision"]
            assert stages[1].schema_revision == "pandary.document.v1"
            links = (
                await connection.execute(
                    text(
                        "SELECT stage_revision_id, task_contract_revision_id FROM stage_tasks "
                        "WHERE stage_revision_id IN (:copied, :document)"
                    ),
                    {"copied": copied_stage_id, "document": document_stage_id},
                )
            ).all()
            assert {(row.stage_revision_id, row.task_contract_revision_id) for row in links} == {
                (copied_stage_id, ids["vision_task"]),
                (document_stage_id, document_task_id),
            }
    finally:
        await engine.dispose()
    return successor_id


async def _assert_downgraded_before_successor_run(ids: dict[str, uuid.UUID]) -> None:
    assert _TEST_URL is not None
    engine = create_async_engine(_TEST_URL)
    try:
        async with engine.connect() as connection:
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version"))
                == _DOCUMENTS
            )
            versions = (
                await connection.execute(
                    text(
                        "SELECT id, lifecycle_state FROM processing_profile_revisions "
                        "WHERE profile_id = :profile"
                    ),
                    {"profile": ids["profile"]},
                )
            ).all()
            assert [(row.id, row.lifecycle_state) for row in versions] == [
                (ids["original"], "active")
            ]
            assert (
                await connection.scalar(
                    text("SELECT profile_revision_id FROM processing_runs WHERE id = :run"),
                    {"run": ids["pinned_run"]},
                )
                == ids["original"]
            )
    finally:
        await engine.dispose()


async def _seed_user_document_revision(ids: dict[str, uuid.UUID]) -> tuple[uuid.UUID, uuid.UUID]:
    """Write a user-edited document revision as the document schema first stored it."""
    assert _TEST_URL is not None
    node_id = uuid.uuid7()
    revision_id = uuid.uuid7()
    page_id = str(uuid.uuid7())
    engine = create_async_engine(_TEST_URL)
    try:
        async with engine.begin() as connection:
            kind_id = await connection.scalar(
                text(
                    "SELECT id FROM node_kinds WHERE workspace_id = :workspace "
                    "AND stable_key = 'document' AND is_system"
                ),
                {"workspace": ids["workspace"]},
            )
            assert kind_id is not None
            await _insert(
                connection,
                "nodes",
                {
                    "id": node_id,
                    "workspace_id": ids["workspace"],
                    "kind_id": kind_id,
                    "created_by_account_id": ids["account"],
                    "provisional_name": "Document downgrade guard fixture",
                },
            )
            await _insert(
                connection,
                "document_revisions",
                {
                    "id": revision_id,
                    "workspace_id": ids["workspace"],
                    "node_id": node_id,
                    "created_by_account_id": ids["account"],
                    "source_kind": "user",
                    "review_state": "edited",
                    "is_current": True,
                    "completeness": "complete",
                    "source_digest": "a" * 64,
                    "recipe": "user-correction-v1",
                    "source_manifest": [
                        {
                            "page_id": page_id,
                            "observation_id": str(uuid.uuid7()),
                            "media_asset_id": page_id,
                            "original_sha256": "b" * 64,
                            "position": 0,
                        }
                    ],
                    "metadata": {},
                    "pages": [
                        {
                            "page_id": page_id,
                            "status": "readable",
                            "html": "<p>Retained document body</p>",
                            "markdown": "Retained document body",
                            "plain_text": "Retained document body",
                            "uncertainties": [],
                        }
                    ],
                    "plain_text": "Retained document body",
                },
            )
    finally:
        await engine.dispose()
    return node_id, revision_id


async def _assert_user_document_revision(ids: dict[str, uuid.UUID], revision_id: uuid.UUID) -> None:
    assert _TEST_URL is not None
    engine = create_async_engine(_TEST_URL)
    try:
        async with engine.connect() as connection:
            revision = (
                await connection.execute(
                    text(
                        "SELECT workspace_id, node_id, source_kind, review_state, is_current, "
                        "plain_text, pages FROM document_revisions WHERE id = :id"
                    ),
                    {"id": revision_id},
                )
            ).one()
            assert revision.workspace_id == ids["workspace"]
            assert revision.source_kind == "user"
            assert revision.review_state == "edited"
            assert revision.is_current is True
            assert revision.plain_text == "Retained document body"
            assert revision.pages[0]["html"] == "<p>Retained document body</p>"
            assert (
                await connection.scalar(
                    text("SELECT count(*) FROM nodes WHERE id = :id"), {"id": revision.node_id}
                )
                == 1
            )
            indexes = set(
                await connection.scalars(
                    text(
                        "SELECT indexname FROM pg_indexes "
                        "WHERE schemaname = 'public' AND tablename = 'document_revisions'"
                    )
                )
            )
            assert "ix_document_revisions_pending" in indexes
            assert "uq_document_revision_current_node" in indexes
    finally:
        await engine.dispose()


async def _remove_user_document_revision(node_id: uuid.UUID, revision_id: uuid.UUID) -> None:
    assert _TEST_URL is not None
    engine = create_async_engine(_TEST_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM document_revisions WHERE id = :id"), {"id": revision_id}
            )
            await connection.execute(text("DELETE FROM nodes WHERE id = :id"), {"id": node_id})
            assert await connection.scalar(text("SELECT count(*) FROM document_revisions")) == 0
    finally:
        await engine.dispose()


async def _remove_fixture_rows() -> None:
    """Leave the database empty at head for the integration pass that follows."""
    assert _TEST_URL is not None
    engine = create_async_engine(_TEST_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_populated_document_migration_upgrade_replay_and_guarded_downgrade() -> None:
    assert _TEST_URL is not None
    if os.environ.get("PANDARY_DATABASE_URL") != _TEST_URL:
        pytest.fail("API and Alembic disposable database URLs must match exactly")
    revisions = ScriptDirectory.from_config(Config(str(_ROOT / "services/api/alembic.ini")))
    assert revisions.get_revision(_DOCUMENTS).down_revision == _PREVIOUS
    assert revisions.get_revision(_SUCCESSORS).down_revision == _DOCUMENTS
    head = revisions.get_current_head()
    assert head is not None
    assert _SUCCESSORS in {script.revision for script in revisions.iterate_revisions(head, "base")}
    if await _revision() != head:
        pytest.fail("The exclusive disposable database must start at the current head")
    engine = create_async_engine(_TEST_URL)
    try:
        async with engine.connect() as connection:
            if (await connection.scalar(text("SELECT count(*) FROM accounts"))) != 0:
                pytest.fail("This migration test requires an empty disposable database")
            if (await connection.scalar(text("SELECT count(*) FROM workspaces"))) != 0:
                pytest.fail("This migration test requires an empty disposable database")
    finally:
        await engine.dispose()

    try:
        await _run_alembic("downgrade", _PREVIOUS)
        assert await _revision() == _PREVIOUS
        ids = await _seed_previous_schema()
        await _run_alembic("upgrade", _SUCCESSORS)
        successor_id = await _assert_upgraded(ids)
        await _run_alembic("downgrade", _DOCUMENTS)
        await _assert_downgraded_before_successor_run(ids)
        node_id, revision_id = await _seed_user_document_revision(ids)
        await _run_alembic(
            "downgrade",
            _PREVIOUS,
            expected_failure=b"Document revisions have retained data",
        )
        assert await _revision() == _DOCUMENTS
        await _assert_user_document_revision(ids, revision_id)
        await _remove_user_document_revision(node_id, revision_id)
        await _run_alembic("downgrade", _PREVIOUS)
        assert await _revision() == _PREVIOUS
        await _run_alembic("upgrade", _SUCCESSORS)
        assert await _assert_upgraded(ids) == successor_id
        successor_run_id = uuid.uuid7()
        engine = create_async_engine(_TEST_URL)
        try:
            async with engine.begin() as connection:
                await _insert(
                    connection,
                    "processing_runs",
                    {
                        "id": successor_run_id,
                        "workspace_id": ids["workspace"],
                        "profile_revision_id": successor_id,
                        "requested_by_account_id": ids["account"],
                        "idempotency_key": "post-document-successor",
                        "state": "pending",
                        "priority": 100,
                        "input_manifest": {"source": "node_process"},
                    },
                )
        finally:
            await engine.dispose()
        await _run_alembic(
            "downgrade",
            _DOCUMENTS,
            expected_failure=b"Document successor has retained processing runs",
        )
        assert await _revision() == _SUCCESSORS
        assert await _assert_upgraded(ids) == successor_id
        engine = create_async_engine(_TEST_URL)
        try:
            async with engine.connect() as connection:
                assert (
                    await connection.scalar(
                        text("SELECT profile_revision_id FROM processing_runs WHERE id = :run"),
                        {"run": successor_run_id},
                    )
                    == successor_id
                )
        finally:
            await engine.dispose()
    finally:
        if await _revision() != head:
            await _run_alembic("upgrade", "head")
        await _remove_fixture_rows()

"""Seed the extraction task and upgrade capture defaults using immutable successors.

Revision ID: b6e8f0d3c215
Revises: a5d7e9c2b104
"""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "b6e8f0d3c215"
down_revision: str | Sequence[str] | None = "a5d7e9c2b104"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
_MARKER = "document_capture_upgrade"


def upgrade() -> None:
    bind = op.get_bind()
    metadata = sa.MetaData()
    tables = {
        name: sa.Table(name, metadata, autoload_with=bind)
        for name in (
            "workspaces",
            "task_contract_revisions",
            "processing_profiles",
            "processing_profile_revisions",
            "processing_stage_revisions",
            "stage_tasks",
        )
    }
    tasks = tables["task_contract_revisions"]
    profiles = tables["processing_profiles"]
    revisions = tables["processing_profile_revisions"]
    stages = tables["processing_stage_revisions"]
    links = tables["stage_tasks"]
    now = datetime.now(UTC)
    for workspace_id in bind.scalars(sa.select(tables["workspaces"].c.id)):
        task_id = bind.scalar(
            sa.select(tasks.c.id)
            .where(
                tasks.c.workspace_id == workspace_id,
                tasks.c.stable_key == "document_extract",
            )
            .order_by(tasks.c.revision.desc())
            .limit(1)
        )
        if task_id is None:
            task_id = uuid.uuid5(uuid.NAMESPACE_URL, f"pandary:document-task:{workspace_id}:v1")
            bind.execute(
                tasks.insert().values(
                    id=task_id,
                    workspace_id=workspace_id,
                    stable_key="document_extract",
                    revision=1,
                    display_name="Document extraction",
                    input_schema={},
                    output_schema={},
                    capability_requirements={
                        "all_of": {"input.image": True, "output.structured": True}
                    },
                    validation_policy={"mode": "schema_and_semantic"},
                    resource_policy={},
                    privacy_class="private",
                    partial_output_useful=True,
                    activated_at=now,
                )
            )
        for profile in bind.execute(
            sa.select(profiles).where(
                profiles.c.workspace_id == workspace_id,
                profiles.c.is_capture_default.is_(True),
            )
        ).mappings():
            active = (
                bind.execute(
                    sa.select(revisions)
                    .where(
                        revisions.c.profile_id == profile["id"],
                        revisions.c.lifecycle_state == "active",
                    )
                    .order_by(revisions.c.revision.desc())
                    .limit(1)
                )
                .mappings()
                .first()
            )
            if active is None or active["resource_policy"].get("document_support") is True:
                continue
            originals = list(
                bind.execute(
                    sa.select(stages)
                    .where(
                        stages.c.profile_revision_id == active["id"],
                    )
                    .order_by(stages.c.position)
                ).mappings()
            )
            vision_stage = None
            for stage in originals:
                requirements = bind.scalars(
                    sa.select(tasks.c.capability_requirements)
                    .join(
                        links,
                        links.c.task_contract_revision_id == tasks.c.id,
                    )
                    .where(links.c.stage_revision_id == stage["id"])
                )
                if any(req.get("all_of", {}).get("input.image") is True for req in requirements):
                    vision_stage = stage
                    break
            # A text-only profile needs an explicit vision role, not an invented assignment.
            if vision_stage is None:
                continue
            successor_id = uuid.uuid5(
                uuid.NAMESPACE_URL, f"pandary:document-successor:{active['id']}"
            )
            number = (
                bind.scalar(
                    sa.select(sa.func.max(revisions.c.revision)).where(
                        revisions.c.profile_id == profile["id"],
                    )
                )
                or 0
            ) + 1
            bind.execute(
                revisions.insert().values(
                    id=successor_id,
                    workspace_id=workspace_id,
                    profile_id=profile["id"],
                    revision=number,
                    execution_mode=active["execution_mode"],
                    execution_policy=active["execution_policy"],
                    decomposition_policy=active["decomposition_policy"],
                    lifecycle_state="active",
                    resource_policy={
                        **active["resource_policy"],
                        "document_support": True,
                        _MARKER: str(active["id"]),
                    },
                    activated_at=now,
                )
            )
            for position, original in enumerate(originals):
                stage_id = uuid.uuid5(successor_id, str(original["id"]))
                values = {
                    key: original[key]
                    for key in (
                        "role_revision_id",
                        "tool_policy_revision_id",
                        "stable_key",
                        "reasoning_preset",
                        "prompt_revision",
                        "timeout_seconds",
                        "maximum_attempts",
                        "stage_policy",
                    )
                }
                bind.execute(
                    stages.insert().values(
                        **values,
                        id=stage_id,
                        workspace_id=workspace_id,
                        profile_revision_id=successor_id,
                        position=position,
                        schema_revision="v2-documents",
                    )
                )
                for link in bind.execute(
                    sa.select(links).where(
                        links.c.stage_revision_id == original["id"],
                    )
                ).mappings():
                    bind.execute(
                        links.insert().values(
                            workspace_id=workspace_id,
                            stage_revision_id=stage_id,
                            task_contract_revision_id=link["task_contract_revision_id"],
                            position=link["position"],
                        )
                    )
            stage_id = uuid.uuid5(successor_id, "document_extract")
            bind.execute(
                stages.insert().values(
                    id=stage_id,
                    workspace_id=workspace_id,
                    profile_revision_id=successor_id,
                    stable_key="document_extract",
                    position=len(originals),
                    role_revision_id=vision_stage["role_revision_id"],
                    tool_policy_revision_id=None,
                    reasoning_preset=vision_stage["reasoning_preset"],
                    prompt_revision="document-v1",
                    schema_revision="pandary.document.v1",
                    timeout_seconds=vision_stage["timeout_seconds"],
                    maximum_attempts=vision_stage["maximum_attempts"],
                    stage_policy={},
                )
            )
            bind.execute(
                links.insert().values(
                    workspace_id=workspace_id,
                    stage_revision_id=stage_id,
                    task_contract_revision_id=task_id,
                    position=0,
                )
            )
            bind.execute(
                revisions.update()
                .where(revisions.c.id == active["id"])
                .values(
                    lifecycle_state="retired",
                    retired_at=now,
                )
            )


def downgrade() -> None:
    bind = op.get_bind()
    metadata = sa.MetaData()
    revisions = sa.Table("processing_profile_revisions", metadata, autoload_with=bind)
    runs = sa.Table("processing_runs", metadata, autoload_with=bind)
    successors = [
        row
        for row in bind.execute(sa.select(revisions)).mappings()
        if _MARKER in row["resource_policy"]
    ]
    for successor in successors:
        if bind.scalar(
            sa.select(runs.c.id).where(runs.c.profile_revision_id == successor["id"]).limit(1)
        ):
            raise RuntimeError(
                "Document successor has retained processing runs; downgrade requires a backup restore"
            )
        original_id = uuid.UUID(successor["resource_policy"][_MARKER])
        bind.execute(revisions.delete().where(revisions.c.id == successor["id"]))
        active = bind.scalar(
            sa.select(revisions.c.id)
            .where(
                revisions.c.profile_id == successor["profile_id"],
                revisions.c.lifecycle_state == "active",
            )
            .limit(1)
        )
        if active is None:
            bind.execute(
                revisions.update()
                .where(revisions.c.id == original_id)
                .values(
                    lifecycle_state="active",
                    retired_at=None,
                )
            )

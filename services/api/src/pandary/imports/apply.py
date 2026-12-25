"""Lock acquisition and batched inserts for a verified import plan."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import insert, select, text
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import (
    AuditEvent,
    ChangeEvent,
    Collection,
    ContainmentEvent,
    Node,
    NodeAttributeValue,
    NodeCode,
    NodeCollectionMembership,
    NodeTag,
    NodeTaxonValue,
    RecordCodeCounter,
    Tag,
    Taxon,
)
from pandary.dependencies import Principal
from pandary.domain.attributes import normalized_attribute_parts
from pandary.domain.locks import lock_advisory_keys
from pandary.domain.node_events import record_node_change
from pandary.domain.taxonomy import lock_category_tree
from pandary.imports.plan import (
    ImportPlan,
    PlannedCategory,
    PlannedNode,
    ReportData,
    report_with_applied,
)


def _node_operation_id(import_operation_id: uuid.UUID, node_id: uuid.UUID) -> uuid.UUID:
    return uuid.uuid5(import_operation_id, f"node:{node_id}")


async def acquire_import_lock(session: AsyncSession, *, workspace_id: uuid.UUID) -> None:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"{workspace_id}:record-import"},
    )


async def _lock_keys(session: AsyncSession, *, keys: list[str], seed: int) -> None:
    await lock_advisory_keys(session, keys=keys, seed=seed)


async def acquire_plan_locks(
    session: AsyncSession, *, workspace_id: uuid.UUID, plan: ImportPlan
) -> None:
    """Take the remaining advisory locks in the shared catalogue order."""

    if plan.needs_category_lock:
        await lock_category_tree(session, workspace_id)
    if plan.needs_collection_lock:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 3))"),
            {"key": f"{workspace_id}:collection-lifecycle"},
        )
    if plan.property_lock_keys:
        await _lock_keys(
            session,
            keys=[f"attribute-definition:{workspace_id}:{key}" for key in plan.property_lock_keys],
            seed=14,
        )
    if plan.needs_code_lock:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 16))"),
            {"key": f"{workspace_id}:record-code-allocation"},
        )


def needed_counter_prefixes(plan: ImportPlan) -> set[str]:
    return {code.prefix_key or "" for code in plan.codes if code.strategy in {"number", "prefixed"}}


async def lock_counter_rows(
    session: AsyncSession, *, workspace_id: uuid.UUID, prefixes: set[str]
) -> set[str]:
    ordered = sorted(prefixes)
    if not ordered:
        return set()
    await session.execute(
        postgres_insert(RecordCodeCounter)
        .values(
            [
                {"workspace_id": workspace_id, "prefix_key": prefix, "next_value": 1}
                for prefix in ordered
            ]
        )
        .on_conflict_do_nothing(index_elements=["workspace_id", "prefix_key"])
    )
    rows = list(
        await session.scalars(
            select(RecordCodeCounter)
            .where(
                RecordCodeCounter.workspace_id == workspace_id,
                RecordCodeCounter.prefix_key.in_(ordered),
            )
            .order_by(RecordCodeCounter.prefix_key.collate("C"))
            .with_for_update()
        )
    )
    return {row.prefix_key for row in rows}


async def lock_existing_parents(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    parent_ids: set[uuid.UUID],
    nowait: bool = False,
) -> set[uuid.UUID]:
    """Lock existing parent rows in ascending ID order and return those found.

    The lock stops moves, archiving and deletion. It leaves room for the foreign key
    check of a record that somebody else puts in the same place.
    """

    if not parent_ids:
        return set()
    ordered = sorted(parent_ids)
    rows = list(
        await session.scalars(
            select(Node)
            .where(Node.workspace_id == workspace_id, Node.id.in_(ordered))
            .order_by(Node.id)
            .with_for_update(key_share=True, nowait=nowait)
        )
    )
    return {row.id for row in rows}


def _category_levels(categories: list[PlannedCategory]) -> list[list[PlannedCategory]]:
    by_id = {category.id: category for category in categories}
    depths: dict[uuid.UUID, int] = {}

    def depth(category: PlannedCategory) -> int:
        if category.id in depths:
            return depths[category.id]
        if category.parent_id is not None and category.parent_id in by_id:
            value = depth(by_id[category.parent_id]) + 1
        else:
            value = 0
        depths[category.id] = value
        return value

    by_depth: dict[int, list[PlannedCategory]] = {}
    for category in categories:
        by_depth.setdefault(depth(category), []).append(category)
    return [by_depth[key] for key in sorted(by_depth)]


async def _bulk_insert(session: AsyncSession, model: Any, rows: list[dict[str, object]]) -> None:
    """Insert rows in constant-size executemany batches."""

    if not rows:
        return
    # The ORM-enabled insert can execute mixed JSON rows one at a time, so use the table.
    table = model.__table__
    for start in range(0, len(rows), 1_000):
        chunk = rows[start : start + 1_000]
        await session.execute(insert(table), chunk)


async def apply_plan(
    session: AsyncSession,
    *,
    principal: Principal,
    plan: ImportPlan,
    operation_id: uuid.UUID,
    now: datetime,
) -> ReportData:
    """Insert everything in the plan, batching each dependency level."""

    workspace_id = principal.workspace_id
    for level in _category_levels(plan.new_categories):
        session.add_all(
            [
                Taxon(
                    id=category.id,
                    workspace_id=workspace_id,
                    parent_id=category.parent_id,
                    stable_key=category.stable_key,
                    display_name=category.display_name,
                    normalized_name=category.normalized_name,
                    revision=1,
                    sort_order=category.sort_order,
                    origin="user",
                    governance_state="governed",
                )
                for category in level
            ]
        )
        await session.flush()

    if plan.new_collections:
        session.add_all(
            [
                Collection(
                    id=collection.id,
                    workspace_id=workspace_id,
                    display_name=collection.display_name,
                    normalized_name=collection.normalized_name,
                    revision=1,
                )
                for collection in plan.new_collections
            ]
        )
        await session.flush()

    node_models: dict[uuid.UUID, Node] = {}
    planned_by_id: dict[uuid.UUID, PlannedNode] = {}
    for node_level in plan.node_levels:
        level_models: list[Node] = []
        for planned in node_level:
            node = Node(
                id=planned.id,
                workspace_id=workspace_id,
                parent_id=planned.parent_id,
                kind_id=planned.kind_id,
                created_by_account_id=principal.account_id,
                provisional_name=planned.name,
                description=planned.description,
                record_state="ready",
                version=1,
                properties={},
                holds_items=planned.holds_items,
            )
            level_models.append(node)
            node_models[planned.id] = node
            planned_by_id[planned.id] = planned
        session.add_all(level_models)
        await session.flush()

    attribute_rows: list[dict[str, object]] = []
    taxon_rows: list[dict[str, object]] = []
    planned_tag_links: list[tuple[uuid.UUID, uuid.UUID]] = []
    membership_rows: list[dict[str, object]] = []
    containment_rows: list[dict[str, object]] = []
    audit_rows: list[dict[str, object]] = []
    change_rows: list[dict[str, object]] = []
    for position, planned in enumerate(planned_by_id.values()):
        if position % 100 == 0:
            # Let other requests in: this loop takes seconds for a wide file.
            await asyncio.sleep(0)
        node = node_models[planned.id]
        node_operation_id = _node_operation_id(operation_id, planned.id)
        for attribute in planned.attributes:
            normalized_text, numeric_value, boolean_value, date_value = normalized_attribute_parts(
                attribute.value
            )
            attribute_rows.append(
                {
                    "id": uuid.uuid7(),
                    "workspace_id": workspace_id,
                    "node_id": planned.id,
                    "attribute_definition_id": attribute.definition_id,
                    "value": attribute.value,
                    "normalized_text": normalized_text,
                    "numeric_value": numeric_value,
                    "boolean_value": boolean_value,
                    "date_value": date_value,
                    "unit": attribute.unit,
                    "source_kind": "user",
                    "review_state": "accepted",
                    "is_current": True,
                }
            )
        for category_id in planned.category_ids:
            taxon_rows.append(
                {
                    "id": uuid.uuid7(),
                    "workspace_id": workspace_id,
                    "node_id": planned.id,
                    "taxon_id": category_id,
                    "source_kind": "user",
                    "review_state": "accepted",
                    "is_current": True,
                }
            )
        for tag_id in planned.tag_ids:
            planned_tag_links.append((planned.id, tag_id))
        for collection_id in planned.collection_ids:
            membership_rows.append(
                {
                    "workspace_id": workspace_id,
                    "node_id": planned.id,
                    "collection_id": collection_id,
                }
            )
        containment_rows.append(
            {
                "id": uuid.uuid7(),
                "workspace_id": workspace_id,
                "node_id": planned.id,
                "previous_parent_id": None,
                "new_parent_id": planned.parent_id,
                "actor_account_id": principal.account_id,
                "device_id": principal.device_id,
                "operation_id": node_operation_id,
                "node_version": 1,
                "occurred_at": now,
                "reason": "CSV import",
            }
        )
        record_node_change(
            session,
            workspace_id=workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            node=node,
            operation="created",
            operation_id=node_operation_id,
            changed_fields={
                "parent_id": str(planned.parent_id) if planned.parent_id is not None else None
            },
            now=now,
        )

    code_rows: list[dict[str, object]] = []
    for code in plan.codes:
        node_operation_id = _node_operation_id(operation_id, code.node_id)
        code_rows.append(
            {
                "id": uuid.uuid7(),
                "workspace_id": workspace_id,
                "node_id": code.node_id,
                "code": code.code,
                "code_key": code.code_key,
                "state": "current",
                "strategy": code.strategy,
                "prefix_key": code.prefix_key,
                "number": code.number,
                "assigned_at": now,
                "assigned_by_account_id": principal.account_id,
                "operation_id": node_operation_id,
            }
        )

    for category in plan.new_categories:
        audit_rows.append(
            {
                "id": uuid.uuid7(),
                "workspace_id": workspace_id,
                "actor_account_id": principal.account_id,
                "device_id": principal.device_id,
                "action": "category.created",
                "subject_type": "category",
                "subject_id": category.id,
                "operation_id": operation_id,
                "detail": {
                    "stable_key": category.stable_key,
                    "revision": 1,
                    "parent_id": (
                        str(category.parent_id) if category.parent_id is not None else None
                    ),
                },
                "occurred_at": now,
            }
        )

    for collection in plan.new_collections:
        audit_rows.append(
            {
                "id": uuid.uuid7(),
                "workspace_id": workspace_id,
                "actor_account_id": principal.account_id,
                "device_id": principal.device_id,
                "action": "collection.created",
                "subject_type": "collection",
                "subject_id": collection.id,
                "operation_id": operation_id,
                "detail": {
                    "display_name": collection.display_name,
                    "normalized_name": collection.normalized_name,
                    "revision": 1,
                },
                "occurred_at": now,
            }
        )
        change_rows.append(
            {
                "id": uuid.uuid7(),
                "workspace_id": workspace_id,
                "entity_type": "collection",
                "entity_id": collection.id,
                "operation": "created",
                "entity_version": 1,
                "changed_fields": {"display_name": collection.display_name},
                "operation_id": operation_id,
            }
        )

    report = plan.report
    audit_rows.append(
        {
            "id": uuid.uuid7(),
            "workspace_id": workspace_id,
            "actor_account_id": principal.account_id,
            "device_id": principal.device_id,
            "action": "records.imported",
            "subject_type": "workspace",
            "subject_id": workspace_id,
            "operation_id": operation_id,
            "detail": {
                "rows": report.rows,
                "created": report.created,
                "existing": report.existing,
                "deleted": report.deleted,
                "failed": report.failed,
                "warnings": report.warnings,
                "new_places": len(report.new_places),
                "new_categories": len(report.new_categories),
                "new_collections": len(report.new_collections),
                "new_tags": len(report.new_tags),
            },
            "occurred_at": now,
        }
    )

    # Node events come from the shared helper; the remaining child rows are
    # batched inserts because ORM unit-of-work overhead dominates 2,000 rows.
    await session.flush()
    await _bulk_insert(session, NodeAttributeValue, attribute_rows)
    await _bulk_insert(session, NodeTaxonValue, taxon_rows)
    await _bulk_insert(session, NodeCollectionMembership, membership_rows)
    await _bulk_insert(session, ContainmentEvent, containment_rows)
    await _bulk_insert(session, NodeCode, code_rows)
    await _bulk_insert(session, AuditEvent, audit_rows)
    await _bulk_insert(session, ChangeEvent, change_rows)

    if plan.counter_updates:
        values = [
            {
                "workspace_id": workspace_id,
                "prefix_key": prefix_key,
                "next_value": next_value,
            }
            for prefix_key, next_value in sorted(plan.counter_updates.items())
        ]
        statement = postgres_insert(RecordCodeCounter).values(values)
        statement = statement.on_conflict_do_update(
            index_elements=["workspace_id", "prefix_key"],
            set_={"next_value": statement.excluded.next_value},
        )
        await session.execute(statement)

    if plan.new_tags:
        await _lock_keys(
            session,
            keys=[f"{workspace_id}:tag:{tag.normalized_name}" for tag in plan.new_tags],
            seed=5,
        )
        await session.execute(
            postgres_insert(Tag)
            .values(
                [
                    {
                        "id": tag.id,
                        "workspace_id": workspace_id,
                        "name": tag.name,
                        "normalized_name": tag.normalized_name,
                    }
                    for tag in plan.new_tags
                ]
            )
            .on_conflict_do_nothing(index_elements=["workspace_id", "normalized_name"])
        )
        tag_id_rows = (
            await session.execute(
                select(Tag.id, Tag.normalized_name).where(
                    Tag.workspace_id == workspace_id,
                    Tag.normalized_name.in_([tag.normalized_name for tag in plan.new_tags]),
                )
            )
        ).all()
        resolved_tag_ids = {normalized: tag_id for tag_id, normalized in tag_id_rows}
    else:
        resolved_tag_ids = {}
    planned_new_tag_names = {tag.id: tag.normalized_name for tag in plan.new_tags}
    tag_rows: list[dict[str, object]] = []
    for node_id, tag_id in planned_tag_links:
        normalized_name = planned_new_tag_names.get(tag_id)
        actual_tag_id = resolved_tag_ids[normalized_name] if normalized_name is not None else tag_id
        tag_rows.append(
            {
                "workspace_id": workspace_id,
                "node_id": node_id,
                "tag_id": actual_tag_id,
                "source_kind": "user",
                "review_state": "accepted",
            }
        )
    await _bulk_insert(session, NodeTag, tag_rows)
    return report_with_applied(report, applied=True)


__all__ = [
    "acquire_import_lock",
    "acquire_plan_locks",
    "apply_plan",
    "lock_counter_rows",
    "lock_existing_parents",
    "needed_counter_prefixes",
]

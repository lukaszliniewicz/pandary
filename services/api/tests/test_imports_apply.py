from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import Select
from sqlalchemy.dialects import postgresql

from pandary.db.models import Node, NodeTag
from pandary.imports.apply import (
    _bulk_insert,
    _category_levels,
    _lock_keys,
    acquire_plan_locks,
    lock_existing_parents,
)
from pandary.imports.plan import PlannedCategory


@pytest.mark.asyncio
async def test_bulk_insert_uses_thousand_row_executemany_chunks() -> None:
    calls: list[list[dict[str, object]]] = []

    class _Session:
        async def execute(self, _statement: object, parameters: object = None) -> None:
            assert isinstance(parameters, list)
            calls.append(parameters)

    rows = [{"workspace_id": uuid.uuid7()} for _ in range(1001)]
    await _bulk_insert(_Session(), NodeTag, rows)  # type: ignore[arg-type]
    assert [len(chunk) for chunk in calls] == [1000, 1]


class _TrackingList(list[PlannedCategory]):
    def __init__(self, values: list[PlannedCategory]) -> None:
        super().__init__(values)
        self.iterations = 0

    def __iter__(self):  # type: ignore[override]
        self.iterations += 1
        return super().__iter__()


def test_category_levels_use_one_index_pass() -> None:
    root = PlannedCategory(
        id=uuid.uuid7(),
        parent_id=None,
        stable_key="root",
        display_name="Root",
        normalized_name="root",
        sort_order=0,
    )
    child = PlannedCategory(
        id=uuid.uuid7(),
        parent_id=root.id,
        stable_key="child",
        display_name="Child",
        normalized_name="child",
        sort_order=0,
    )
    grandchild = PlannedCategory(
        id=uuid.uuid7(),
        parent_id=child.id,
        stable_key="grandchild",
        display_name="Grandchild",
        normalized_name="grandchild",
        sort_order=0,
    )
    categories = _TrackingList([root, child, grandchild])
    levels = _category_levels(categories)
    assert [[item.stable_key for item in level] for level in levels] == [
        ["root"],
        ["child"],
        ["grandchild"],
    ]
    assert categories.iterations <= 2


@pytest.mark.asyncio
async def test_acquire_plan_locks_leaves_tags_for_the_end_of_the_apply() -> None:
    calls: list[object] = []

    class _Session:
        async def execute(self, statement: object, parameters: object = None) -> None:
            calls.append((statement, parameters))

    class _Plan:
        def __init__(self) -> None:
            self.needs_category_lock = False
            self.needs_collection_lock = False
            self.property_lock_keys: list[str] = []
            self.tag_lock_keys = ["tools"]
            self.needs_code_lock = False

    await acquire_plan_locks(
        _Session(),  # type: ignore[arg-type]
        workspace_id=uuid.uuid7(),
        plan=_Plan(),  # type: ignore[arg-type]
    )
    assert calls == []


@pytest.mark.asyncio
async def test_lock_keys_orders_keys_with_the_c_collation() -> None:
    statements: list[tuple[str, object]] = []

    class _Session:
        async def execute(self, statement: object, parameters: object = None) -> None:
            statements.append((str(statement), parameters))

    await _lock_keys(
        _Session(),  # type: ignore[arg-type]
        keys=["workspace:tag:łyżka", "workspace:tag:młot"],
        seed=5,
    )
    assert len(statements) == 1
    statement, parameters = statements[0]
    assert 'ORDER BY k COLLATE "C"' in statement
    assert isinstance(parameters, dict)
    assert json.loads(parameters["keys"]) == ["workspace:tag:młot", "workspace:tag:łyżka"]


@pytest.mark.asyncio
async def test_parent_locks_let_others_put_records_in_the_same_place() -> None:
    statements: list[str] = []

    class _Session:
        async def scalars(self, statement: Select[tuple[Node]]) -> list[Node]:
            statements.append(str(statement.compile(dialect=postgresql.dialect())))
            return []

    for nowait in (False, True):
        await lock_existing_parents(
            _Session(),  # type: ignore[arg-type]
            workspace_id=uuid.uuid7(),
            parent_ids={uuid.uuid7()},
            nowait=nowait,
        )
    assert statements[0].endswith("FOR NO KEY UPDATE")
    assert statements[1].endswith("FOR NO KEY UPDATE NOWAIT")

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

import pandary.imports.workspace as workspace_module
from pandary.db.models import Node


@pytest.mark.asyncio
async def test_display_titles_are_loaded_in_chunks_of_ten_thousand(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id = uuid.uuid7()
    node_rows = [
        SimpleNamespace(
            id=uuid.uuid7(),
            parent_id=None,
            kind_id=uuid.uuid7(),
            provisional_name=f"Node {index}",
            deleted_at=None,
            archived_at=None,
            holds_items=False,
        )
        for index in range(10_001)
    ]
    chunk_sizes: list[int] = []

    class _FakeSession:
        async def scalars(self, statement: object) -> list[object]:
            entity = statement.column_descriptions[0]["entity"]  # type: ignore[attr-defined]
            if entity is Node:
                return list(node_rows)
            return []

        async def scalar(self, _statement: object) -> None:
            return None

    async def fake_resolve_titles(
        _session: object, _workspace_id: uuid.UUID, nodes: list[object]
    ) -> dict[uuid.UUID, object]:
        chunk_sizes.append(len(nodes))
        return {}

    monkeypatch.setattr(workspace_module, "resolve_display_titles", fake_resolve_titles)
    snapshot = await workspace_module.load_workspace_snapshot(
        _FakeSession(),
        workspace_id,  # type: ignore[arg-type]
    )
    assert len(snapshot.nodes) == 10_001
    assert chunk_sizes == [10_000, 1]

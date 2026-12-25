from __future__ import annotations

import uuid

import pytest

from pandary.search.embeddings import (
    QUERY_EMBEDDING_CACHE_MAX_ENTRIES,
    QUERY_EMBEDDING_CACHE_MAX_FLOATS,
    QUERY_EMBEDDING_CACHE_TTL_SECONDS,
    cache_query_embedding,
    cached_query_embedding,
    clear_query_embedding_cache,
)


def test_query_embedding_cache_collapses_whitespace_but_keeps_exact_text() -> None:
    clear_query_embedding_cache()
    workspace_id = uuid.uuid4()
    revision_id = uuid.uuid4()

    assert (
        cached_query_embedding(
            workspace_id=workspace_id,
            revision_id=revision_id,
            query="  Red   Wrench ",
        )
        is None
    )
    cache_query_embedding(
        workspace_id=workspace_id,
        revision_id=revision_id,
        query="  Red   Wrench ",
        vector=[0.0, 1.0, 0.0],
    )

    cached = cached_query_embedding(
        workspace_id=workspace_id,
        revision_id=revision_id,
        query="Red Wrench",
    )
    assert cached == [0.0, 1.0, 0.0]
    assert cached is not None
    cached.append(9.0)
    assert cached_query_embedding(
        workspace_id=workspace_id,
        revision_id=revision_id,
        query="  Red Wrench  ",
    ) == [0.0, 1.0, 0.0]
    assert (
        cached_query_embedding(
            workspace_id=workspace_id,
            revision_id=revision_id,
            query="red wrench",
        )
        is None
    )
    assert (
        cached_query_embedding(
            workspace_id=workspace_id,
            revision_id=revision_id,
            query="RED WRENCH",
        )
        is None
    )
    cache_query_embedding(
        workspace_id=workspace_id,
        revision_id=revision_id,
        query="Maße",
        vector=[1.0, 0.0, 0.0],
    )
    assert (
        cached_query_embedding(
            workspace_id=workspace_id,
            revision_id=revision_id,
            query="Masse",
        )
        is None
    )
    assert (
        cached_query_embedding(
            workspace_id=workspace_id,
            revision_id=uuid.uuid4(),
            query="Red Wrench",
        )
        is None
    )
    assert (
        cached_query_embedding(
            workspace_id=uuid.uuid4(),
            revision_id=revision_id,
            query="Red Wrench",
        )
        is None
    )


def test_query_embedding_cache_expires_and_evicts_old_entries() -> None:
    clear_query_embedding_cache()
    assert QUERY_EMBEDDING_CACHE_MAX_FLOATS == 4_000_000
    workspace_id = uuid.uuid4()
    revision_id = uuid.uuid4()
    cache_query_embedding(
        workspace_id=workspace_id,
        revision_id=revision_id,
        query="expiring",
        vector=[1.0],
        now=100.0,
    )
    assert (
        cached_query_embedding(
            workspace_id=workspace_id,
            revision_id=revision_id,
            query="expiring",
            now=100.0 + QUERY_EMBEDDING_CACHE_TTL_SECONDS,
        )
        is None
    )

    for index in range(QUERY_EMBEDDING_CACHE_MAX_ENTRIES + 5):
        cache_query_embedding(
            workspace_id=workspace_id,
            revision_id=revision_id,
            query=f"query {index}",
            vector=[float(index)],
            now=1_000.0,
        )
    assert (
        cached_query_embedding(
            workspace_id=workspace_id,
            revision_id=revision_id,
            query="query 0",
            now=1_000.0,
        )
        is None
    )
    assert cached_query_embedding(
        workspace_id=workspace_id,
        revision_id=revision_id,
        query=f"query {QUERY_EMBEDDING_CACHE_MAX_ENTRIES + 4}",
        now=1_000.0,
    ) == [float(QUERY_EMBEDDING_CACHE_MAX_ENTRIES + 4)]


def test_query_embedding_cache_evicts_oldest_entries_over_float_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_query_embedding_cache()
    monkeypatch.setattr("pandary.search.embeddings.QUERY_EMBEDDING_CACHE_MAX_FLOATS", 6)
    workspace_id = uuid.uuid4()
    revision_id = uuid.uuid4()

    def put_and_get(query: str, vector: list[float]) -> list[float] | None:
        cache_query_embedding(
            workspace_id=workspace_id,
            revision_id=revision_id,
            query=query,
            vector=vector,
            now=1_000.0,
        )
        return cached_query_embedding(
            workspace_id=workspace_id,
            revision_id=revision_id,
            query=query,
            now=1_000.0,
        )

    assert put_and_get("first", [1.0, 2.0, 3.0]) == [1.0, 2.0, 3.0]
    assert put_and_get("second", [4.0, 5.0, 6.0]) == [4.0, 5.0, 6.0]
    assert put_and_get("third", [7.0, 8.0, 9.0]) == [7.0, 8.0, 9.0]
    assert (
        cached_query_embedding(
            workspace_id=workspace_id,
            revision_id=revision_id,
            query="first",
            now=1_000.0,
        )
        is None
    )
    assert cached_query_embedding(
        workspace_id=workspace_id,
        revision_id=revision_id,
        query="second",
        now=1_000.0,
    ) == [4.0, 5.0, 6.0]
    assert cached_query_embedding(
        workspace_id=workspace_id,
        revision_id=revision_id,
        query="third",
        now=1_000.0,
    ) == [7.0, 8.0, 9.0]

    # Replacing an entry subtracts its old size; an oversized vector is not stored.
    assert put_and_get("third", [10.0, 11.0, 12.0]) == [10.0, 11.0, 12.0]
    assert cached_query_embedding(
        workspace_id=workspace_id,
        revision_id=revision_id,
        query="second",
        now=1_000.0,
    ) == [4.0, 5.0, 6.0]
    assert put_and_get("oversized", [1.0] * 7) is None
    assert cached_query_embedding(
        workspace_id=workspace_id,
        revision_id=revision_id,
        query="second",
        now=1_000.0,
    ) == [4.0, 5.0, 6.0]

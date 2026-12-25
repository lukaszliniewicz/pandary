"""The content-free shapes of an erasure plan."""

from __future__ import annotations

import uuid

from pandary.domain.erasure_plan import (
    ErasureCounts,
    ErasurePlan,
    _entries_digest,
    _snapshot_media_id,
)


def _plan(*, version: int = 1, digest: str = "a" * 64) -> ErasurePlan:
    node_id = uuid.UUID("00000000-0000-0000-0000-000000000001")
    return ErasurePlan(
        workspace_id=uuid.UUID("00000000-0000-0000-0000-000000000010"),
        node_ids=(node_id,),
        node_versions=((node_id, version),),
        already_purged_ids=(),
        observation_ids=(),
        kept_observation_ids=(),
        pinned_observation_ids=(),
        media_ids=(),
        media_keys=(),
        deferred_media_keys=(),
        candidate_media_ids=(),
        document_revision_ids=(),
        processing_run_ids=(),
        pinned_run_ids=(),
        stage_run_ids=(),
        tool_run_ids=(),
        reclassification_ids=(),
        label_ids=(),
        tag_ids=(),
        collection_ids=(),
        counts=ErasureCounts(records=1, photos=2, notes=3, documents=4, bytes=5),
        kept_shared=6,
        blocked=0,
        digest=digest,
    )


def test_digest_is_order_independent_and_sensitive_to_a_version() -> None:
    assert _entries_digest(["node:b:2", "node:a:1"]) == _entries_digest(["node:a:1", "node:b:2"])
    assert _entries_digest(["node:a:1"]) != _entries_digest(["node:a:2"])
    assert _entries_digest([]) == _entries_digest([])


def test_preview_exposes_counts_digest_and_kept_shared_only() -> None:
    preview = _plan().preview()

    assert preview == {
        "records": 1,
        "photos": 2,
        "notes": 3,
        "documents": 4,
        "bytes": 5,
        "digest": "a" * 64,
        "kept_shared": 6,
        "blocked": 0,
    }
    assert "node_ids" not in preview


def test_planned_list_is_sorted_ids_and_versions_without_names() -> None:
    planned = _plan(version=7).planned()

    assert planned == [
        {
            "id": "00000000-0000-0000-0000-000000000001",
            "version": 7,
        }
    ]


def test_lineage_snapshot_media_is_read_defensively() -> None:
    media_id = uuid.uuid4()

    assert _snapshot_media_id({"representative_media_id": str(media_id)}) == media_id
    assert _snapshot_media_id({"representative_media_id": None}) is None
    assert _snapshot_media_id({"representative_media_id": "not-a-uuid"}) is None
    assert _snapshot_media_id({}) is None
    assert _snapshot_media_id([]) is None


def test_id_lists_compile_to_one_array_parameter() -> None:
    """A 100,000-id list must stay one bound parameter, not 100,000."""

    from sqlalchemy import select
    from sqlalchemy.dialects import postgresql

    from pandary.db.models import Node
    from pandary.domain.erasure_ids import all_id, any_id

    identifiers = [uuid.uuid4() for _ in range(100_000)]
    statement = select(Node.id).where(any_id(Node.id, identifiers))
    compiled = statement.compile(dialect=postgresql.dialect())
    assert "ANY" in str(compiled)
    assert len(compiled.params) == 1

    excluded = select(Node.id).where(all_id(Node.id, identifiers))
    compiled_excluded = excluded.compile(dialect=postgresql.dialect())
    assert "ALL" in str(compiled_excluded)
    assert len(compiled_excluded.params) == 1

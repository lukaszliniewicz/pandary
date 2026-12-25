"""Source identity and normalized document payload regression checks."""

import uuid

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from pandary.documents.contracts import DocumentPayload
from pandary.documents.service import _base_manifest, _normalize_payload, source_digest


def _source(
    media_id: uuid.UUID, observation_id: uuid.UUID, position: int, page: int | None = None
) -> dict[str, object]:
    result: dict[str, object] = {
        "page_id": f"{media_id}:p{page}" if page is not None else str(media_id),
        "observation_id": str(observation_id),
        "media_asset_id": str(media_id),
        "original_sha256": "a" * 64,
        "position": position,
    }
    if page is not None:
        result.update(pdf_page_number=page, image_sha256="b" * 64, render_recipe="pdf-v1")
    return result


def test_pdf_expansion_reconstructs_original_base_digest() -> None:
    observation_id, pdf_id, image_id = (uuid.uuid4() for _ in range(3))
    expanded = [
        _source(pdf_id, observation_id, 0, 1),
        _source(pdf_id, observation_id, 1, 2),
        _source(image_id, observation_id, 2),
    ]
    originals = [
        _source(pdf_id, observation_id, 0),
        _source(image_id, observation_id, 1),
    ]
    assert source_digest(_base_manifest(expanded)) == source_digest(originals)


@pytest.mark.parametrize("change", ["wrong_id", "skipped_page", "duplicate_source", "bad_position"])
def test_frozen_manifest_rejects_invalid_source_identity(change: str) -> None:
    observation_id, pdf_id, image_id = (uuid.uuid4() for _ in range(3))
    manifest = [_source(pdf_id, observation_id, 0, 1), _source(pdf_id, observation_id, 1, 2)]
    if change == "wrong_id":
        manifest[1]["page_id"] = str(image_id)
    elif change == "skipped_page":
        manifest[1]["pdf_page_number"] = 3
        manifest[1]["page_id"] = f"{pdf_id}:p3"
    elif change == "duplicate_source":
        manifest.insert(1, _source(image_id, observation_id, 1))
        manifest[2]["position"] = 2
    elif change == "bad_position":
        manifest[1]["position"] = 3
    with pytest.raises(HTTPException):
        _base_manifest(manifest)


def test_document_payload_requires_exact_decimal_and_source_provenance() -> None:
    page_id = str(uuid.uuid4())
    valid = {
        "schema": "pandary.document.v1",
        "pages": [{"page_id": page_id, "status": "readable", "html": "<p>10</p>"}],
        "metadata": {"total": {"value": "10.00", "source_page_ids": [page_id]}},
    }
    assert DocumentPayload.model_validate(valid).metadata["total"].value == "10.00"
    for invalid_metadata in (
        {"total": {"value": 10.0, "source_page_ids": [page_id]}},
        {"total": {"value": "10.00", "source_page_ids": [str(uuid.uuid4())]}},
        {"invented": {"value": "x", "source_page_ids": [page_id]}},
    ):
        with pytest.raises(ValidationError):
            DocumentPayload.model_validate({**valid, "metadata": invalid_metadata})


def test_model_order_is_frozen_and_user_correction_may_reorder() -> None:
    observation_id, first_id, second_id = (uuid.uuid4() for _ in range(3))
    manifest = [
        _source(first_id, observation_id, 0),
        _source(second_id, observation_id, 1),
    ]
    payload = DocumentPayload.model_validate(
        {
            "schema": "pandary.document.v1",
            "pages": [
                {"page_id": str(second_id), "status": "blank"},
                {"page_id": str(first_id), "status": "readable", "html": "<p>Hello</p>"},
            ],
            "metadata": {},
        }
    )
    with pytest.raises(HTTPException):
        _normalize_payload(payload, manifest, allow_reorder=False)
    pages, plain_text, completeness = _normalize_payload(payload, manifest)
    assert [page["page_id"] for page in pages] == [str(second_id), str(first_id)]
    assert "[Page 2]\nHello" in plain_text
    assert completeness == "complete"


def test_metadata_values_are_short_strings_with_unique_provenance() -> None:
    page_id = str(uuid.uuid4())
    base = {
        "schema": "pandary.document.v1",
        "pages": [{"page_id": page_id, "status": "blank"}],
    }
    for bad_value in (123, 1.5, True, [], {}, "x" * 2001):
        with pytest.raises(ValidationError):
            DocumentPayload.model_validate(
                {
                    **base,
                    "metadata": {"issuer": {"value": bad_value, "source_page_ids": [page_id]}},
                }
            )
    with pytest.raises(ValidationError):
        DocumentPayload.model_validate(
            {
                **base,
                "metadata": {"issuer": {"value": "A", "source_page_ids": [page_id, page_id]}},
            }
        )
    assert (
        DocumentPayload.model_validate(
            {
                **base,
                "metadata": {"issuer": {"value": "x" * 2000, "source_page_ids": [page_id]}},
            }
        )
        .metadata["issuer"]
        .value
        == "x" * 2000
    )


def test_normalized_body_has_combined_utf8_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from pandary.documents import service

    observation_id, first_id, second_id = (uuid.uuid4() for _ in range(3))
    manifest = [_source(first_id, observation_id, 0), _source(second_id, observation_id, 1)]
    payload = DocumentPayload.model_validate(
        {
            "schema": "pandary.document.v1",
            "pages": [
                {"page_id": str(first_id), "status": "readable", "html": "<p>x</p>"},
                {"page_id": str(second_id), "status": "readable", "html": "<p>y</p>"},
            ],
        }
    )
    rendered = "é" * 400_000
    monkeypatch.setattr(
        service,
        "normalize_content",
        lambda _html: SimpleNamespace(html=rendered, markdown=rendered, plain_text=rendered),
    )
    with pytest.raises(HTTPException) as error:
        _normalize_payload(payload, manifest)
    assert error.value.status_code == 422
    assert "4 MiB" in str(error.value.detail)


def _revision(
    *,
    node_id: uuid.UUID,
    source_manifest: list[dict[str, object]],
    state: str,
    current: bool = False,
):
    from datetime import UTC, datetime

    from pandary.db.models.documents import DocumentRevision

    return DocumentRevision(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        node_id=node_id,
        supersedes_id=None,
        stage_run_id=None,
        source_kind="model",
        review_state=state,
        is_current=current,
        completeness="complete",
        created_at=datetime.now(UTC),
        source_digest=source_digest(source_manifest),
        recipe="test",
        source_manifest=source_manifest,
        metadata_={},
        pages=[
            {
                "page_id": source_manifest[0]["page_id"],
                "html": "<p>A</p>",
                "markdown": "A",
                "plain_text": "A",
            }
        ],
        plain_text="[Page 1]\nA",
    )


def test_revision_summary_keeps_provenance_and_page_count() -> None:
    from pandary.documents.service import revision_view

    observation_id, media_id, node_id = (uuid.uuid4() for _ in range(3))
    revision = _revision(
        node_id=node_id, source_manifest=[_source(media_id, observation_id, 0)], state="accepted"
    )
    full = revision_view(revision)
    summary = revision_view(revision, include_body=False)
    assert full.page_count == summary.page_count == 1
    assert full.pages and full.plain_text
    assert summary.pages == [] and summary.plain_text == ""
    assert summary.source_manifest == full.source_manifest
    assert summary.metadata == full.metadata


@pytest.mark.asyncio
async def test_document_view_bounds_history_bodies_and_keeps_latest_pending_full(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from pandary.documents import service

    observation_id, media_id, node_id, workspace_id = (uuid.uuid4() for _ in range(4))
    manifest = [_source(media_id, observation_id, 0)]
    current = _revision(node_id=node_id, source_manifest=manifest, state="accepted", current=True)
    latest = _revision(node_id=node_id, source_manifest=manifest, state="proposed")
    older = _revision(node_id=node_id, source_manifest=manifest, state="proposed")

    class _Scalars:
        def __init__(self, rows: list[object]) -> None:
            self.rows = rows

        def all(self) -> list[object]:
            return self.rows

    class _Session:
        def __init__(self) -> None:
            self.scalar_calls = 0
            self.scalars_calls = 0

        async def scalars(self, _query: object) -> _Scalars:
            self.scalars_calls += 1
            return _Scalars(
                [latest, older, current] if self.scalars_calls == 1 else [latest, older]
            )

        async def scalar(self, _query: object) -> object:
            self.scalar_calls += 1
            return (
                current
                if self.scalar_calls == 1
                else SimpleNamespace(deleted_at=None, archived_at=None)
            )

    async def _manifest(*_args: object) -> list[dict[str, object]]:
        return manifest

    monkeypatch.setattr(service, "source_manifest_for_node", _manifest)
    view = await service.document_view_for_node(_Session(), workspace_id, node_id)  # type: ignore[arg-type]
    assert view.current is not None and view.current.pages
    assert all(revision.pages == [] and revision.plain_text == "" for revision in view.revisions)
    assert view.pending_revisions[0].pages
    assert view.pending_revisions[1].pages == []


@pytest.mark.asyncio
async def test_accept_flushes_previous_current_before_promoting_pending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from pandary.documents import service

    observation_id, media_id, node_id, workspace_id = (uuid.uuid4() for _ in range(4))
    manifest = [_source(media_id, observation_id, 0)]
    proposal = _revision(node_id=node_id, source_manifest=manifest, state="proposed")
    current = _revision(node_id=node_id, source_manifest=manifest, state="accepted", current=True)
    events: list[tuple[bool, bool]] = []

    class _Session:
        def __init__(self) -> None:
            self.scalar_calls = 0

        async def scalar(self, _query: object) -> object:
            self.scalar_calls += 1
            return proposal if self.scalar_calls == 1 else current

        async def scalars(self, _query: object) -> object:
            return SimpleNamespace(all=list)

        async def flush(self) -> None:
            events.append((current.is_current, proposal.is_current))

    async def _manifest(*_args: object) -> list[dict[str, object]]:
        return manifest

    async def _kind(*_args: object) -> bool:
        return False

    monkeypatch.setattr(service, "source_manifest_for_node", _manifest)
    monkeypatch.setattr(service, "apply_reviewed_document_kind", _kind)
    result, _ = await service.decide_document_revision(
        _Session(),
        workspace_id,
        SimpleNamespace(id=node_id),
        proposal.id,
        "accept",
        None,
        uuid.uuid4(),  # type: ignore[arg-type]
    )
    assert events == [(False, False)]
    assert result.is_current and result.review_state == "accepted"


@pytest.mark.asyncio
async def test_stale_document_proposal_can_be_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from pandary.documents import service

    observation_id, media_id, node_id, workspace_id = (uuid.uuid4() for _ in range(4))
    proposal = _revision(
        node_id=node_id, source_manifest=[_source(media_id, observation_id, 0)], state="proposed"
    )
    current = _revision(
        node_id=node_id,
        source_manifest=[_source(media_id, observation_id, 0)],
        state="accepted",
        current=True,
    )

    class _Session:
        def __init__(self) -> None:
            self.scalar_calls = 0

        async def scalar(self, _query: object) -> object:
            self.scalar_calls += 1
            return proposal if self.scalar_calls == 1 else current

    async def _must_not_read_source(*_args: object) -> list[dict[str, object]]:
        raise AssertionError("Rejection must not require live source coverage")

    monkeypatch.setattr(service, "source_manifest_for_node", _must_not_read_source)
    result, after = await service.decide_document_revision(
        _Session(),
        workspace_id,
        SimpleNamespace(id=node_id),
        proposal.id,
        "reject",
        None,
        uuid.uuid4(),  # type: ignore[arg-type]
    )
    assert result.review_state == "rejected" and not result.is_current
    assert current.is_current and after is None

import json
import uuid

import pytest
from fastapi import HTTPException

from pandary.api.ingestion import (
    IngestionBatchCreate,
    IngestionEntryCreate,
    _effective_processing_intent,
    _idempotency_request_bytes,
)
from pandary.db.models import ProcessingProfile


def _request(
    *,
    intent: str | None = None,
    revision_id: uuid.UUID | None = None,
) -> IngestionBatchCreate:
    return IngestionBatchCreate(
        processing_intent=intent,  # type: ignore[arg-type]
        processing_profile_revision_id=revision_id,
        entries=[
            IngestionEntryCreate(
                kind="note",
                note="A bounded capture-intent contract test",
            )
        ],
    )


@pytest.mark.parametrize(
    ("intent", "revision_present", "expected"),
    [
        (None, False, "none"),
        (None, True, "pinned"),
        ("none", False, "none"),
        ("pinned", True, "pinned"),
        ("default", False, "default"),
    ],
)
def test_processing_intent_keeps_legacy_requests_and_new_choices_unambiguous(
    intent: str | None,
    revision_present: bool,
    expected: str,
) -> None:
    request = _request(
        intent=intent,
        revision_id=uuid.uuid7() if revision_present else None,
    )

    assert _effective_processing_intent(request) == expected


@pytest.mark.parametrize(
    ("intent", "revision_id", "expected_detail"),
    [
        ("pinned", None, "requires processing_profile_revision_id"),
        ("none", uuid.uuid7(), "does not allow processing_profile_revision_id"),
        ("default", uuid.uuid7(), "does not allow processing_profile_revision_id"),
    ],
)
def test_invalid_processing_intent_combinations_fail_before_ingestion_writes(
    intent: str,
    revision_id: uuid.UUID | None,
    expected_detail: str,
) -> None:
    with pytest.raises(HTTPException, match=expected_detail):
        _effective_processing_intent(_request(intent=intent, revision_id=revision_id))


def test_processing_profile_schema_has_one_partial_capture_default_per_workspace() -> None:
    index = next(
        index
        for index in ProcessingProfile.__table__.indexes
        if index.name == "uq_processing_profiles_workspace_capture_default"
    )

    assert index.unique is True
    assert str(index.dialect_options["postgresql"]["where"]) == "is_capture_default"


def test_legacy_request_idempotency_digest_omits_the_new_optional_intent() -> None:
    legacy = _request(revision_id=uuid.uuid7())
    explicit = legacy.model_copy(update={"processing_intent": "pinned"})

    legacy_document = json.loads(_idempotency_request_bytes(legacy))
    explicit_document = json.loads(_idempotency_request_bytes(explicit))

    assert "processing_intent" not in legacy_document
    assert explicit_document["processing_intent"] == "pinned"
    assert {
        key: value for key, value in explicit_document.items() if key != "processing_intent"
    } == legacy_document

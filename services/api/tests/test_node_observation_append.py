import uuid
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from pandary.api.node_models import NodeObservationAppend


def _request(**overrides: object) -> dict[str, object]:
    return {
        "observation_id": uuid.uuid4(),
        "client_operation_id": uuid.uuid4(),
        **overrides,
    }


def test_observation_append_accepts_text_and_bounded_ordered_media() -> None:
    observation_id = uuid.uuid4()
    operation_id = uuid.uuid4()
    media_ids = [uuid.uuid4() for _ in range(33)]
    raw_text = "  note as supplied\n"
    captured_at = datetime(2026, 10, 12, 10, 30, tzinfo=timezone(timedelta(hours=2)))

    parsed = NodeObservationAppend.model_validate(
        {
            "observation_id": observation_id,
            "client_operation_id": operation_id,
            "raw_user_text": raw_text,
            "media_asset_ids": media_ids,
            "captured_at": captured_at,
        }
    )

    assert parsed.observation_id == observation_id
    assert parsed.client_operation_id == operation_id
    assert parsed.raw_user_text == raw_text
    assert parsed.media_asset_ids == media_ids
    assert parsed.captured_at == captured_at


def test_observation_append_defaults_media_and_accepts_text_only() -> None:
    request = NodeObservationAppend.model_validate(
        _request(raw_user_text="A note without attachments")
    )
    assert request.media_asset_ids == []
    assert request.raw_user_text == "A note without attachments"


@pytest.mark.parametrize(
    "overrides",
    [
        {},
        {"raw_user_text": None},
        {"raw_user_text": ""},
        {"raw_user_text": " \t\n"},
    ],
)
def test_observation_append_rejects_empty_evidence(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        NodeObservationAppend.model_validate(_request(**overrides))


def test_observation_append_rejects_duplicate_media_ids_and_more_than_33() -> None:
    duplicate = uuid.uuid4()
    with pytest.raises(ValidationError, match="duplicate IDs"):
        NodeObservationAppend.model_validate(_request(media_asset_ids=[duplicate, duplicate]))

    with pytest.raises(ValidationError):
        NodeObservationAppend.model_validate(
            _request(media_asset_ids=[uuid.uuid4() for _ in range(34)])
        )


def test_observation_append_enforces_text_bound_and_timezone() -> None:
    with pytest.raises(ValidationError):
        NodeObservationAppend.model_validate(_request(raw_user_text="x" * 100_001))

    with pytest.raises(ValidationError, match="timezone"):
        NodeObservationAppend.model_validate(
            _request(
                raw_user_text="note",
                captured_at=datetime(2026, 10, 12, 10, 30),
            )
        )


def test_observation_append_forbids_unknown_fields() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        NodeObservationAppend.model_validate(_request(expected_version=1, raw_user_text="note"))

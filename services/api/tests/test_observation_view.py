import uuid
from datetime import UTC, datetime

from pandary.api.node_models import ObservationView


def test_observation_processing_eligibility_defaults_false_and_serializes() -> None:
    observation = ObservationView(
        id=uuid.uuid7(),
        kind="note",
        raw_user_text="A source observation.",
        barcode_value=None,
        captured_at=None,
        received_at=datetime.now(UTC),
        media=[],
    )

    assert observation.processing_eligible is False
    assert observation.model_dump(mode="json")["processing_eligible"] is False

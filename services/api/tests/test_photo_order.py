import uuid

import pytest
from pydantic import ValidationError

from pandary.api.node_models import NodePhotoOrderUpdate
from pandary.domain.photo_order import ordered_photo_ids


def test_ordered_photo_ids_filters_and_appends_available_once() -> None:
    first, second, third, missing = (uuid.uuid7() for _ in range(4))

    assert ordered_photo_ids(
        [second, missing, second, first],
        [first, third, second, third],
    ) == [second, first, third]


def test_empty_preference_uses_available_observation_order() -> None:
    first, second = uuid.uuid7(), uuid.uuid7()

    assert ordered_photo_ids([], [first, second, first]) == [first, second]


def test_photo_order_update_requires_unique_ids_and_forbids_extra_fields() -> None:
    first = uuid.uuid7()

    with pytest.raises(ValidationError):
        NodePhotoOrderUpdate(expected_version=1)
    with pytest.raises(ValidationError):
        NodePhotoOrderUpdate(expected_version=1, photo_order=[first, first])
    with pytest.raises(ValidationError):
        NodePhotoOrderUpdate(expected_version=1, photo_order=[], extra_value="forbidden")

    request = NodePhotoOrderUpdate(expected_version=1, photo_order=[])
    assert request.operation_id.version == 7

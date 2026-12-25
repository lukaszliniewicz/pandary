"""The node-create request digest stays compatible across the holds_items field."""

from __future__ import annotations

import uuid

from pandary.api.node_models import NodeCreate
from pandary.api.nodes import _node_create_digest
from pandary.domain.operations import request_digest

NODE_ID = "0199d5e8-318f-7eb8-88d7-78322f1c1852"
OPERATION_ID = "0199d5e8-318f-7eb8-88d7-78322f1c1853"


def _request(**overrides: object) -> NodeCreate:
    values: dict[str, object] = {
        "id": NODE_ID,
        "operation_id": OPERATION_ID,
        "kind_key": "item",
        "provisional_name": "Amber (cat)",
    }
    values.update(overrides)
    return NodeCreate.model_validate(values)


def test_create_digest_is_the_pre_holds_items_wire_shape() -> None:
    # The exact bytes a client sent before the field existed: a create first sent
    # before the deploy must replay after it instead of looking like a new request.
    legacy = (
        '{"id":"0199d5e8-318f-7eb8-88d7-78322f1c1852",'
        '"operation_id":"0199d5e8-318f-7eb8-88d7-78322f1c1853",'
        '"parent_id":null,"kind_key":"item","provisional_name":"Amber (cat)",'
        '"description":null,"properties":{}}'
    )
    assert _node_create_digest(_request()) == request_digest(legacy.encode())
    assert _node_create_digest(_request(holds_items=False)) == request_digest(legacy.encode())


def test_create_digest_keeps_a_true_holds_items() -> None:
    without = _node_create_digest(_request())
    with_container = _node_create_digest(_request(holds_items=True))

    assert with_container != without
    assert b"holds_items" in _request(holds_items=True).model_dump_json(exclude_none=False).encode()


def test_create_digest_still_separates_different_requests() -> None:
    assert _node_create_digest(_request()) != _node_create_digest(_request(id=str(uuid.uuid7())))

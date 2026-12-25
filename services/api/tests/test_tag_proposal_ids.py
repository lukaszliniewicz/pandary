from __future__ import annotations

import uuid

from pandary.api.node_models import TagValueView
from pandary.domain.tags import tag_proposal_id


def test_tag_proposal_id_is_stable_and_per_node_tag_pair() -> None:
    node_id, other_node_id, tag_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    assert tag_proposal_id(node_id, tag_id) == tag_proposal_id(node_id, tag_id)
    assert tag_proposal_id(node_id, tag_id) != tag_proposal_id(other_node_id, tag_id)
    assert tag_proposal_id(node_id, tag_id) != tag_id


def test_tag_proposal_id_matches_the_review_api_derivation() -> None:
    node_id, tag_id = uuid.uuid4(), uuid.uuid4()

    assert tag_proposal_id(node_id, tag_id) == uuid.uuid5(
        uuid.NAMESPACE_URL, f"pandary:node-tag:{node_id}:{tag_id}"
    )


def test_tag_view_exposes_proposal_id_as_optional_field() -> None:
    tag_id, proposal_id = uuid.uuid4(), uuid.uuid4()
    view = TagValueView(
        id=tag_id,
        name="garage",
        source_kind="ai",
        review_state="proposed",
        proposal_id=proposal_id,
    )

    assert view.model_dump(mode="json")["proposal_id"] == str(proposal_id)
    legacy = TagValueView(id=tag_id, name="garage", source_kind="ai", review_state="proposed")
    assert legacy.proposal_id is None

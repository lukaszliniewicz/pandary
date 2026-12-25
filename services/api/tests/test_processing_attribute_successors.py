import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from pandary.db.models import AttributeDefinition, NodeAttributeValue
from pandary.domain.attributes import TEXT_TOO_LONG_MESSAGE
from pandary.processing.engine import _apply_attribute


def _definition(*, stable_key: str, revision: int = 1) -> AttributeDefinition:
    return AttributeDefinition(
        id=uuid.uuid7(),
        workspace_id=uuid.uuid7(),
        stable_key=stable_key,
        revision=revision,
        display_name=stable_key.title(),
        value_type="text",
        value_schema={},
        facetable=True,
        searchable=True,
        display_priority=60,
        is_system=True,
    )


@pytest.mark.asyncio
async def test_frozen_manufacturer_proposal_lands_on_brand_successor() -> None:
    brand = _definition(stable_key="brand", revision=2)
    manufacturer_id = uuid.uuid7()
    run = SimpleNamespace(workspace_id=brand.workspace_id, observation_id=uuid.uuid7())
    node = SimpleNamespace(id=uuid.uuid7())
    stage_run = SimpleNamespace(id=uuid.uuid7())
    session = SimpleNamespace(
        scalars=AsyncMock(return_value=[]),
        flush=AsyncMock(),
        add=Mock(),
    )
    issues: list[str] = []

    applied = await _apply_attribute(
        session,
        run=run,
        node=node,
        stage_run=stage_run,
        key="manufacturer",
        value="Acme",
        confidence=None,
        unit=None,
        definitions={"brand": brand},
        # The run froze manufacturer before the merge; the stale check must not drop it.
        frozen_definitions={
            "manufacturer": {
                "id": str(manufacturer_id),
                "key": "manufacturer",
                "revision": 1,
                "value_type": "text",
                "value_schema": {},
            }
        },
        issues=issues,
    )

    assert applied == 1
    assert issues == []
    added = session.add.call_args.args[0]
    assert isinstance(added, NodeAttributeValue)
    assert added.attribute_definition_id == brand.id
    assert added.value == "Acme"


@pytest.mark.asyncio
async def test_active_manufacturer_definition_is_not_redirected() -> None:
    manufacturer = _definition(stable_key="manufacturer")
    brand = _definition(stable_key="brand", revision=2)
    run = SimpleNamespace(workspace_id=manufacturer.workspace_id, observation_id=uuid.uuid7())
    node = SimpleNamespace(id=uuid.uuid7())
    stage_run = SimpleNamespace(id=uuid.uuid7())
    session = SimpleNamespace(
        scalars=AsyncMock(return_value=[]),
        flush=AsyncMock(),
        add=Mock(),
    )
    issues: list[str] = []

    applied = await _apply_attribute(
        session,
        run=run,
        node=node,
        stage_run=stage_run,
        key="manufacturer",
        value="Acme",
        confidence=None,
        unit=None,
        definitions={"manufacturer": manufacturer, "brand": brand},
        frozen_definitions={
            "manufacturer": {
                "id": str(uuid.uuid7()),
                "key": "manufacturer",
                "revision": 99,
                "value_type": "text",
                "value_schema": {},
            }
        },
        issues=issues,
    )

    assert applied == 0
    assert issues == ["Ignored stale attribute definition: manufacturer"]
    session.add.assert_not_called()


@pytest.mark.asyncio
async def test_overlong_text_proposal_is_dropped_instead_of_failing_the_stage() -> None:
    notes = _definition(stable_key="notes")
    run = SimpleNamespace(workspace_id=notes.workspace_id, observation_id=uuid.uuid7())
    node = SimpleNamespace(id=uuid.uuid7())
    stage_run = SimpleNamespace(id=uuid.uuid7())
    session = SimpleNamespace(
        scalars=AsyncMock(return_value=[]),
        flush=AsyncMock(),
        add=Mock(),
    )
    issues: list[str] = []

    applied = await _apply_attribute(
        session,
        run=run,
        node=node,
        stage_run=stage_run,
        key="notes",
        value="x" * 4_000,
        confidence=None,
        unit=None,
        definitions={"notes": notes},
        frozen_definitions=None,
        issues=issues,
    )

    assert applied == 0
    assert issues == [f"Ignored 'notes': {TEXT_TOO_LONG_MESSAGE}"]
    session.add.assert_not_called()

import asyncio
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from pandary.api import reclassifications
from pandary.api.reclassification_models import NodeReclassificationRequest


def _choose(
    monkeypatch: pytest.MonkeyPatch, *, source_stages: int
) -> tuple[object, object, object]:
    source = SimpleNamespace(id=uuid.uuid7())
    default = SimpleNamespace(id=uuid.uuid7())
    session = AsyncMock()
    session.scalar.return_value = source

    async def stage_count(_session: object, _workspace: object, revision_id: object) -> int:
        return source_stages if revision_id == source.id else 1

    monkeypatch.setattr(reclassifications, "_stage_count", stage_count)
    monkeypatch.setattr(
        reclassifications, "load_capture_default_revision", AsyncMock(return_value=default)
    )
    chosen = asyncio.run(
        reclassifications._resolve_profile_revision(
            session,
            workspace_id=uuid.uuid7(),
            request=NodeReclassificationRequest(idempotency_key="k", observation_id=uuid.uuid7()),
            source_run=SimpleNamespace(profile_revision_id=source.id),  # type: ignore[arg-type]
        )
    )
    return chosen, source, default


def test_a_single_stage_source_profile_is_reused(monkeypatch: pytest.MonkeyPatch) -> None:
    chosen, source, _default = _choose(monkeypatch, source_stages=1)
    assert chosen is source


def test_a_multi_stage_source_profile_falls_back_to_the_capture_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chosen, _source, default = _choose(monkeypatch, source_stages=3)
    assert chosen is default

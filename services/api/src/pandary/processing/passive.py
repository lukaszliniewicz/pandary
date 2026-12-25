"""Prepare immutable passive work in the caller's processing transaction."""

from __future__ import annotations

import copy
import json
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models.passive import PassiveWorkItem
from pandary.db.models.processing import ProcessingRun, StageRun

MAX_PACKET_BYTES = 24 * 1024 * 1024


async def prepare_work_item(
    session: AsyncSession,
    *,
    run: ProcessingRun,
    stage_run: StageRun,
    packet: dict[str, Any],
) -> PassiveWorkItem:
    """Insert once per stage run, returning its original frozen packet on retry.

    The caller owns commit/rollback alongside the transition to waiting_external.
    """

    if stage_run.processing_run_id != run.id or stage_run.workspace_id != run.workspace_id:
        raise ValueError("Stage run and processing run must belong to the same workspace and run")
    if not isinstance(packet.get("response_schema"), dict):
        raise ValueError("Passive packet requires an object response_schema")

    # Copy before handing the mapping to SQLAlchemy so later caller mutations cannot
    # alter the snapshot prior to the transaction's flush.
    frozen_packet = copy.deepcopy(packet)
    try:
        packet_bytes = json.dumps(
            frozen_packet, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("Passive packet must be JSON serializable") from exc
    if len(packet_bytes) > MAX_PACKET_BYTES:
        raise ValueError("Passive packet exceeds the 24 MiB limit")
    await session.execute(
        pg_insert(PassiveWorkItem)
        .values(
            id=uuid.uuid7(),
            workspace_id=run.workspace_id,
            run_id=run.id,
            stage_run_id=stage_run.id,
            packet=frozen_packet,
            state="pending",
            claim_attempts=0,
        )
        .on_conflict_do_nothing(index_elements=[PassiveWorkItem.stage_run_id])
    )
    item = await session.scalar(
        select(PassiveWorkItem).where(PassiveWorkItem.stage_run_id == stage_run.id)
    )
    assert item is not None
    if item.run_id != run.id or item.workspace_id != run.workspace_id:
        raise ValueError("Existing passive item belongs to a different processing run")
    if item.packet != frozen_packet:
        raise ValueError("Existing passive item has a different immutable packet")
    return item

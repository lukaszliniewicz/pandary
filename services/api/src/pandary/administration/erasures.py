"""Replay the erasure ledger on a restored database.

A backup restored after a record was erased must not bring that record back.
This command deletes every record the ledger names that still exists, live or
tombstoned, using the same erasure code as the API.  It also moves a surviving
child of an erased record to the nearest ancestor that stays.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pandary.config import get_settings
from pandary.db.models import Erasure, Node, NodeTombstone, Workspace
from pandary.domain.erasure import erase_nodes
from pandary.domain.erasure_ids import any_id
from pandary.domain.erasure_plan import MAX_ERASURE_BATCH
from pandary.media.erasure import LedgerRead, finish_stale_erasures, read_ledger


def _cutoffs(ledger: LedgerRead) -> dict[uuid.UUID, datetime]:
    """The earliest time each named record may be erased at."""

    cutoff: dict[uuid.UUID, datetime] = {}
    for entry in ledger.entries:
        for node_id in entry.node_ids:
            previous = cutoff.get(node_id)
            cutoff[node_id] = entry.at if previous is None else min(previous, entry.at)
    return cutoff


async def execute_erasures(
    session: AsyncSession,
    arguments: argparse.Namespace,
) -> dict[str, object]:
    if arguments.erasure_command == "finish-pending":
        return await execute_finish_pending(session, arguments)
    assert arguments.erasure_command == "apply"
    ledger_file = Path(arguments.ledger)
    try:
        await asyncio.to_thread(ledger_file.stat)
    except FileNotFoundError:
        raise SystemExit(f"erasure ledger is missing: {ledger_file}") from None
    try:
        ledger = read_ledger(ledger_file)
    except OSError as error:
        raise SystemExit(f"erasure ledger could not be read: {error.strerror or error}") from None
    expected = getattr(arguments, "expect_entries", None)
    if expected is not None and expected != len(ledger.entries):
        raise SystemExit(f"erasure ledger has {len(ledger.entries)} entries, expected {expected}")
    cutoff = _cutoffs(ledger)
    workspace_of: dict[uuid.UUID, uuid.UUID] = {}
    for entry in ledger.entries:
        for node_id in entry.node_ids:
            workspace_of.setdefault(node_id, entry.workspace_id)
    requested = sorted({entry.workspace_id for entry in ledger.entries}, key=str)
    known = (
        set(
            (
                await session.scalars(select(Workspace.id).where(any_id(Workspace.id, requested)))
            ).all()
        )
        if requested
        else set()
    )
    # A ledger can outlive a workspace that the restored copy never had; that
    # entry is skipped instead of failing the whole replay.
    skipped_workspaces = len(
        [workspace_id for workspace_id in requested if workspace_id not in known]
    )
    eligible: dict[uuid.UUID, list[uuid.UUID]] = {}
    kept_newer = 0
    if cutoff:
        rows = await session.execute(
            select(Node.id, Node.created_at, Node.workspace_id).where(
                any_id(Node.id, cutoff),
                # A repeated replay must not write an empty erasures row for a
                # record that an earlier replay already purged.
                Node.purged_at.is_(None),
            )
        )
        for node_id, created_at, node_workspace_id in rows:
            workspace_id = workspace_of.get(node_id)
            if workspace_id is None or workspace_id != node_workspace_id:
                continue
            if workspace_id not in known:
                continue
            # A later record can reuse an id; the ledger entry only speaks
            # about records that existed when it was written.
            if created_at <= cutoff[node_id]:
                eligible.setdefault(workspace_id, []).append(node_id)
            else:
                kept_newer += 1
    repeated = 0
    batches = 0
    for workspace_id in sorted(eligible, key=str):
        ordered = sorted(eligible[workspace_id], key=str)
        context = set(ordered)
        for offset in range(0, len(ordered), MAX_ERASURE_BATCH):
            batch = ordered[offset : offset + MAX_ERASURE_BATCH]
            result = await erase_nodes(
                session,
                workspace_id=workspace_id,
                actor_account_id=None,
                node_ids=batch,
                allow_live=True,
                reparent_children=True,
                erased_context_ids=context,
            )
            repeated += result.records
            batches += 1
            await session.commit()
    grace_days = getattr(arguments, "grace_days", None)
    if grace_days is not None and grace_days > 0:
        threshold = datetime.now(UTC) + timedelta(days=grace_days)
        await session.execute(
            update(NodeTombstone)
            .where(
                NodeTombstone.state == "active",
                NodeTombstone.purge_after < threshold,
            )
            .values(purge_after=threshold)
        )
        await session.commit()
    warnings = list(ledger.warnings)
    if kept_newer:
        warnings.append(
            f"{kept_newer} record(s) named by the ledger were kept because they were "
            "created after their entry"
        )
    return {
        "ledger_entries": len(ledger.entries),
        "batches": batches,
        "repeated": repeated,
        "skipped_workspaces": skipped_workspaces,
        "kept_newer": kept_newer,
        "warnings": warnings,
    }


async def execute_finish_pending(
    session: AsyncSession,
    arguments: argparse.Namespace,
) -> dict[str, object]:
    """Finish erasures whose finish job has not run yet, before a restore."""

    assert arguments.erasure_command == "finish-pending"
    if session.bind is None:
        raise SystemExit("finish-pending has no database binding")
    factory = async_sessionmaker(session.bind, expire_on_commit=False)
    finished = await finish_stale_erasures(
        factory,
        media_root=get_settings().media_root,
        older_than=timedelta(0),
        limit=1000,
    )
    pending = await session.scalar(
        select(func.count()).select_from(Erasure).where(Erasure.state == "pending")
    )
    remaining = int(pending or 0)
    result: dict[str, object] = {"finished": finished, "pending": remaining}
    if remaining > 0:
        # A pending erasure means files or its ledger line are still owed; the
        # controller must warn, so the command exits non-zero with the counts.
        print(json.dumps(result, sort_keys=True))
        raise SystemExit(1)
    return result


__all__ = ["execute_erasures", "execute_finish_pending"]

"""The erasure ledger: durable appends, torn tails and the restore union."""

from __future__ import annotations

import asyncio
import json
import os
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest

from pandary.media import erasure as erasure_module
from pandary.media.erasure import (
    LedgerCorruptError,
    LedgerEntry,
    append_ledger_entry,
    merged_entries,
    read_ledger,
    write_ledger_atomically,
)


def _entry(*, at: datetime | None = None) -> LedgerEntry:
    return LedgerEntry(
        erasure_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        at=at or datetime.now(UTC),
        node_ids=(uuid.uuid4(), uuid.uuid4()),
    )


def _line(entry: LedgerEntry) -> bytes:
    return json.dumps(entry.as_json(), sort_keys=True).encode() + b"\n"


async def test_append_is_durable_deduplicated_and_content_free(tmp_path: Path) -> None:
    path = tmp_path / "media" / ".erasures" / "ledger.jsonl"
    entry = _entry()

    assert await append_ledger_entry(path, entry) is True
    assert await append_ledger_entry(path, entry) is False

    text = path.read_text(encoding="utf-8")
    assert text.count(str(entry.erasure_id)) == 1
    assert str(entry.node_ids[0]) in text
    assert "title" not in text
    read = read_ledger(path)
    assert read.entries == (entry,)
    assert read.damaged_tail_bytes == 0


async def test_a_torn_last_line_is_skipped_and_truncated_before_the_next_append(
    tmp_path: Path,
) -> None:
    path = tmp_path / "ledger.jsonl"
    first = _entry()
    path.write_bytes(_line(first) + b'{"v":1,"erasure_id":"torn')

    read = read_ledger(path)
    assert read.entries == (first,)
    assert read.damaged_tail_bytes > 0
    assert read.warnings == ("skipped a damaged last ledger line",)

    second = _entry()
    assert await append_ledger_entry(path, second) is True
    repaired = read_ledger(path)
    assert repaired.entries == (first, second)
    assert repaired.damaged_tail_bytes == 0


async def test_damage_before_the_last_line_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    path.write_bytes(b"not json\n" + _line(_entry()))

    with pytest.raises(LedgerCorruptError, match="line 1"):
        read_ledger(path)
    with pytest.raises(LedgerCorruptError):
        await append_ledger_entry(path, _entry())


def test_union_is_deduplicated_by_erasure_id_and_ordered(tmp_path: Path) -> None:
    early = _entry(at=datetime(2026, 1, 1, tzinfo=UTC))
    late = _entry(at=datetime(2026, 2, 1, tzinfo=UTC))
    current = tmp_path / "current.jsonl"
    backup = tmp_path / "backup.jsonl"
    current.write_bytes(_line(late) + _line(early))
    duplicate = LedgerEntry(
        erasure_id=early.erasure_id,
        workspace_id=early.workspace_id,
        at=early.at,
        node_ids=early.node_ids,
    )
    backup.write_bytes(_line(duplicate))

    merged = merged_entries(read_ledger(current), read_ledger(backup))

    assert [entry.erasure_id for entry in merged] == [early.erasure_id, late.erasure_id]


def test_a_missing_ledger_is_empty_but_an_unreadable_one_is_an_error(tmp_path: Path) -> None:
    assert read_ledger(tmp_path / "missing.jsonl").entries == ()
    if os.geteuid() == 0:
        pytest.skip("root can read a mode-000 directory")
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    unreadable = blocked / "ledger.jsonl"
    unreadable.write_bytes(_line(_entry()))
    blocked.chmod(0o000)
    try:
        # path.exists() would answer False here and hide the permission error.
        with pytest.raises(PermissionError):
            read_ledger(unreadable)
    finally:
        blocked.chmod(0o700)


def test_atomic_write_replaces_the_whole_file(tmp_path: Path) -> None:
    path = tmp_path / "ledger.jsonl"
    path.write_bytes(b"old\n")
    entries = (_entry(), _entry())

    write_ledger_atomically(path, entries)

    assert read_ledger(path).entries == entries
    assert not list(tmp_path.glob(".*.tmp"))


def test_two_appenders_serialize_on_the_ledger_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second worker must wait before it reads, truncates or appends."""

    path = tmp_path / "ledger.jsonl"
    first = _entry()
    second = _entry()
    real_read = erasure_module.read_ledger
    entered = threading.Event()
    release = threading.Event()
    calls = 0
    calls_lock = threading.Lock()

    def slow_read(target: Path):
        nonlocal calls
        with calls_lock:
            calls += 1
            position = calls
        if position == 1:
            entered.set()
            release.wait(5)
        return real_read(target)

    monkeypatch.setattr(erasure_module, "read_ledger", slow_read)

    async def run() -> None:
        first_task = asyncio.create_task(append_ledger_entry(path, first))
        assert await asyncio.to_thread(entered.wait, 5)
        second_task = asyncio.create_task(append_ledger_entry(path, second))
        await asyncio.sleep(0.2)
        assert calls == 1, "the second appender did not wait for the lock"
        release.set()
        await asyncio.gather(first_task, second_task)

    asyncio.run(run())

    entries = read_ledger(path).entries
    assert {entry.erasure_id for entry in entries} == {first.erasure_id, second.erasure_id}

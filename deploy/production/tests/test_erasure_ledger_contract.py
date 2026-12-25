"""The restore-side erasure ledger: union, torn tail and hard damage."""

from __future__ import annotations

import json
import os
import subprocess
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
PRODUCTION = ROOT / "deploy" / "production"


@pytest.fixture
def ledger_environment(tmp_path: Path) -> dict[str, str]:
    """The tests run as an ordinary user; record the ownership request instead."""

    shims = tmp_path / "shims"
    shims.mkdir()
    chown = shims / "chown"
    chown.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    chown.chmod(0o755)
    return os.environ | {"PATH": f"{shims}:{os.environ['PATH']}"}


def _entry(at: datetime, *, erasure_id: uuid.UUID | None = None) -> dict[str, object]:
    return {
        "v": 1,
        "erasure_id": str(erasure_id or uuid.uuid4()),
        "workspace_id": str(uuid.uuid4()),
        "at": at.isoformat(),
        "node_ids": [str(uuid.uuid4())],
    }


def _line(entry: dict[str, object]) -> bytes:
    return json.dumps(entry, sort_keys=True, separators=(",", ":")).encode() + b"\n"


def _ledger_tool(
    action: str, *arguments: Path, environment: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    script = r"""
source "$1"
shift
ledger_tool "$@"
"""
    command = [
        "bash",
        "-c",
        script,
        "bash",
        str(PRODUCTION / "pandaryctl"),
        action,
        *map(str, arguments),
    ]
    return subprocess.run(
        command,
        capture_output=True,
        text=True,
        env=environment or os.environ,
    )


def _read(path: Path) -> list[dict[str, object]]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def test_capture_skips_a_torn_last_line_with_a_warning(tmp_path: Path) -> None:
    source = tmp_path / "ledger.jsonl"
    first = _entry(datetime(2026, 1, 1, tzinfo=UTC))
    source.write_bytes(_line(first) + b'{"v":1,"erasure_id":"torn')
    captured = tmp_path / "captured.jsonl"

    completed = _ledger_tool("capture", source, captured)

    assert completed.returncode == 0, completed.stderr
    assert "damaged last line" in completed.stderr
    assert _read(captured) == [first]


def test_damage_before_the_last_line_stops_the_restore(tmp_path: Path) -> None:
    source = tmp_path / "ledger.jsonl"
    source.write_bytes(b"not json\n" + _line(_entry(datetime(2026, 1, 1, tzinfo=UTC))))
    captured = tmp_path / "captured.jsonl"

    completed = _ledger_tool("capture", source, captured)

    assert completed.returncode != 0
    assert "line 1 is damaged" in completed.stderr
    assert "repair or remove" in completed.stderr


def test_merge_unions_both_ledgers_by_erasure_id_and_orders_them(tmp_path: Path) -> None:
    early = _entry(datetime(2026, 1, 1, tzinfo=UTC))
    late = _entry(datetime(2026, 2, 1, tzinfo=UTC))
    only_in_backup = _entry(datetime(2026, 3, 1, tzinfo=UTC))
    current = tmp_path / "current.jsonl"
    backup = tmp_path / "backup.jsonl"
    merged = tmp_path / "merged.jsonl"
    current.write_bytes(_line(late) + _line(early))
    backup.write_bytes(_line(early) + _line(only_in_backup))

    completed = _ledger_tool("merge", current, backup, merged)

    assert completed.returncode == 0, completed.stderr
    values = _read(merged)
    assert [value["erasure_id"] for value in values] == [
        early["erasure_id"],
        late["erasure_id"],
        only_in_backup["erasure_id"],
    ]


def test_install_writes_the_whole_file(tmp_path: Path, ledger_environment: dict[str, str]) -> None:
    source = tmp_path / "union.jsonl"
    first = _entry(datetime(2026, 1, 1, tzinfo=UTC))
    second = _entry(datetime(2026, 1, 2, tzinfo=UTC))
    source.write_bytes(_line(first) + _line(second))
    destination = tmp_path / "media" / ".erasures" / "ledger.jsonl"
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"old\n")

    completed = _ledger_tool("install", source, destination, environment=ledger_environment)

    assert completed.returncode == 0, completed.stderr
    assert _read(destination) == [first, second]
    assert not list(destination.parent.glob(".*.tmp"))


@pytest.mark.parametrize("action", ["capture", "merge", "install"])
def test_missing_inputs_are_treated_as_empty_ledgers(
    tmp_path: Path, action: str, ledger_environment: dict[str, str]
) -> None:
    missing = tmp_path / "missing.jsonl"
    other = tmp_path / "other.jsonl"
    other.write_bytes(_line(_entry(datetime.now(UTC) - timedelta(days=1))))
    destination = tmp_path / "destination.jsonl"

    if action == "capture":
        completed = _ledger_tool(action, missing, destination)
    elif action == "merge":
        completed = _ledger_tool(action, missing, other, destination)
    else:
        completed = _ledger_tool(action, missing, destination, environment=ledger_environment)

    assert completed.returncode == 0, completed.stderr
    assert _read(destination) == ([] if action in {"capture", "install"} else _read(other))

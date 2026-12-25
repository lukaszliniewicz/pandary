import asyncio
import os
from pathlib import Path

import pytest

from pandary.media import storage


@pytest.fixture
def durability_log(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    log: list[tuple[str, str]] = []
    real_fsync = os.fsync
    real_link = os.link

    def fsync(descriptor: int) -> None:
        log.append(("fsync", os.readlink(f"/proc/self/fd/{descriptor}")))
        real_fsync(descriptor)

    def link(source: Path, target: Path) -> None:
        real_link(source, target)
        log.append(("link", str(target)))

    monkeypatch.setattr(storage.os, "fsync", fsync)
    monkeypatch.setattr(storage.os, "link", link)
    return log


def test_promotion_flushes_bytes_before_linking_and_the_entries_after(
    tmp_path: Path, durability_log: list[tuple[str, str]]
) -> None:
    temporary = tmp_path / "staging" / "upload"
    temporary.parent.mkdir()
    temporary.write_bytes(b"photo")
    final = tmp_path / "workspaces" / "w" / "originals" / "ab" / "abc"

    created = asyncio.run(
        storage.promote_temporary_file(temporary_path=temporary, final_path=final)
    )

    assert created is True
    assert final.read_bytes() == b"photo"
    assert durability_log[0] == ("fsync", str(temporary))
    link_at = durability_log.index(("link", str(final)))
    synced = [path for kind, path in durability_log if kind == "fsync"]
    # Every new directory's parent, so each new entry is durable.
    for directory in [tmp_path, *final.parents][: len(final.relative_to(tmp_path).parts)]:
        assert str(directory) in synced
    assert durability_log[link_at + 1 :] == [("fsync", str(final.parent))]


def test_losing_a_race_still_flushes_the_winner_directory_entry(
    tmp_path: Path, durability_log: list[tuple[str, str]]
) -> None:
    temporary = tmp_path / "upload"
    temporary.write_bytes(b"photo")
    final = tmp_path / "originals" / "abc"
    final.parent.mkdir()
    final.write_bytes(b"photo")

    created = asyncio.run(
        storage.promote_temporary_file(temporary_path=temporary, final_path=final)
    )

    assert created is False
    assert durability_log[-1] == ("fsync", str(final.parent))

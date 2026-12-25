"""A restore that is cut off has to leave something the restore can be repeated on.

Every command needs the installation ID in the media folder.  Replacing the
folder takes long with many photos, so these tests stop the replacement half
way and look at what is left.
"""

from __future__ import annotations

import io
import os
import shutil
import stat
import subprocess
import tarfile
from pathlib import Path

import pytest

CONTROLLER = Path(__file__).resolve().parents[1] / "pandaryctl"
IDENTITY = "8d2d9d0e-3f0a-4f43-9f43-6c1f3e0f7a11"
FOLDERS = ("media", "valkey", "caddy-data", "caddy-config")

RESTORE = """
source "$1"
DATA_DIR="$2"
restore_data_archives_into_live_root "$3" "$(tar -xOf "$3/media.tar.gz" media/.pandary-instance-id)"
"""

# The only call of tar is the one that unpacks the media.
CUT_OFF_RESTORE = f"""
source "$1"
DATA_DIR="$2"
restore_data_archives_into_live_root "$3" {IDENTITY}
"""

READ_IDENTITY = """
source "$1"
DATA_DIR="$2"
read_installation_identity
printf '%s' "$INSTALLATION_ID"
"""


def _run(
    script: str, *arguments: Path, path: Path | None = None
) -> subprocess.CompletedProcess[str]:
    environment = dict(os.environ)
    if path is not None:
        environment["PATH"] = f"{path}:{environment['PATH']}"
    return subprocess.run(
        ["bash", "-c", script, "bash", str(CONTROLLER), *map(str, arguments)],
        capture_output=True,
        text=True,
        check=False,
        env=environment,
    )


def _archive(path: Path, files: dict[str, bytes]) -> None:
    with tarfile.open(path, "w:gz") as archive:
        for name, content in files.items():
            member = tarfile.TarInfo(name)
            member.size = len(content)
            member.mode = 0o644
            archive.addfile(member, io.BytesIO(content))


def _live_and_backup(tmp_path: Path) -> tuple[Path, Path]:
    data, backup = tmp_path / "data", tmp_path / "backup"
    backup.mkdir()
    for name in FOLDERS:
        (data / name).mkdir(parents=True)
        (data / name).chmod(0o777)
        (data / name / "before").write_text("before", encoding="utf-8")
    (data / "media" / ".pandary-instance-id").write_text(IDENTITY + "\n", encoding="ascii")
    _archive(
        backup / "media.tar.gz",
        {
            "media/.pandary-instance-id": (IDENTITY + "\n").encode(),
            "media/workspaces/one/photo": b"photo",
            # Only the ID of the installation itself is left out.
            "media/workspaces/media/.pandary-instance-id": b"another",
        },
    )
    _archive(backup / "valkey.tar.gz", {"valkey/dump.rdb": b"queue"})
    _archive(
        backup / "caddy-state.tar.gz",
        {"caddy-data/state": b"certificates", "caddy-config/state": b"settings"},
    )
    return data, backup


def test_a_restore_cut_off_while_unpacking_can_be_repeated(tmp_path: Path) -> None:
    data, backup = _live_and_backup(tmp_path)
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "tar").write_text("#!/bin/sh\nkill -9 $PPID\n", encoding="utf-8")
    (tools / "tar").chmod(0o755)

    cut_off = _run(CUT_OFF_RESTORE, data, backup, path=tools)
    assert cut_off.returncode != 0
    assert _run(READ_IDENTITY, data).stdout == IDENTITY
    for name in FOLDERS:
        assert stat.S_IMODE((data / name).stat().st_mode) == 0o777
        assert not (data / name / "before").exists()

    # What a cut in the middle of the deletion would leave as well.
    (data / ".media.old" / "workspaces").mkdir(parents=True)
    (data / ".media.old" / "workspaces" / "photo").write_text("old", encoding="utf-8")
    (data / ".valkey.new").mkdir()

    repeated = _run(RESTORE, data, backup)
    assert repeated.returncode == 0, repeated.stderr
    assert _run(READ_IDENTITY, data).stdout == IDENTITY
    restored = {
        str(path.relative_to(data)): path.read_bytes() for path in data.rglob("*") if path.is_file()
    }
    assert restored == {
        "media/.pandary-instance-id": (IDENTITY + "\n").encode(),
        "media/workspaces/one/photo": b"photo",
        "media/workspaces/media/.pandary-instance-id": b"another",
        "valkey/dump.rdb": b"queue",
        "caddy-data/state": b"certificates",
        "caddy-config/state": b"settings",
    }
    assert sorted(path.name for path in data.iterdir()) == sorted(FOLDERS)


@pytest.mark.parametrize("live", [None, "", "31ab6f0b-8a52-4d3a-9f55-2f3b3f6f7c22"])
def test_the_id_of_the_backup_replaces_a_missing_broken_or_other_one(
    tmp_path: Path, live: str | None
) -> None:
    data, backup = _live_and_backup(tmp_path)
    identity = data / "media" / ".pandary-instance-id"
    identity.unlink()
    if live is not None:
        identity.write_text(live, encoding="ascii")

    restored = _run(RESTORE, data, backup)

    assert restored.returncode == 0, restored.stderr
    assert _run(READ_IDENTITY, data).stdout == IDENTITY


def test_a_restore_creates_folders_that_are_missing(tmp_path: Path) -> None:
    data, backup = _live_and_backup(tmp_path)
    shutil.rmtree(data / "caddy-config")

    restored = _run(RESTORE, data, backup)

    assert restored.returncode == 0, restored.stderr
    assert (data / "caddy-config" / "state").read_bytes() == b"settings"

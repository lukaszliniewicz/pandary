"""The controller side of the erasure ledger: replay modes, old images, damage.

The restore and upgrade paths run the real controller with a stubbed Docker, so
these tests see exactly which container commands it would run and in what
order.  A failed upgrade always ends in a rollback, which must still get the
server back when the paired image predates the erasures command.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
PRODUCTION = ROOT / "deploy" / "production"
DEVELOPMENT = ROOT / "deploy" / "development"


def _distribution_helpers():
    path = Path(__file__).with_name("test_distribution_contract.py")
    spec = importlib.util.spec_from_file_location("distribution_contract", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


tdc = _distribution_helpers()

BACKUP_NAMES = (
    "pandary.dump",
    "postgres-globals.sql",
    "media.tar.gz",
    "valkey.tar.gz",
    "caddy-state.tar.gz",
    "config-and-keys.tar.gz",
    "README-SENSITIVE.txt",
    "metadata.env",
    "globals-restore-test.log",
)
ERASURE_ONE = "00000000-0000-4000-8000-0000000000a1"
ERASURE_TWO = "00000000-0000-4000-8000-0000000000a2"


def _ledger_line(erasure_id: str, at: str = "2026-01-01T00:00:00+00:00") -> bytes:
    return (
        json.dumps(
            {
                "v": 1,
                "erasure_id": erasure_id,
                "workspace_id": "00000000-0000-4000-8000-000000000001",
                "at": at,
                "node_ids": ["00000000-0000-4000-8000-000000000002"],
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        + b"\n"
    )


def _write_media_ledger(fixture: dict[str, object], *lines: bytes) -> Path:
    data_dir = Path(str(fixture["data_dir"]))
    ledger = data_dir / "media" / ".erasures" / "ledger.jsonl"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_bytes(b"".join(lines))
    return ledger


def _media_members(backup: Path) -> list[tuple[str, bytes]]:
    members: list[tuple[str, bytes]] = []
    with tarfile.open(backup / "media.tar.gz", "r:gz") as archive:
        for member in archive.getmembers():
            if not member.isreg():
                continue
            handle = archive.extractfile(member)
            assert handle is not None
            members.append((member.name, handle.read()))
    return members


def _rewrite_media_archive(backup: Path, members: list[tuple[str, bytes]]) -> None:
    with tarfile.open(backup / "media.tar.gz", "w:gz") as archive:
        for name, content in members:
            info = tarfile.TarInfo(name)
            info.size = len(content)
            info.mode = 0o600
            archive.addfile(info, io.BytesIO(content))
    (backup / "SHA256SUMS").write_text(
        "".join(
            f"{hashlib.sha256((backup / name).read_bytes()).hexdigest()}  {name}\n"
            for name in BACKUP_NAMES
        ),
        encoding="ascii",
    )


def _docker_script(
    *,
    old_image: bool = False,
    help_code: int | None = None,
    fail_migrate: bool = False,
    fail_apply: bool = False,
    fail_finish_pending: bool = False,
    damage_ledger: bool = False,
    link_ledger: bool = False,
    unreadable_ledger: bool = False,
    apply_output: str = "",
) -> str:
    script = tdc._lifecycle_docker_script()
    extra = (
        '\n  *" ps --status running -q api "*) printf "api-unit\\n"; exit 0 ;;'
        '\n  *" exec -T --user 10001:10001 api "*) cat "$PANDARY_TEST_AUTH_STATUS"; exit 0 ;;'
    )
    if fail_migrate:
        damage = ""
        if damage_ledger:
            damage = (
                ' { printf "not json\\n"; cat "$PANDARY_TEST_LEDGER"; } '
                '>"$PANDARY_TEST_LEDGER.next" &&'
                ' mv -f "$PANDARY_TEST_LEDGER.next" "$PANDARY_TEST_LEDGER";'
            )
        if link_ledger:
            damage += (
                ' mv -f "$PANDARY_TEST_LEDGER" "$PANDARY_TEST_LEDGER.real" &&'
                ' ln -s "$PANDARY_TEST_LEDGER.real" "$PANDARY_TEST_LEDGER";'
            )
        if unreadable_ledger:
            damage += ' chmod 000 "$PANDARY_TEST_LEDGER";'
        extra += f'\n  *" -T migrate "*) {damage} printf "migration failed\\n" >&2; exit 1 ;;'
    if old_image:
        extra += (
            '\n  *" pandary-admin erasures "*)'
            " printf \"pandary-admin: error: argument command: invalid choice: 'erasures'\\n\""
            " >&2; exit 2 ;;"
        )
    elif help_code is not None:
        extra += f'\n  *" pandary-admin erasures --help "*) exit {help_code} ;;'
    if fail_apply:
        extra += '\n  *" pandary-admin erasures apply "*) exit 1 ;;'
    elif apply_output:
        extra += f"\n  *\" pandary-admin erasures apply \"*) printf '%s\\n' '{apply_output}' ;;"
    if fail_finish_pending:
        extra += '\n  *" pandary-admin erasures finish-pending "*) exit 1 ;;'
    return script.replace('case " $* " in', 'case " $* " in' + extra, 1)


def _run(
    tmp_path: Path,
    fixture: dict[str, object],
    shims: Path,
    docker_log: Path,
    *arguments: str,
    **extra: str,
) -> subprocess.CompletedProcess[str]:
    environment = tdc._controller_environment(
        tmp_path,
        fixture,
        shims,
        PANDARY_TEST_DOCKER_LOG=str(docker_log),
        **extra,
    )
    return subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), *arguments],
        capture_output=True,
        text=True,
        env=environment,
    )


def _calls(docker_log: Path) -> list[str]:
    if not docker_log.exists():
        return []
    return docker_log.read_text(encoding="utf-8").splitlines()


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
@pytest.mark.parametrize("with_ledger", [False, True])
def test_failed_upgrade_rolls_back_when_the_paired_image_is_old(
    tmp_path: Path, with_ledger: bool
) -> None:
    fixture = tdc._write_installed_controller_fixture(tmp_path)
    if with_ledger:
        _write_media_ledger(fixture, _ledger_line(ERASURE_ONE))
    manifest, digest = tdc._write_release_manifest(tmp_path, "v0.3.0")
    docker_log = tmp_path / "docker.log"
    shims = tdc._write_controller_shims(tmp_path, _docker_script(old_image=True, fail_migrate=True))

    completed = _run(
        tmp_path,
        fixture,
        shims,
        docker_log,
        "upgrade",
        "--manifest",
        str(manifest),
        "--manifest-sha256",
        digest,
    )

    assert completed.returncode != 0
    assert "the failed upgrade's paired backup was restored" in completed.stdout
    if with_ledger:
        assert "does not know the erasure ledger" in completed.stdout
        assert (Path(str(fixture["data_dir"])) / "media" / ".erasures" / "ledger.jsonl").exists()
    else:
        assert "does not know the erasure ledger" not in completed.stdout
    assert any("up -d --no-build --wait api" in call for call in _calls(docker_log))


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_manual_restore_of_an_older_backup_warns_but_completes(tmp_path: Path) -> None:
    fixture = tdc._write_installed_controller_fixture(tmp_path)
    backup = tdc._write_backup_fixture(fixture, tmp_path / "backup")
    members = _media_members(backup)
    _rewrite_media_archive(
        backup, [("media/.erasures/ledger.jsonl", _ledger_line(ERASURE_ONE)), *members]
    )
    docker_log = tmp_path / "docker.log"
    shims = tdc._write_controller_shims(tmp_path, _docker_script(old_image=True))

    completed = _run(
        tmp_path,
        fixture,
        shims,
        docker_log,
        "restore",
        "--from",
        str(backup),
        "--confirm-instance-id",
        str(fixture["identity"]),
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "does not know the erasure ledger" in completed.stdout
    assert "does not know the erasures command" in completed.stdout
    assert "does not know the erasure ledger" in completed.stdout
    ledger = Path(str(fixture["data_dir"])) / "media" / ".erasures" / "ledger.jsonl"
    assert [json.loads(line)["erasure_id"] for line in ledger.read_text().splitlines()] == [
        ERASURE_ONE
    ]


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_manual_restore_stops_on_a_damaged_middle_line_before_any_service_stop(
    tmp_path: Path,
) -> None:
    fixture = tdc._write_installed_controller_fixture(tmp_path)
    _write_media_ledger(fixture, b"not json\n", _ledger_line(ERASURE_ONE))
    backup = tdc._write_backup_fixture(fixture, tmp_path / "backup")
    docker_log = tmp_path / "docker.log"
    shims = tdc._write_controller_shims(tmp_path, _docker_script())

    completed = _run(
        tmp_path,
        fixture,
        shims,
        docker_log,
        "restore",
        "--from",
        str(backup),
        "--confirm-instance-id",
        str(fixture["identity"]),
    )

    assert completed.returncode != 0
    assert "line 1 is damaged" in completed.stderr
    assert not any(" stop " in f" {call} " for call in _calls(docker_log))
    assert list(Path(str(fixture["backup_root"])).iterdir()) == []


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_upgrade_stops_on_a_damaged_ledger_before_the_backup(tmp_path: Path) -> None:
    fixture = tdc._write_installed_controller_fixture(tmp_path)
    _write_media_ledger(fixture, b"not json\n", _ledger_line(ERASURE_ONE))
    manifest, digest = tdc._write_release_manifest(tmp_path, "v0.3.0")
    docker_log = tmp_path / "docker.log"
    shims = tdc._write_controller_shims(tmp_path, _docker_script())

    completed = _run(
        tmp_path,
        fixture,
        shims,
        docker_log,
        "upgrade",
        "--manifest",
        str(manifest),
        "--manifest-sha256",
        digest,
    )

    assert completed.returncode != 0
    assert "line 1 is damaged" in completed.stderr
    assert list(Path(str(fixture["backup_root"])).iterdir()) == []
    assert not any("-T migrate" in call for call in _calls(docker_log))


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_failed_upgrade_rolls_back_over_a_ledger_damaged_meanwhile(tmp_path: Path) -> None:
    fixture = tdc._write_installed_controller_fixture(tmp_path)
    ledger = _write_media_ledger(fixture, _ledger_line(ERASURE_ONE))
    manifest, digest = tdc._write_release_manifest(tmp_path, "v0.3.0")
    docker_log = tmp_path / "docker.log"
    shims = tdc._write_controller_shims(
        tmp_path, _docker_script(fail_migrate=True, damage_ledger=True)
    )

    completed = _run(
        tmp_path,
        fixture,
        shims,
        docker_log,
        "upgrade",
        "--manifest",
        str(manifest),
        "--manifest-sha256",
        digest,
        PANDARY_TEST_LEDGER=str(ledger),
    )

    assert completed.returncode != 0
    assert "the failed upgrade's paired backup was restored" in completed.stdout
    assert "damaged line" in completed.stdout
    ledger_directory = Path(str(fixture["data_dir"])) / "media" / ".erasures"
    assert list(ledger_directory.glob("ledger.jsonl.damaged-*"))
    entries = [
        json.loads(line)
        for line in (ledger_directory / "ledger.jsonl").read_text().splitlines()
        if line.strip()
    ]
    assert [entry["erasure_id"] for entry in entries] == [ERASURE_ONE]


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_failed_upgrade_still_rolls_back_when_the_replay_fails(tmp_path: Path) -> None:
    fixture = tdc._write_installed_controller_fixture(tmp_path)
    _write_media_ledger(fixture, _ledger_line(ERASURE_ONE))
    manifest, digest = tdc._write_release_manifest(tmp_path, "v0.3.0")
    docker_log = tmp_path / "docker.log"
    shims = tdc._write_controller_shims(
        tmp_path, _docker_script(fail_migrate=True, fail_apply=True)
    )

    completed = _run(
        tmp_path,
        fixture,
        shims,
        docker_log,
        "upgrade",
        "--manifest",
        str(manifest),
        "--manifest-sha256",
        digest,
    )

    assert completed.returncode != 0
    assert "the failed upgrade's paired backup was restored" in completed.stdout
    assert "could not be replayed" in completed.stdout
    assert (Path(str(fixture["data_dir"])) / "media" / ".erasures" / "ledger.jsonl").exists()


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_failed_restore_restores_the_safety_backup_when_the_replay_fails(
    tmp_path: Path,
) -> None:
    fixture = tdc._write_installed_controller_fixture(tmp_path)
    backup = tdc._write_backup_fixture(fixture, tmp_path / "backup")
    docker_log = tmp_path / "docker.log"
    shims = tdc._write_controller_shims(tmp_path, _docker_script(fail_apply=True))

    completed = _run(
        tmp_path,
        fixture,
        shims,
        docker_log,
        "restore",
        "--from",
        str(backup),
        "--confirm-instance-id",
        str(fixture["identity"]),
    )

    assert completed.returncode != 0
    assert "requested restore failed; restoring the just-created safety backup" in completed.stdout
    assert "the pre-restore safety backup was restored" in completed.stdout


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_a_large_media_archive_keeps_the_backup_ledger(tmp_path: Path) -> None:
    fixture = tdc._write_installed_controller_fixture(tmp_path)
    backup = tdc._write_backup_fixture(fixture, tmp_path / "backup")
    existing = _media_members(backup)
    workspace = uuid.uuid4()
    large: list[tuple[str, bytes]] = [("media/.erasures/ledger.jsonl", _ledger_line(ERASURE_ONE))]
    for index in range(1500):
        digest = f"{index:064x}"
        large.append((f"media/workspaces/{workspace}/originals/{digest[:2]}/{digest}", b"x"))
    _rewrite_media_archive(backup, large + existing)
    docker_log = tmp_path / "docker.log"
    shims = tdc._write_controller_shims(tmp_path, _docker_script())

    completed = _run(
        tmp_path,
        fixture,
        shims,
        docker_log,
        "restore",
        "--from",
        str(backup),
        "--confirm-instance-id",
        str(fixture["identity"]),
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    ledger = Path(str(fixture["data_dir"])) / "media" / ".erasures" / "ledger.jsonl"
    assert [json.loads(line)["erasure_id"] for line in ledger.read_text().splitlines()] == [
        ERASURE_ONE
    ]


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_a_media_archive_read_error_stops_a_manual_restore(tmp_path: Path) -> None:
    fixture = tdc._write_installed_controller_fixture(tmp_path)
    backup = tdc._write_backup_fixture(fixture, tmp_path / "backup")
    docker_log = tmp_path / "docker.log"
    real_tar = shutil.which("tar") or "/usr/bin/tar"
    shims = tdc._write_controller_shims(
        tmp_path,
        _docker_script(),
        extra={
            "tar": f"""#!/bin/sh
case "$*" in
  *-tzf*media.tar.gz*) printf 'unreadable archive\\n' >&2; exit 1 ;;
esac
exec {real_tar} "$@"
"""
        },
    )

    completed = _run(
        tmp_path,
        fixture,
        shims,
        docker_log,
        "restore",
        "--from",
        str(backup),
        "--confirm-instance-id",
        str(fixture["identity"]),
    )

    assert completed.returncode != 0
    assert "could not read the media archive of backup" in completed.stdout + completed.stderr


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_upgrade_replays_the_ledger_without_grace(tmp_path: Path) -> None:
    fixture = tdc._write_installed_controller_fixture(tmp_path)
    _write_media_ledger(fixture, _ledger_line(ERASURE_ONE), _ledger_line(ERASURE_TWO))
    manifest, digest = tdc._write_release_manifest(tmp_path, "v0.3.0")
    docker_log = tmp_path / "docker.log"
    auth_status = tmp_path / "auth-status.json"
    auth_status.write_text(
        json.dumps(
            {
                "bootstrapped": False,
                "bootstrap_token_required": True,
                "bootstrap_available": True,
                "bootstrap_state": "available",
                "expires_at": fixture["expires_at"],
                "installation_id": fixture["identity"],
                "canonical_origin": fixture["origin"],
            },
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )
    shims = tdc._write_controller_shims(tmp_path, _docker_script(apply_output='{"kept_newer": 2}'))

    completed = _run(
        tmp_path,
        fixture,
        shims,
        docker_log,
        "upgrade",
        "--manifest",
        str(manifest),
        "--manifest-sha256",
        digest,
        PANDARY_TEST_AUTH_STATUS=str(auth_status),
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    apply = [call for call in _calls(docker_log) if "pandary-admin erasures apply" in call]
    assert len(apply) == 1
    assert "--expect-entries 2" in apply[0]
    assert "--grace-days" not in apply[0]
    assert "2 record(s) named by the erasure ledger were kept" in completed.stdout


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_restore_finishes_pending_erasures_and_replays_with_grace(tmp_path: Path) -> None:
    fixture = tdc._write_installed_controller_fixture(tmp_path)
    backup = tdc._write_backup_fixture(fixture, tmp_path / "backup")
    docker_log = tmp_path / "docker.log"
    shims = tdc._write_controller_shims(tmp_path, _docker_script())

    completed = _run(
        tmp_path,
        fixture,
        shims,
        docker_log,
        "restore",
        "--from",
        str(backup),
        "--confirm-instance-id",
        str(fixture["identity"]),
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    calls = _calls(docker_log)
    assert any("pandary-admin erasures finish-pending" in call for call in calls)
    apply = [call for call in calls if "pandary-admin erasures apply" in call]
    assert len(apply) == 1
    assert "--expect-entries 0" in apply[0]
    assert "--grace-days 7" in apply[0]


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_ledger_install_uses_the_container_identity(tmp_path: Path) -> None:
    shims = tmp_path / "bin"
    shims.mkdir()
    chown_log = tmp_path / "chown.log"
    chown = shims / "chown"
    chown.write_text(
        '#!/bin/sh\nprintf \'%s\\n\' "$*" >>"$PANDARY_TEST_CHOWN_LOG"\nexit 0\n',
        encoding="utf-8",
    )
    chown.chmod(0o755)
    source = tmp_path / "union.jsonl"
    source.write_bytes(_ledger_line(ERASURE_ONE))
    destination = tmp_path / "media" / ".erasures" / "ledger.jsonl"
    destination.parent.mkdir(parents=True)
    lock = destination.with_name("ledger.jsonl.lock")
    lock.write_text("", encoding="utf-8")
    environment = os.environ | {
        "PATH": f"{shims}:{os.environ['PATH']}",
        "PANDARY_TEST_CHOWN_LOG": str(chown_log),
    }

    completed = subprocess.run(
        [
            "bash",
            "-c",
            'source "$1"; shift; ledger_tool install "$@"',
            "bash",
            str(PRODUCTION / "pandaryctl"),
            str(source),
            str(destination),
        ],
        capture_output=True,
        text=True,
        env=environment,
    )

    assert completed.returncode == 0, completed.stderr
    assert destination.stat().st_mode & 0o777 == 0o640
    assert destination.parent.stat().st_mode & 0o777 == 0o750
    assert lock.stat().st_mode & 0o777 == 0o640
    lines = chown_log.read_text(encoding="utf-8").splitlines()
    assert f"10001:10001 {destination.parent}" in lines
    assert f"10001:10001 {lock}" in lines
    file_lines = [
        line
        for line in lines
        if line.startswith("10001:10001 ")
        and line.split(" ", 1)[1] != str(destination.parent)
        and line.split(" ", 1)[1] != str(lock)
    ]
    assert len(file_lines) == 1
    temporary = Path(file_lines[0].split(" ", 1)[1])
    # The owner is set on the temporary file, before it replaces the ledger.
    assert temporary.name.startswith(".ledger.")
    assert temporary != destination


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_restore_merges_a_pending_ledger_left_by_an_interrupted_restore(
    tmp_path: Path,
) -> None:
    fixture = tdc._write_installed_controller_fixture(tmp_path)
    pending = Path(str(fixture["data_dir"])) / "erasure-ledger.pending.jsonl"
    pending.write_bytes(_ledger_line(ERASURE_ONE))
    backup = tdc._write_backup_fixture(fixture, tmp_path / "backup")
    docker_log = tmp_path / "docker.log"
    shims = tdc._write_controller_shims(tmp_path, _docker_script())

    completed = _run(
        tmp_path,
        fixture,
        shims,
        docker_log,
        "restore",
        "--from",
        str(backup),
        "--confirm-instance-id",
        str(fixture["identity"]),
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    ledger = Path(str(fixture["data_dir"])) / "media" / ".erasures" / "ledger.jsonl"
    assert [json.loads(line)["erasure_id"] for line in ledger.read_text().splitlines()] == [
        ERASURE_ONE
    ]
    assert not pending.exists()
    apply = [call for call in _calls(docker_log) if "pandary-admin erasures apply" in call]
    assert len(apply) == 1
    assert "--expect-entries 1" in apply[0]


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_restore_stops_on_a_damaged_pending_ledger(tmp_path: Path) -> None:
    fixture = tdc._write_installed_controller_fixture(tmp_path)
    pending = Path(str(fixture["data_dir"])) / "erasure-ledger.pending.jsonl"
    pending.write_bytes(b"not json\n" + _ledger_line(ERASURE_ONE))
    backup = tdc._write_backup_fixture(fixture, tmp_path / "backup")
    docker_log = tmp_path / "docker.log"
    shims = tdc._write_controller_shims(tmp_path, _docker_script())

    completed = _run(
        tmp_path,
        fixture,
        shims,
        docker_log,
        "restore",
        "--from",
        str(backup),
        "--confirm-instance-id",
        str(fixture["identity"]),
    )

    assert completed.returncode != 0
    assert "line 1 is damaged" in completed.stderr
    assert list(Path(str(fixture["backup_root"])).iterdir()) == []


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_repair_ledger_keeps_the_readable_lines_of_the_current_ledger(tmp_path: Path) -> None:
    fixture = tdc._write_installed_controller_fixture(tmp_path)
    _write_media_ledger(fixture, b"not json\n", _ledger_line(ERASURE_ONE))
    backup = tdc._write_backup_fixture(fixture, tmp_path / "backup")
    docker_log = tmp_path / "docker.log"
    shims = tdc._write_controller_shims(tmp_path, _docker_script())

    completed = _run(
        tmp_path,
        fixture,
        shims,
        docker_log,
        "restore",
        "--from",
        str(backup),
        "--confirm-instance-id",
        str(fixture["identity"]),
        "--repair-ledger",
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    ledger_directory = Path(str(fixture["data_dir"])) / "media" / ".erasures"
    assert list(ledger_directory.glob("ledger.jsonl.damaged-*"))
    entries = [
        json.loads(line)
        for line in (ledger_directory / "ledger.jsonl").read_text().splitlines()
        if line.strip()
    ]
    assert [entry["erasure_id"] for entry in entries] == [ERASURE_ONE]


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
@pytest.mark.parametrize("repair", [False, True])
def test_a_damaged_ledger_inside_the_backup(tmp_path: Path, repair: bool) -> None:
    fixture = tdc._write_installed_controller_fixture(tmp_path)
    backup = tdc._write_backup_fixture(fixture, tmp_path / "backup")
    existing = _media_members(backup)
    _rewrite_media_archive(
        backup,
        [
            (
                "media/.erasures/ledger.jsonl",
                b"not json\n" + _ledger_line(ERASURE_ONE),
            ),
            *existing,
        ],
    )
    docker_log = tmp_path / "docker.log"
    shims = tdc._write_controller_shims(tmp_path, _docker_script())
    arguments = [
        "restore",
        "--from",
        str(backup),
        "--confirm-instance-id",
        str(fixture["identity"]),
    ]
    if repair:
        arguments.append("--repair-ledger")

    completed = _run(tmp_path, fixture, shims, docker_log, *arguments)

    ledger_directory = Path(str(fixture["data_dir"])) / "media" / ".erasures"
    if repair:
        assert completed.returncode == 0, completed.stdout + completed.stderr
        assert "damaged" in completed.stdout
        assert list(ledger_directory.glob("ledger.jsonl.damaged-*"))
        entries = [
            json.loads(line)
            for line in (ledger_directory / "ledger.jsonl").read_text().splitlines()
            if line.strip()
        ]
        assert [entry["erasure_id"] for entry in entries] == [ERASURE_ONE]
    else:
        assert completed.returncode != 0
        assert str(backup) in completed.stderr
        assert "--repair-ledger" in completed.stderr
        assert list(Path(str(fixture["backup_root"])).iterdir()) == []


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_an_unexpected_help_exit_code_stops_an_upgrade(tmp_path: Path) -> None:
    fixture = tdc._write_installed_controller_fixture(tmp_path)
    _write_media_ledger(fixture, _ledger_line(ERASURE_ONE))
    manifest, digest = tdc._write_release_manifest(tmp_path, "v0.3.0")
    docker_log = tmp_path / "docker.log"
    shims = tdc._write_controller_shims(tmp_path, _docker_script(help_code=1))

    completed = _run(
        tmp_path,
        fixture,
        shims,
        docker_log,
        "upgrade",
        "--manifest",
        str(manifest),
        "--manifest-sha256",
        digest,
    )

    assert completed.returncode != 0
    assert "could not ask this release about the erasure ledger (exit 1)" in (
        completed.stdout + completed.stderr
    )


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_an_unexpected_help_exit_code_only_warns_in_a_rollback(tmp_path: Path) -> None:
    fixture = tdc._write_installed_controller_fixture(tmp_path)
    _write_media_ledger(fixture, _ledger_line(ERASURE_ONE))
    manifest, digest = tdc._write_release_manifest(tmp_path, "v0.3.0")
    docker_log = tmp_path / "docker.log"
    shims = tdc._write_controller_shims(tmp_path, _docker_script(fail_migrate=True, help_code=1))

    completed = _run(
        tmp_path,
        fixture,
        shims,
        docker_log,
        "upgrade",
        "--manifest",
        str(manifest),
        "--manifest-sha256",
        digest,
    )

    assert completed.returncode != 0
    assert "the failed upgrade's paired backup was restored" in completed.stdout
    assert "could not ask this release about the erasure ledger (exit 1)" in completed.stdout


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_a_refused_chown_only_warns_in_a_rollback(tmp_path: Path) -> None:
    fixture = tdc._write_installed_controller_fixture(tmp_path)
    _write_media_ledger(fixture, _ledger_line(ERASURE_ONE))
    manifest, digest = tdc._write_release_manifest(tmp_path, "v0.3.0")
    docker_log = tmp_path / "docker.log"
    shims = tdc._write_controller_shims(
        tmp_path,
        _docker_script(fail_migrate=True),
        extra={"chown": "#!/bin/sh\nexit 1\n"},
    )

    completed = _run(
        tmp_path,
        fixture,
        shims,
        docker_log,
        "upgrade",
        "--manifest",
        str(manifest),
        "--manifest-sha256",
        digest,
    )

    assert completed.returncode != 0
    assert "the failed upgrade's paired backup was restored" in completed.stdout
    assert "could not give the erasure ledger" in completed.stdout


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_a_symlinked_ledger_is_refused_in_a_restore(tmp_path: Path) -> None:
    fixture = tdc._write_installed_controller_fixture(tmp_path)
    ledger = _write_media_ledger(fixture, _ledger_line(ERASURE_ONE))
    (ledger.parent / "ledger-real.jsonl").write_bytes(ledger.read_bytes())
    ledger.unlink()
    ledger.symlink_to("ledger-real.jsonl")
    backup = tdc._write_backup_fixture(fixture, tmp_path / "backup")
    docker_log = tmp_path / "docker.log"
    shims = tdc._write_controller_shims(tmp_path, _docker_script())

    completed = _run(
        tmp_path,
        fixture,
        shims,
        docker_log,
        "restore",
        "--from",
        str(backup),
        "--confirm-instance-id",
        str(fixture["identity"]),
    )

    assert completed.returncode != 0
    assert "refusing to follow the symbolic link" in completed.stderr
    assert list(Path(str(fixture["backup_root"])).iterdir()) == []


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_a_symlinked_ledger_is_skipped_in_a_rollback(tmp_path: Path) -> None:
    fixture = tdc._write_installed_controller_fixture(tmp_path)
    ledger = _write_media_ledger(fixture, _ledger_line(ERASURE_ONE))
    manifest, digest = tdc._write_release_manifest(tmp_path, "v0.3.0")
    docker_log = tmp_path / "docker.log"
    shims = tdc._write_controller_shims(
        tmp_path, _docker_script(fail_migrate=True, link_ledger=True)
    )

    completed = _run(
        tmp_path,
        fixture,
        shims,
        docker_log,
        "upgrade",
        "--manifest",
        str(manifest),
        "--manifest-sha256",
        digest,
        PANDARY_TEST_LEDGER=str(ledger),
    )

    assert completed.returncode != 0
    assert "the failed upgrade's paired backup was restored" in completed.stdout, (
        completed.stdout + completed.stderr
    )
    assert "refusing to follow the symbolic link" in completed.stdout


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_a_pending_ledger_does_not_break_a_backup(tmp_path: Path) -> None:
    fixture = tdc._write_installed_controller_fixture(tmp_path)
    pending = Path(str(fixture["data_dir"])) / "erasure-ledger.pending.jsonl"
    pending.write_bytes(_ledger_line(ERASURE_ONE))
    docker_log = tmp_path / "docker.log"
    shims = tdc._write_controller_shims(tmp_path, _docker_script())

    completed = _run(tmp_path, fixture, shims, docker_log, "backup")

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "restore-tested quiesced backup written" in completed.stdout


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_an_uninstallable_ledger_keeps_the_pending_file_in_a_rollback(
    tmp_path: Path,
) -> None:
    fixture = tdc._write_installed_controller_fixture(tmp_path)
    _write_media_ledger(fixture, _ledger_line(ERASURE_ONE))
    manifest, digest = tdc._write_release_manifest(tmp_path, "v0.3.0")
    docker_log = tmp_path / "docker.log"
    shims = tdc._write_controller_shims(
        tmp_path,
        _docker_script(fail_migrate=True),
        extra={
            "mktemp": """#!/bin/sh
case "$*" in
  *.erasures*) exit 1 ;;
esac
exec /usr/bin/mktemp "$@"
"""
        },
    )

    completed = _run(
        tmp_path,
        fixture,
        shims,
        docker_log,
        "upgrade",
        "--manifest",
        str(manifest),
        "--manifest-sha256",
        digest,
    )

    assert completed.returncode != 0
    assert "the failed upgrade's paired backup was restored" in completed.stdout
    assert "kept" in completed.stdout and "pending" in completed.stdout
    pending = Path(str(fixture["data_dir"])) / "erasure-ledger.pending.jsonl"
    assert pending.exists()
    assert ERASURE_ONE in pending.read_text()


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_a_rollback_does_not_overwrite_a_leftover_it_cannot_merge(tmp_path: Path) -> None:
    fixture = tdc._write_installed_controller_fixture(tmp_path)
    _write_media_ledger(fixture, _ledger_line(ERASURE_TWO))
    pending = Path(str(fixture["data_dir"])) / "erasure-ledger.pending.jsonl"
    pending.write_bytes(_ledger_line(ERASURE_ONE))
    manifest, digest = tdc._write_release_manifest(tmp_path, "v0.3.0")
    shims = tdc._write_controller_shims(
        tmp_path, _docker_script(fail_migrate=True, damage_ledger=True)
    )

    completed = _run(
        tmp_path,
        fixture,
        shims,
        tmp_path / "docker.log",
        "upgrade",
        "--manifest",
        str(manifest),
        "--manifest-sha256",
        digest,
        PANDARY_TEST_LEDGER=str(pending),
    )

    assert completed.returncode != 0
    assert "the failed upgrade's paired backup was restored" in completed.stdout
    assert f"could not merge {pending}" in completed.stdout
    assert ERASURE_ONE in pending.read_text()


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_an_unreadable_ledger_still_rolls_back(tmp_path: Path) -> None:
    fixture = tdc._write_installed_controller_fixture(tmp_path)
    _write_media_ledger(fixture, _ledger_line(ERASURE_ONE))
    manifest, digest = tdc._write_release_manifest(tmp_path, "v0.3.0")
    docker_log = tmp_path / "docker.log"
    ledger = _write_media_ledger(fixture, _ledger_line(ERASURE_ONE))
    shims = tdc._write_controller_shims(
        tmp_path, _docker_script(fail_migrate=True, unreadable_ledger=True)
    )

    completed = _run(
        tmp_path,
        fixture,
        shims,
        docker_log,
        "upgrade",
        "--manifest",
        str(manifest),
        "--manifest-sha256",
        digest,
        PANDARY_TEST_LEDGER=str(ledger),
    )

    assert completed.returncode != 0
    assert "the failed upgrade's paired backup was restored" in completed.stdout
    assert "could not preserve a copy of the damaged erasure ledger" in completed.stdout
    assert "could not repair the damaged erasure ledger" in completed.stdout


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_a_failed_finish_pending_warns_before_a_restore(tmp_path: Path) -> None:
    fixture = tdc._write_installed_controller_fixture(tmp_path)
    backup = tdc._write_backup_fixture(fixture, tmp_path / "backup")
    docker_log = tmp_path / "docker.log"
    shims = tdc._write_controller_shims(tmp_path, _docker_script(fail_finish_pending=True))

    completed = _run(
        tmp_path,
        fixture,
        shims,
        docker_log,
        "restore",
        "--from",
        str(backup),
        "--confirm-instance-id",
        str(fixture["identity"]),
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "pending erasures could not be finished (exit 1)" in completed.stdout


def _function_body(path: Path, name: str) -> str:
    lines = path.read_text(encoding="utf-8").splitlines()
    start = next(index for index, line in enumerate(lines) if re.match(rf"^{name}\(\) \{{", line))
    end = next(index for index in range(start + 1, len(lines)) if lines[index] == "}")
    return "\n".join(lines[start:end])


@pytest.mark.parametrize(
    ("controller", "function"),
    [
        ("deploy/production/pandaryctl", "upgrade_after_backup"),
        ("deploy/development/pandary-devctl", "dev_upgrade_after_backup"),
        ("deploy/development/pandary-devctl", "dev_recovery_upgrade_after_backup"),
    ],
)
def test_upgrade_paths_replay_the_ledger_before_starting_services(
    controller: str, function: str
) -> None:
    body = _function_body(ROOT / controller, function)
    replay = body.index("replay_erasure_ledger upgrade")
    assert body.index("initialize_key_lifecycle") < replay
    if "start_application_services" in body:
        assert replay < body.index("start_application_services")


@pytest.mark.parametrize(
    "controller",
    ["deploy/production/pandaryctl", "deploy/development/pandary-devctl"],
)
def test_no_condition_line_opens_a_heredoc(controller: str) -> None:
    """bash 5.2 cannot re-import an exported function whose if condition has a heredoc."""

    lines = (ROOT / controller).read_text(encoding="utf-8").splitlines()
    offenders = [
        f"{number}: {line.strip()}"
        for number, line in enumerate(lines, 1)
        if re.match(r"\s*(if|elif|while)\b", line) and "<<" in line
    ]
    assert offenders == []

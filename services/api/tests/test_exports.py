from __future__ import annotations

import hashlib
import io
import json
import shutil
import subprocess
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import IO

import pandary.db.models  # noqa: F401
from pandary.db.base import Base
from pandary.exports.archive import (
    MediaFilePlan,
    MediaTarget,
    PreparedExport,
    TextMember,
    stream_export_archive,
)
from pandary.exports.registry import EXPORT_REGISTRY, LeftOut, LeftOutTable


def _text_member(name: str, content: bytes) -> TextMember:
    stream: IO[bytes] = tempfile.SpooledTemporaryFile(  # noqa: SIM115
        max_size=1024 * 1024, mode="w+b"
    )
    stream.write(content)
    stream.seek(0)
    return TextMember(name, stream)


def _prepared(
    *,
    text_members: list[TextMember],
    media_files: list[MediaFilePlan] | None = None,
    problems: list[dict[str, object]] | None = None,
    includes_files: bool = True,
) -> PreparedExport:
    return PreparedExport(
        created_at=datetime(2026, 12, 22, 16, 30, tzinfo=UTC),
        pandary_version="test-version",
        workspace_id="00000000-0000-7000-8000-000000000001",
        workspace_name="Test workspace",
        workspace_slug="test-workspace",
        includes_files=includes_files,
        text_members=text_members,
        media_files=media_files or [],
        problems=problems or [],
        counts={
            "records": 2,
            "archived_records": 1,
            "evidence": 3,
            "files": 1,
            "file_bytes": 5,
        },
    )


def _zip_bytes(prepared: PreparedExport) -> bytes:
    return b"".join(stream_export_archive(prepared))


def test_registry_classifies_every_workspace_scoped_column() -> None:
    workspace_tables = {
        name: table
        for name, table in Base.metadata.tables.items()
        if "workspace_id" in table.columns
    }
    assert set(EXPORT_REGISTRY) == set(workspace_tables)
    for table_name, decision in EXPORT_REGISTRY.items():
        table = workspace_tables[table_name]
        if isinstance(decision, LeftOutTable):
            assert decision.reason.strip()
            continue
        assert set(decision) == {column.name for column in table.columns}, table_name
        for column_name, column_decision in decision.items():
            if isinstance(column_decision, LeftOut):
                assert column_decision.reason.strip(), (table_name, column_name)
            else:
                assert column_decision.strip(), (table_name, column_name)


def test_archive_is_valid_zip_with_manifest_last_and_media_written_once(tmp_path: Path) -> None:
    media_path = tmp_path / "original.bin"
    content = b"photo bytes"
    media_path.write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    first_target = MediaTarget("00000000-0000-7000-8000-000000000011", ("r1",))
    second_target = MediaTarget("00000000-0000-7000-8000-000000000012", ("r1",))
    prepared = _prepared(
        text_members=[
            _text_member("README.txt", b"hello\n"),
            _text_member("records.jsonl", b"{}\n"),
            _text_member("media.jsonl", b'{"id":"1"}\n'),
        ],
        media_files=[
            MediaFilePlan(f"media/{digest}.bin", media_path, digest, [first_target, second_target]),
        ],
    )
    archive_bytes = _zip_bytes(prepared)
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        assert archive.testzip() is None
        assert archive.namelist() == [
            "README.txt",
            "records.jsonl",
            "media.jsonl",
            f"media/{digest}.bin",
            "manifest.json",
        ]
        assert archive.read(f"media/{digest}.bin") == content
        assert {info.date_time[:3] for info in archive.infolist()} == {(2026, 12, 22)}
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["format"] == "pandary.workspace-export"
        assert manifest["version"] == 1
        assert manifest["created_at"] == "2026-12-22T16:30:00Z"
        assert manifest["workspace"] == {
            "id": "00000000-0000-7000-8000-000000000001",
            "name": "Test workspace",
        }
        assert manifest["includes_files"] is True
        assert manifest["counts"] == {
            "records": 2,
            "archived_records": 1,
            "evidence": 3,
            "files": 1,
            "file_bytes": 5,
        }
        assert manifest["problems"] == []
    zip_path = tmp_path / "export.zip"
    zip_path.write_bytes(archive_bytes)
    if shutil.which("unzip"):
        subprocess.run(["unzip", "-t", str(zip_path)], check=True, capture_output=True)
    elif shutil.which("bsdtar"):
        subprocess.run(["bsdtar", "-tf", str(zip_path)], check=True, capture_output=True)


def test_archive_reports_missing_and_damaged_files(tmp_path: Path) -> None:
    missing_prep = MediaTarget("00000000-0000-7000-8000-000000000021", ("r1",))
    damaged = MediaTarget("00000000-0000-7000-8000-000000000022", ("r1", "r2"))
    vanished = MediaTarget("00000000-0000-7000-8000-000000000023", ("r3",))
    damaged_path = tmp_path / "damaged.bin"
    damaged_path.write_bytes(b"wrong bytes")
    expected_digest = hashlib.sha256(b"expected bytes").hexdigest()
    missing_path = tmp_path / "vanished.bin"
    prepared = _prepared(
        text_members=[
            _text_member(
                "media.jsonl",
                b'{"id":"21","file":null}\n'
                b'{"id":"22","file":"media/damaged.bin"}\n'
                b'{"id":"23","file":"media/vanished.bin"}\n',
            )
        ],
        media_files=[
            MediaFilePlan(
                "media/damaged.bin",
                damaged_path,
                expected_digest,
                [damaged],
            ),
            MediaFilePlan(
                "media/vanished.bin",
                missing_path,
                hashlib.sha256(b"gone").hexdigest(),
                [vanished],
            ),
        ],
        problems=[
            {
                "media_id": missing_prep.media_id,
                "problem": "missing",
                "record_ids": list(missing_prep.record_ids),
            }
        ],
    )
    archive_bytes = _zip_bytes(prepared)
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        assert archive.testzip() is None
        assert archive.read("media/damaged.bin") == b"wrong bytes"
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["problems"] == [
            {
                "media_id": "00000000-0000-7000-8000-000000000021",
                "problem": "missing",
                "record_ids": ["r1"],
            },
            {
                "media_id": "00000000-0000-7000-8000-000000000022",
                "problem": "checksum_mismatch",
                "record_ids": ["r1", "r2"],
            },
            {
                "media_id": "00000000-0000-7000-8000-000000000023",
                "problem": "missing",
                "record_ids": ["r3"],
            },
        ]


class _FailingStream(io.BytesIO):
    def read(self, size: int | None = -1, /) -> bytes:
        chunk = super().read(4)
        if not chunk:
            raise OSError("disk error")
        return chunk


def test_a_disk_error_halfway_is_reported_as_damage(tmp_path: Path) -> None:
    content = b"twelve bytes"
    target = MediaTarget("00000000-0000-7000-8000-000000000024", ("r1",))
    prepared = _prepared(
        text_members=[],
        media_files=[
            MediaFilePlan("media/a.bin", tmp_path / "a.bin", "0" * 64, [target]),
        ],
    )
    archive_bytes = b"".join(
        stream_export_archive(prepared, opener=lambda *_args: _FailingStream(content))
    )
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        assert archive.testzip() is None
        assert json.loads(archive.read("manifest.json"))["problems"] == [
            {"media_id": target.media_id, "problem": "checksum_mismatch", "record_ids": ["r1"]}
        ]


def test_closing_archive_generator_early_closes_spools_and_media_files(tmp_path: Path) -> None:
    media_path = tmp_path / "large.bin"
    media_path.write_bytes(b"x" * (2 * 1024 * 1024))
    digest = hashlib.sha256(media_path.read_bytes()).hexdigest()
    text = _text_member("README.txt", b"text " * 200_000)
    prepared = _prepared(
        text_members=[text],
        media_files=[
            MediaFilePlan(
                f"media/{digest}.bin",
                media_path,
                digest,
                [MediaTarget("00000000-0000-7000-8000-000000000031", ("r1",))],
            )
        ],
    )
    opened: list[IO[bytes]] = []

    def tracking_open(path: object, mode: str = "r", *args: object, **kwargs: object) -> IO[bytes]:
        stream = open(path, mode, *args, **kwargs)  # noqa: SIM115
        opened.append(stream)
        return stream

    generator = stream_export_archive(prepared, opener=tracking_open)
    try:
        for _chunk in generator:
            if opened:
                break
        assert opened
        assert not opened[0].closed
    finally:
        generator.close()
    assert text.stream.closed
    assert all(stream.closed for stream in opened)
    # PreparedExport.close() is safe to call again after the generator closes it.
    prepared.close()

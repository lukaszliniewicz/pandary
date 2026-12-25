"""Streaming ZIP writer for a prepared workspace export."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from collections.abc import Buffer, Callable, Iterator, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import IO

from pandary.exports.formatting import format_utc

TEXT_CHUNK_BYTES = 64 * 1024
MEDIA_CHUNK_BYTES = 1024 * 1024
MANIFEST_FORMAT = "pandary.workspace-export"
MANIFEST_VERSION = 1


@dataclass(frozen=True, slots=True)
class TextMember:
    name: str
    stream: IO[bytes]


@dataclass(frozen=True, slots=True)
class MediaTarget:
    media_id: str
    record_ids: tuple[str, ...]


@dataclass(slots=True)
class MediaFilePlan:
    zip_path: str
    source_path: Path
    expected_sha256: str
    entries: list[MediaTarget] = field(default_factory=list)


@dataclass(slots=True)
class PreparedExport:
    created_at: datetime
    pandary_version: str
    workspace_id: str
    workspace_name: str
    workspace_slug: str
    includes_files: bool
    text_members: list[TextMember]
    media_files: list[MediaFilePlan]
    problems: list[dict[str, object]]
    counts: Mapping[str, int]

    def close(self) -> None:
        for member in self.text_members:
            with suppress(Exception):
                member.stream.close()


class _UnseekableWriter(io.RawIOBase):
    """Small write buffer that streams bytes out instead of seeking back."""

    def __init__(self) -> None:
        self._buffer = bytearray()

    def writable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return False

    def write(self, data: Buffer, /) -> int:
        with memoryview(data) as view:
            self._buffer.extend(view)
            return view.nbytes

    def flush(self) -> None:
        return None

    def drain(self) -> bytes:
        if not self._buffer:
            return b""
        data = bytes(self._buffer)
        self._buffer.clear()
        return data


def _problem(
    target: MediaTarget,
    problem: str,
) -> dict[str, object]:
    return {
        "media_id": target.media_id,
        "problem": problem,
        "record_ids": list(target.record_ids),
    }


def _sorted_problems(problems: list[dict[str, object]]) -> list[dict[str, object]]:
    seen: set[tuple[object, object, tuple[object, ...]]] = set()
    result: list[dict[str, object]] = []
    for item in problems:
        record_ids = item.get("record_ids")
        key = (
            item.get("media_id"),
            item.get("problem"),
            tuple(record_ids) if isinstance(record_ids, list) else (),
        )
        if key in seen:
            continue
        seen.add(key)
        result.append(
            {
                "media_id": item["media_id"],
                "problem": item["problem"],
                "record_ids": list(record_ids) if isinstance(record_ids, list) else [],
            }
        )
    result.sort(
        key=lambda item: (
            str(item["media_id"]),
            str(item["problem"]),
            tuple(str(value) for value in item["record_ids"])
            if isinstance(item["record_ids"], list)
            else (),
        )
    )
    return result


def build_manifest(
    prepared: PreparedExport,
    problems: list[dict[str, object]],
) -> dict[str, object]:
    counts = prepared.counts
    return {
        "format": MANIFEST_FORMAT,
        "version": MANIFEST_VERSION,
        "created_at": format_utc(prepared.created_at),
        "pandary_version": prepared.pandary_version,
        "workspace": {
            "id": prepared.workspace_id,
            "name": prepared.workspace_name,
        },
        "includes_files": prepared.includes_files,
        "counts": {
            "records": int(counts.get("records", 0)),
            "archived_records": int(counts.get("archived_records", 0)),
            "evidence": int(counts.get("evidence", 0)),
            "files": int(counts.get("files", 0)),
            "file_bytes": int(counts.get("file_bytes", 0)),
        },
        "problems": _sorted_problems(problems),
    }


def _manifest_bytes(prepared: PreparedExport, problems: list[dict[str, object]]) -> bytes:
    manifest = build_manifest(prepared, problems)
    return (json.dumps(manifest, ensure_ascii=False) + "\n").encode("utf-8")


def _zip_info(prepared: PreparedExport, name: str, *, media: bool = False) -> zipfile.ZipInfo:
    # Without a date every file would unpack as if made in 1980.
    info = zipfile.ZipInfo(name, date_time=prepared.created_at.timetuple()[:6])
    info.compress_type = zipfile.ZIP_DEFLATED
    # Photos and recordings do not compress. Deflate without compression, unlike
    # ZIP_STORED, can still be read front to back by streaming readers.
    info.compress_level = 0 if media else None
    return info


def _copy_member(
    archive: zipfile.ZipFile,
    writer: _UnseekableWriter,
    info: zipfile.ZipInfo,
    chunks: Iterator[bytes],
) -> Iterator[bytes]:
    with archive.open(info, "w") as destination:
        for chunk in chunks:
            destination.write(chunk)
            if data := writer.drain():
                yield data
    if data := writer.drain():
        yield data


def _chunks(stream: IO[bytes], size: int) -> Iterator[bytes]:
    while chunk := stream.read(size):
        yield chunk


def _media_chunks(stream: IO[bytes], digest: hashlib._Hash) -> Iterator[bytes]:
    # A disk error halfway ends the file early; its checksum then reports it.
    with suppress(OSError):
        for chunk in _chunks(stream, MEDIA_CHUNK_BYTES):
            digest.update(chunk)
            yield chunk


def stream_export_archive(
    prepared: PreparedExport,
    *,
    opener: Callable[..., IO[bytes]] = open,
) -> Iterator[bytes]:
    """Yield a complete ZIP, writing the manifest only after media is checked."""

    writer = _UnseekableWriter()
    problems = [dict(item) for item in prepared.problems]
    try:
        with zipfile.ZipFile(writer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for member in prepared.text_members:
                yield from _copy_member(
                    archive,
                    writer,
                    _zip_info(prepared, member.name),
                    _chunks(member.stream, TEXT_CHUNK_BYTES),
                )
            for plan in prepared.media_files:
                try:
                    source = opener(plan.source_path, "rb")
                except OSError:
                    problems.extend(_problem(entry, "missing") for entry in plan.entries)
                    continue
                digest = hashlib.sha256()
                with source:
                    yield from _copy_member(
                        archive,
                        writer,
                        _zip_info(prepared, plan.zip_path, media=True),
                        _media_chunks(source, digest),
                    )
                if digest.hexdigest() != plan.expected_sha256:
                    problems.extend(_problem(entry, "checksum_mismatch") for entry in plan.entries)
            archive.writestr(
                _zip_info(prepared, "manifest.json"), _manifest_bytes(prepared, problems)
            )
        yield writer.drain()
    finally:
        prepared.close()

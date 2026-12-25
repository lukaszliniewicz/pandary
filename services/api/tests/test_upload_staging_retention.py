from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest

from pandary.api.media import _temporary_storage_key
from pandary.db.models import UploadSession
from pandary.upload_staging_retention import _unlink_staging_path, _validated_staging_path


@dataclass(frozen=True, slots=True)
class _UploadFixture:
    id: uuid.UUID
    workspace_id: uuid.UUID
    temporary_storage_key: str


def test_validated_staging_path_accepts_only_exact_server_generated_keys(tmp_path: Path) -> None:
    workspace_id = uuid.uuid7()
    upload_id = uuid.uuid7()
    expected = _temporary_storage_key(
        workspace_id=workspace_id,
        upload_id=upload_id,
        require_focus_later=False,
    )
    upload = _UploadFixture(
        id=upload_id,
        workspace_id=workspace_id,
        temporary_storage_key=expected,
    )

    assert _validated_staging_path(tmp_path, cast(UploadSession, upload)) == tmp_path / expected

    focus_upload = _UploadFixture(
        id=upload_id,
        workspace_id=workspace_id,
        temporary_storage_key=_temporary_storage_key(
            workspace_id=workspace_id,
            upload_id=upload_id,
            require_focus_later=True,
        ),
    )
    assert _validated_staging_path(tmp_path, cast(UploadSession, focus_upload)) == (
        tmp_path / focus_upload.temporary_storage_key
    )


@pytest.mark.parametrize(
    "key",
    [
        "staging/../outside.part",
        "workspaces/anything/originals/aa/original",
        "staging/not-the-workspace/not-the-upload.part",
        "/tmp/not-pandary",
    ],
)
def test_validated_staging_path_rejects_unconfined_or_noncanonical_keys(
    tmp_path: Path, key: str
) -> None:
    upload = _UploadFixture(
        id=uuid.uuid7(),
        workspace_id=uuid.uuid7(),
        temporary_storage_key=key,
    )

    assert _validated_staging_path(tmp_path, cast(UploadSession, upload)) is None


@pytest.mark.asyncio
async def test_unlink_staging_path_treats_a_missing_file_as_success(tmp_path: Path) -> None:
    assert await _unlink_staging_path(tmp_path / "not-present.part") == "missing"


@pytest.mark.asyncio
async def test_validated_staging_child_symlink_is_unlinked_without_touching_its_target(
    tmp_path: Path,
) -> None:
    workspace_id = uuid.uuid7()
    upload_id = uuid.uuid7()
    upload = _UploadFixture(
        id=upload_id,
        workspace_id=workspace_id,
        temporary_storage_key=_temporary_storage_key(
            workspace_id=workspace_id,
            upload_id=upload_id,
            require_focus_later=False,
        ),
    )
    target = tmp_path.parent / f"staging-symlink-target-{uuid.uuid7()}.jpg"
    try:
        target.write_bytes(b"original-must-survive")
        staging_path = tmp_path / upload.temporary_storage_key
        staging_path.parent.mkdir(parents=True)
        staging_path.symlink_to(target)

        path = _validated_staging_path(tmp_path, cast(UploadSession, upload))

        assert path == staging_path
        assert path is not None
        assert await _unlink_staging_path(path) == "removed"
        assert not staging_path.exists()
        assert target.read_bytes() == b"original-must-survive"
    finally:
        target.unlink(missing_ok=True)


def test_validated_staging_path_rejects_a_symlinked_parent(tmp_path: Path) -> None:
    workspace_id = uuid.uuid7()
    upload_id = uuid.uuid7()
    upload = _UploadFixture(
        id=upload_id,
        workspace_id=workspace_id,
        temporary_storage_key=_temporary_storage_key(
            workspace_id=workspace_id,
            upload_id=upload_id,
            require_focus_later=False,
        ),
    )
    outside_directory = tmp_path.parent / f"staging-parent-target-{uuid.uuid7()}"
    outside_directory.mkdir()
    (tmp_path / "staging").symlink_to(outside_directory, target_is_directory=True)

    assert _validated_staging_path(tmp_path, cast(UploadSession, upload)) is None

from __future__ import annotations

import hashlib
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from PIL import Image
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from pandary.config import Settings
from pandary.db.models import MediaAsset, Workspace
from pandary.main import create_app
from pandary.media.storage import safe_media_path

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None,
        reason="PANDARY_TEST_DATABASE_URL is not configured",
    ),
]


async def _truncate() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()


def _png_bytes(path: Path, *, color: str) -> bytes:
    Image.new("RGB", (16, 10), color).save(path, format="PNG")
    return path.read_bytes()


def _add_media_asset(
    session: AsyncSession,
    *,
    media_root: Path,
    workspace_id: uuid.UUID,
    media_id: uuid.UUID,
    sha256: str,
    mime_type: str,
    content: bytes | None,
    width: int | None = None,
    height: int | None = None,
    original_asset_id: uuid.UUID | None = None,
) -> None:
    storage_key = f"workspaces/{workspace_id}/test-crop-sources/{media_id}"
    if content is not None:
        path = safe_media_path(media_root, storage_key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    session.add(
        MediaAsset(
            id=media_id,
            workspace_id=workspace_id,
            sha256=sha256,
            storage_key=storage_key,
            mime_type=mime_type,
            byte_size=len(content) if content is not None else 0,
            width=width,
            height=height,
            status="available",
            original_asset_id=original_asset_id,
            derivation={},
            available_at=datetime.now(UTC),
        )
    )


@pytest.mark.asyncio
async def test_verify_crop_source_backfills_only_matching_legacy_image_metadata(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("crop-source-verification-secret"),
        )
    )
    primary_bytes = _png_bytes(tmp_path / "primary.png", color="purple")
    mismatch_bytes = _png_bytes(tmp_path / "mismatch.png", color="blue")
    partial_bytes = _png_bytes(tmp_path / "partial.png", color="green")
    tampered_bytes = _png_bytes(tmp_path / "tampered.png", color="white")
    primary_sha256 = hashlib.sha256(primary_bytes).hexdigest()
    mismatch_sha256 = hashlib.sha256(mismatch_bytes).hexdigest()
    partial_sha256 = hashlib.sha256(partial_bytes).hexdigest()
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "crop-source@example.test",
                        "password": "a long crop source test password",
                        "workspace_name": "Crop sources",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                body = bootstrap.json()
                headers = {"X-CSRF-Token": body["csrf_token"]}
                workspace_id = uuid.UUID(body["workspace"]["id"])
                account_id = uuid.UUID(body["account"]["id"])
                primary_id = uuid.uuid7()
                mismatch_id = uuid.uuid7()
                partial_id = uuid.uuid7()
                tampered_id = uuid.uuid7()
                missing_id = uuid.uuid7()
                audio_id = uuid.uuid7()
                foreign_id = uuid.uuid7()

                async with app.state.session_factory() as session:
                    _add_media_asset(
                        session,
                        media_root=tmp_path,
                        workspace_id=workspace_id,
                        media_id=primary_id,
                        sha256=primary_sha256,
                        mime_type="image/png",
                        content=primary_bytes,
                    )
                    await session.flush()
                    _add_media_asset(
                        session,
                        media_root=tmp_path,
                        workspace_id=workspace_id,
                        media_id=mismatch_id,
                        sha256=mismatch_sha256,
                        mime_type="image/png",
                        content=mismatch_bytes,
                        width=99,
                        height=99,
                    )
                    _add_media_asset(
                        session,
                        media_root=tmp_path,
                        workspace_id=workspace_id,
                        media_id=partial_id,
                        sha256=partial_sha256,
                        mime_type="image/png",
                        content=partial_bytes,
                        width=16,
                    )
                    _add_media_asset(
                        session,
                        media_root=tmp_path,
                        workspace_id=workspace_id,
                        media_id=tampered_id,
                        sha256=primary_sha256,
                        mime_type="image/png",
                        content=tampered_bytes,
                        original_asset_id=primary_id,
                    )
                    _add_media_asset(
                        session,
                        media_root=tmp_path,
                        workspace_id=workspace_id,
                        media_id=missing_id,
                        sha256="a" * 64,
                        mime_type="image/png",
                        content=None,
                    )
                    _add_media_asset(
                        session,
                        media_root=tmp_path,
                        workspace_id=workspace_id,
                        media_id=audio_id,
                        sha256="b" * 64,
                        mime_type="audio/ogg",
                        content=None,
                    )
                    foreign_workspace_id = uuid.uuid7()
                    session.add(
                        Workspace(
                            id=foreign_workspace_id,
                            owner_account_id=account_id,
                            name="Foreign crop source workspace",
                            slug="foreign-crop-source-workspace",
                        )
                    )
                    await session.flush()
                    _add_media_asset(
                        session,
                        media_root=tmp_path,
                        workspace_id=foreign_workspace_id,
                        media_id=foreign_id,
                        sha256="c" * 64,
                        mime_type="image/png",
                        content=None,
                    )
                    await session.commit()

                csrf_required = await client.post(
                    f"/api/v1/media/assets/{primary_id}/verify-crop-source"
                )
                assert csrf_required.status_code == 403, csrf_required.text

                verified = await client.post(
                    f"/api/v1/media/assets/{primary_id}/verify-crop-source",
                    headers=headers,
                )
                assert verified.status_code == 200, verified.text
                assert verified.json()["width"] == 16
                assert verified.json()["height"] == 10
                replay = await client.post(
                    f"/api/v1/media/assets/{primary_id}/verify-crop-source",
                    headers=headers,
                )
                assert replay.status_code == 200, replay.text
                assert replay.json() == verified.json()

                for media_id, expected_status in (
                    (mismatch_id, 409),
                    (partial_id, 409),
                    (tampered_id, 422),
                    (missing_id, 503),
                    (audio_id, 422),
                    (foreign_id, 404),
                ):
                    response = await client.post(
                        f"/api/v1/media/assets/{media_id}/verify-crop-source",
                        headers=headers,
                    )
                    assert response.status_code == expected_status, response.text

                async with app.state.session_factory() as session:
                    primary = await session.get(MediaAsset, primary_id)
                    mismatch = await session.get(MediaAsset, mismatch_id)
                    partial = await session.get(MediaAsset, partial_id)
                    tampered = await session.get(MediaAsset, tampered_id)
                    assert primary is not None
                    assert mismatch is not None
                    assert partial is not None
                    assert tampered is not None
                    assert (primary.width, primary.height) == (16, 10)
                    assert (mismatch.width, mismatch.height) == (99, 99)
                    assert (partial.width, partial.height) == (16, None)
                    assert (tampered.width, tampered.height) == (None, None)
    finally:
        await _truncate()

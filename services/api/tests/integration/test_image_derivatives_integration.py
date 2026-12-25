"""Database and HTTP-handler contracts for WebP rendition publication."""

from __future__ import annotations

import hashlib
import os
import uuid
from pathlib import Path
from typing import Literal

import pytest
from fastapi import Request
from fastapi.responses import FileResponse
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from pandary.api.media import get_media_asset
from pandary.config import Settings
from pandary.db.models import Account, MediaAsset, OutboxEvent, Workspace
from pandary.dependencies import Principal
from pandary.media.image_derivatives import service
from pandary.media.image_derivatives.encoding import EncodedImage
from pandary.media.storage import content_addressed_storage_key, safe_media_path
from pandary.worker import _handle_event

MediaVariant = Literal["original", "preview", "thumbnail", "model"]

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]


async def _database(
    tmp_path: Path,
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession], Settings, MediaAsset, uuid.UUID]:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    async with engine.begin() as connection:
        await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    factory = async_sessionmaker(engine, expire_on_commit=False)
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("image-derivative-integration-secret"),
    )
    owner_id, workspace_id, other_id = uuid.uuid7(), uuid.uuid7(), uuid.uuid7()
    source_bytes = b"immutable-source-contents"
    digest = hashlib.sha256(source_bytes).hexdigest()
    storage_key = content_addressed_storage_key(
        workspace_id=workspace_id,
        namespace="originals",
        sha256=digest,
    )
    source_path = safe_media_path(tmp_path, storage_key)
    source_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.write_bytes(source_bytes)
    source = MediaAsset(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        sha256=digest,
        storage_key=storage_key,
        mime_type="image/png",
        byte_size=len(source_bytes),
        status="available",
        derivation={},
    )
    async with factory() as session:
        session.add(
            Account(
                id=owner_id,
                email="renditions@example.test",
                normalized_email="renditions@example.test",
                password_hash="test-only",
            )
        )
        await session.flush()
        session.add_all(
            [
                Workspace(
                    id=workspace_id, owner_account_id=owner_id, name="Renditions", slug="renditions"
                ),
                Workspace(id=other_id, owner_account_id=owner_id, name="Other", slug="other"),
            ]
        )
        await session.flush()
        session.add(source)
        await session.commit()
    return engine, factory, settings, source, other_id


@pytest.mark.asyncio
async def test_scoped_enqueue_replay_profile_identity_and_source_immutability(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, factory, settings, source, other_id = await _database(tmp_path)

    async def fake_render(*args: object, **kwargs: object) -> EncodedImage:
        return EncodedImage(content=b"fake-webp-rendition", width=8, height=6)

    monkeypatch.setattr(service, "async_render_webp", fake_render)
    try:
        async with factory() as session:
            await service.ensure_image_derivatives(session, source, settings)
            await service.ensure_image_derivatives(session, source, settings)
            await session.commit()
            events = (
                await session.scalars(
                    select(OutboxEvent).where(
                        OutboxEvent.workspace_id == source.workspace_id,
                        OutboxEvent.topic == "media.derive_image",
                    )
                )
            ).all()
            assert len(events) == 2
            preview = next(e for e in events if e.payload["profile"]["long_edge"] == 3000)
            await _handle_event(session, preview, runtime_settings=settings)
            await _handle_event(session, preview, runtime_settings=settings)
            assert (
                await session.scalar(
                    select(func.count(MediaAsset.id)).where(
                        MediaAsset.workspace_id == source.workspace_id,
                        MediaAsset.original_asset_id == source.id,
                    )
                )
                == 1
            )
            ready = await service.get_ready_derivative(session, source, "model", settings)
            assert ready is not None
            assert ready.mime_type == "image/webp"
            assert ready.original_asset_id == source.id
            assert ready.derivation["source_sha256"] == source.sha256
            assert (
                await session.scalar(
                    select(MediaAsset.id).where(
                        MediaAsset.workspace_id == other_id,
                        MediaAsset.derivation_key == ready.derivation_key,
                    )
                )
                is None
            )
            assert (
                await session.scalar(
                    select(MediaAsset.id).where(
                        MediaAsset.workspace_id == other_id,
                        MediaAsset.id == source.id,
                    )
                )
                is None
            )
            forged = OutboxEvent(
                id=uuid.uuid7(),
                workspace_id=other_id,
                event_key=f"cross-workspace-image:{source.id}",
                topic="media.derive_image",
                aggregate_type="media_asset",
                aggregate_id=source.id,
                payload={
                    "source_media_id": str(source.id),
                    "source_sha256": source.sha256,
                    "profile": preview.payload["profile"],
                },
                state="pending",
                priority=100,
            )
            session.add(forged)
            await session.flush()
            await _handle_event(session, forged, runtime_settings=settings)
            assert (
                await session.scalar(
                    select(func.count(MediaAsset.id)).where(
                        MediaAsset.workspace_id == other_id,
                        MediaAsset.original_asset_id == source.id,
                    )
                )
                == 0
            )
            changed = settings.model_copy(update={"image_webp_quality": 75})
            assert await service.get_ready_derivative(session, source, "preview", changed) is None
            await service.ensure_image_derivatives(session, source, changed, variants=("preview",))
            await session.commit()
            assert (
                await session.scalar(
                    select(func.count(OutboxEvent.id)).where(
                        OutboxEvent.workspace_id == source.workspace_id,
                        OutboxEvent.topic == "media.derive_image",
                    )
                )
                == 3
            )
            persisted = await session.get(MediaAsset, source.id)
            assert persisted is not None
            assert (persisted.sha256, persisted.storage_key, persisted.status) == (
                source.sha256,
                source.storage_key,
                "available",
            )
            assert (
                safe_media_path(tmp_path, source.storage_key).read_bytes()
                == b"immutable-source-contents"
            )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_committed_image_survives_a_lost_commit_response(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine, factory, settings, source, _ = await _database(tmp_path)

    async def fake_render(*args: object, **kwargs: object) -> EncodedImage:
        return EncodedImage(content=b"published-webp", width=9, height=7)

    monkeypatch.setattr(service, "async_render_webp", fake_render)
    profile = await service.expected_profile("preview", settings)
    try:
        async with factory() as session:
            commit = session.commit

            async def lose_response() -> None:
                await commit()
                raise OSError("Commit response lost after PostgreSQL accepted it")

            monkeypatch.setattr(session, "commit", lose_response)
            with pytest.raises(OSError, match="response lost"):
                await service.derive_image(
                    session,
                    workspace_id=source.workspace_id,
                    source_media_id=source.id,
                    source_sha256=source.sha256,
                    profile_snapshot=profile.snapshot(),
                    media_root=tmp_path,
                )
        async with factory() as session:
            ready = await service.get_ready_derivative(session, source, "preview", settings)
            assert ready is not None
            output = safe_media_path(tmp_path, ready.storage_key)
            assert output.read_bytes() == b"published-webp"
            # Retried worker delivery recognizes the already committed asset.
            await service.derive_image(
                session,
                workspace_id=source.workspace_id,
                source_media_id=source.id,
                source_sha256=source.sha256,
                profile_snapshot=profile.snapshot(),
                media_root=tmp_path,
            )
            assert (
                await session.scalar(
                    select(func.count(MediaAsset.id)).where(
                        MediaAsset.original_asset_id == source.id
                    )
                )
                == 1
            )
            assert (
                safe_media_path(tmp_path, source.storage_key).read_bytes()
                == b"immutable-source-contents"
            )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_handler_selects_pending_original_then_ready_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, factory, settings, source, _ = await _database(tmp_path)

    async def fake_render(*args: object, **kwargs: object) -> EncodedImage:
        return EncodedImage(content=b"fake-webp-ready", width=9, height=7)

    monkeypatch.setattr(service, "async_render_webp", fake_render)
    principal = Principal(
        account_id=uuid.uuid7(),
        workspace_id=source.workspace_id,
        session_id=uuid.uuid7(),
        device_id=None,
        role="owner",
        client_kind="web",
        must_change_password=False,
        authentication_method="cookie",
    )

    async def fetch(session: AsyncSession, variant: MediaVariant = "original") -> FileResponse:
        request = Request({"type": "http", "method": "GET", "headers": [], "query_string": b""})
        response = await get_media_asset(source.id, request, principal, session, settings, variant)
        assert isinstance(response, FileResponse)
        return response

    try:
        async with factory() as session:
            pending = await fetch(session, "preview")
            assert Path(pending.path) == safe_media_path(tmp_path, source.storage_key)
            assert pending.headers["x-pandary-derivative-state"] == "pending"
            assert pending.headers["cache-control"] == "no-store"
            events = (
                await session.scalars(
                    select(OutboxEvent).where(
                        OutboxEvent.workspace_id == source.workspace_id,
                        OutboxEvent.topic == "media.derive_image",
                    )
                )
            ).all()
            event = next(e for e in events if e.payload["profile"]["long_edge"] == 3000)
            assert event is not None
            await _handle_event(session, event, runtime_settings=settings)
            ready = await fetch(session, "model")
            assert Path(ready.path) != Path(pending.path)
            assert ready.media_type == "image/webp"
            assert ready.headers["x-pandary-derivative-state"] == "ready"
            assert ready.headers["cache-control"] == "private, max-age=3600"
            original = await fetch(session)
            assert Path(original.path) == Path(pending.path)
            assert original.headers["cache-control"] == "private, max-age=31536000, immutable"
    finally:
        await engine.dispose()

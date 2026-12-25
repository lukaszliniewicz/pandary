"""Shared source-media validation for lineage crop requests."""

from __future__ import annotations

import asyncio
import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.config import Settings
from pandary.db.models import (
    MediaAsset,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
)
from pandary.media.derivatives import verified_image_dimensions
from pandary.media.storage import safe_media_path


async def ordered_available_image_ids(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
) -> list[uuid.UUID]:
    """Return a record's available linked images in node-detail order."""

    ordered: list[uuid.UUID] = []
    for available_id in (
        await session.scalars(
            select(MediaAsset.id)
            .join(
                ObservationMedia,
                ObservationMedia.media_asset_id == MediaAsset.id,
            )
            .join(
                Observation,
                Observation.id == ObservationMedia.observation_id,
            )
            .join(
                ObservationNodeLink,
                (ObservationNodeLink.observation_id == ObservationMedia.observation_id)
                & (ObservationNodeLink.workspace_id == ObservationMedia.workspace_id),
            )
            .where(
                ObservationNodeLink.workspace_id == workspace_id,
                ObservationNodeLink.node_id == node_id,
                Observation.workspace_id == workspace_id,
                ObservationMedia.workspace_id == workspace_id,
                MediaAsset.workspace_id == workspace_id,
                MediaAsset.status == "available",
                MediaAsset.mime_type.like("image/%"),
            )
            .order_by(
                Observation.received_at.desc(),
                Observation.id.desc(),
                ObservationMedia.position,
                MediaAsset.id,
            )
        )
    ).all():
        if available_id not in ordered:
            ordered.append(available_id)
    return ordered


async def lock_verified_crop_source(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    settings: Settings,
    source_media_id: uuid.UUID,
    subject: str,
) -> MediaAsset:
    """Lock one crop source and verify (or safely backfill) its dimensions.

    ``subject`` names the kind of crop in error details, for example ``split
    crop`` or ``crop``.  Legacy assets without trusted dimensions are backfilled
    from the same verified bytes that authorize the crop in this transaction; no
    migration performs filesystem I/O.
    """

    source = await session.scalar(
        select(MediaAsset)
        .where(
            MediaAsset.id == source_media_id,
            MediaAsset.workspace_id == workspace_id,
            MediaAsset.status == "available",
        )
        .with_for_update()
    )
    if source is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"A {subject} must use an available image from the source evidence",
        )
    try:
        trusted_dimensions = await asyncio.to_thread(
            verified_image_dimensions,
            safe_media_path(settings.media_root, source.storage_key),
            source.mime_type,
            source.sha256,
        )
    except RuntimeError:
        trusted_dimensions = None
    if trusted_dimensions is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"A {subject} requires verified dimensions from a supported source image",
        )
    if source.width is None and source.height is None:
        source.width, source.height = trusted_dimensions
    elif (source.width, source.height) != trusted_dimensions:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"A {subject} source has inconsistent trusted dimensions",
        )
    return source

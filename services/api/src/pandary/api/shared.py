"""What a link shows. These two routes are open to anybody who holds one.

They know one record, take no identifier and return none. The secret comes in the
Authorization header: addresses end up in logs, and so do headers with names of their own,
while web servers know to keep this one out. Every way a link can fail has the same answer.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path as FilePath
from typing import Annotated

import anyio
from fastapi import APIRouter, HTTPException, Path, Response, Security, status
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.security.http import HTTPBase
from pydantic import BaseModel
from sqlalchemy import update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.api.auth import _authentication_keys
from pandary.api.share_links import SharedBook, shared_book, working_links
from pandary.config import Settings
from pandary.db.models import MediaAsset, ShareLink
from pandary.dependencies import DatabaseSession, SettingsDependency
from pandary.domain.share_links import Shareable, shareable_parts
from pandary.media.image_derivatives import ensure_image_derivatives, get_ready_derivative
from pandary.media.image_derivatives.encoding import ImageEncoderUnavailable
from pandary.media.storage import safe_media_path
from pandary.security import token_digest

router = APIRouter(prefix="/shared", tags=["sharing"])

_SECRET = re.compile(r"^[A-Za-z0-9_-]{43}$")
_PRIVATE_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Robots-Tag": "noindex, nofollow",
}

ShareSecret = Annotated[
    HTTPAuthorizationCredentials | None,
    Security(
        HTTPBase(
            scheme="Pandary-Share",
            scheme_name="ShareLink",
            description="The part of a shared link after the #.",
            auto_error=False,
        )
    ),
]


class SharedProperty(BaseModel):
    display_name: str
    value_type: str
    text: str


class SharedRecord(BaseModel):
    title: str | None
    kind: str
    description: str | None
    book: SharedBook | None
    photo_count: int
    """Photos are fetched by number, from 1."""
    properties: list[SharedProperty]
    expires_at: datetime


def _not_working() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={
            "code": "share_link_not_working",
            "message": "This link has expired or was stopped.",
        },
        headers=_PRIVATE_HEADERS,
    )


async def _open(
    session: AsyncSession, settings: Settings, credentials: HTTPAuthorizationCredentials | None
) -> tuple[ShareLink, Shareable, list[MediaAsset]]:
    if credentials is None or credentials.scheme.lower() != "pandary-share":
        raise _not_working()
    secret = credentials.credentials
    if not _SECRET.fullmatch(secret):
        raise _not_working()
    row = (
        await session.execute(
            working_links(datetime.now(UTC)).where(
                ShareLink.token_hash.in_(
                    [token_digest(secret, key) for key in _authentication_keys(settings)]
                )
            )
        )
    ).one_or_none()
    if row is None:
        raise _not_working()
    link, node, _maker = row
    parts = await shareable_parts(
        session, workspace_id=link.workspace_id, node=node, settings=settings
    )
    chosen = set(link.photo_ids)
    return link, parts, [photo for photo in parts.photos if photo.id in chosen]


@router.get("", response_model=SharedRecord)
async def shared_record(
    response: Response,
    session: DatabaseSession,
    settings: SettingsDependency,
    secret: ShareSecret = None,
) -> SharedRecord:
    link, parts, photos = await _open(session, settings, secret)
    shown = SharedRecord(
        title=parts.title,
        kind=parts.kind,
        description=parts.description if link.include_description else None,
        book=shared_book(parts) if link.include_book else None,
        photo_count=len(photos),
        properties=[
            SharedProperty(
                display_name=item.display_name,
                value_type=item.value_type,
                text=item.text,
            )
            for item in parts.properties
            if item.key in link.property_keys
        ],
        expires_at=link.expires_at,
    )
    await session.execute(
        update(ShareLink)
        .where(ShareLink.id == link.id)
        .values(opened_count=ShareLink.opened_count + 1, last_opened_at=datetime.now(UTC))
    )
    await session.commit()
    response.headers.update(_PRIVATE_HEADERS)
    return shown


@router.get("/photos/{number}", response_class=StreamingResponse)
async def shared_photo(
    number: Annotated[int, Path(ge=1, le=1000)],
    session: DatabaseSession,
    settings: SettingsDependency,
    secret: ShareSecret = None,
) -> Response:
    """A re-encoded copy without the place, time and camera that the original names."""
    _link, _parts, photos = await _open(session, settings, secret)
    if number > len(photos):
        raise _not_working()
    copy = await _copy_to_show(session, settings, photos[number - 1])
    if copy is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "photo_not_ready", "message": "This photo is being prepared."},
            headers={**_PRIVATE_HEADERS, "Retry-After": "3"},
        )
    path = safe_media_path(settings.media_root, copy.storage_key)
    # Not a FileResponse: its headers name the second the copy was made, which is close to
    # when the photo was taken.
    response = StreamingResponse(
        _chunks(path),
        media_type=copy.mime_type,
        headers={**_PRIVATE_HEADERS, "Content-Length": str(copy.byte_size)},
    )
    # Somebody who reads slowly must not hold a database connection meanwhile.
    await session.close()
    return response


async def _chunks(path: FilePath) -> AsyncIterator[bytes]:
    async with await anyio.open_file(path, "rb") as file:
        while chunk := await file.read(256 * 1024):
            yield chunk


async def _copy_to_show(
    session: AsyncSession, settings: Settings, photo: MediaAsset
) -> MediaAsset | None:
    """The copy, or nothing. There is no way from here to the original file."""
    photo_id: uuid.UUID = photo.id
    try:
        ready = await get_ready_derivative(session, photo, "preview", settings)
        if ready is None:
            # Queued once per photo and encoder version, however often this is asked for.
            await ensure_image_derivatives(session, photo, settings, variants=("preview",))
            await session.commit()
            return None
    except ImageEncoderUnavailable, SQLAlchemyError:
        await session.rollback()
        return None
    return ready if ready.original_asset_id == photo_id else None

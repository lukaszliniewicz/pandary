"""Make, list and stop links that show one record to somebody without an account."""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import ColumnElement, Select, delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.api.account_confirmation import audit_identity
from pandary.api.node_access import load_node
from pandary.config import Settings
from pandary.db.models import Account, Node, ShareLink, Workspace, WorkspaceMember
from pandary.dependencies import (
    AdminCsrfPrincipal,
    AdminPrincipal,
    DatabaseSession,
    PrincipalDependency,
    SettingsDependency,
)
from pandary.domain.display_titles import resolve_display_titles
from pandary.domain.share_links import (
    SUGGESTED_KEYS,
    Shareable,
    missing_choices,
    shareable_parts,
)
from pandary.media.image_derivatives import ensure_image_derivatives
from pandary.security import token_digest

router = APIRouter(tags=["sharing"])

MAX_SHARED_PHOTOS = 50
SHARE_PATH = "/shared"


class SharedBook(BaseModel):
    subtitle: str | None
    authors: list[str]
    publisher: str | None
    published: str | None
    isbn: str | None


class ShareOptionPhoto(BaseModel):
    id: uuid.UUID
    suggested: bool


class ShareOptionProperty(BaseModel):
    key: str
    display_name: str
    value_type: str
    text: str
    suggested: bool


class ShareOptions(BaseModel):
    """What a link to this record could show. Nothing else can be shared."""

    title: str | None
    kind: str
    description: str | None
    book: SharedBook | None
    photos: list[ShareOptionPhoto]
    properties: list[ShareOptionProperty]


class ShareLinkCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: bool = False
    book: bool = False
    photo_ids: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_SHARED_PHOTOS)
    property_keys: list[str] = Field(default_factory=list, max_length=200)
    days: Literal[1, 7, 30, 90] = 7


class ShareLinkView(BaseModel):
    id: uuid.UUID
    node_id: uuid.UUID
    title: str | None
    created_by: str | None
    created_at: datetime
    expires_at: datetime
    description: bool
    book: bool
    photo_count: int
    property_count: int
    opened_count: int
    last_opened_at: datetime | None


class ShareLinkCreated(BaseModel):
    link: ShareLinkView
    url: str
    """The only time the whole address is known: the server keeps a fingerprint of it."""


class ShareLinkList(BaseModel):
    items: list[ShareLinkView]


def working_links(now: datetime) -> Select[tuple[ShareLink, Node, str | None]]:
    """Links that open, each with its record and the name of whoever made it.

    The one rule for the list and for the visitor. It is checked each time, so nothing has
    to remember to stop links when a record goes or somebody may no longer share.
    """
    return (
        select(ShareLink, Node, Account.display_name)
        .join(
            Node,
            (Node.workspace_id == ShareLink.workspace_id) & (Node.id == ShareLink.node_id),
        )
        .join(Workspace, Workspace.id == ShareLink.workspace_id)
        .join(Account, Account.id == ShareLink.created_by_account_id)
        .join(
            WorkspaceMember,
            (WorkspaceMember.workspace_id == ShareLink.workspace_id)
            & (WorkspaceMember.account_id == ShareLink.created_by_account_id),
        )
        .where(
            ShareLink.expires_at > now,
            Node.archived_at.is_(None),
            Node.deleted_at.is_(None),
            Node.purged_at.is_(None),
            Workspace.is_active,
            Account.is_active,
            WorkspaceMember.role.in_(["owner", "admin"]),
            WorkspaceMember.revoked_at.is_(None),
        )
    )


async def _shareable_node(
    session: AsyncSession, workspace_id: uuid.UUID, node_id: uuid.UUID
) -> Node:
    node = await load_node(session, workspace_id, node_id)
    if node.archived_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="An archived record can't be shared."
        )
    return node


@router.get("/nodes/{node_id}/share-options", response_model=ShareOptions)
async def share_options(
    node_id: uuid.UUID,
    principal: AdminPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> ShareOptions:
    node = await _shareable_node(session, principal.workspace_id, node_id)
    parts = await shareable_parts(
        session, workspace_id=principal.workspace_id, node=node, settings=settings
    )
    return ShareOptions(
        title=parts.title,
        kind=parts.kind,
        description=parts.description,
        book=shared_book(parts),
        photos=[
            # The cover is what a record is recognised by. Any other photo is a choice.
            ShareOptionPhoto(id=photo.id, suggested=position == 0)
            for position, photo in enumerate(parts.photos)
        ],
        properties=[
            ShareOptionProperty(
                key=item.key,
                display_name=item.display_name,
                value_type=item.value_type,
                text=item.text,
                suggested=item.key in SUGGESTED_KEYS,
            )
            for item in parts.properties
        ],
    )


def shared_book(parts: Shareable) -> SharedBook | None:
    if parts.book is None:
        return None
    return SharedBook(
        subtitle=parts.book.subtitle,
        authors=parts.book.authors,
        publisher=parts.book.publisher,
        published=parts.book.published,
        isbn=parts.book.isbn,
    )


@router.post(
    "/nodes/{node_id}/share-links",
    response_model=ShareLinkCreated,
    status_code=status.HTTP_201_CREATED,
)
async def create_share_link(
    node_id: uuid.UUID,
    request: ShareLinkCreate,
    response: Response,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> ShareLinkCreated:
    node = await _shareable_node(session, principal.workspace_id, node_id)
    parts = await shareable_parts(
        session, workspace_id=principal.workspace_id, node=node, settings=settings
    )
    if (
        missing_choices(parts, photo_ids=request.photo_ids, property_keys=request.property_keys)
        or (request.description and parts.description is None)
        or (request.book and parts.book is None)
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This record changed in the meantime. Look again at what to share.",
        )
    now = datetime.now(UTC)
    await session.execute(
        delete(ShareLink).where(
            ShareLink.workspace_id == principal.workspace_id, ShareLink.expires_at <= now
        )
    )
    secret = secrets.token_urlsafe(32)
    link = ShareLink(
        id=uuid.uuid7(),
        workspace_id=principal.workspace_id,
        node_id=node.id,
        created_by_account_id=principal.account_id,
        token_hash=token_digest(secret, settings.auth_active_key),
        include_description=request.description,
        include_book=request.book,
        photo_ids=list(dict.fromkeys(request.photo_ids)),
        property_keys=list(dict.fromkeys(request.property_keys)),
        created_at=now,
        expires_at=now + timedelta(days=request.days),
        opened_count=0,
    )
    session.add(link)
    chosen = set(link.photo_ids)
    for photo in parts.photos:
        if photo.id in chosen:
            await ensure_image_derivatives(session, photo, settings, variants=("preview",))
    audit_identity(
        session,
        workspace_id=principal.workspace_id,
        actor_account_id=principal.account_id,
        device_id=principal.device_id,
        action="share_link.created",
        subject_type="node",
        subject_id=node.id,
        detail={
            "share_link_id": str(link.id),
            "expires_at": link.expires_at.isoformat(),
            "photos": len(link.photo_ids),
            "properties": link.property_keys,
        },
    )
    await session.flush()
    views = await _views(session, principal.workspace_id, ShareLink.id == link.id)
    await session.commit()
    response.headers["Cache-Control"] = "no-store"
    return ShareLinkCreated(link=views[0], url=_address(settings, secret))


def _address(settings: Settings, secret: str) -> str:
    # Browsers keep the part after "#" to themselves, so the secret reaches no server or
    # proxy log, no referrer and no preview a chat app makes of the address.
    return f"{str(settings.web_origin).rstrip('/')}{SHARE_PATH}#{secret}"


@router.get("/share-links", response_model=ShareLinkList)
async def share_links(
    principal: PrincipalDependency,
    session: DatabaseSession,
    node_id: uuid.UUID | None = None,
) -> ShareLinkList:
    """Links that work now, the one that ends first on top."""
    conditions = [] if node_id is None else [ShareLink.node_id == node_id]
    return ShareLinkList(items=await _views(session, principal.workspace_id, *conditions))


async def _views(
    session: AsyncSession, workspace_id: uuid.UUID, *conditions: ColumnElement[bool]
) -> list[ShareLinkView]:
    rows = (
        await session.execute(
            working_links(datetime.now(UTC))
            .where(ShareLink.workspace_id == workspace_id, *conditions)
            .order_by(ShareLink.expires_at, ShareLink.id)
        )
    ).all()
    titles = await resolve_display_titles(session, workspace_id, [node for _, node, _ in rows])
    return [
        ShareLinkView(
            id=link.id,
            node_id=link.node_id,
            title=titles[node.id].title,
            created_by=created_by,
            created_at=link.created_at,
            expires_at=link.expires_at,
            description=link.include_description,
            book=link.include_book,
            photo_count=len(link.photo_ids),
            property_count=len(link.property_keys),
            opened_count=link.opened_count,
            last_opened_at=link.last_opened_at,
        )
        for link, node, created_by in rows
    ]


@router.delete("/share-links/{link_id}", status_code=status.HTTP_204_NO_CONTENT)
async def stop_share_link(
    link_id: uuid.UUID,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> None:
    node_id = await session.scalar(
        delete(ShareLink)
        .where(ShareLink.id == link_id, ShareLink.workspace_id == principal.workspace_id)
        .returning(ShareLink.node_id)
    )
    if node_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="This link has already ended."
        )
    audit_identity(
        session,
        workspace_id=principal.workspace_id,
        actor_account_id=principal.account_id,
        device_id=principal.device_id,
        action="share_link.stopped",
        subject_type="node",
        subject_id=node_id,
        detail={"share_link_id": str(link_id)},
    )
    await session.commit()

"""Authenticated, lease-based passive processing queue."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy import select

from pandary.api.passive_models import (
    PassiveClaimRequest,
    PassiveClaimView,
    PassiveLeaseRequest,
    PassiveReleaseRequest,
    PassiveState,
    PassiveSubmitReceipt,
    PassiveSubmitRequest,
    PassiveWorkPage,
    PassiveWorkView,
    _receipt,
    _view,
)
from pandary.db.models.passive import PassiveWorkItem
from pandary.dependencies import CsrfPrincipal, DatabaseSession, PrincipalDependency
from pandary.processing.passive_queue import (
    MAX_RESULT_BYTES as MAX_RESULT_BYTES,
)
from pandary.processing.passive_queue import (
    _conflict as _conflict,
)
from pandary.processing.passive_queue import (
    _locked_run_and_item,
    _require_active_lease,
    _require_live_wait,
    claim_items,
    submit_item,
)
from pandary.processing.passive_queue import (
    _result_payload_and_digest as _result_payload_and_digest,
)

router = APIRouter(prefix="/passive-work", tags=["passive processing"])


@router.get("", response_model=PassiveWorkPage)
async def list_passive_work(
    principal: PrincipalDependency,
    session: DatabaseSession,
    run_id: uuid.UUID | None = None,
    state: PassiveState | None = None,
    limit: int = Query(default=100, ge=1, le=100),
) -> PassiveWorkPage:
    statement = select(PassiveWorkItem).where(
        PassiveWorkItem.workspace_id == principal.workspace_id
    )
    if run_id is not None:
        statement = statement.where(PassiveWorkItem.run_id == run_id)
    if state is not None:
        statement = statement.where(PassiveWorkItem.state == state)
    items = (
        await session.scalars(
            statement.order_by(PassiveWorkItem.created_at, PassiveWorkItem.id).limit(limit)
        )
    ).all()
    return PassiveWorkPage(items=[_view(item) for item in items])


@router.get("/{item_id}", response_model=PassiveWorkView)
async def get_passive_work(
    item_id: uuid.UUID,
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> PassiveWorkView:
    item = await session.scalar(
        select(PassiveWorkItem).where(
            PassiveWorkItem.id == item_id,
            PassiveWorkItem.workspace_id == principal.workspace_id,
        )
    )
    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Passive work item not found"
        )
    return _view(item, include_packet=True)


@router.post(
    "/claim", response_model=PassiveClaimView, responses={204: {"description": "No claimable work"}}
)
async def claim_passive_work(
    request: PassiveClaimRequest,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> PassiveClaimView | Response:
    items = await claim_items(
        session,
        workspace_id=principal.workspace_id,
        account_id=principal.account_id,
        client_id=request.client_id,
        lease_seconds=request.lease_seconds,
        run_id=request.run_id,
        limit=1,
    )
    if not items:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    item = items[0]
    assert item.claim_token is not None
    await session.commit()
    await session.refresh(item)
    return PassiveClaimView(item=_view(item, include_packet=True), claim_token=item.claim_token)


@router.post("/{item_id}/renew", response_model=PassiveClaimView)
async def renew_passive_work(
    item_id: uuid.UUID,
    request: PassiveLeaseRequest,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> PassiveClaimView:
    run, item = await _locked_run_and_item(
        session, workspace_id=principal.workspace_id, item_id=item_id
    )
    now = datetime.now(UTC)
    _require_active_lease(
        item, account_id=principal.account_id, claim_token=request.claim_token, now=now
    )
    await _require_live_wait(session, run=run, item=item)
    item.lease_until = now + timedelta(seconds=request.lease_seconds)
    await session.commit()
    await session.refresh(item)
    return PassiveClaimView(item=_view(item), claim_token=request.claim_token)


@router.post("/{item_id}/release", response_model=PassiveWorkView)
async def release_passive_work(
    item_id: uuid.UUID,
    request: PassiveReleaseRequest,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> PassiveWorkView:
    run, item = await _locked_run_and_item(
        session, workspace_id=principal.workspace_id, item_id=item_id
    )
    _require_active_lease(
        item,
        account_id=principal.account_id,
        claim_token=request.claim_token,
        now=datetime.now(UTC),
    )
    await _require_live_wait(session, run=run, item=item)
    item.state = "pending"
    item.claim_token = None
    item.claimed_by_account_id = None
    item.client_id = None
    item.lease_until = None
    await session.commit()
    await session.refresh(item)
    return _view(item)


@router.post("/{item_id}/submit", response_model=PassiveSubmitReceipt)
async def submit_passive_work(
    item_id: uuid.UUID,
    request: PassiveSubmitRequest,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> PassiveSubmitReceipt:
    item = await submit_item(
        session,
        workspace_id=principal.workspace_id,
        account_id=principal.account_id,
        item_id=item_id,
        claim_token=request.claim_token,
        result=request.result,
    )
    await session.commit()
    return _receipt(item)

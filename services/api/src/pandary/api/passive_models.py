"""Wire models and projections for passive work."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, cast

from pydantic import BaseModel, Field, model_validator

from pandary.db.models.passive import PassiveWorkItem

PassiveState = Literal["pending", "claimed", "submitted", "consumed"]


class PassiveWorkView(BaseModel):
    id: uuid.UUID
    run_id: uuid.UUID
    stage_run_id: uuid.UUID
    state: PassiveState
    lease_until: datetime | None
    attempts: int
    created_at: datetime
    updated_at: datetime
    packet: dict[str, Any] | None = None


class PassiveWorkPage(BaseModel):
    items: list[PassiveWorkView]


class PassiveClaimRequest(BaseModel):
    client_id: str = Field(min_length=1, max_length=160)
    lease_seconds: int = Field(default=300, ge=30, le=1800)
    run_id: uuid.UUID | None = None


class PassiveLeaseRequest(BaseModel):
    claim_token: uuid.UUID
    lease_seconds: int = Field(default=300, ge=30, le=1800)


class PassiveReleaseRequest(BaseModel):
    claim_token: uuid.UUID


class PassiveSubmitRequest(BaseModel):
    claim_token: uuid.UUID
    result: dict[str, Any]


class PassiveClaimView(BaseModel):
    item: PassiveWorkView
    claim_token: uuid.UUID


class PassiveSubmitReceipt(BaseModel):
    id: uuid.UUID
    run_id: uuid.UUID
    stage_run_id: uuid.UUID
    state: PassiveState
    accepted_for_worker_validation: bool = True


class PassiveBatchClaimRequest(PassiveClaimRequest):
    limit: int = Field(default=4, ge=1, le=8)
    operation_id: uuid.UUID


class PassiveBatchClaimReceipt(BaseModel):
    items: list[PassiveClaimView]
    operation_id: uuid.UUID


class PassiveBatchSubmitItem(BaseModel):
    item_id: uuid.UUID
    claim_token: uuid.UUID
    result: dict[str, Any]


class PassiveBatchSubmitRequest(BaseModel):
    items: list[PassiveBatchSubmitItem] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def unique_item_ids(self) -> PassiveBatchSubmitRequest:
        if len({item.item_id for item in self.items}) != len(self.items):
            raise ValueError("Duplicate passive item IDs")
        return self


class PassiveBatchSubmitOutcome(BaseModel):
    item_id: uuid.UUID
    status: Literal["submitted", "error"]
    http_status: int
    receipt: PassiveSubmitReceipt | None = None
    detail: str | None = None


class PassiveBatchSubmitReceipt(BaseModel):
    items: list[PassiveBatchSubmitOutcome]


class PassiveBatchStatusRequest(BaseModel):
    item_ids: list[uuid.UUID] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def unique_item_ids(self) -> PassiveBatchStatusRequest:
        if len(set(self.item_ids)) != len(self.item_ids):
            raise ValueError("Duplicate passive item IDs")
        return self


class PassiveBatchStatusItem(BaseModel):
    item_id: uuid.UUID
    run_id: uuid.UUID
    stage_run_id: uuid.UUID
    state: PassiveState
    run_state: str
    stage_state: str
    node_id: uuid.UUID | None
    validation_summary: dict[str, Any]
    failure_code: str | None = None
    failure_detail: str | None = None


class PassiveBatchStatusError(BaseModel):
    item_id: uuid.UUID
    status: Literal["error"] = "error"
    http_status: Literal[404] = 404
    detail: Literal["Passive work item not found"] = "Passive work item not found"


class PassiveBatchStatusReceipt(BaseModel):
    items: list[PassiveBatchStatusItem | PassiveBatchStatusError]


def _view(item: PassiveWorkItem, *, include_packet: bool = False) -> PassiveWorkView:
    return PassiveWorkView(
        id=item.id,
        run_id=item.run_id,
        stage_run_id=item.stage_run_id,
        state=cast(PassiveState, item.state),
        lease_until=item.lease_until,
        attempts=item.claim_attempts,
        created_at=item.created_at,
        updated_at=item.updated_at,
        packet=item.packet if include_packet else None,
    )


def _receipt(item: PassiveWorkItem) -> PassiveSubmitReceipt:
    return PassiveSubmitReceipt(
        id=item.id,
        run_id=item.run_id,
        stage_run_id=item.stage_run_id,
        state=cast(PassiveState, item.state),
    )

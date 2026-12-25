from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal, cast

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from pandary.api.conflicts import assert_expected_version
from pandary.db.models import (
    AuditEvent,
    LabelTemplateRevision,
    PrintAgent,
    PrinterMediaProfile,
    PrinterProfile,
    PrintingPolicy,
)
from pandary.dependencies import AdminCsrfPrincipal, DatabaseSession, PrincipalDependency
from pandary.printers.templates import (
    DEFAULT_TEMPLATE_KEY,
    DEFAULT_TEMPLATE_REVISION,
    default_printing_policy_id,
)
from pandary_printer_catalog import load_catalog

media_router = APIRouter(prefix="/printer-media", tags=["printing"])
profiles_router = APIRouter(prefix="/printer-profiles", tags=["printing"])
templates_router = APIRouter(prefix="/label-templates", tags=["printing"])
policy_router = APIRouter(prefix="/printing-policy", tags=["printing"])
configuration_router = APIRouter(prefix="/printing-configuration", tags=["printing"])

MediaType = Literal["continuous", "die_cut"]
MediaShape = Literal["rectangle", "round"]
MediaRotation = Literal["auto", "none", "rotate_90"]
LayoutFamily = Literal["adaptive", "compact", "standard", "large"]
BarcodeFormat = Literal["qr", "code128", "data_matrix", "none"]
LabelOrientation = Literal["auto", "portrait", "landscape"]
CreatePrintMode = Literal["ask", "queue", "never"]


class PrinterMediaCreate(BaseModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid7)
    stable_key: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$", min_length=1, max_length=160)
    display_name: str = Field(min_length=1, max_length=160)
    media_type: MediaType
    shape: MediaShape = "rectangle"
    width_mm: float = Field(gt=0, le=1000)
    height_mm: float | None = Field(default=None, gt=0, le=2000)
    gap_mm: float = Field(default=0, ge=0, le=100)
    preferred_rotation: MediaRotation = "auto"
    source_catalog_key: str | None = Field(default=None, max_length=240)


class PrinterMediaPatch(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=160)
    width_mm: float | None = Field(default=None, gt=0, le=1000)
    height_mm: float | None = Field(default=None, gt=0, le=2000)
    gap_mm: float | None = Field(default=None, ge=0, le=100)

    @model_validator(mode="after")
    def require_editable_field(self) -> PrinterMediaPatch:
        if not self.model_fields_set:
            raise ValueError("At least one field is required")
        for name in ("display_name", "width_mm", "gap_mm"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class PrinterMediaView(BaseModel):
    id: uuid.UUID
    stable_key: str
    display_name: str
    media_type: str
    shape: str
    width_mm: float
    height_mm: float | None
    gap_mm: float
    preferred_rotation: str
    source_catalog_key: str | None
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime


class PrinterMediaCatalogue(BaseModel):
    built_in: list[dict[str, Any]]
    custom: list[PrinterMediaView]


class LabelCodeSpecification(BaseModel):
    format: BarcodeFormat = "qr"
    payload: Literal["label_token", "human_code"] = "label_token"
    error_correction: Literal["L", "M", "Q", "H"] = "Q"
    quiet_zone_modules: int = Field(default=4, ge=0, le=8)
    minimum_module_dots: int = Field(default=2, ge=1, le=8)
    preferred_module_dots: int = Field(default=3, ge=1, le=12)


class LabelFieldSpecification(BaseModel):
    human_code: bool = True
    code: bool = True
    name: bool = True
    kind: bool = True
    breadcrumb: bool = False


class LabelTemplateSpecification(BaseModel):
    schema_version: Literal[1] = 1
    layout: LayoutFamily = "adaptive"
    code: LabelCodeSpecification = Field(default_factory=LabelCodeSpecification)
    fields: LabelFieldSpecification = Field(default_factory=LabelFieldSpecification)
    margins_mm: float = Field(default=1.0, ge=0, le=20)
    orientation: LabelOrientation = "auto"


class LabelTemplateCreate(BaseModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid7)
    stable_key: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$", min_length=1, max_length=160)
    display_name: str = Field(min_length=1, max_length=160)
    specification: LabelTemplateSpecification
    activate: bool = True


class LabelTemplateView(BaseModel):
    id: uuid.UUID
    stable_key: str
    revision: int
    display_name: str
    layout_family: str
    specification: dict[str, Any]
    lifecycle_state: str
    activated_at: datetime | None
    retired_at: datetime | None
    created_at: datetime


class PrinterProfileCreate(BaseModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid7)
    display_name: str = Field(min_length=1, max_length=160)
    catalog_model_key: str = Field(min_length=1, max_length=240)
    media_profile_id: uuid.UUID | None = None
    catalog_media_key: str | None = Field(default=None, max_length=240)
    assigned_agent_id: uuid.UUID | None = None
    default_template_key: str = Field(default=DEFAULT_TEMPLATE_KEY, min_length=1, max_length=160)
    default_template_revision: int = Field(default=DEFAULT_TEMPLATE_REVISION, ge=1)
    setting_overrides: dict[str, object] = Field(default_factory=dict)


class PrinterProfilePatch(BaseModel):
    expected_version: int = Field(ge=1)
    display_name: str | None = Field(default=None, min_length=1, max_length=160)
    catalog_model_key: str | None = Field(default=None, min_length=1, max_length=240)
    media_profile_id: uuid.UUID | None = None
    catalog_media_key: str | None = Field(default=None, max_length=240)
    assigned_agent_id: uuid.UUID | None = None
    default_template_key: str | None = Field(default=None, min_length=1, max_length=160)
    default_template_revision: int | None = Field(default=None, ge=1)
    setting_overrides: dict[str, object] | None = None


class PrinterProfileView(BaseModel):
    id: uuid.UUID
    display_name: str
    catalog_model_key: str
    catalog_revision: str
    media_profile_id: uuid.UUID | None
    catalog_media_key: str | None
    assigned_agent_id: uuid.UUID | None
    default_template_key: str
    default_template_revision: int
    setting_overrides: dict[str, Any]
    version: int
    lifecycle_state: str
    last_test_status: str
    last_tested_at: datetime | None
    created_at: datetime
    updated_at: datetime


class PrintingPolicyUpdate(BaseModel):
    expected_version: int = Field(ge=1)
    default_profile_id: uuid.UUID | None = None
    default_template_key: str = Field(min_length=1, max_length=160)
    default_template_revision: int = Field(ge=1)
    on_label_create: CreatePrintMode
    default_copies: int = Field(ge=1, le=100)


class PrintingPolicyView(BaseModel):
    id: uuid.UUID
    default_profile_id: uuid.UUID | None
    default_template_key: str
    default_template_revision: int
    on_label_create: str
    default_copies: int
    version: int
    created_at: datetime
    updated_at: datetime


class PrintingConfigurationView(BaseModel):
    schema_version: Literal[1] = 1
    catalog_revision: str
    custom_media: list[PrinterMediaView]
    templates: list[LabelTemplateView]
    profiles: list[PrinterProfileView]
    policy: PrintingPolicyView


def _audit(
    session: DatabaseSession,
    *,
    principal: PrincipalDependency,
    action: str,
    subject_type: str,
    subject_id: uuid.UUID,
    detail: dict[str, object],
) -> None:
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            action=action,
            subject_type=subject_type,
            subject_id=subject_id,
            detail=detail,
            occurred_at=datetime.now(UTC),
        )
    )


def _media_view(value: PrinterMediaProfile) -> PrinterMediaView:
    return PrinterMediaView(
        id=value.id,
        stable_key=value.stable_key,
        display_name=value.display_name,
        media_type=value.media_type,
        shape=value.shape,
        width_mm=float(value.width_mm),
        height_mm=None if value.height_mm is None else float(value.height_mm),
        gap_mm=float(value.gap_mm),
        preferred_rotation=value.preferred_rotation,
        source_catalog_key=value.source_catalog_key,
        archived_at=value.archived_at,
        created_at=value.created_at,
        updated_at=value.updated_at,
    )


def _template_view(value: LabelTemplateRevision) -> LabelTemplateView:
    return LabelTemplateView(
        id=value.id,
        stable_key=value.stable_key,
        revision=value.revision,
        display_name=value.display_name,
        layout_family=value.layout_family,
        specification=value.specification,
        lifecycle_state=value.lifecycle_state,
        activated_at=value.activated_at,
        retired_at=value.retired_at,
        created_at=value.created_at,
    )


def _profile_view(value: PrinterProfile) -> PrinterProfileView:
    return PrinterProfileView(
        id=value.id,
        display_name=value.display_name,
        catalog_model_key=value.catalog_model_key,
        catalog_revision=value.catalog_revision,
        media_profile_id=value.media_profile_id,
        catalog_media_key=value.catalog_media_key,
        assigned_agent_id=value.assigned_agent_id,
        default_template_key=value.default_template_key,
        default_template_revision=value.default_template_revision,
        setting_overrides=value.setting_overrides,
        version=value.version,
        lifecycle_state=value.lifecycle_state,
        last_test_status=value.last_test_status,
        last_tested_at=value.last_tested_at,
        created_at=value.created_at,
        updated_at=value.updated_at,
    )


def _policy_view(value: PrintingPolicy) -> PrintingPolicyView:
    return PrintingPolicyView(
        id=value.id,
        default_profile_id=value.default_profile_id,
        default_template_key=value.default_template_key,
        default_template_revision=value.default_template_revision,
        on_label_create=value.on_label_create,
        default_copies=value.default_copies,
        version=value.version,
        created_at=value.created_at,
        updated_at=value.updated_at,
    )


def _catalog_model(model_key: str) -> dict[str, Any]:
    catalogue = load_catalog()
    model = next(
        (value for value in catalogue["models"] if value["key"] == model_key),
        None,
    )
    if model is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Printer model is not present in the pinned catalogue",
        )
    return cast(dict[str, Any], model)


def _validate_setting_overrides(model: Mapping[str, Any], values: dict[str, object]) -> None:
    capabilities = model.get("capabilities") or {}
    for key, value in values.items():
        capability = capabilities.get(key)
        if not isinstance(capability, Mapping) or not capability.get("available"):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"{model['display_name']} does not expose the {key!r} setting",
            )
        if key == "paper_mode":
            allowed = {str(item) for item in capability.get("values") or []}
            if not isinstance(value, str) or value not in allowed:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Paper mode is not supported by this printer",
                )
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Printer setting {key!r} must be numeric",
            )
        minimum = capability.get("min")
        maximum = capability.get("max")
        if (minimum is not None and value < minimum) or (maximum is not None and value > maximum):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Printer setting {key!r} is outside the model's safe range",
            )


async def _load_media(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
    media_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> PrinterMediaProfile:
    query = select(PrinterMediaProfile).where(
        PrinterMediaProfile.id == media_id,
        PrinterMediaProfile.workspace_id == workspace_id,
        PrinterMediaProfile.archived_at.is_(None),
    )
    if for_update:
        query = query.with_for_update()
    value = await session.scalar(query)
    if value is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media profile not found")
    return value


async def _load_media_for_lifecycle(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
    media_id: uuid.UUID,
) -> PrinterMediaProfile:
    value = await session.scalar(
        select(PrinterMediaProfile)
        .where(
            PrinterMediaProfile.id == media_id,
            PrinterMediaProfile.workspace_id == workspace_id,
        )
        .with_for_update()
    )
    if value is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media profile not found")
    return value


async def _lock_template_lifecycle(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
) -> None:
    """Serialize revision creation and lifecycle changes for a workspace's templates."""

    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 14))"),
        {"key": f"label-template-lifecycle:{workspace_id}"},
    )


async def _load_template_revisions(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
    stable_key: str,
    *,
    for_update: bool = False,
) -> list[LabelTemplateRevision]:
    query = (
        select(LabelTemplateRevision)
        .where(
            LabelTemplateRevision.workspace_id == workspace_id,
            LabelTemplateRevision.stable_key == stable_key,
        )
        .order_by(LabelTemplateRevision.revision)
    )
    if for_update:
        query = query.with_for_update()
    values = list(await session.scalars(query))
    if not values:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Label template not found"
        )
    return values


async def _load_template(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
    stable_key: str,
    revision: int,
) -> LabelTemplateRevision:
    value = await session.scalar(
        select(LabelTemplateRevision).where(
            LabelTemplateRevision.workspace_id == workspace_id,
            LabelTemplateRevision.stable_key == stable_key,
            LabelTemplateRevision.revision == revision,
            LabelTemplateRevision.lifecycle_state == "active",
        )
    )
    if value is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Active label template revision not found",
        )
    return value


async def _load_agent(
    session: DatabaseSession, workspace_id: uuid.UUID, agent_id: uuid.UUID
) -> PrintAgent:
    value = await session.scalar(
        select(PrintAgent).where(
            PrintAgent.id == agent_id,
            PrintAgent.workspace_id == workspace_id,
            PrintAgent.revoked_at.is_(None),
        )
    )
    if value is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Print agent not found")
    return value


async def _load_profile(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
    profile_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> PrinterProfile:
    query = select(PrinterProfile).where(
        PrinterProfile.id == profile_id,
        PrinterProfile.workspace_id == workspace_id,
    )
    if for_update:
        query = query.with_for_update()
    value = await session.scalar(query)
    if value is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Printer profile not found"
        )
    return value


async def _validate_profile_references(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    model: Mapping[str, Any],
    media_profile_id: uuid.UUID | None,
    catalog_media_key: str | None,
    assigned_agent_id: uuid.UUID | None,
    template_key: str,
    template_revision: int,
) -> None:
    if media_profile_id is not None and catalog_media_key is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Choose either built-in or custom media, not both",
        )
    if media_profile_id is not None:
        await _load_media(session, workspace_id, media_profile_id, for_update=True)
    if catalog_media_key is not None:
        available = {str(value["key"]) for value in load_catalog()["media_presets"]}
        if catalog_media_key not in available:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Built-in media preset is not present in the pinned catalogue",
            )
        compatible = {str(value) for value in model.get("media_preset_keys") or []}
        if compatible and catalog_media_key not in compatible:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Built-in media preset does not belong to this printer vendor",
            )
    if assigned_agent_id is not None:
        await _load_agent(session, workspace_id, assigned_agent_id)
    # Retiring a template takes this lock before it looks for printers that use it.
    await _lock_template_lifecycle(session, workspace_id)
    await _load_template(session, workspace_id, template_key, template_revision)


@media_router.get("", response_model=PrinterMediaCatalogue)
async def list_printer_media(
    principal: PrincipalDependency,
    session: DatabaseSession,
    include_archived: bool = False,
) -> PrinterMediaCatalogue:
    query = select(PrinterMediaProfile).where(
        PrinterMediaProfile.workspace_id == principal.workspace_id
    )
    if not include_archived:
        query = query.where(PrinterMediaProfile.archived_at.is_(None))
    custom = list(await session.scalars(query.order_by(PrinterMediaProfile.display_name)))
    return PrinterMediaCatalogue(
        built_in=load_catalog()["media_presets"],
        custom=[_media_view(value) for value in custom],
    )


@media_router.post("", response_model=PrinterMediaView, status_code=status.HTTP_201_CREATED)
async def create_printer_media(
    request: PrinterMediaCreate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> PrinterMediaView:
    value = PrinterMediaProfile(
        id=request.id,
        workspace_id=principal.workspace_id,
        stable_key=request.stable_key,
        display_name=request.display_name.strip(),
        media_type=request.media_type,
        shape=request.shape,
        width_mm=request.width_mm,
        height_mm=request.height_mm,
        gap_mm=request.gap_mm,
        preferred_rotation=request.preferred_rotation,
        source_catalog_key=request.source_catalog_key,
    )
    session.add(value)
    _audit(
        session,
        principal=principal,
        action="printer_media.created",
        subject_type="printer_media",
        subject_id=value.id,
        detail={"stable_key": value.stable_key},
    )
    try:
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Media profile ID or key is already in use",
        ) from error
    await session.refresh(value)
    return _media_view(value)


@media_router.patch("/{media_id}", response_model=PrinterMediaView)
async def update_printer_media(
    media_id: uuid.UUID,
    request: PrinterMediaPatch,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> PrinterMediaView:
    value = await _load_media_for_lifecycle(session, principal.workspace_id, media_id)
    if value.archived_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "media_archived",
                "message": "Restore this label stock first, then edit it.",
            },
        )
    changed = request.model_fields_set
    if request.display_name is not None:
        value.display_name = request.display_name.strip()
    if request.width_mm is not None:
        value.width_mm = Decimal(str(request.width_mm))
    if "height_mm" in changed:
        value.height_mm = None if request.height_mm is None else Decimal(str(request.height_mm))
    if request.gap_mm is not None:
        value.gap_mm = Decimal(str(request.gap_mm))
    _audit(
        session,
        principal=principal,
        action="printer_media.updated",
        subject_type="printer_media",
        subject_id=value.id,
        detail={"stable_key": value.stable_key, "changed_fields": sorted(changed)},
    )
    await session.commit()
    await session.refresh(value)
    return _media_view(value)


@media_router.post("/{media_id}/archive", response_model=PrinterMediaView)
async def archive_printer_media(
    media_id: uuid.UUID,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> PrinterMediaView:
    value = await _load_media_for_lifecycle(session, principal.workspace_id, media_id)
    if value.archived_at is not None:
        return _media_view(value)
    users = list(
        await session.scalars(
            select(PrinterProfile)
            .where(
                PrinterProfile.workspace_id == principal.workspace_id,
                PrinterProfile.media_profile_id == media_id,
                PrinterProfile.lifecycle_state != "retired",
            )
            .order_by(PrinterProfile.display_name)
        )
    )
    if users:
        names = ", ".join(user.display_name for user in users)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "media_in_use",
                "message": (
                    f"This label stock is still used by {names}. "
                    "Retire those printers or assign different stock first."
                ),
            },
        )
    value.archived_at = datetime.now(UTC)
    _audit(
        session,
        principal=principal,
        action="printer_media.archived",
        subject_type="printer_media",
        subject_id=value.id,
        detail={"stable_key": value.stable_key},
    )
    await session.commit()
    await session.refresh(value)
    return _media_view(value)


@media_router.post("/{media_id}/restore", response_model=PrinterMediaView)
async def restore_printer_media(
    media_id: uuid.UUID,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> PrinterMediaView:
    value = await _load_media_for_lifecycle(session, principal.workspace_id, media_id)
    if value.archived_at is None:
        return _media_view(value)
    value.archived_at = None
    _audit(
        session,
        principal=principal,
        action="printer_media.restored",
        subject_type="printer_media",
        subject_id=value.id,
        detail={"stable_key": value.stable_key},
    )
    await session.commit()
    await session.refresh(value)
    return _media_view(value)


@templates_router.get("", response_model=list[LabelTemplateView])
async def list_label_templates(
    principal: PrincipalDependency,
    session: DatabaseSession,
    include_retired: bool = False,
) -> list[LabelTemplateView]:
    query = select(LabelTemplateRevision).where(
        LabelTemplateRevision.workspace_id == principal.workspace_id
    )
    if not include_retired:
        query = query.where(LabelTemplateRevision.lifecycle_state != "retired")
    values = list(
        await session.scalars(
            query.order_by(
                LabelTemplateRevision.stable_key,
                LabelTemplateRevision.revision.desc(),
            )
        )
    )
    return [_template_view(value) for value in values]


@templates_router.post("", response_model=LabelTemplateView, status_code=status.HTTP_201_CREATED)
async def create_label_template_revision(
    request: LabelTemplateCreate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> LabelTemplateView:
    await _lock_template_lifecycle(session, principal.workspace_id)
    latest = await session.scalar(
        select(func.max(LabelTemplateRevision.revision)).where(
            LabelTemplateRevision.workspace_id == principal.workspace_id,
            LabelTemplateRevision.stable_key == request.stable_key,
        )
    )
    revision = int(latest or 0) + 1
    value = LabelTemplateRevision(
        id=request.id,
        workspace_id=principal.workspace_id,
        stable_key=request.stable_key,
        revision=revision,
        display_name=request.display_name.strip(),
        layout_family=request.specification.layout,
        specification=request.specification.model_dump(mode="json"),
        lifecycle_state="active" if request.activate else "draft",
        activated_at=datetime.now(UTC) if request.activate else None,
    )
    session.add(value)
    _audit(
        session,
        principal=principal,
        action="label_template.created",
        subject_type="label_template",
        subject_id=value.id,
        detail={"stable_key": value.stable_key, "revision": value.revision},
    )
    try:
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Template revision changed concurrently; retry from the latest revision",
        ) from error
    await session.refresh(value)
    return _template_view(value)


@templates_router.post("/{stable_key}/retire", response_model=list[LabelTemplateView])
async def retire_label_template(
    stable_key: str,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> list[LabelTemplateView]:
    await _lock_template_lifecycle(session, principal.workspace_id)
    revisions = await _load_template_revisions(
        session, principal.workspace_id, stable_key, for_update=True
    )
    active = [revision for revision in revisions if revision.lifecycle_state == "active"]
    if not active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "template_not_active",
                "message": "This label template is already retired.",
            },
        )
    other_active = await session.scalar(
        select(func.count(func.distinct(LabelTemplateRevision.stable_key))).where(
            LabelTemplateRevision.workspace_id == principal.workspace_id,
            LabelTemplateRevision.lifecycle_state == "active",
            LabelTemplateRevision.stable_key != stable_key,
        )
    )
    if not other_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "last_active_template",
                "message": (
                    "Create or restore another label template first; "
                    "at least one active template is needed."
                ),
            },
        )
    policy = await session.scalar(
        select(PrintingPolicy)
        .where(PrintingPolicy.workspace_id == principal.workspace_id)
        .with_for_update()
    )
    if policy is not None and policy.default_template_key == stable_key:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "default_template_in_use",
                "message": "Choose another default label template first, then retire this one.",
            },
        )
    users = list(
        await session.scalars(
            select(PrinterProfile)
            .where(
                PrinterProfile.workspace_id == principal.workspace_id,
                PrinterProfile.default_template_key == stable_key,
                PrinterProfile.lifecycle_state != "retired",
            )
            .order_by(PrinterProfile.display_name)
        )
    )
    if users:
        names = ", ".join(user.display_name for user in users)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "template_in_use",
                "message": (
                    f"This label template is still used by {names}. "
                    "Choose another template for those printers first."
                ),
            },
        )
    now = datetime.now(UTC)
    for revision in active:
        revision.lifecycle_state = "retired"
        revision.retired_at = now
    _audit(
        session,
        principal=principal,
        action="label_template.retired",
        subject_type="label_template",
        subject_id=active[-1].id,
        detail={
            "stable_key": stable_key,
            "retired_revisions": [revision.revision for revision in active],
        },
    )
    await session.commit()
    return [_template_view(revision) for revision in revisions]


@templates_router.post("/{stable_key}/restore", response_model=list[LabelTemplateView])
async def restore_label_template(
    stable_key: str,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> list[LabelTemplateView]:
    await _lock_template_lifecycle(session, principal.workspace_id)
    revisions = await _load_template_revisions(
        session, principal.workspace_id, stable_key, for_update=True
    )
    if any(revision.lifecycle_state == "active" for revision in revisions):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "template_not_retired",
                "message": "This label template is already active.",
            },
        )
    retired = [revision for revision in revisions if revision.lifecycle_state == "retired"]
    if not retired:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "template_not_retired",
                "message": "This label template has no retired revision to restore.",
            },
        )
    retirement_times = [
        revision.retired_at for revision in retired if revision.retired_at is not None
    ]
    if retirement_times:
        last_retired_at = max(retirement_times)
        restoring = [revision for revision in retired if revision.retired_at == last_retired_at]
    else:
        restoring = [max(retired, key=lambda revision: revision.revision)]
    now = datetime.now(UTC)
    for revision in restoring:
        revision.lifecycle_state = "active"
        revision.retired_at = None
        revision.activated_at = now
    _audit(
        session,
        principal=principal,
        action="label_template.restored",
        subject_type="label_template",
        subject_id=max(restoring, key=lambda revision: revision.revision).id,
        detail={
            "stable_key": stable_key,
            "revisions": sorted(revision.revision for revision in restoring),
        },
    )
    await session.commit()
    return [_template_view(revision) for revision in revisions]


@profiles_router.get("", response_model=list[PrinterProfileView])
async def list_printer_profiles(
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> list[PrinterProfileView]:
    values = list(
        await session.scalars(
            select(PrinterProfile)
            .where(PrinterProfile.workspace_id == principal.workspace_id)
            .order_by(PrinterProfile.lifecycle_state, PrinterProfile.display_name)
        )
    )
    return [_profile_view(value) for value in values]


@profiles_router.post("", response_model=PrinterProfileView, status_code=status.HTTP_201_CREATED)
async def create_printer_profile(
    request: PrinterProfileCreate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> PrinterProfileView:
    model = _catalog_model(request.catalog_model_key)
    _validate_setting_overrides(model, request.setting_overrides)
    await _validate_profile_references(
        session,
        workspace_id=principal.workspace_id,
        model=model,
        media_profile_id=request.media_profile_id,
        catalog_media_key=request.catalog_media_key,
        assigned_agent_id=request.assigned_agent_id,
        template_key=request.default_template_key,
        template_revision=request.default_template_revision,
    )
    value = PrinterProfile(
        id=request.id,
        workspace_id=principal.workspace_id,
        display_name=request.display_name.strip(),
        catalog_model_key=request.catalog_model_key,
        catalog_revision=str(load_catalog()["catalog_revision"]),
        media_profile_id=request.media_profile_id,
        catalog_media_key=request.catalog_media_key,
        assigned_agent_id=request.assigned_agent_id,
        default_template_key=request.default_template_key,
        default_template_revision=request.default_template_revision,
        setting_overrides=request.setting_overrides,
        version=1,
        lifecycle_state="active",
        last_test_status="untested",
    )
    session.add(value)
    _audit(
        session,
        principal=principal,
        action="printer_profile.created",
        subject_type="printer_profile",
        subject_id=value.id,
        detail={"catalog_model_key": value.catalog_model_key},
    )
    try:
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Printer profile ID is already in use",
        ) from error
    await session.refresh(value)
    return _profile_view(value)


@profiles_router.patch("/{profile_id}", response_model=PrinterProfileView)
async def update_printer_profile(
    profile_id: uuid.UUID,
    request: PrinterProfilePatch,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> PrinterProfileView:
    value = await _load_profile(session, principal.workspace_id, profile_id, for_update=True)
    assert_expected_version(
        current_version=value.version,
        expected_version=request.expected_version,
    )
    changed = request.model_fields_set - {"expected_version"}
    model_key = request.catalog_model_key or value.catalog_model_key
    model = _catalog_model(model_key)
    media_profile_id = (
        request.media_profile_id if "media_profile_id" in changed else value.media_profile_id
    )
    catalog_media_key = (
        request.catalog_media_key if "catalog_media_key" in changed else value.catalog_media_key
    )
    assigned_agent_id = (
        request.assigned_agent_id if "assigned_agent_id" in changed else value.assigned_agent_id
    )
    template_key = request.default_template_key or value.default_template_key
    template_revision = request.default_template_revision or value.default_template_revision
    overrides = (
        request.setting_overrides or {}
        if "setting_overrides" in changed
        else value.setting_overrides
    )
    _validate_setting_overrides(model, overrides)
    await _validate_profile_references(
        session,
        workspace_id=principal.workspace_id,
        model=model,
        media_profile_id=media_profile_id,
        catalog_media_key=catalog_media_key,
        assigned_agent_id=assigned_agent_id,
        template_key=template_key,
        template_revision=template_revision,
    )
    if request.display_name is not None:
        value.display_name = request.display_name.strip()
    value.catalog_model_key = model_key
    value.catalog_revision = str(load_catalog()["catalog_revision"])
    value.media_profile_id = media_profile_id
    value.catalog_media_key = catalog_media_key
    value.assigned_agent_id = assigned_agent_id
    value.default_template_key = template_key
    value.default_template_revision = template_revision
    value.setting_overrides = overrides
    value.version += 1
    _audit(
        session,
        principal=principal,
        action="printer_profile.updated",
        subject_type="printer_profile",
        subject_id=value.id,
        detail={"changed_fields": sorted(changed), "version": value.version},
    )
    await session.commit()
    await session.refresh(value)
    return _profile_view(value)


@profiles_router.post("/{profile_id}/retire", response_model=PrinterProfileView)
async def retire_printer_profile(
    profile_id: uuid.UUID,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> PrinterProfileView:
    value = await _load_profile(session, principal.workspace_id, profile_id, for_update=True)
    policy = await session.scalar(
        select(PrintingPolicy)
        .where(PrintingPolicy.workspace_id == principal.workspace_id)
        .with_for_update()
    )
    if policy is not None and policy.default_profile_id == profile_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "default_profile_in_use",
                "message": "Choose another default printer first, then retire this profile.",
            },
        )
    if value.lifecycle_state != "retired":
        value.lifecycle_state = "retired"
        value.version += 1
        _audit(
            session,
            principal=principal,
            action="printer_profile.retired",
            subject_type="printer_profile",
            subject_id=value.id,
            detail={"version": value.version},
        )
        await session.commit()
        await session.refresh(value)
    return _profile_view(value)


@profiles_router.post("/{profile_id}/restore", response_model=PrinterProfileView)
async def restore_printer_profile(
    profile_id: uuid.UUID,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> PrinterProfileView:
    value = await _load_profile(session, principal.workspace_id, profile_id, for_update=True)
    if value.lifecycle_state != "retired":
        return _profile_view(value)
    if value.media_profile_id is not None:
        media = await session.scalar(
            select(PrinterMediaProfile)
            .where(
                PrinterMediaProfile.id == value.media_profile_id,
                PrinterMediaProfile.workspace_id == principal.workspace_id,
            )
            .with_for_update()
        )
        if media is not None and media.archived_at is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "media_archived",
                    "message": "Restore the label stock first, then restore this printer profile.",
                },
            )
    template_revisions = list(
        await session.scalars(
            select(LabelTemplateRevision)
            .where(
                LabelTemplateRevision.workspace_id == principal.workspace_id,
                LabelTemplateRevision.stable_key == value.default_template_key,
            )
            .order_by(LabelTemplateRevision.revision)
            .with_for_update()
        )
    )
    pinned_available = any(
        revision.revision == value.default_template_revision
        and revision.lifecycle_state == "active"
        for revision in template_revisions
    )
    if not pinned_available:
        if not any(revision.lifecycle_state == "active" for revision in template_revisions):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "template_retired",
                    "message": (
                        "Restore the label template first, then restore this printer profile."
                    ),
                },
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "template_revision_unavailable",
                "message": (
                    "This printer's label template revision is no longer available. "
                    "Add a new printer instead."
                ),
            },
        )
    value.lifecycle_state = "active"
    value.version += 1
    _audit(
        session,
        principal=principal,
        action="printer_profile.restored",
        subject_type="printer_profile",
        subject_id=value.id,
        detail={"version": value.version},
    )
    await session.commit()
    await session.refresh(value)
    return _profile_view(value)


async def _get_or_create_policy(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
) -> PrintingPolicy:
    value = await session.scalar(
        select(PrintingPolicy).where(PrintingPolicy.workspace_id == workspace_id)
    )
    if value is not None:
        return value
    value = PrintingPolicy(
        id=default_printing_policy_id(workspace_id),
        workspace_id=workspace_id,
        default_template_key=DEFAULT_TEMPLATE_KEY,
        default_template_revision=DEFAULT_TEMPLATE_REVISION,
        on_label_create="ask",
        default_copies=1,
        version=1,
    )
    session.add(value)
    await session.commit()
    await session.refresh(value)
    return value


@policy_router.get("", response_model=PrintingPolicyView)
async def get_printing_policy(
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> PrintingPolicyView:
    return _policy_view(await _get_or_create_policy(session, principal.workspace_id))


@policy_router.put("", response_model=PrintingPolicyView)
async def update_printing_policy(
    request: PrintingPolicyUpdate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> PrintingPolicyView:
    value = await _get_or_create_policy(session, principal.workspace_id)
    locked_value = await session.scalar(
        select(PrintingPolicy)
        .where(PrintingPolicy.id == value.id, PrintingPolicy.workspace_id == principal.workspace_id)
        .with_for_update()
    )
    if locked_value is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Printing policy not found",
        )
    value = locked_value
    assert_expected_version(
        current_version=value.version,
        expected_version=request.expected_version,
    )
    if request.default_profile_id is not None:
        profile = await _load_profile(
            session,
            principal.workspace_id,
            request.default_profile_id,
        )
        if profile.lifecycle_state != "active":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="The default printer profile is retired",
            )
    await _load_template(
        session,
        principal.workspace_id,
        request.default_template_key,
        request.default_template_revision,
    )
    value.default_profile_id = request.default_profile_id
    value.default_template_key = request.default_template_key
    value.default_template_revision = request.default_template_revision
    value.on_label_create = request.on_label_create
    value.default_copies = request.default_copies
    value.version += 1
    _audit(
        session,
        principal=principal,
        action="printing_policy.updated",
        subject_type="printing_policy",
        subject_id=value.id,
        detail={"version": value.version},
    )
    await session.commit()
    await session.refresh(value)
    return _policy_view(value)


@configuration_router.get("", response_model=PrintingConfigurationView)
async def get_printing_configuration(
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> PrintingConfigurationView:
    custom_media = list(
        await session.scalars(
            select(PrinterMediaProfile)
            .where(PrinterMediaProfile.workspace_id == principal.workspace_id)
            .order_by(PrinterMediaProfile.archived_at, PrinterMediaProfile.display_name)
        )
    )
    templates = list(
        await session.scalars(
            select(LabelTemplateRevision)
            .where(LabelTemplateRevision.workspace_id == principal.workspace_id)
            .order_by(LabelTemplateRevision.stable_key, LabelTemplateRevision.revision.desc())
        )
    )
    profiles = list(
        await session.scalars(
            select(PrinterProfile)
            .where(PrinterProfile.workspace_id == principal.workspace_id)
            .order_by(PrinterProfile.lifecycle_state, PrinterProfile.display_name)
        )
    )
    policy = await _get_or_create_policy(session, principal.workspace_id)
    return PrintingConfigurationView(
        catalog_revision=str(load_catalog()["catalog_revision"]),
        custom_media=[_media_view(value) for value in custom_media],
        templates=[_template_view(value) for value in templates],
        profiles=[_profile_view(value) for value in profiles],
        policy=_policy_view(policy),
    )

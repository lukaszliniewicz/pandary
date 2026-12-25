"""Admin-only import surface for bundled, declarative Category packs."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from pandary.db.models import AuditEvent, CategoryPackInstallation
from pandary.dependencies import AdminCsrfPrincipal, AdminPrincipal, DatabaseSession
from pandary.domain.category_packs import (
    CATEGORY_PACKS,
    CategoryPackManifest,
    CategoryPackPreview,
    CategoryPackRemovalEntry,
    CategoryPackRemovalPlan,
    CategoryPackUpdateEntry,
    CategoryPackUpdatePlan,
    apply_category_pack_removal,
    apply_category_pack_update,
    category_pack_manifest,
    import_category_pack,
    preview_category_pack,
    preview_category_pack_removal,
    preview_category_pack_update,
)
from pandary.domain.operations import (
    begin_idempotent_operation,
    complete_idempotent_operation,
    request_digest,
)
from pandary.domain.operations import (
    canonical_uuid_parameter as _canonical_uuid_parameter,
)
from pandary.domain.taxonomy import lock_category_tree

router = APIRouter(prefix="/metadata/category-packs", tags=["category packs"])


class CategoryPackInstallationView(BaseModel):
    manifest_revision: str
    manifest_digest: str
    ledger_revision: int
    installed_at: datetime
    updated_at: datetime
    last_operation_id: uuid.UUID | None


class CategoryPackView(BaseModel):
    key: str
    display_name: str
    description: str
    manifest_revision: str
    manifest_digest: str
    category_count: int
    installation: CategoryPackInstallationView | None


class CategoryPackPreviewEntryView(BaseModel):
    stable_key: str
    display_name: str
    category_id: uuid.UUID
    parent_stable_key: str | None
    parent_id: uuid.UUID | None
    path: list[str]
    action: Literal[
        "create",
        "reuse",
        "noop",
        "conflict",
        "restore",
        "leave_archived",
    ]
    reason: str | None
    remediation: str | None


class CategoryPackPreviewView(BaseModel):
    key: str
    display_name: str
    description: str
    manifest_revision: str
    manifest_digest: str
    can_import: bool
    installed: bool
    entries: list[CategoryPackPreviewEntryView]
    conflicts: list[dict[str, str]]


class CategoryPackImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    manifest_revision: str = Field(min_length=1, max_length=80)
    manifest_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    operation_id: uuid.UUID


class CategoryPackUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    manifest_revision: str | None = Field(default=None, min_length=1, max_length=80)
    manifest_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    operation_id: uuid.UUID
    dry_run: bool = False
    # From the dry run: refuses to apply anything that it did not show.
    plan_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class CategoryPackRemovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    manifest_revision: str | None = Field(default=None, min_length=1, max_length=80)
    manifest_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    operation_id: uuid.UUID
    dry_run: bool = False
    # From the dry run: refuses to apply anything that it did not show.
    plan_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class CategoryPackChangeEntryView(BaseModel):
    stable_key: str
    display_name: str
    category_id: uuid.UUID
    parent_stable_key: str | None
    parent_id: uuid.UUID | None
    path: list[str]
    reason: str | None = None
    count: int | None = None


class CategoryPackUpdateResult(BaseModel):
    key: str
    display_name: str
    description: str
    manifest_revision: str
    manifest_digest: str
    plan_digest: str
    dry_run: bool
    applied: bool
    installed: bool
    added: list[CategoryPackChangeEntryView]
    left_alone: list[CategoryPackChangeEntryView]
    installation: CategoryPackInstallationView | None


class CategoryPackRemovalResult(BaseModel):
    key: str
    display_name: str
    description: str
    manifest_revision: str
    manifest_digest: str
    plan_digest: str
    dry_run: bool
    applied: bool
    installed: bool
    archived: list[CategoryPackChangeEntryView]
    kept: list[CategoryPackChangeEntryView]
    installation: CategoryPackInstallationView | None


class CategoryPackImportResult(CategoryPackPreviewView):
    outcome: Literal["imported", "noop"]
    created_category_ids: list[uuid.UUID]
    reused_category_ids: list[uuid.UUID]
    noop_category_ids: list[uuid.UUID]
    restored_category_ids: list[uuid.UUID] = Field(default_factory=list)
    left_archived_category_ids: list[uuid.UUID] = Field(default_factory=list)
    installation: CategoryPackInstallationView


def _installation_view(
    installation: CategoryPackInstallation | None,
) -> CategoryPackInstallationView | None:
    if installation is None:
        return None
    return CategoryPackInstallationView(
        manifest_revision=installation.manifest_revision,
        manifest_digest=installation.manifest_digest,
        ledger_revision=installation.ledger_revision,
        installed_at=installation.installed_at,
        updated_at=installation.updated_at,
        last_operation_id=installation.last_operation_id,
    )


def _preview_view(preview: CategoryPackPreview) -> CategoryPackPreviewView:
    return CategoryPackPreviewView(
        key=preview.manifest.key,
        display_name=preview.manifest.display_name,
        description=preview.manifest.description,
        manifest_revision=preview.manifest.revision,
        manifest_digest=preview.manifest.digest,
        can_import=preview.can_import,
        installed=preview.installation is not None,
        entries=[
            CategoryPackPreviewEntryView(
                stable_key=entry.stable_key,
                display_name=entry.display_name,
                category_id=entry.category_id,
                parent_stable_key=entry.parent_stable_key,
                parent_id=entry.parent_id,
                path=list(entry.path),
                action=entry.action,
                reason=entry.reason,
                remediation=entry.remediation,
            )
            for entry in preview.entries
        ],
        conflicts=list(preview.conflicts),
    )


def _require_manifest(pack_key: str) -> CategoryPackManifest:
    manifest = category_pack_manifest(pack_key)
    if manifest is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Category pack not found")
    return manifest


def _require_shown_plan(shown: str | None, current: str) -> None:
    if shown is not None and shown != current:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "category_pack_plan_changed",
                "message": "The Categories changed in the meantime. Check the list again.",
            },
        )


def _update_entry_views(
    entries: tuple[CategoryPackUpdateEntry, ...],
) -> list[CategoryPackChangeEntryView]:
    return [
        CategoryPackChangeEntryView(
            stable_key=entry.stable_key,
            display_name=entry.display_name,
            category_id=entry.category_id,
            parent_stable_key=entry.parent_stable_key,
            parent_id=entry.parent_id,
            path=list(entry.path),
            reason=entry.reason,
        )
        for entry in entries
    ]


def _removal_entry_views(
    entries: tuple[CategoryPackRemovalEntry, ...],
) -> list[CategoryPackChangeEntryView]:
    return [
        CategoryPackChangeEntryView(
            stable_key=entry.stable_key,
            display_name=entry.display_name,
            category_id=entry.category_id,
            parent_stable_key=entry.parent_stable_key,
            parent_id=entry.parent_id,
            path=list(entry.path),
            reason=entry.reason,
            count=entry.count,
        )
        for entry in entries
    ]


def _update_result_view(
    plan: CategoryPackUpdatePlan,
    *,
    dry_run: bool,
    applied: bool,
    installation: CategoryPackInstallation | None,
) -> CategoryPackUpdateResult:
    return CategoryPackUpdateResult(
        key=plan.manifest.key,
        display_name=plan.manifest.display_name,
        description=plan.manifest.description,
        manifest_revision=plan.manifest.revision,
        manifest_digest=plan.manifest.digest,
        plan_digest=plan.digest,
        dry_run=dry_run,
        applied=applied,
        installed=installation is not None,
        added=_update_entry_views(plan.added),
        left_alone=_update_entry_views(plan.left_alone),
        installation=_installation_view(installation),
    )


def _removal_result_view(
    plan: CategoryPackRemovalPlan,
    *,
    dry_run: bool,
    applied: bool,
    installation: CategoryPackInstallation | None,
) -> CategoryPackRemovalResult:
    return CategoryPackRemovalResult(
        key=plan.manifest.key,
        display_name=plan.manifest.display_name,
        description=plan.manifest.description,
        manifest_revision=plan.manifest.revision,
        manifest_digest=plan.manifest.digest,
        plan_digest=plan.digest,
        dry_run=dry_run,
        applied=applied,
        installed=installation is not None,
        archived=_removal_entry_views(plan.archived),
        kept=_removal_entry_views(plan.kept),
        installation=_installation_view(installation),
    )


def _require_requested_manifest(
    manifest: CategoryPackManifest,
    *,
    manifest_revision: str | None,
    manifest_digest: str | None,
) -> None:
    if manifest_revision is not None and manifest_revision != manifest.revision:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The Category pack manifest changed; refresh its preview before continuing.",
        )
    if manifest_digest is not None and manifest_digest != manifest.digest:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The Category pack manifest changed; refresh its preview before continuing.",
        )


@router.get("", response_model=list[CategoryPackView])
async def list_category_packs(
    principal: AdminPrincipal,
    session: DatabaseSession,
) -> list[CategoryPackView]:
    installations = {
        installation.pack_key: installation
        for installation in await session.scalars(
            select(CategoryPackInstallation).where(
                CategoryPackInstallation.workspace_id == principal.workspace_id,
                CategoryPackInstallation.removed_at.is_(None),
            )
        )
    }
    return [
        CategoryPackView(
            key=manifest.key,
            display_name=manifest.display_name,
            description=manifest.description,
            manifest_revision=manifest.revision,
            manifest_digest=manifest.digest,
            category_count=len(manifest.entries),
            installation=_installation_view(installations.get(manifest.key)),
        )
        for manifest in CATEGORY_PACKS
    ]


@router.get("/{pack_key}/preview", response_model=CategoryPackPreviewView)
async def preview_pack(
    pack_key: str,
    principal: AdminPrincipal,
    session: DatabaseSession,
) -> CategoryPackPreviewView:
    manifest = _require_manifest(pack_key)
    return _preview_view(
        await preview_category_pack(session, workspace_id=principal.workspace_id, manifest=manifest)
    )


@router.post(
    "/{pack_key}/import",
    response_model=CategoryPackImportResult,
    responses={
        status.HTTP_409_CONFLICT: {
            "description": "Stale manifest, category conflict, or reused operation identity"
        }
    },
)
async def import_pack(
    pack_key: str,
    request: CategoryPackImportRequest,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str = Header(default=..., alias="Idempotency-Key", max_length=128),
) -> CategoryPackImportResult:
    header_operation_id = _canonical_uuid_parameter(
        idempotency_key, parameter_name="Idempotency-Key"
    )
    if header_operation_id != request.operation_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="operation_id and Idempotency-Key must identify the same UUID",
        )
    request_path = f"/api/v1/metadata/category-packs/{pack_key}/import"
    attempt = await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        scope_key="workspace:category-pack-import",
        idempotency_key=idempotency_key,
        http_method="POST",
        request_path=request_path,
        digest=request_digest(
            json.dumps(
                {
                    "pack_key": pack_key,
                    "manifest_revision": request.manifest_revision,
                    "manifest_digest": request.manifest_digest,
                    "operation_id": str(request.operation_id),
                },
                separators=(",", ":"),
                sort_keys=True,
            ).encode()
        ),
    )
    if attempt.replay_body is not None:
        return CategoryPackImportResult.model_validate(attempt.replay_body)

    # A completed operation is a durable fact even if a later service bundle
    # ships a newer manifest.  Freshness governs *new* imports only.
    manifest = _require_manifest(pack_key)
    if request.manifest_revision != manifest.revision or request.manifest_digest != manifest.digest:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The Category pack manifest changed; refresh its preview before importing.",
        )

    # Category lifecycle operations acquire this same workspace advisory lock,
    # so a preview cannot race an archive/reparent/import into a partial tree.
    await lock_category_tree(session, principal.workspace_id)
    preview = await preview_category_pack(
        session, workspace_id=principal.workspace_id, manifest=manifest
    )
    if not preview.can_import:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "Category pack conflicts with this workspace",
                "conflicts": preview.conflicts,
            },
        )
    installation, _categories, is_noop = await import_category_pack(
        session,
        workspace_id=principal.workspace_id,
        account_id=principal.account_id,
        operation_id=request.operation_id,
        preview=preview,
    )
    post_import_preview = await preview_category_pack(
        session, workspace_id=principal.workspace_id, manifest=manifest
    )
    view = _preview_view(post_import_preview)
    created = [entry.category_id for entry in preview.entries if entry.action == "create"]
    reused = [entry.category_id for entry in preview.entries if entry.action == "reuse"]
    noop = [entry.category_id for entry in preview.entries if entry.action == "noop"]
    restored = [entry.category_id for entry in preview.entries if entry.action == "restore"]
    left_archived = [
        entry.category_id for entry in preview.entries if entry.action == "leave_archived"
    ]
    installation_view = _installation_view(installation)
    assert installation_view is not None
    result = CategoryPackImportResult(
        **view.model_dump(exclude={"installation"}),
        outcome="noop" if is_noop else "imported",
        created_category_ids=created,
        reused_category_ids=reused,
        noop_category_ids=noop,
        restored_category_ids=restored,
        left_archived_category_ids=left_archived,
        installation=installation_view,
    )
    if not is_noop:
        session.add(
            AuditEvent(
                id=uuid.uuid7(),
                workspace_id=principal.workspace_id,
                actor_account_id=principal.account_id,
                device_id=principal.device_id,
                action="category_pack.imported",
                subject_type="category_pack_installation",
                subject_id=installation.id,
                operation_id=request.operation_id,
                detail={
                    "pack_key": manifest.key,
                    "manifest_revision": manifest.revision,
                    "manifest_digest": manifest.digest,
                    "created_count": len(created),
                    "reused_count": len(reused),
                    "restored_count": len(restored),
                    "left_archived_count": len(left_archived),
                    "reused_category_ids": [str(category_id) for category_id in reused],
                    "restored_category_ids": [str(category_id) for category_id in restored],
                },
                occurred_at=datetime.now(UTC),
            )
        )
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_200_OK,
        response_body=result.model_dump(mode="json"),
        resource_type="category_pack_installation",
        resource_id=installation.id,
    )
    await session.commit()
    return result


@router.post(
    "/{pack_key}/update",
    response_model=CategoryPackUpdateResult,
    responses={
        status.HTTP_409_CONFLICT: {
            "description": "Stale manifest, pack not installed, or reused operation identity"
        }
    },
)
async def update_pack(
    pack_key: str,
    request: CategoryPackUpdateRequest,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str = Header(default=..., alias="Idempotency-Key", max_length=128),
    dry_run_query: bool | None = Query(default=None, alias="dry_run"),
) -> CategoryPackUpdateResult:
    header_operation_id = _canonical_uuid_parameter(
        idempotency_key, parameter_name="Idempotency-Key"
    )
    if header_operation_id != request.operation_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="operation_id and Idempotency-Key must identify the same UUID",
        )
    dry_run = dry_run_query if dry_run_query is not None else request.dry_run
    manifest = _require_manifest(pack_key)
    _require_requested_manifest(
        manifest,
        manifest_revision=request.manifest_revision,
        manifest_digest=request.manifest_digest,
    )
    request_path = f"/api/v1/metadata/category-packs/{pack_key}/update"
    attempt = None
    if not dry_run:
        attempt = await begin_idempotent_operation(
            session,
            workspace_id=principal.workspace_id,
            scope_key="workspace:category-pack-import",
            idempotency_key=idempotency_key,
            http_method="POST",
            request_path=request_path,
            digest=request_digest(
                json.dumps(
                    {
                        "pack_key": pack_key,
                        "manifest_revision": manifest.revision,
                        "manifest_digest": manifest.digest,
                        "operation_id": str(request.operation_id),
                        "dry_run": dry_run,
                    },
                    separators=(",", ":"),
                    sort_keys=True,
                ).encode()
            ),
        )
        if attempt.replay_body is not None:
            return CategoryPackUpdateResult.model_validate(attempt.replay_body)
    await lock_category_tree(session, principal.workspace_id)
    try:
        plan = await preview_category_pack_update(
            session, workspace_id=principal.workspace_id, manifest=manifest
        )
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "category_pack_state_conflict", "message": str(error)},
        ) from error
    if dry_run:
        return _update_result_view(
            plan,
            dry_run=True,
            applied=False,
            installation=plan.installation,
        )
    _require_shown_plan(request.plan_digest, plan.digest)
    changed = (
        plan.installation.manifest_revision != manifest.revision
        or plan.installation.manifest_digest != manifest.digest
        or bool(plan.added)
    )
    if changed:
        installation = await apply_category_pack_update(
            session,
            workspace_id=principal.workspace_id,
            account_id=principal.account_id,
            operation_id=request.operation_id,
            plan=plan,
        )
        session.add(
            AuditEvent(
                id=uuid.uuid7(),
                workspace_id=principal.workspace_id,
                actor_account_id=principal.account_id,
                device_id=principal.device_id,
                action="category_pack.updated",
                subject_type="category_pack_installation",
                subject_id=installation.id,
                operation_id=request.operation_id,
                detail={
                    "pack_key": manifest.key,
                    "manifest_revision": manifest.revision,
                    "manifest_digest": manifest.digest,
                    "added_count": len(plan.added),
                    "added_category_ids": [str(entry.category_id) for entry in plan.added],
                    "left_alone_count": len(plan.left_alone),
                },
                occurred_at=datetime.now(UTC),
            )
        )
    else:
        installation = plan.installation
    result = _update_result_view(
        plan,
        dry_run=False,
        applied=changed,
        installation=installation,
    )
    assert attempt is not None
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_200_OK,
        response_body=result.model_dump(mode="json"),
        resource_type="category_pack_installation",
        resource_id=installation.id,
    )
    await session.commit()
    return result


@router.post(
    "/{pack_key}/remove",
    response_model=CategoryPackRemovalResult,
    responses={
        status.HTTP_409_CONFLICT: {
            "description": "Pack not installed, or reused operation identity"
        }
    },
)
async def remove_pack(
    pack_key: str,
    request: CategoryPackRemovalRequest,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str = Header(default=..., alias="Idempotency-Key", max_length=128),
    dry_run_query: bool | None = Query(default=None, alias="dry_run"),
) -> CategoryPackRemovalResult:
    header_operation_id = _canonical_uuid_parameter(
        idempotency_key, parameter_name="Idempotency-Key"
    )
    if header_operation_id != request.operation_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="operation_id and Idempotency-Key must identify the same UUID",
        )
    dry_run = dry_run_query if dry_run_query is not None else request.dry_run
    manifest = _require_manifest(pack_key)
    _require_requested_manifest(
        manifest,
        manifest_revision=request.manifest_revision,
        manifest_digest=request.manifest_digest,
    )
    request_path = f"/api/v1/metadata/category-packs/{pack_key}/remove"
    attempt = None
    if not dry_run:
        attempt = await begin_idempotent_operation(
            session,
            workspace_id=principal.workspace_id,
            scope_key="workspace:category-pack-import",
            idempotency_key=idempotency_key,
            http_method="POST",
            request_path=request_path,
            digest=request_digest(
                json.dumps(
                    {
                        "pack_key": pack_key,
                        "manifest_revision": manifest.revision,
                        "manifest_digest": manifest.digest,
                        "operation_id": str(request.operation_id),
                        "dry_run": dry_run,
                    },
                    separators=(",", ":"),
                    sort_keys=True,
                ).encode()
            ),
        )
        if attempt.replay_body is not None:
            return CategoryPackRemovalResult.model_validate(attempt.replay_body)
    await lock_category_tree(session, principal.workspace_id)
    try:
        plan = await preview_category_pack_removal(
            session, workspace_id=principal.workspace_id, manifest=manifest
        )
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "category_pack_state_conflict", "message": str(error)},
        ) from error
    if dry_run:
        return _removal_result_view(
            plan,
            dry_run=True,
            applied=False,
            installation=plan.installation,
        )
    _require_shown_plan(request.plan_digest, plan.digest)
    installation = await apply_category_pack_removal(
        session,
        workspace_id=principal.workspace_id,
        account_id=principal.account_id,
        operation_id=request.operation_id,
        plan=plan,
    )
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            action="category_pack.removed",
            subject_type="category_pack_installation",
            subject_id=installation.id,
            operation_id=request.operation_id,
            detail={
                "pack_key": manifest.key,
                "manifest_revision": manifest.revision,
                "manifest_digest": manifest.digest,
                "archived_count": len(plan.archived),
                "archived_category_ids": [str(entry.category_id) for entry in plan.archived],
                "kept_count": len(plan.kept),
            },
            occurred_at=datetime.now(UTC),
        )
    )
    result = _removal_result_view(
        plan,
        dry_run=False,
        applied=True,
        installation=None,
    )
    assert attempt is not None
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_200_OK,
        response_body=result.model_dump(mode="json"),
        resource_type="category_pack_installation",
        resource_id=installation.id,
    )
    await session.commit()
    return result

import base64
import uuid
from datetime import UTC, datetime
from typing import Literal, cast

import httpx
from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from pandary.ai.embeddings import EmbeddingInput, normalize_vector
from pandary.db.models import (
    AuditEvent,
    CapabilityDeclaration,
    Embedding,
    EmbeddingModelRevision,
    EmbeddingProjectionBuild,
    ModelEndpoint,
    ProviderConnection,
)
from pandary.dependencies import (
    AdminCsrfPrincipal,
    AdminPrincipal,
    DatabaseSession,
    SettingsDependency,
)
from pandary.search.embeddings import (
    embed_with_revision,
    lock_embedding_projection,
    schedule_embedding_projection_gc,
    snapshot_embedding_revision,
    start_embedding_projection_build,
)

router = APIRouter(prefix="/embedding-models", tags=["search models"])

EmbeddingBuildStatus = Literal["building", "serving", "failed", "retired", "superseded"]

Modality = Literal["text", "image", "multimodal"]
DistanceMetric = Literal["cosine", "inner_product", "l2"]
_EMBEDDING_MODEL_REVISION_UNIQUE_CONSTRAINTS = {
    "pk_embedding_model_revisions",
    "uq_embedding_model_revisions_workspace_id_id",
    "uq_embedding_model_revisions_workspace_id_stable_key_revision",
}
PROBE_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


class EmbeddingModelCreate(BaseModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid7)
    stable_key: str = Field(
        min_length=1,
        max_length=160,
        pattern=r"^[a-z0-9][a-z0-9._-]*$",
    )
    revision: int = Field(default=1, ge=1)
    endpoint_id: uuid.UUID
    modality: Modality
    dimensions: int = Field(ge=1, le=65_535)
    normalized: bool = True
    distance_metric: DistanceMetric = "cosine"
    license_metadata: dict[str, object] = Field(default_factory=dict)


class EmbeddingModelView(BaseModel):
    id: uuid.UUID
    stable_key: str
    revision: int
    endpoint_id: uuid.UUID | None
    endpoint_alias: str | None
    model_identifier: str
    modality: str
    dimensions: int
    normalized: bool
    distance_metric: str
    license_metadata: dict[str, object]
    lifecycle_state: str
    test_status: str
    test_detail: str | None
    active_generation: int | None
    build_id: uuid.UUID | None
    build_status: EmbeddingBuildStatus | None
    build_generation: int | None
    build_progress_known: bool
    expected_nodes: int
    completed_nodes: int
    failed_nodes: int
    build_purged_at: datetime | None
    indexed_nodes: int
    indexed_media: int
    activated_at: datetime | None
    retired_at: datetime | None
    created_at: datetime
    updated_at: datetime


class EmbeddingTestView(BaseModel):
    success: bool
    detail: str
    observed_dimensions: dict[str, int]


class RebuildView(BaseModel):
    scheduled: int
    revision_id: uuid.UUID
    build_id: uuid.UUID
    generation: int
    status: EmbeddingBuildStatus
    progress_known: bool
    expected_nodes: int
    completed_nodes: int
    failed_nodes: int
    purged_at: datetime | None


def _test_metadata(revision: EmbeddingModelRevision) -> dict[str, object]:
    test_value = revision.license_metadata.get("pandary_test")
    return dict(test_value) if isinstance(test_value, dict) else {}


def _lifecycle(
    revision: EmbeddingModelRevision,
    build: EmbeddingProjectionBuild | None,
) -> str:
    if revision.retired_at is not None:
        return "retired"
    if revision.active_generation is not None:
        return "active"
    if build is not None and build.status == "building":
        return "building"
    if _test_metadata(revision).get("status") == "passed":
        return "tested"
    return "draft"


async def _load_revision(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
    revision_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> EmbeddingModelRevision:
    query = select(EmbeddingModelRevision).where(
        EmbeddingModelRevision.id == revision_id,
        EmbeddingModelRevision.workspace_id == workspace_id,
    )
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    revision = await session.scalar(query)
    if revision is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Embedding model revision not found",
        )
    return revision


async def _view(
    session: DatabaseSession,
    revision: EmbeddingModelRevision,
) -> EmbeddingModelView:
    await session.refresh(revision)
    build = await session.scalar(
        select(EmbeddingProjectionBuild)
        .where(
            EmbeddingProjectionBuild.workspace_id == revision.workspace_id,
            EmbeddingProjectionBuild.model_revision_id == revision.id,
        )
        .order_by(EmbeddingProjectionBuild.generation.desc())
        .limit(1)
    )
    endpoint_alias = (
        await session.scalar(
            select(ModelEndpoint.display_alias).where(
                ModelEndpoint.id == revision.endpoint_id,
                ModelEndpoint.workspace_id == revision.workspace_id,
            )
        )
        if revision.endpoint_id is not None
        else None
    )
    indexed_nodes = int(
        await session.scalar(
            select(func.count(Embedding.id)).where(
                Embedding.workspace_id == revision.workspace_id,
                Embedding.model_revision_id == revision.id,
                Embedding.index_generation == revision.active_generation,
                Embedding.is_active,
                Embedding.node_id.is_not(None),
            )
        )
        or 0
    )
    indexed_media = int(
        await session.scalar(
            select(func.count(Embedding.id)).where(
                Embedding.workspace_id == revision.workspace_id,
                Embedding.model_revision_id == revision.id,
                Embedding.index_generation == revision.active_generation,
                Embedding.is_active,
                Embedding.media_asset_id.is_not(None),
            )
        )
        or 0
    )
    test = _test_metadata(revision)
    detail = test.get("detail")
    return EmbeddingModelView(
        id=revision.id,
        stable_key=revision.stable_key,
        revision=revision.revision,
        endpoint_id=revision.endpoint_id,
        endpoint_alias=endpoint_alias,
        model_identifier=revision.model_identifier,
        modality=revision.modality,
        dimensions=revision.dimensions,
        normalized=revision.normalized,
        distance_metric=revision.distance_metric,
        license_metadata=revision.license_metadata,
        lifecycle_state=_lifecycle(revision, build),
        test_status=str(test.get("status", "untested")),
        test_detail=detail if isinstance(detail, str) else None,
        active_generation=revision.active_generation,
        build_id=build.id if build is not None else None,
        build_status=cast(EmbeddingBuildStatus, build.status) if build is not None else None,
        build_generation=build.generation if build is not None else None,
        build_progress_known=build.progress_known if build is not None else True,
        expected_nodes=build.expected_nodes if build is not None else 0,
        completed_nodes=build.completed_nodes if build is not None else 0,
        failed_nodes=build.failed_nodes if build is not None else 0,
        build_purged_at=build.purged_at if build is not None else None,
        indexed_nodes=indexed_nodes,
        indexed_media=indexed_media,
        activated_at=revision.activated_at,
        retired_at=revision.retired_at,
        created_at=revision.created_at,
        updated_at=revision.updated_at,
    )


def _audit(
    session: DatabaseSession,
    *,
    principal: AdminCsrfPrincipal,
    action: str,
    revision: EmbeddingModelRevision,
    detail: dict[str, object],
) -> None:
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            action=action,
            subject_type="embedding_model_revision",
            subject_id=revision.id,
            detail=detail,
            occurred_at=datetime.now(UTC),
        )
    )


def _required_capabilities(modality: str) -> set[str]:
    if modality == "multimodal":
        return {"embedding.text", "embedding.image"}
    return {f"embedding.{modality}"}


def _is_embedding_model_revision_conflict(error: IntegrityError) -> bool:
    original = error.orig
    diagnostic = getattr(original, "diag", None)
    return (
        getattr(original, "sqlstate", None) == "23505"
        and getattr(diagnostic, "constraint_name", None)
        in _EMBEDDING_MODEL_REVISION_UNIQUE_CONSTRAINTS
    )


@router.get("", response_model=list[EmbeddingModelView])
async def list_embedding_models(
    principal: AdminPrincipal,
    session: DatabaseSession,
) -> list[EmbeddingModelView]:
    revisions = list(
        (
            await session.scalars(
                select(EmbeddingModelRevision)
                .where(EmbeddingModelRevision.workspace_id == principal.workspace_id)
                .order_by(
                    EmbeddingModelRevision.stable_key,
                    EmbeddingModelRevision.revision.desc(),
                )
            )
        ).all()
    )
    return [await _view(session, revision) for revision in revisions]


@router.post("", response_model=EmbeddingModelView, status_code=status.HTTP_201_CREATED)
async def create_embedding_model(
    request: EmbeddingModelCreate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> EmbeddingModelView:
    endpoint = await session.scalar(
        select(ModelEndpoint).where(
            ModelEndpoint.id == request.endpoint_id,
            ModelEndpoint.workspace_id == principal.workspace_id,
        )
    )
    if endpoint is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Model endpoint not found"
        )
    if endpoint.lifecycle_state == "retired":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Model endpoint is retired"
        )
    if endpoint.api_dialect not in {
        "openai_embeddings",
        "vertex_predict",
        "vertex_embed_content",
    }:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Embedding projections require an embedding API dialect",
        )
    declarations = list(
        (
            await session.scalars(
                select(CapabilityDeclaration).where(
                    CapabilityDeclaration.workspace_id == principal.workspace_id,
                    CapabilityDeclaration.endpoint_id == endpoint.id,
                    CapabilityDeclaration.capability_key.in_(
                        _required_capabilities(request.modality)
                    ),
                )
            )
        ).all()
    )
    effective = {
        declaration.capability_key
        for declaration in declarations
        if declaration.effective_value is True
    }
    missing = _required_capabilities(request.modality) - effective
    if missing:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Endpoint is missing declared capabilities: {', '.join(sorted(missing))}",
        )
    duplicate = await session.scalar(
        select(EmbeddingModelRevision.id).where(
            EmbeddingModelRevision.workspace_id == principal.workspace_id,
            EmbeddingModelRevision.stable_key == request.stable_key,
            EmbeddingModelRevision.revision == request.revision,
        )
    )
    if duplicate is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="That embedding model revision already exists",
        )
    metadata = {
        key: value for key, value in request.license_metadata.items() if key != "pandary_test"
    }
    revision = EmbeddingModelRevision(
        id=request.id,
        workspace_id=principal.workspace_id,
        stable_key=request.stable_key,
        revision=request.revision,
        endpoint_id=endpoint.id,
        model_identifier=endpoint.provider_model_id,
        modality=request.modality,
        dimensions=request.dimensions,
        normalized=request.normalized,
        distance_metric=request.distance_metric,
        license_metadata=metadata,
    )
    session.add(revision)
    _audit(
        session,
        principal=principal,
        action="embedding_model.created",
        revision=revision,
        detail={"modality": request.modality, "dimensions": request.dimensions},
    )
    try:
        await session.commit()
    except IntegrityError as error:
        if not _is_embedding_model_revision_conflict(error):
            raise
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="That embedding model revision already exists",
        ) from error
    await session.refresh(revision)
    return await _view(session, revision)


@router.post("/{revision_id}/test", response_model=EmbeddingTestView)
async def test_embedding_model(
    revision_id: uuid.UUID,
    request: Request,
    principal: AdminCsrfPrincipal,
    settings: SettingsDependency,
    session: DatabaseSession,
) -> EmbeddingTestView:
    revision = await _load_revision(session, principal.workspace_id, revision_id, for_update=True)
    if revision.retired_at is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Revision is retired")
    if revision.endpoint_id is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Endpoint was removed")
    runtime = (
        await session.execute(
            select(ModelEndpoint, ProviderConnection)
            .join(ProviderConnection, ProviderConnection.id == ModelEndpoint.connection_id)
            .where(
                ModelEndpoint.id == revision.endpoint_id,
                ModelEndpoint.workspace_id == principal.workspace_id,
                ProviderConnection.workspace_id == principal.workspace_id,
            )
        )
    ).one_or_none()
    if runtime is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Endpoint was removed")
    was_active = revision.active_generation is not None
    revision_snapshot = snapshot_embedding_revision(revision)
    modality = revision_snapshot.modality
    dimensions = revision_snapshot.dimensions
    normalized = revision_snapshot.normalized
    inputs: list[tuple[str, EmbeddingInput]] = []
    if modality in {"text", "multimodal"}:
        inputs.append(
            (
                "text",
                EmbeddingInput(
                    text="A red metal wrench in a garage drawer",
                    purpose="query",
                ),
            )
        )
    if modality in {"image", "multimodal"}:
        inputs.append(("image", EmbeddingInput(media_type="image/png", media=PROBE_PNG)))
    # The probes are provider calls: end the request transaction and drop the loaded
    # rows (their values stay readable) so nothing is held, or stale, while they run.
    # The result is applied below against freshly locked rows.
    await session.commit()
    session.expunge_all()
    observed: dict[str, int] = {}
    detail = "Embedding probe passed."
    success = False
    try:
        for modality_name, embedding_input in inputs:
            vector = await embed_with_revision(
                session,
                settings=settings,
                client=request.app.state.external_http,
                revision=revision_snapshot,
                embedding_input=embedding_input,
                idempotency_key=f"embedding-probe-{revision_id}-{modality_name}-{uuid.uuid7()}",
            )
            observed[modality_name] = len(vector)
            if len(vector) != dimensions:
                raise ValueError(
                    f"{modality_name} probe returned {len(vector)} dimensions; "
                    f"the revision declares {dimensions}"
                )
            if normalized:
                normalize_vector(vector)
        if len(set(observed.values())) > 1:
            raise ValueError("Text and image vectors do not share one embedding space")
        success = True
    except (httpx.HTTPError, ValueError) as error:
        detail = f"Embedding probe failed: {error}"
    revision = await _load_revision(
        session,
        principal.workspace_id,
        revision_id,
        for_update=True,
    )
    if revision.retired_at is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Revision is retired")
    if revision.endpoint_id is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Endpoint was removed")
    if not was_active and revision.active_generation is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "The revision was activated while its probe was running; "
                "the probe result was not applied."
            ),
        )
    metadata = {
        key: value for key, value in revision.license_metadata.items() if key != "pandary_test"
    }
    metadata["pandary_test"] = {
        "status": "passed" if success else "failed",
        "detail": detail,
        "observed_dimensions": observed,
        "tested_at": datetime.now(UTC).isoformat(),
    }
    revision.license_metadata = metadata
    _audit(
        session,
        principal=principal,
        action="embedding_model.tested",
        revision=revision,
        detail={"success": success, "observed_dimensions": observed},
    )
    await session.commit()
    return EmbeddingTestView(success=success, detail=detail, observed_dimensions=observed)


@router.post("/{revision_id}/activate", response_model=EmbeddingModelView)
async def activate_embedding_model(
    revision_id: uuid.UUID,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> EmbeddingModelView:
    await lock_embedding_projection(session, workspace_id=principal.workspace_id)
    # The probe no longer holds its row lock during provider I/O, so re-read and
    # check the test status here, while this activation holds its own locks.
    revision = await _load_revision(session, principal.workspace_id, revision_id, for_update=True)
    if revision.retired_at is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Revision is retired")
    if _test_metadata(revision).get("status") != "passed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Test the embedding revision successfully before activation",
        )
    endpoint_state = await session.scalar(
        select(ModelEndpoint.lifecycle_state).where(
            ModelEndpoint.id == revision.endpoint_id,
            ModelEndpoint.workspace_id == principal.workspace_id,
        )
    )
    if endpoint_state != "active":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Activate the underlying model endpoint first",
        )
    if revision.active_generation is not None:
        await session.commit()
        return await _view(session, revision)
    build, scheduled, created = await start_embedding_projection_build(
        session,
        workspace_id=principal.workspace_id,
        revision=revision,
        operation="activate",
    )
    if created:
        _audit(
            session,
            principal=principal,
            action="embedding_model.activation_build_started",
            revision=revision,
            detail={
                "generation": build.generation,
                "scheduled": scheduled,
                "expected_nodes": build.expected_nodes,
            },
        )
    await session.commit()
    return await _view(session, revision)


@router.post("/{revision_id}/rebuild", response_model=RebuildView)
async def rebuild_embedding_model(
    revision_id: uuid.UUID,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> RebuildView:
    await lock_embedding_projection(session, workspace_id=principal.workspace_id)
    revision = await _load_revision(session, principal.workspace_id, revision_id, for_update=True)
    if revision.active_generation is None or revision.retired_at is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Revision is not active")
    build, scheduled, created = await start_embedding_projection_build(
        session,
        workspace_id=principal.workspace_id,
        revision=revision,
        operation="rebuild",
    )
    if created:
        _audit(
            session,
            principal=principal,
            action="embedding_model.rebuild_scheduled",
            revision=revision,
            detail={"generation": build.generation, "scheduled": scheduled},
        )
    await session.commit()
    return RebuildView(
        scheduled=scheduled,
        revision_id=revision.id,
        build_id=build.id,
        generation=build.generation,
        status=cast(EmbeddingBuildStatus, build.status),
        progress_known=build.progress_known,
        expected_nodes=build.expected_nodes,
        completed_nodes=build.completed_nodes,
        failed_nodes=build.failed_nodes,
        purged_at=build.purged_at,
    )


@router.post("/{revision_id}/retire", response_model=EmbeddingModelView)
async def retire_embedding_model(
    revision_id: uuid.UUID,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> EmbeddingModelView:
    await lock_embedding_projection(session, workspace_id=principal.workspace_id)
    revision = await _load_revision(session, principal.workspace_id, revision_id, for_update=True)
    now = datetime.now(UTC)
    revision.retired_at = revision.retired_at or now
    revision.active_generation = None
    builds = list(
        (
            await session.scalars(
                select(EmbeddingProjectionBuild)
                .where(
                    EmbeddingProjectionBuild.workspace_id == principal.workspace_id,
                    EmbeddingProjectionBuild.model_revision_id == revision.id,
                    EmbeddingProjectionBuild.status.in_(["building", "serving"]),
                )
                .with_for_update()
            )
        ).all()
    )
    for build in builds:
        build.status = "superseded" if build.status == "building" else "retired"
        build.completed_at = now
        await schedule_embedding_projection_gc(session, build=build, now=now)
    _audit(
        session,
        principal=principal,
        action="embedding_model.retired",
        revision=revision,
        detail={},
    )
    await session.commit()
    return await _view(session, revision)


@router.post("/{revision_id}/restore", response_model=EmbeddingModelView)
async def restore_embedding_model(
    revision_id: uuid.UUID,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> EmbeddingModelView:
    await lock_embedding_projection(session, workspace_id=principal.workspace_id)
    revision = await _load_revision(session, principal.workspace_id, revision_id, for_update=True)
    if revision.retired_at is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Revision is not retired",
        )
    revision.retired_at = None
    revision.active_generation = None
    revision.activated_at = None
    _audit(
        session,
        principal=principal,
        action="embedding_model.restored",
        revision=revision,
        detail={},
    )
    await session.commit()
    return await _view(session, revision)

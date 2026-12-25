import asyncio
import os
import uuid

from fastapi import APIRouter, Request
from fastapi import Response as FastAPIResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from pandary import __version__
from pandary.api.activity import router as activity_router
from pandary.api.auth import router as auth_router
from pandary.api.books import node_books_router
from pandary.api.books import router as books_router
from pandary.api.capture_recoveries import router as capture_recoveries_router
from pandary.api.catalogue import router as catalogue_router
from pandary.api.catalogue_commands import router as catalogue_commands_router
from pandary.api.catalogue_requests import router as catalogue_requests_router
from pandary.api.catalogue_values import router as catalogue_values_router
from pandary.api.category_fields import router as category_fields_router
from pandary.api.category_packs import router as category_packs_router
from pandary.api.collections import (
    node_collections_router,
)
from pandary.api.collections import (
    router as collections_router,
)
from pandary.api.deferred_review import router as deferred_review_router
from pandary.api.diagnostics import router as diagnostics_router
from pandary.api.documents import router as documents_router
from pandary.api.embedding_models import router as embedding_models_router
from pandary.api.exports import router as exports_router
from pandary.api.focus_review import router as focus_review_router
from pandary.api.identity import router as identity_router
from pandary.api.imports import router as imports_router
from pandary.api.ingestion import router as ingestion_router
from pandary.api.integrations import authorizations_router, credentials_router
from pandary.api.jobs import router as jobs_router
from pandary.api.labels import router as labels_router
from pandary.api.lineage import router as lineage_router
from pandary.api.locations import router as locations_router
from pandary.api.media import router as media_router
from pandary.api.metadata import metadata_router, node_metadata_router
from pandary.api.models import (
    HealthResponse,
    ReadinessResponse,
    ServiceMetadata,
    ToolCatalogueResponse,
)
from pandary.api.node_parts import router as node_parts_router
from pandary.api.node_processing import router as node_processing_router
from pandary.api.nodes import router as nodes_router
from pandary.api.notification_channels import router as notification_channels_router
from pandary.api.passive import router as passive_router
from pandary.api.passive_batch import router as passive_batch_router
from pandary.api.password_reset import router as password_reset_router
from pandary.api.print_jobs import agents_router as print_agents_router
from pandary.api.print_jobs import jobs_router as print_jobs_router
from pandary.api.printer_settings import (
    configuration_router as printing_configuration_router,
)
from pandary.api.printer_settings import (
    media_router as printer_media_router,
)
from pandary.api.printer_settings import (
    policy_router as printing_policy_router,
)
from pandary.api.printer_settings import (
    profiles_router as printer_profiles_router,
)
from pandary.api.printer_settings import (
    templates_router as label_templates_router,
)
from pandary.api.printers import router as printers_router
from pandary.api.processing_profiles import profiles_router, roles_router, tasks_router
from pandary.api.processing_runs import router as processing_runs_router
from pandary.api.providers import capabilities_router, models_router, providers_router
from pandary.api.reclassifications import router as reclassifications_router
from pandary.api.record_codes import router as record_codes_router
from pandary.api.review import router as review_router
from pandary.api.saved_views import router as saved_views_router
from pandary.api.share_links import router as share_links_router
from pandary.api.shared import router as shared_router
from pandary.api.sync import router as sync_router
from pandary.api.tool_runs import router as tool_runs_router
from pandary.api.tool_settings import connections_router, policies_router
from pandary.api.transcription import router as transcription_router
from pandary.api.trash import router as trash_router
from pandary.db.revision import database_revision_is_current
from pandary.dependencies import DatabaseSession, SettingsDependency
from pandary.discovery import DISCOVERY_PROTOCOL, load_instance_id
from pandary.tools.catalogue import TOOL_CATALOGUE

router = APIRouter(prefix="/api/v1")
router.include_router(auth_router)
router.include_router(password_reset_router)
router.include_router(identity_router)
router.include_router(credentials_router)
router.include_router(authorizations_router)
router.include_router(ingestion_router)
router.include_router(imports_router)
router.include_router(capture_recoveries_router)
router.include_router(media_router)
router.include_router(jobs_router)
router.include_router(passive_batch_router)
router.include_router(passive_router)
router.include_router(nodes_router)
router.include_router(documents_router)
router.include_router(collections_router)
router.include_router(node_collections_router)
router.include_router(node_processing_router)
router.include_router(node_parts_router)
router.include_router(reclassifications_router)
router.include_router(lineage_router)
router.include_router(locations_router)
router.include_router(catalogue_router)
router.include_router(catalogue_values_router)
router.include_router(catalogue_commands_router)
router.include_router(saved_views_router)
router.include_router(record_codes_router)
router.include_router(share_links_router)
router.include_router(catalogue_requests_router)
router.include_router(shared_router)
router.include_router(diagnostics_router)
router.include_router(embedding_models_router)
router.include_router(metadata_router)
router.include_router(category_fields_router)
router.include_router(category_packs_router)
router.include_router(node_metadata_router)
router.include_router(labels_router)
router.include_router(activity_router)
router.include_router(sync_router)
router.include_router(review_router)
router.include_router(notification_channels_router)
router.include_router(deferred_review_router)
router.include_router(focus_review_router)
router.include_router(books_router)
router.include_router(node_books_router)
router.include_router(providers_router)
router.include_router(models_router)
router.include_router(capabilities_router)
router.include_router(roles_router)
router.include_router(tasks_router)
router.include_router(profiles_router)
router.include_router(processing_runs_router)
router.include_router(printers_router)
router.include_router(printer_media_router)
router.include_router(printer_profiles_router)
router.include_router(label_templates_router)
router.include_router(printing_policy_router)
router.include_router(printing_configuration_router)
router.include_router(print_agents_router)
router.include_router(print_jobs_router)
router.include_router(connections_router)
router.include_router(policies_router)
router.include_router(tool_runs_router)
router.include_router(transcription_router)
router.include_router(exports_router)
router.include_router(trash_router)


@router.get("/health", response_model=HealthResponse, tags=["system"])
async def health() -> HealthResponse:
    return HealthResponse(version=__version__)


@router.get("/ready", response_model=ReadinessResponse, tags=["system"])
async def readiness(
    response: FastAPIResponse,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> ReadinessResponse:
    checks: dict[str, str] = {
        "database": "failed",
        "migration": "failed",
        "media": "failed",
        "security": "failed",
    }
    try:
        revision = await session.scalar(text("SELECT version_num FROM alembic_version"))
        checks["database"] = "ok"
        if database_revision_is_current(revision):
            checks["migration"] = "ok"
    except SQLAlchemyError:
        pass
    media_root = settings.media_root
    if await asyncio.to_thread(
        lambda: media_root.is_dir() and os.access(media_root, os.R_OK | os.W_OK)
    ):
        checks["media"] = "ok"
    if not settings.security_configuration_errors():
        checks["security"] = "ok"
    ready = all(value == "ok" for value in checks.values())
    if not ready:
        response.status_code = 503
    return ReadinessResponse(
        status="ready" if ready else "not_ready",
        checks={key: "ok" if value == "ok" else "failed" for key, value in checks.items()},
    )


@router.get("/meta", response_model=ServiceMetadata, tags=["system"])
async def metadata(request: Request) -> ServiceMetadata:
    instance_id: uuid.UUID | None = request.app.state.instance_id
    if instance_id is None:
        instance_id = await asyncio.to_thread(load_instance_id, request.app.state.settings)
        request.app.state.instance_id = instance_id
    return ServiceMetadata(
        name="Pandary",
        descriptor="A directory for physical things",
        version=__version__,
        api_version="v1",
        python_target="3.14",
        instance_id=instance_id,
        discovery_protocol=DISCOVERY_PROTOCOL,
    )


@router.get("/tools", response_model=ToolCatalogueResponse, tags=["tools"])
async def tool_catalogue() -> ToolCatalogueResponse:
    return ToolCatalogueResponse(tools=list(TOOL_CATALOGUE))

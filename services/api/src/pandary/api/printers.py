from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel, Field

from pandary.api.conditional import etag_matches
from pandary.dependencies import PrincipalDependency
from pandary_printer_catalog import load_catalog

router = APIRouter(prefix="/printer-catalog", tags=["printing"])


class PrinterProtocolView(BaseModel):
    family: str
    variant: str | None


class PrinterTransportView(BaseModel):
    kind: Literal["ble", "bluetooth_classic"]
    chunk_size: int = Field(ge=1)
    delay_ms: int = Field(ge=0)


class PrinterGeometryView(BaseModel):
    dpi: int = Field(ge=1)
    head_width_dots: int = Field(ge=1)
    printable_width_dots: int = Field(ge=1)
    left_offset_dots: int = Field(ge=0)
    max_feed_dots: int | None = Field(default=None, ge=1)


class PrinterModelView(BaseModel):
    key: str
    vendor: str
    display_name: str
    marketing_name: str | None
    profile_key: str | None
    protocol: PrinterProtocolView
    transport: PrinterTransportView
    geometry: PrinterGeometryView
    image_pipeline: dict[str, Any]
    capabilities: dict[str, Any]
    detection_rules: list[dict[str, Any]]
    paper_preset_keys: list[str]
    media_preset_keys: list[str] = Field(default_factory=list)
    origin_app_packages: list[str]
    android_support: Literal["catalogued", "implemented", "experimental", "verified"]


class PrinterCatalogueView(BaseModel):
    schema_version: Literal[1]
    catalog_revision: str
    source: dict[str, Any]
    stats: dict[str, int]
    models: list[PrinterModelView]
    paper_presets: dict[str, dict[str, Any]]
    media_presets: list[dict[str, Any]]
    transport_policies: dict[str, dict[str, Any]]
    unsupported_devices: list[dict[str, Any]]


@router.get("", response_model=PrinterCatalogueView)
async def get_printer_catalogue(
    request: Request,
    response: Response,
    _principal: PrincipalDependency,
) -> PrinterCatalogueView | Response:
    catalogue = PrinterCatalogueView.model_validate(load_catalog())
    headers = {
        "Cache-Control": "private, max-age=3600",
        "ETag": f'"{catalogue.catalog_revision}"',
    }
    if etag_matches(request.headers.get("if-none-match"), headers["ETag"]):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    response.headers.update(headers)
    return catalogue

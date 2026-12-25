"""Stateless CSV upload inspection and record import routes."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy.exc import DBAPIError, IntegrityError

from pandary.api.integrity import DEADLOCK_DETECTED
from pandary.dependencies import AdminCsrfPrincipal, DatabaseSession
from pandary.domain.locks import lock_containment
from pandary.imports.apply import (
    acquire_import_lock,
    acquire_plan_locks,
    apply_plan,
    lock_counter_rows,
    lock_existing_parents,
    needed_counter_prefixes,
)
from pandary.imports.csv_file import MAX_FILE_BYTES, CsvFileError, parse_csv_bytes
from pandary.imports.mapping import ColumnTarget, parse_target, suggest_targets
from pandary.imports.plan import ImportPlan, PlanOptions, ReportData, build_plan
from pandary.imports.values import normalize_cell, quote_cell, validate_tag_name
from pandary.imports.workspace import load_property_names, load_workspace_snapshot
from pandary.texts import phrase

router = APIRouter(prefix="/import", tags=["import"])
logger = logging.getLogger(__name__)
LOCK_NOT_AVAILABLE = "55P03"
CATALOGUE_CHANGING_DETAIL = "The catalogue is changing right now. Nothing was imported; try again."

Encoding = Literal["utf-8", "utf-16", "windows-1250", "windows-1252"]
Delimiter = Literal[",", ";", "\t"]


class InspectOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    encoding: Encoding | None = None
    delimiter: Delimiter | None = None


class ImportOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    encoding: Encoding | None = None
    delimiter: Delimiter | None = None
    decimal_comma: bool | None = None
    columns: dict[int, str] = Field(default_factory=dict)
    create_places: bool = True
    create_categories: bool = False
    create_collections: bool = False
    tag_all: str | None = None

    @field_validator("columns")
    @classmethod
    def validate_columns(cls, value: dict[int, str]) -> dict[int, str]:
        used: set[str] = set()
        cleaned: dict[int, str] = {}
        for index in sorted(value):
            if index < 0:
                raise ValueError("Column indexes must not be negative")
            target = parse_target(value[index])
            if target.canonical in used:
                raise ValueError(f"Target {quote_cell(target.canonical)} is used more than once")
            used.add(target.canonical)
            cleaned[index] = target.canonical
        return cleaned

    @field_validator("tag_all")
    @classmethod
    def validate_tag_all(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            return None
        if validate_tag_name(stripped) is None:
            raise ValueError("The tag for every new record can have at most 160 characters.")
        return stripped


class ImportColumnView(BaseModel):
    index: int
    heading: str
    samples: list[str]
    target: str | None


class ImportInspection(BaseModel):
    encoding: str
    delimiter: str
    decimal_comma: bool
    row_count: int
    columns: list[ImportColumnView]


class ImportIssueView(BaseModel):
    row: int
    level: Literal["error", "warning", "info"]
    column: str | None
    message: str


class ImportReportView(BaseModel):
    dry_run: bool
    applied: bool
    rows: int
    created: int
    existing: int
    deleted: int
    failed: int
    warnings: int
    new_places: list[str]
    new_categories: list[str]
    new_collections: list[str]
    new_tags: list[str]
    issues: list[ImportIssueView]
    issues_truncated: bool


def _options_from_form[ModelT: BaseModel](raw: str | None, model: type[ModelT]) -> ModelT:
    if raw is None or not raw.strip():
        return model()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="options must be valid JSON",
        ) from error
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="options must be a JSON object",
        )
    try:
        return model.model_validate(payload)
    except ValidationError as error:
        messages = []
        for detail in error.errors():
            location = ".".join(str(part) for part in detail["loc"])
            message = str(detail["msg"]).removeprefix("Value error, ")
            if location == "tag_all":
                messages.append(message)
            elif location:
                messages.append(f"{location}: {message}")
            else:
                messages.append(message)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="; ".join(messages) or "Invalid options",
        ) from error


async def _read_upload(file: UploadFile) -> bytes:
    chunks: list[bytes] = []
    total = 0
    try:
        while True:
            chunk = await file.read(min(64 * 1024, MAX_FILE_BYTES + 1 - total))
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_FILE_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail="The file is larger than the 5 MB limit.",
                )
            chunks.append(chunk)
    finally:
        await file.close()
    return b"".join(chunks)


def _report_view(report: ReportData) -> ImportReportView:
    return ImportReportView(
        dry_run=report.dry_run,
        applied=report.applied,
        rows=report.rows,
        created=report.created,
        existing=report.existing,
        deleted=report.deleted,
        failed=report.failed,
        warnings=report.warnings,
        new_places=report.new_places,
        new_categories=report.new_categories,
        new_collections=report.new_collections,
        new_tags=report.new_tags,
        issues=[
            ImportIssueView(
                row=issue.row,
                level=issue.level,
                column=issue.column,
                message=issue.message,
            )
            for issue in report.issues
        ],
        issues_truncated=report.issues_truncated,
    )


def _parse_options_model(options: ImportOptions, *, guessed_decimal_comma: bool) -> PlanOptions:
    columns: dict[int, ColumnTarget] = {
        index: parse_target(target) for index, target in options.columns.items()
    }
    return PlanOptions(
        decimal_comma=(
            options.decimal_comma if options.decimal_comma is not None else guessed_decimal_comma
        ),
        columns=columns,
        create_places=options.create_places,
        create_categories=options.create_categories,
        create_collections=options.create_collections,
        tag_all=options.tag_all,
    )


def _sample_values(values: list[str], encoding: str) -> list[str]:
    if encoding not in {"utf-8", "utf-16"}:
        values = sorted(
            values,
            key=lambda value: (
                not any(ord(character) > 127 and character.isalpha() for character in value)
            ),
        )
    return values[:3]


def _database_conflict_label(error: DBAPIError) -> str:
    original = error.orig
    diagnostics = getattr(original, "diag", None)
    constraint = getattr(diagnostics, "constraint_name", None) if diagnostics is not None else None
    sqlstate = getattr(original, "sqlstate", None) or getattr(original, "pgcode", None)
    return str(constraint or sqlstate or type(original).__name__)


@router.post("/records/inspect", response_model=ImportInspection)
async def inspect_records(
    file: Annotated[UploadFile, File()],
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
    options: Annotated[str | None, Form()] = None,
) -> ImportInspection:
    parsed_options = _options_from_form(options, InspectOptions)
    data = await _read_upload(file)
    try:
        parsed = await asyncio.to_thread(
            parse_csv_bytes,
            data,
            encoding=parsed_options.encoding,
            delimiter=parsed_options.delimiter,
        )
    except CsvFileError as error:
        raise HTTPException(status_code=error.status_code, detail=error.message) from error

    properties = await load_property_names(session, principal.workspace_id)
    suggestions = suggest_targets(parsed.headings, properties)
    columns: list[ImportColumnView] = []
    for index, heading in enumerate(parsed.headings):
        cells: list[str] = []
        for row in parsed.rows:
            cell = normalize_cell(row.cells[index]) if index < len(row.cells) else ""
            if cell:
                cells.append(cell)
        columns.append(
            ImportColumnView(
                index=index,
                heading=heading,
                samples=_sample_values(cells, parsed.encoding),
                target=suggestions[index],
            )
        )
    return ImportInspection(
        encoding=parsed.encoding,
        delimiter=parsed.delimiter,
        decimal_comma=parsed.decimal_comma,
        row_count=parsed.row_count,
        columns=columns,
    )


@router.post("/records", response_model=ImportReportView)
async def import_records(
    file: Annotated[UploadFile, File()],
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
    dry_run: Annotated[bool, Query()] = True,
    options: Annotated[str | None, Form()] = None,
) -> ImportReportView:
    parsed_options = _options_from_form(options, ImportOptions)
    data = await _read_upload(file)
    try:
        parsed = await asyncio.to_thread(
            parse_csv_bytes,
            data,
            encoding=parsed_options.encoding,
            delimiter=parsed_options.delimiter,
        )
    except CsvFileError as error:
        raise HTTPException(status_code=error.status_code, detail=error.message) from error
    for index in parsed_options.columns:
        if index >= len(parsed.headings):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=phrase(
                    "Column {column} does not exist; the file has {count} columns.",
                    column=index + 1,
                    count=len(parsed.headings),
                ),
            )
    plan_options = _parse_options_model(parsed_options, guessed_decimal_comma=parsed.decimal_comma)

    workspace_id = principal.workspace_id
    if dry_run:
        snapshot = await load_workspace_snapshot(session, workspace_id)
        plan = await asyncio.to_thread(build_plan, snapshot, parsed, plan_options, dry_run=True)
        return _report_view(plan.report)

    try:
        snapshot = await load_workspace_snapshot(session, workspace_id)
        pre_plan = await asyncio.to_thread(
            build_plan, snapshot, parsed, plan_options, dry_run=False
        )
        await acquire_import_lock(session, workspace_id=workspace_id)
        await acquire_plan_locks(session, workspace_id=workspace_id, plan=pre_plan)
        initial_parents = {
            parent_id for parent_id in pre_plan.existing_parent_ids if parent_id in snapshot.nodes
        }
        locked_parents = await lock_existing_parents(
            session, workspace_id=workspace_id, parent_ids=initial_parents
        )
        await lock_containment(session, workspace_id=workspace_id)
        locked_prefixes = await lock_counter_rows(
            session,
            workspace_id=workspace_id,
            prefixes=needed_counter_prefixes(pre_plan),
        )
        final_plan: ImportPlan | None = None
        for _attempt in range(4):
            snapshot = await load_workspace_snapshot(session, workspace_id)
            candidate = await asyncio.to_thread(
                build_plan, snapshot, parsed, plan_options, dry_run=False
            )
            missing_parents = {
                parent_id
                for parent_id in candidate.existing_parent_ids
                if parent_id in snapshot.nodes and parent_id not in locked_parents
            }
            missing_prefixes = needed_counter_prefixes(candidate) - locked_prefixes
            if not missing_parents and not missing_prefixes:
                final_plan = candidate
                break
            if missing_parents:
                # Out of the usual order, because the containment lock is already held:
                # give up instead of waiting for somebody who may be waiting for us.
                locked_parents |= await lock_existing_parents(
                    session, workspace_id=workspace_id, parent_ids=missing_parents, nowait=True
                )
            if missing_prefixes:
                locked_prefixes |= await lock_counter_rows(
                    session, workspace_id=workspace_id, prefixes=missing_prefixes
                )
        if final_plan is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=CATALOGUE_CHANGING_DETAIL,
            )
        if final_plan.has_errors:
            refused = _report_view(final_plan.report)
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=refused.model_dump(mode="json"),
            )
        operation_id = uuid.uuid7()
        now = datetime.now(UTC)
        applied_report = await apply_plan(
            session,
            principal=principal,
            plan=final_plan,
            operation_id=operation_id,
            now=now,
        )
        await session.commit()
        return _report_view(applied_report)
    except HTTPException:
        await session.rollback()
        raise
    except DBAPIError as error:
        await session.rollback()
        if isinstance(error, IntegrityError) or _database_conflict_label(error) in {
            DEADLOCK_DETECTED,
            LOCK_NOT_AVAILABLE,
        }:
            logger.warning(
                "CSV import rolled back after database conflict (%s)",
                _database_conflict_label(error),
            )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=CATALOGUE_CHANGING_DETAIL,
            ) from error
        raise
    except BaseException:
        await session.rollback()
        raise


__all__ = ["router"]

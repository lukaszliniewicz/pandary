from __future__ import annotations

import asyncio
import hashlib
import json
import time
import uuid
from contextlib import AbstractAsyncContextManager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, cast

import httpx
from fastapi import HTTPException, status
from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from pandary.books.google_books import GoogleBooksCatalogue
from pandary.books.models import BookLookupRequest
from pandary.books.open_library import OpenLibraryCatalogue
from pandary.books.ports import BookCatalogue
from pandary.books.service import BookLookupService
from pandary.config import Settings
from pandary.db.base import JsonObject, JsonValue
from pandary.db.locks import LockConnection, lock_connection
from pandary.db.models import (
    ExternalEvidenceArtifact,
    Node,
    Observation,
    ProcessingRun,
    StageRun,
    ToolConnection,
    ToolDefinitionRevision,
    ToolPolicyGrant,
    ToolPolicyRevision,
    ToolRun,
)
from pandary.secret_vault import credential_envelope_version, decrypt_connection_credentials
from pandary.tools.evidence import clean_external_text
from pandary.tools.external import (
    ExternalToolResponse,
    ToolConnectionConfig,
    jina_read,
    jina_search,
)
from pandary.tools.url_policy import UnsafeUrlError, validate_public_https_url

ExecutionContext = Literal["automatic", "explicit_request", "test_lab"]

_TOOL_SLOT_POLL_SECONDS = 0.1
_DEFAULT_CACHE_TTL_SECONDS = {
    "books.lookup": 7 * 24 * 60 * 60,
    "web.search": 60 * 60,
    "web.read": 24 * 60 * 60,
}
_DEFAULT_STALE_SECONDS = {
    "books.lookup": 14 * 24 * 60 * 60,
    "web.search": 24 * 60 * 60,
    "web.read": 7 * 24 * 60 * 60,
}
_DEFAULT_REQUESTS_PER_MINUTE = {
    "book_catalogues": 60,
    "google_books": 60,
    "open_library": 60,
    "jina_search_reader": 90,
    "jina_search": 90,
    "application_default": 60,
}
_DEFAULT_CONCURRENCY = {
    "book_catalogues": 2,
    "google_books": 2,
    "open_library": 1,
    "jina_search_reader": 2,
    "jina_search": 2,
    "application_default": 1,
}


@dataclass(frozen=True, slots=True)
class ToolExecutionResult:
    tool_run_id: uuid.UUID
    evidence_artifact_id: uuid.UUID
    tool_name: str
    normalized_result: JsonValue
    source_adapter: str
    untrusted_external_evidence: bool = True
    cache_status: str = "miss"


class ToolExecutionCancelled(Exception):
    """A stage target disappeared or its durable tool attempt was cancelled."""


@dataclass(frozen=True, slots=True)
class CacheConfiguration:
    enabled: bool
    ttl_seconds: int
    stale_if_error_seconds: int
    retention_class: str


@dataclass(frozen=True, slots=True)
class RateConfiguration:
    requests_per_minute: int
    concurrency_limit: int


def _allowed(execution_mode: str, context: ExecutionContext) -> bool:
    if execution_mode == "denied":
        return False
    if context == "test_lab":
        return True
    if context == "explicit_request":
        return execution_mode in {"automatic", "explicit_request"}
    return execution_mode == "automatic"


def _positive_int(value: object, default: int, maximum: int) -> int:
    if isinstance(value, int) and not isinstance(value, bool) and 0 < value <= maximum:
        return value
    return default


def _decimal(value: object) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        parsed = Decimal(str(value))
    except InvalidOperation, ValueError:
        return None
    return parsed if parsed.is_finite() and parsed >= 0 else None


def _redacted_arguments(arguments: dict[str, Any], encoded: bytes) -> JsonObject:
    return {
        "keys": sorted(arguments),
        "byte_size": len(encoded),
        "sha256": hashlib.sha256(encoded).hexdigest(),
    }


def _credentials(connection: ToolConnection, settings: Settings) -> dict[str, Any]:
    if connection.credential_ciphertext is None:
        return {}
    return decrypt_connection_credentials(
        connection.credential_ciphertext,
        settings=settings,
        workspace_id=connection.workspace_id,
        record_id=connection.id,
        record_type="tool_connection",
        envelope_version=credential_envelope_version(connection),
        key_id=connection.credential_key_id,
    )


def _connection_config(connection: ToolConnection, settings: Settings) -> ToolConnectionConfig:
    return ToolConnectionConfig(
        adapter_type=connection.adapter_type,
        endpoint=connection.endpoint,
        credentials=_credentials(connection, settings),
        options=connection.options,
    )


async def _book_lookup(
    client: httpx.AsyncClient,
    settings: Settings,
    connection: ToolConnection | None,
    arguments: dict[str, Any],
) -> JsonValue:
    request = BookLookupRequest.model_validate(arguments)
    catalogues: list[BookCatalogue] = []
    if connection is None:
        if settings.google_books_api_key is not None:
            catalogues.append(
                GoogleBooksCatalogue(
                    client,
                    api_key=settings.google_books_api_key.get_secret_value(),
                )
            )
        if settings.open_library_contact:
            catalogues.append(OpenLibraryCatalogue(client, settings.open_library_contact))
    else:
        config = _connection_config(connection, settings)
        api_key = config.credentials.get("google_books_api_key") or config.credentials.get(
            "api_key"
        )
        if connection.adapter_type in {"book_catalogues", "google_books"}:
            if isinstance(api_key, str) and api_key:
                catalogues.append(
                    GoogleBooksCatalogue(
                        client,
                        api_key=api_key,
                        endpoint=connection.endpoint,
                    )
                )
            elif connection.adapter_type == "google_books":
                raise ValueError("Google Books tool connections require an API key")
        contact = config.options.get("contact")
        if connection.adapter_type in {"book_catalogues", "open_library"}:
            if not isinstance(contact, str) or not contact.strip():
                raise ValueError("Open Library tool connections require a contact identity")
            catalogues.append(
                OpenLibraryCatalogue(
                    client,
                    contact=contact,
                    endpoint=connection.endpoint,
                )
            )
    if not catalogues:
        raise ValueError("No usable book catalogue adapter is configured")
    return (await BookLookupService(catalogues).lookup(request)).model_dump(mode="json")


def _cache_configuration(connection: ToolConnection | None, tool_name: str) -> CacheConfiguration:
    policy = connection.cache_policy if connection is not None else {}
    enabled = policy.get("enabled") is True
    ttl = _positive_int(
        policy.get("ttl_seconds"),
        _DEFAULT_CACHE_TTL_SECONDS.get(tool_name, 3_600),
        31_536_000,
    )
    stale = _positive_int(
        policy.get("stale_if_error_seconds"),
        _DEFAULT_STALE_SECONDS.get(tool_name, 86_400),
        31_536_000,
    )
    retention = policy.get("retention_class")
    if retention not in {"cache", "short", "catalogue", "preserved"}:
        retention = "cache" if enabled else "short"
    return CacheConfiguration(enabled, ttl, stale, retention)


def _rate_configuration(connection: ToolConnection | None) -> RateConfiguration:
    adapter = connection.adapter_type if connection is not None else "application_default"
    configured = connection.rate_limits if connection is not None else {}
    return RateConfiguration(
        requests_per_minute=_positive_int(
            configured.get("requests_per_minute"),
            _DEFAULT_REQUESTS_PER_MINUTE[adapter],
            100_000,
        ),
        concurrency_limit=_positive_int(
            configured.get("concurrency_limit"),
            _DEFAULT_CONCURRENCY[adapter],
            1_000,
        ),
    )


def _allowed_domains(policy: ToolPolicyRevision) -> frozenset[str] | None:
    values = frozenset(value for value in policy.permitted_domains if isinstance(value, str))
    return values or None


def _automatic_search_allowed(
    policy: ToolPolicyRevision,
    arguments: dict[str, Any],
) -> bool:
    if policy.privacy_rules.get("allow_sensitive_queries") is True:
        return True
    return (
        arguments.get("purpose") == "book_metadata"
        and policy.privacy_rules.get("allow_automatic_book_fallback_queries") is True
    )


def _effective_arguments(
    *,
    tool_name: str,
    arguments: dict[str, Any],
    policy: ToolPolicyRevision,
    definition: ToolDefinitionRevision,
    context: ExecutionContext,
) -> tuple[dict[str, Any], str | None]:
    if (
        definition.privacy_class == "sensitive_query"
        and context == "automatic"
        and not _automatic_search_allowed(policy, arguments)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The active policy does not permit this automatic sensitive query",
        )
    if tool_name == "books.lookup":
        request = BookLookupRequest.model_validate(arguments)
        normalized = request.model_dump(mode="json", exclude_none=True)
        query_limit = _positive_int(
            policy.privacy_rules.get("maximum_query_characters"),
            240,
            500,
        )
        for key in ("title", "author"):
            if isinstance(normalized.get(key), str):
                normalized[key] = normalized[key][:query_limit]
        return normalized, None
    if tool_name == "web.search":
        query_limit = _positive_int(
            policy.privacy_rules.get("maximum_query_characters"),
            240,
            500,
        )
        query = clean_external_text(
            arguments.get("query"),
            maximum_characters=query_limit,
            collapse_whitespace=True,
        )
        limit = arguments.get("limit", 5)
        if query is None or not isinstance(limit, int) or isinstance(limit, bool):
            raise ValueError("web.search requires a query and integer limit")
        purpose = arguments.get("purpose")
        if purpose not in {None, "book_metadata", "object_identification", "user_research"}:
            raise ValueError("web.search purpose is not recognized")
        return {
            "query": query,
            "limit": max(1, min(limit, 5)),
            **({"purpose": purpose} if purpose is not None else {}),
        }, None
    if tool_name == "web.read":
        raw_url = arguments.get("url")
        maximum = arguments.get("max_characters", 20_000)
        if (
            not isinstance(raw_url, str)
            or not isinstance(maximum, int)
            or isinstance(maximum, bool)
        ):
            raise ValueError("web.read requires a URL and integer character limit")
        try:
            validated = validate_public_https_url(
                raw_url,
                allowed_domains=_allowed_domains(policy),
            ).url
        except UnsafeUrlError as error:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(error)) from error
        return {
            "url": validated,
            "max_characters": max(500, min(maximum, 50_000)),
        }, validated
    raise ValueError(f"Unsupported tool: {tool_name}")


def _safe_search_results(result: JsonValue, policy: ToolPolicyRevision) -> JsonValue:
    if not isinstance(result, dict) or not isinstance(result.get("results"), list):
        return {"results": [], "discarded_unsafe_results": 0}
    safe: list[JsonObject] = []
    discarded = 0
    for item in result["results"]:
        if not isinstance(item, dict) or not isinstance(item.get("url"), str):
            discarded += 1
            continue
        try:
            canonical = validate_public_https_url(
                item["url"],
                allowed_domains=_allowed_domains(policy),
            ).url
        except UnsafeUrlError:
            discarded += 1
            continue
        safe.append({**item, "url": canonical})
    return {"results": safe, "discarded_unsafe_results": discarded}


def _slot_timeout() -> TimeoutError:
    return TimeoutError("Tool execution waited beyond its wall-time budget")


async def _slot_poll() -> None:
    await asyncio.sleep(_TOOL_SLOT_POLL_SECONDS)


def _engine(session: AsyncSession) -> AsyncEngine:
    bound = session.bind
    if not isinstance(bound, AsyncEngine):
        raise TypeError("Guarded tool execution requires an async database engine")
    return bound


async def _evidence_for_run(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    run: ToolRun,
) -> ExternalEvidenceArtifact | None:
    raw_id = run.usage.get("evidence_artifact_id")
    try:
        evidence_id = uuid.UUID(str(raw_id))
    except TypeError, ValueError, AttributeError:
        return None
    return cast(
        ExternalEvidenceArtifact | None,
        await session.scalar(
            select(ExternalEvidenceArtifact).where(
                ExternalEvidenceArtifact.id == evidence_id,
                ExternalEvidenceArtifact.workspace_id == workspace_id,
            )
        ),
    )


async def _cache_candidate(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    definition_id: uuid.UUID,
    connection_id: uuid.UUID | None,
    arguments_hash: bytes,
    configuration: CacheConfiguration,
) -> tuple[ExternalEvidenceArtifact | None, ExternalEvidenceArtifact | None]:
    if not configuration.enabled:
        return None, None
    connection_clause = (
        ToolRun.tool_connection_id == connection_id
        if connection_id is not None
        else ToolRun.tool_connection_id.is_(None)
    )
    oldest = datetime.now(UTC) - timedelta(
        seconds=configuration.ttl_seconds + configuration.stale_if_error_seconds
    )
    evidence = await session.scalar(
        select(ExternalEvidenceArtifact)
        .join(ToolRun, ExternalEvidenceArtifact.tool_run_id == ToolRun.id)
        .where(
            ToolRun.workspace_id == workspace_id,
            ToolRun.tool_definition_revision_id == definition_id,
            connection_clause,
            ToolRun.arguments_hash == arguments_hash,
            ToolRun.state == "succeeded",
            ExternalEvidenceArtifact.workspace_id == workspace_id,
            ExternalEvidenceArtifact.retrieved_at >= oldest,
        )
        .order_by(ExternalEvidenceArtifact.retrieved_at.desc())
        .limit(1)
    )
    if evidence is None:
        return None, None
    fresh_after = datetime.now(UTC) - timedelta(seconds=configuration.ttl_seconds)
    return (evidence, None) if evidence.retrieved_at >= fresh_after else (None, evidence)


async def _stage_call_budget(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    policy: ToolPolicyRevision,
    stage_run_id: uuid.UUID | None,
) -> None:
    if stage_run_id is None:
        return
    previous_calls = await session.scalar(
        select(func.count(ToolRun.id)).where(
            ToolRun.workspace_id == workspace_id,
            ToolRun.stage_run_id == stage_run_id,
            ToolRun.policy_revision_id == policy.id,
        )
    )
    if (previous_calls or 0) >= policy.maximum_calls:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="The stage tool-call budget is exhausted",
        )


async def _cost_budget(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    policy: ToolPolicyRevision,
    stage_run_id: uuid.UUID | None,
    estimated_call_cost: Decimal | None,
) -> None:
    if policy.maximum_estimated_cost is None:
        return
    if estimated_call_cost is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The tool connection has no enforceable per-call cost estimate",
        )
    spent = Decimal(0)
    if stage_run_id is not None:
        usages = (
            await session.scalars(
                select(ToolRun.usage).where(
                    ToolRun.workspace_id == workspace_id,
                    ToolRun.stage_run_id == stage_run_id,
                    ToolRun.policy_revision_id == policy.id,
                )
            )
        ).all()
        for usage in usages:
            amount = _decimal(usage.get("estimated_cost"))
            if amount is not None:
                spent += amount
    if spent + estimated_call_cost > policy.maximum_estimated_cost:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="The stage tool cost budget is exhausted",
        )


async def _enforce_rate_limit(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID | None,
    definition_id: uuid.UUID,
    configuration: RateConfiguration,
) -> None:
    key = f"pandary-tool-rate:{workspace_id}:{connection_id or definition_id}"
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": key},
    )
    cutoff = datetime.now(UTC) - timedelta(minutes=1)
    connection_clause = (
        ToolRun.tool_connection_id == connection_id
        if connection_id is not None
        else ToolRun.tool_connection_id.is_(None)
    )
    started = [
        value
        for value in (
            (
                await session.scalars(
                    select(ToolRun.started_at)
                    .where(
                        ToolRun.workspace_id == workspace_id,
                        connection_clause,
                        ToolRun.started_at >= cutoff,
                        ToolRun.cache_status.notin_({"hit", "replay"}),
                    )
                    .order_by(ToolRun.started_at)
                )
            ).all()
        )
        if value is not None
    ]
    if len(started) >= configuration.requests_per_minute:
        retry_after = max(1, round(60 - (datetime.now(UTC) - started[0]).total_seconds()))
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="The tool connection request-rate limit is exhausted",
            headers={"Retry-After": str(retry_after)},
        )


def _estimated_call_cost(connection: ToolConnection | None) -> Decimal | None:
    if connection is None or connection.adapter_type in {
        "book_catalogues",
        "google_books",
        "open_library",
    }:
        return Decimal(0)
    return _decimal(connection.options.get("estimated_cost_per_call"))


def _failure(error: BaseException) -> tuple[str, str]:
    if isinstance(error, httpx.HTTPStatusError):
        code = error.response.status_code
        return f"upstream_http_{code}", f"The tool provider returned HTTP {code}."
    if isinstance(error, httpx.HTTPError):
        return type(error).__name__, "The tool provider transport failed."
    if isinstance(error, TimeoutError):
        return "wall_time_exceeded", "The tool wall-time budget was exceeded."
    return type(error).__name__, str(error)[:500]


async def _invoke_external(
    *,
    client: httpx.AsyncClient,
    settings: Settings,
    connection: ToolConnection | None,
    tool_name: str,
    arguments: dict[str, Any],
    policy: ToolPolicyRevision,
) -> tuple[JsonValue, JsonObject, str | None]:
    if tool_name == "books.lookup":
        return await _book_lookup(client, settings, connection, arguments), {}, None
    if connection is None:
        raise ValueError(f"{tool_name} requires an active external connection")
    config = _connection_config(connection, settings)
    response: ExternalToolResponse
    if tool_name == "web.search":
        response = await jina_search(
            client,
            config,
            query=arguments["query"],
            limit=arguments["limit"],
        )
        return _safe_search_results(response.result, policy), response.usage, None
    if tool_name == "web.read":
        response = await jina_read(
            client,
            config,
            url=arguments["url"],
            max_characters=arguments["max_characters"],
        )
        return response.result, response.usage, arguments["url"]
    raise ValueError(f"Unsupported tool: {tool_name}")


def _result_bytes(value: JsonValue) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _stronger_retention(current: str, requested: str) -> str:
    rank = {"short": 0, "cache": 1, "catalogue": 2, "preserved": 3}
    return requested if rank[requested] > rank[current] else current


async def _lock_active_stage_target(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    stage_run_id: uuid.UUID | None,
) -> None:
    """Use the node-before-tool terminal-write order for processing-owned tools."""

    if stage_run_id is None:
        return
    row = (
        await session.execute(
            select(ProcessingRun, Observation)
            .join(
                StageRun,
                (StageRun.processing_run_id == ProcessingRun.id)
                & (StageRun.workspace_id == ProcessingRun.workspace_id),
            )
            .outerjoin(
                Observation,
                (Observation.id == ProcessingRun.observation_id)
                & (Observation.workspace_id == ProcessingRun.workspace_id),
            )
            .where(
                StageRun.id == stage_run_id,
                StageRun.workspace_id == workspace_id,
                ProcessingRun.workspace_id == workspace_id,
            )
        )
    ).one_or_none()
    if row is None:
        raise ToolExecutionCancelled("The processing stage disappeared before tool completion")
    processing_run, observation = row
    configured_target = processing_run.input_manifest.get("target_node_id")
    if configured_target is None:
        target_node_id = observation.node_id if observation is not None else None
    else:
        try:
            target_node_id = uuid.UUID(str(configured_target))
        except ValueError as error:
            raise ToolExecutionCancelled(
                "The processing run has an invalid catalogue target"
            ) from error
    if target_node_id is None:
        return
    live_target = await session.scalar(
        select(Node.id)
        .where(
            Node.id == target_node_id,
            Node.workspace_id == workspace_id,
            Node.deleted_at.is_(None),
        )
        .with_for_update()
    )
    if live_target is None:
        raise ToolExecutionCancelled("The processing target was deleted before tool completion")


async def _lock_terminal_tool_run(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    tool_run_id: uuid.UUID,
    stage_run_id: uuid.UUID | None,
) -> ToolRun:
    """Refresh and lock a ToolRun so cancellation cannot be overwritten by success."""

    await _lock_active_stage_target(
        session,
        workspace_id=workspace_id,
        stage_run_id=stage_run_id,
    )
    current = await session.scalar(
        select(ToolRun)
        .where(ToolRun.id == tool_run_id, ToolRun.workspace_id == workspace_id)
        .execution_options(populate_existing=True)
        .with_for_update()
    )
    if current is None:
        raise RuntimeError("The durable tool attempt disappeared")
    if current.state == "cancelled":
        raise ToolExecutionCancelled("The tool attempt was cancelled before completion")
    if current.state != "running":
        raise ToolExecutionCancelled("The tool attempt is no longer active for completion")
    return current


async def execute_tool(
    session: AsyncSession,
    *,
    client: httpx.AsyncClient,
    settings: Settings,
    workspace_id: uuid.UUID,
    policy_id: uuid.UUID,
    tool_name: str,
    arguments: dict[str, Any],
    idempotency_key: str,
    context: ExecutionContext,
    stage_run_id: uuid.UUID | None = None,
    _cache_slot: tuple[LockConnection, float] | None = None,
) -> ToolExecutionResult:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"pandary-tool-idempotency:{workspace_id}:{idempotency_key}"},
    )
    existing = await session.scalar(
        select(ToolRun).where(
            ToolRun.workspace_id == workspace_id,
            ToolRun.idempotency_key == idempotency_key,
        )
    )
    row = (
        await session.execute(
            select(ToolPolicyRevision, ToolPolicyGrant, ToolDefinitionRevision, ToolConnection)
            .join(
                ToolPolicyGrant,
                ToolPolicyGrant.policy_revision_id == ToolPolicyRevision.id,
            )
            .join(
                ToolDefinitionRevision,
                ToolDefinitionRevision.id == ToolPolicyGrant.tool_definition_revision_id,
            )
            .outerjoin(ToolConnection, ToolConnection.id == ToolPolicyGrant.tool_connection_id)
            .where(
                ToolPolicyRevision.id == policy_id,
                ToolPolicyRevision.workspace_id == workspace_id,
                ToolPolicyGrant.workspace_id == workspace_id,
                or_(ToolConnection.id.is_(None), ToolConnection.workspace_id == workspace_id),
                ToolPolicyRevision.lifecycle_state == "active",
                ToolDefinitionRevision.stable_name == tool_name,
            )
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The active policy does not grant this tool",
        )
    policy, grant, definition, connection = row
    if not _allowed(grant.execution_mode, context):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The tool is not allowed in this execution context",
        )
    if connection is not None and connection.lifecycle_state != "active":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The tool connection is not active",
        )
    allowed_adapters = {
        "books.lookup": {"book_catalogues", "google_books", "open_library"},
        "web.search": {"jina_search_reader", "jina_search"},
        "web.read": {"jina_search_reader"},
    }
    if connection is not None and connection.adapter_type not in allowed_adapters.get(
        tool_name, set()
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The granted tool connection uses an incompatible adapter",
        )

    original_bytes = _result_bytes(arguments)
    if len(original_bytes) > policy.maximum_input_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="Tool input too large",
        )
    try:
        effective_arguments, source_url = _effective_arguments(
            tool_name=tool_name,
            arguments=arguments,
            policy=policy,
            definition=definition,
            context=context,
        )
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(error),
        ) from error
    encoded_arguments = _result_bytes(effective_arguments)
    arguments_hash = hashlib.sha256(encoded_arguments).digest()
    connection_id = connection.id if connection is not None else None
    source_adapter = connection.adapter_type if connection is not None else "application_default"

    if existing is not None:
        evidence = await _evidence_for_run(
            session,
            workspace_id=workspace_id,
            run=existing,
        )
        if (
            existing.state == "succeeded"
            and evidence is not None
            and existing.policy_revision_id == policy.id
            and existing.tool_definition_revision_id == definition.id
            and existing.arguments_hash == arguments_hash
        ):
            return ToolExecutionResult(
                tool_run_id=existing.id,
                evidence_artifact_id=evidence.id,
                tool_name=tool_name,
                normalized_result=evidence.normalized_result,
                source_adapter=evidence.source_adapter,
                cache_status="replay",
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="That tool execution idempotency key is already in use",
        )

    await _stage_call_budget(
        session,
        workspace_id=workspace_id,
        policy=policy,
        stage_run_id=stage_run_id,
    )
    cache_configuration = _cache_configuration(connection, tool_name)
    rate_configuration = _rate_configuration(connection)
    estimated_cost = _estimated_call_cost(connection)
    deadline = time.monotonic() + policy.maximum_wall_time_ms / 1000
    cache_key = (
        f"pandary-tool-cache:{workspace_id}:{definition.id}:{connection_id}:{arguments_hash.hex()}"
    )

    # One lock connection carries both the cache slot and the provider slot, so a miss
    # holds a single pooled connection for as long as the external call runs.
    if _cache_slot is not None:
        # Called again by the wait below: the slot is already held, with the original
        # deadline, and the checks above have just run again.
        held_locks, deadline = _cache_slot
        connection_scope: AbstractAsyncContextManager[LockConnection] = nullcontext(held_locks)
    else:
        connection_scope = lock_connection(_engine(session))
    async with connection_scope as locks:
        if _cache_slot is None and await locks.try_slots(cache_key, 1) is None:
            # Waiting must not keep the request transaction (and the idempotency lock
            # it holds) open. Once the slot is won it is kept, and everything above is
            # checked again against what changed while this call waited.
            await session.commit()
            await locks.acquire_slot(
                cache_key,
                1,
                busy=_slot_timeout,
                deadline=deadline,
                poll=_slot_poll,
            )
            return await execute_tool(
                session,
                client=client,
                settings=settings,
                workspace_id=workspace_id,
                policy_id=policy_id,
                tool_name=tool_name,
                arguments=arguments,
                idempotency_key=idempotency_key,
                context=context,
                stage_run_id=stage_run_id,
                _cache_slot=(locks, deadline),
            )
        fresh, stale = await _cache_candidate(
            session,
            workspace_id=workspace_id,
            definition_id=definition.id,
            connection_id=connection_id,
            arguments_hash=arguments_hash,
            configuration=cache_configuration,
        )
        if fresh is not None:
            await _lock_active_stage_target(
                session,
                workspace_id=workspace_id,
                stage_run_id=stage_run_id,
            )
            now = datetime.now(UTC)
            run = ToolRun(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                stage_run_id=stage_run_id,
                tool_definition_revision_id=definition.id,
                tool_connection_id=connection_id,
                policy_revision_id=policy.id,
                idempotency_key=idempotency_key,
                state="succeeded",
                arguments_redacted=_redacted_arguments(effective_arguments, encoded_arguments),
                arguments_hash=arguments_hash,
                cache_status="hit",
                usage={
                    "latency_ms": 0,
                    "input_bytes": len(encoded_arguments),
                    "output_bytes": len(_result_bytes(fresh.normalized_result)),
                    "evidence_artifact_id": str(fresh.id),
                    "estimated_cost": "0",
                },
                started_at=now,
                completed_at=now,
            )
            session.add(run)
            await session.commit()
            return ToolExecutionResult(
                tool_run_id=run.id,
                evidence_artifact_id=fresh.id,
                tool_name=tool_name,
                normalized_result=fresh.normalized_result,
                source_adapter=fresh.source_adapter,
                cache_status="hit",
            )

        await _cost_budget(
            session,
            workspace_id=workspace_id,
            policy=policy,
            stage_run_id=stage_run_id,
            estimated_call_cost=estimated_cost,
        )
        await _enforce_rate_limit(
            session,
            workspace_id=workspace_id,
            connection_id=connection_id,
            definition_id=definition.id,
            configuration=rate_configuration,
        )
        run = ToolRun(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            stage_run_id=stage_run_id,
            tool_definition_revision_id=definition.id,
            tool_connection_id=connection_id,
            policy_revision_id=policy.id,
            idempotency_key=idempotency_key,
            state="running",
            arguments_redacted=_redacted_arguments(effective_arguments, encoded_arguments),
            arguments_hash=arguments_hash,
            cache_status="miss",
            started_at=datetime.now(UTC),
        )
        session.add(run)
        await session.commit()
        started = time.monotonic()
        try:
            provider_prefix = (
                f"pandary-tool-provider:{workspace_id}:{connection_id or definition.id}"
            )
            provider_slot = await locks.acquire_slot(
                provider_prefix,
                rate_configuration.concurrency_limit,
                busy=_slot_timeout,
                deadline=deadline,
                poll=_slot_poll,
            )
            try:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Tool wall-time budget exceeded")
                async with asyncio.timeout(remaining):
                    (
                        normalized_result,
                        provider_usage,
                        returned_source_url,
                    ) = await _invoke_external(
                        client=client,
                        settings=settings,
                        connection=connection,
                        tool_name=tool_name,
                        arguments=effective_arguments,
                        policy=policy,
                    )
            finally:
                await locks.unlock_slot(provider_prefix, provider_slot)
            source_url = returned_source_url or source_url
            encoded_result = _result_bytes(normalized_result)
            if len(encoded_result) > policy.maximum_output_bytes:
                raise ValueError("Tool output exceeded the active result-size budget")
        except asyncio.CancelledError:
            current = await session.get(ToolRun, run.id)
            if current is not None and current.state == "running":
                current.state = "cancelled"
                current.failure_code = "caller_cancelled"
                current.failure_detail = "The caller cancelled guarded tool execution."
                current.usage = {
                    "latency_ms": round((time.monotonic() - started) * 1000),
                    "input_bytes": len(encoded_arguments),
                    "estimated_cost": (
                        format(estimated_cost, "f") if estimated_cost is not None else None
                    ),
                }
                current.completed_at = datetime.now(UTC)
                await session.commit()
            raise
        except (httpx.HTTPError, UnsafeUrlError, ValueError, TimeoutError) as error:
            failure_code, failure_detail = _failure(error)
            current = await _lock_terminal_tool_run(
                session,
                workspace_id=workspace_id,
                tool_run_id=run.id,
                stage_run_id=stage_run_id,
            )
            if stale is not None:
                current.state = "succeeded"
                current.cache_status = "stale"
                current.usage = {
                    "latency_ms": round((time.monotonic() - started) * 1000),
                    "input_bytes": len(encoded_arguments),
                    "output_bytes": len(_result_bytes(stale.normalized_result)),
                    "evidence_artifact_id": str(stale.id),
                    "estimated_cost": (
                        format(estimated_cost, "f") if estimated_cost is not None else None
                    ),
                    "stale_reason": failure_code,
                }
                current.completed_at = datetime.now(UTC)
                await session.commit()
                return ToolExecutionResult(
                    tool_run_id=current.id,
                    evidence_artifact_id=stale.id,
                    tool_name=tool_name,
                    normalized_result=stale.normalized_result,
                    source_adapter=stale.source_adapter,
                    cache_status="stale",
                )
            current.state = "failed"
            current.failure_code = failure_code
            current.failure_detail = failure_detail
            current.usage = {
                "latency_ms": round((time.monotonic() - started) * 1000),
                "input_bytes": len(encoded_arguments),
                "estimated_cost": (
                    format(estimated_cost, "f") if estimated_cost is not None else None
                ),
            }
            current.completed_at = datetime.now(UTC)
            await session.commit()
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="The guarded tool execution failed",
            ) from error

        checksum_payload = {
            "tool_name": tool_name,
            "tool_definition_revision_id": str(definition.id),
            "tool_connection_id": str(connection_id) if connection_id is not None else None,
            "source_adapter": source_adapter,
            "source_url": source_url,
            "arguments_hash": arguments_hash.hex(),
            "result": normalized_result,
        }
        checksum = hashlib.sha256(_result_bytes(checksum_payload)).hexdigest()
        now = datetime.now(UTC)
        current = await _lock_terminal_tool_run(
            session,
            workspace_id=workspace_id,
            tool_run_id=run.id,
            stage_run_id=stage_run_id,
        )
        expires_at = (
            now + timedelta(seconds=cache_configuration.ttl_seconds)
            if cache_configuration.enabled
            else None
        )
        evidence = await session.scalar(
            select(ExternalEvidenceArtifact).where(
                ExternalEvidenceArtifact.workspace_id == workspace_id,
                ExternalEvidenceArtifact.content_checksum == checksum,
            )
        )
        if evidence is None:
            evidence = ExternalEvidenceArtifact(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                tool_run_id=current.id,
                source_adapter=source_adapter,
                source_url=source_url,
                retrieved_at=now,
                content_checksum=checksum,
                normalized_result=normalized_result,
                evidence_excerpt=None,
                attribution=(
                    connection.attribution_requirements if connection is not None else None
                ),
                retention_class=cache_configuration.retention_class,
                expires_at=expires_at,
            )
            session.add(evidence)
            await session.flush()
        else:
            # A successful revalidation refreshes the content-addressed artifact while
            # the new ToolRun preserves the fact that another external call occurred.
            evidence.retrieved_at = now
            evidence.expires_at = expires_at
            evidence.retention_class = _stronger_retention(
                evidence.retention_class,
                cache_configuration.retention_class,
            )
            if evidence.attribution is None and connection is not None:
                evidence.attribution = connection.attribution_requirements
        current.state = "succeeded"
        current.usage = {
            "latency_ms": round((time.monotonic() - started) * 1000),
            "input_bytes": len(encoded_arguments),
            "output_bytes": len(encoded_result),
            "evidence_artifact_id": str(evidence.id),
            "estimated_cost": format(estimated_cost, "f") if estimated_cost is not None else None,
            "provider": provider_usage,
        }
        current.completed_at = datetime.now(UTC)
        await session.commit()
        return ToolExecutionResult(
            tool_run_id=current.id,
            evidence_artifact_id=evidence.id,
            tool_name=tool_name,
            normalized_result=normalized_result,
            source_adapter=source_adapter,
        )

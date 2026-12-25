#!/usr/bin/env python3
"""Evaluate real generation endpoints against a hash-pinned private media corpus.

The committed manifest contains no media paths or credentials. Operators provide a
private media root and either an existing Pandary provider/endpoint pair or a bounded
ad-hoc OpenAI-compatible endpoint. The full report is written only to the requested
local path; stdout contains an aggregate without model text or private evidence.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib.metadata
import json
import math
import os
import platform
import statistics
import sys
import time
import uuid
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import httpx

from pandary.ai.configured_endpoint import load_configured_generation_endpoint
from pandary.ai.invoke import (
    InvocationRequest,
    ModelOutputError,
    StructuredOutputMode,
    endpoint_generation_request_parameters,
    invoke_model,
)
from pandary.ai.model_presets import MODEL_PRESETS, ModelPreset
from pandary.ai.provider_probe import ProviderProbeConfig
from pandary.ai.usage import metered_usage
from pandary.config import get_settings
from pandary.db.base import JsonObject
from pandary.evaluation.generation import (
    GenerationCaseScore,
    GenerationEvaluationCase,
    GenerationEvaluationManifest,
    automatic_quality_gate_passes,
    load_case_media,
    load_generation_manifest,
    score_generation_content,
)
from pandary.processing.prompts import (
    CATALOGUE_PROPOSAL_SCHEMA_NAME,
    catalogue_proposal_instruction,
    catalogue_proposal_schema,
)


@dataclass(frozen=True, slots=True)
class EvaluationEndpoint:
    provider_type: str
    config: ProviderProbeConfig
    provider_model_id: str
    api_dialect: str
    pricing: JsonObject
    reasoning_mapping: JsonObject
    default_parameters: JsonObject
    summary: JsonObject


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--media-root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument(
        "--minimum-pass-rate",
        type=float,
        default=1.0,
        help="Required automatic pass rate from 0 to 1 (default: 1)",
    )
    parser.add_argument("--provider-id")
    parser.add_argument("--endpoint-id")
    parser.add_argument("--preset-key")
    parser.add_argument("--reasoning-preset")
    parser.add_argument("--provider-type", default="openai_compatible")
    parser.add_argument("--base-url")
    parser.add_argument("--model-id")
    parser.add_argument(
        "--api-dialect",
        choices=(
            "openai_chat",
            "openai_responses",
            "vertex_generate_content",
            "anthropic_messages",
        ),
        default="openai_chat",
    )
    parser.add_argument("--auth-strategy", default="none")
    parser.add_argument("--api-key-env")
    parser.add_argument(
        "--request-parameters-json",
        default="{}",
        help="Non-secret provider request defaults as one JSON object",
    )
    parser.add_argument(
        "--structured-output-mode",
        choices=("json_object", "json_schema", "prompt_only"),
    )
    args = parser.parse_args()
    if args.repeat < 1 or args.repeat > 20:
        parser.error("--repeat must be between 1 and 20")
    if args.concurrency < 1 or args.concurrency > 32:
        parser.error("--concurrency must be between 1 and 32")
    if not 0 <= args.minimum_pass_rate <= 1:
        parser.error("--minimum-pass-rate must be between 0 and 1")
    configured = bool(args.provider_id or args.endpoint_id)
    if configured and not (args.provider_id and args.endpoint_id):
        parser.error("--provider-id and --endpoint-id must be supplied together")
    if not configured and not (args.base_url and args.model_id):
        parser.error("Use a provider/endpoint pair or supply --base-url and --model-id")
    try:
        request_parameters = json.loads(args.request_parameters_json)
    except ValueError:
        parser.error("--request-parameters-json must be valid JSON")
    if not isinstance(request_parameters, dict):
        parser.error("--request-parameters-json must be one JSON object")
    args.request_parameters = {str(key): value for key, value in request_parameters.items()}
    return args


def _preset(key: str | None) -> ModelPreset | None:
    if key is None:
        return None
    preset = next((candidate for candidate in MODEL_PRESETS if candidate.key == key), None)
    if preset is None:
        raise ValueError(f"Unknown model preset: {key}")
    return preset


async def _endpoint(args: argparse.Namespace) -> EvaluationEndpoint:
    selected_preset = _preset(args.preset_key)
    if args.provider_id:
        configured = await load_configured_generation_endpoint(
            get_settings(),
            provider_id=uuid.UUID(args.provider_id),
            endpoint_id=uuid.UUID(args.endpoint_id),
        )
        if selected_preset is not None and (
            configured.provider_type not in selected_preset.provider_types
            or configured.provider_model_id not in selected_preset.provider_model_ids
        ):
            raise ValueError("The selected preset does not match the configured endpoint")
        default_parameters = dict(configured.default_parameters)
        if selected_preset is not None:
            default_parameters.update(selected_preset.default_parameters)
        default_parameters.update(args.request_parameters)
        return EvaluationEndpoint(
            provider_type=configured.provider_type,
            config=configured.config,
            provider_model_id=configured.provider_model_id,
            api_dialect=configured.api_dialect,
            pricing=(selected_preset.pricing if selected_preset else configured.pricing),
            reasoning_mapping=(
                selected_preset.reasoning_mapping
                if selected_preset
                else configured.reasoning_mapping
            ),
            default_parameters=default_parameters,
            summary={
                "provider_id": str(configured.provider_id),
                "endpoint_id": str(configured.endpoint_id),
                "provider_type": configured.provider_type,
                "provider_display_name": configured.provider_display_name,
                "provider_model_id": configured.provider_model_id,
                "endpoint_display_alias": configured.endpoint_display_alias,
                "endpoint_revision": configured.endpoint_revision,
                "endpoint_version": configured.endpoint_version,
                "endpoint_lifecycle_state": configured.endpoint_lifecycle_state,
                "api_dialect": configured.api_dialect,
                "preset_key": selected_preset.key if selected_preset else None,
            },
        )

    credentials: dict[str, Any] = {}
    if args.api_key_env:
        secret = os.environ.get(args.api_key_env)
        if not secret:
            raise ValueError(f"Environment variable {args.api_key_env} is empty or missing")
        credentials["api_key"] = secret
    return EvaluationEndpoint(
        provider_type=args.provider_type,
        config=ProviderProbeConfig(
            provider_type=args.provider_type,
            base_url=args.base_url,
            project=None,
            location=None,
            auth_strategy=args.auth_strategy,
            credentials=credentials,
            timeout_seconds=max(1, math.ceil(args.timeout)),
        ),
        provider_model_id=args.model_id,
        api_dialect=args.api_dialect,
        pricing=selected_preset.pricing if selected_preset else {},
        reasoning_mapping=selected_preset.reasoning_mapping if selected_preset else {},
        default_parameters={
            **(selected_preset.default_parameters if selected_preset else {}),
            **args.request_parameters,
        },
        summary={
            "provider_id": None,
            "endpoint_id": None,
            "provider_type": args.provider_type,
            "provider_display_name": "Ad-hoc release evaluation endpoint",
            "provider_model_id": args.model_id,
            "endpoint_display_alias": args.model_id,
            "endpoint_revision": None,
            "endpoint_version": None,
            "endpoint_lifecycle_state": "ad_hoc",
            "api_dialect": args.api_dialect,
            "preset_key": selected_preset.key if selected_preset else None,
        },
    )


def _request_configuration(
    endpoint: EvaluationEndpoint,
    preset: str | None,
    structured_output_override: str | None,
) -> tuple[JsonObject, StructuredOutputMode]:
    parameters = dict(endpoint.default_parameters)
    if preset is not None:
        mapped = endpoint.reasoning_mapping.get(preset)
        if not isinstance(mapped, dict):
            raise ValueError(f"Reasoning preset {preset!r} has no configured mapping")
        parameters.update({str(key): value for key, value in mapped.items()})
    return endpoint_generation_request_parameters(
        endpoint.provider_type,
        endpoint.api_dialect,
        parameters,
        override=structured_output_override,
    )


def _selected_cases(
    manifest: GenerationEvaluationManifest, selected_ids: list[str]
) -> list[GenerationEvaluationCase]:
    if not selected_ids:
        return manifest.cases
    selected = set(selected_ids)
    unknown = selected - {case.id for case in manifest.cases}
    if unknown:
        raise ValueError(f"Unknown evaluation case IDs: {sorted(unknown)}")
    return [case for case in manifest.cases if case.id in selected]


def _contract_hashes(
    manifest: GenerationEvaluationManifest,
    cases: list[GenerationEvaluationCase],
) -> JsonObject:
    schema_json = json.dumps(
        catalogue_proposal_schema(),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    instructions = {
        case.id: catalogue_proposal_instruction(
            stage_stable_key=f"evaluation:{case.id}",
            prompt_revision=manifest.prompt_revision,
            schema_revision=manifest.schema_revision,
            task_keys=case.tasks,
            attribute_vocabulary=", ".join(manifest.attribute_vocabulary),
            node_kind_vocabulary=", ".join(manifest.node_kind_vocabulary),
        )
        for case in cases
    }
    prompt_json = json.dumps(
        instructions,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return {
        "proposal_schema_sha256": hashlib.sha256(schema_json).hexdigest(),
        "prompt_contract_sha256": hashlib.sha256(prompt_json).hexdigest(),
    }


def _json_hash(value: object) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _redacted_request_parameters(parameters: JsonObject) -> JsonObject:
    sensitive_fragments = ("api_key", "authorization", "credential", "password", "secret", "token")

    def redact(value: Any, key: str = "") -> Any:
        if any(fragment in key.casefold() for fragment in sensitive_fragments):
            return "<redacted>"
        if isinstance(value, dict):
            return {
                str(child_key): redact(child, str(child_key)) for child_key, child in value.items()
            }
        if isinstance(value, list):
            return [redact(child) for child in value]
        return value

    return cast(JsonObject, redact(parameters))


def _runtime_metadata() -> JsonObject:
    packages: JsonObject = {}
    for distribution in ("httpx", "pydantic", "sqlalchemy"):
        try:
            packages[distribution] = importlib.metadata.version(distribution)
        except importlib.metadata.PackageNotFoundError:
            packages[distribution] = None
    return {
        "python": sys.version.split()[0],
        "implementation": platform.python_implementation(),
        "platform": platform.platform(),
        "packages": packages,
    }


async def _run_case(
    *,
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
    endpoint: EvaluationEndpoint,
    manifest: GenerationEvaluationManifest,
    case: GenerationEvaluationCase,
    media_root: Path,
    repetition: int,
    reasoning_parameters: JsonObject,
    structured_output_mode: StructuredOutputMode,
) -> JsonObject:
    invocation_media, media_manifest = load_case_media(
        media_root=media_root,
        fixtures=manifest.media,
        case=case,
    )
    request = InvocationRequest(
        instruction=catalogue_proposal_instruction(
            stage_stable_key=f"evaluation:{case.id}",
            prompt_revision=manifest.prompt_revision,
            schema_revision=manifest.schema_revision,
            task_keys=case.tasks,
            attribute_vocabulary=", ".join(manifest.attribute_vocabulary),
            node_kind_vocabulary=", ".join(manifest.node_kind_vocabulary),
        ),
        evidence_text=case.evidence_text,
        media=invocation_media,
        reasoning_parameters=reasoning_parameters,
        idempotency_key=f"eval-{case.id}-{repetition}-{uuid.uuid4()}",
        structured_output_mode=structured_output_mode,
        response_schema_name=CATALOGUE_PROPOSAL_SCHEMA_NAME,
        response_schema=catalogue_proposal_schema(),
    )
    queued_at = time.perf_counter()
    started = queued_at
    queue_ms = 0
    try:
        async with semaphore:
            started = time.perf_counter()
            queue_ms = round((started - queued_at) * 1000)
            result = await invoke_model(
                client,
                endpoint.config,
                provider_model_id=endpoint.provider_model_id,
                api_dialect=endpoint.api_dialect,
                request=request,
            )
        elapsed_ms = round((time.perf_counter() - started) * 1000)
        usage, estimated_cost = metered_usage(result.usage, endpoint.pricing)
        score = score_generation_content(result.content, case.expected)
        return {
            "case_id": case.id,
            "repetition": repetition,
            "status": "succeeded",
            "latency_ms": elapsed_ms,
            "queue_ms": queue_ms,
            "media": media_manifest,
            "usage": usage,
            "estimated_cost": (format(estimated_cost, "f") if estimated_cost is not None else None),
            "content": result.content,
            "score": score.model_dump(mode="json"),
            "manual_review": case.expected.manual_review,
        }
    except httpx.HTTPStatusError as error:
        return _error_result(
            case,
            repetition,
            media_manifest,
            started,
            queue_ms,
            "provider_http_error",
            _provider_error_detail(error.response),
        )
    except (httpx.HTTPError, ModelOutputError, ValueError) as error:
        return _error_result(
            case,
            repetition,
            media_manifest,
            started,
            queue_ms,
            type(error).__name__,
            str(error)[:500],
        )


def _error_result(
    case: GenerationEvaluationCase,
    repetition: int,
    media_manifest: list[JsonObject],
    started: float,
    queue_ms: int,
    code: str,
    detail: str,
) -> JsonObject:
    return {
        "case_id": case.id,
        "repetition": repetition,
        "status": "failed",
        "latency_ms": round((time.perf_counter() - started) * 1000),
        "queue_ms": queue_ms,
        "media": media_manifest,
        "error": {"code": code, "detail": detail},
        "manual_review": case.expected.manual_review,
    }


def _provider_error_detail(response: httpx.Response) -> str:
    detail = f"HTTP {response.status_code}"
    try:
        payload = response.json()
    except ValueError:
        return detail
    if not isinstance(payload, dict):
        return detail
    error = payload.get("error")
    if not isinstance(error, dict):
        return f"{detail}: {error.strip()[:400]}" if isinstance(error, str) else detail

    fragments: list[str] = []
    message = error.get("message")
    if isinstance(message, str) and message.strip():
        fragments.append(message.strip())
    provider_status = error.get("status")
    if isinstance(provider_status, str) and provider_status.strip():
        fragments.append(provider_status.strip())
    raw_details = error.get("details")
    if isinstance(raw_details, list):
        for raw_detail in raw_details[:5]:
            if not isinstance(raw_detail, dict):
                continue
            violations = raw_detail.get("fieldViolations")
            if not isinstance(violations, list):
                continue
            for violation in violations[:5]:
                if not isinstance(violation, dict):
                    continue
                field = violation.get("field")
                description = violation.get("description")
                if isinstance(description, str) and description.strip():
                    prefix = f"{field}: " if isinstance(field, str) and field.strip() else ""
                    fragments.append(f"{prefix}{description.strip()}")
    retained = "; ".join(dict.fromkeys(fragments))[:1_000]
    return f"{detail}: {retained}" if retained else detail


def _average_metric(scores: list[GenerationCaseScore], field: str) -> float | None:
    values = [getattr(score, field) for score in scores]
    present = [value for value in values if isinstance(value, float)]
    return sum(present) / len(present) if present else None


def _summary(results: list[JsonObject], wall_seconds: float) -> JsonObject:
    succeeded = [result for result in results if result.get("status") == "succeeded"]
    scores = [
        GenerationCaseScore.model_validate(result["score"])
        for result in succeeded
        if isinstance(result.get("score"), dict)
    ]
    latencies = [
        int(result["latency_ms"])
        for result in succeeded
        if isinstance(result.get("latency_ms"), int)
    ]
    costs = [
        Decimal(value)
        for result in succeeded
        if isinstance((value := result.get("estimated_cost")), str)
    ]
    ordered = sorted(latencies)
    p95_index = max(0, math.ceil(len(ordered) * 0.95) - 1) if ordered else 0
    return {
        "attempts": len(results),
        "succeeded": len(succeeded),
        "failed": len(results) - len(succeeded),
        "automatic_passes": sum(score.passed for score in scores),
        "automatic_pass_rate": sum(score.passed for score in scores) / len(scores) if scores else 0,
        "wall_seconds": round(wall_seconds, 3),
        "latency_ms": {
            "median": round(statistics.median(latencies)) if latencies else None,
            "p95": ordered[p95_index] if ordered else None,
            "minimum": min(latencies) if latencies else None,
            "maximum": max(latencies) if latencies else None,
        },
        "metrics": {
            "expected_group_recall": _average_metric(scores, "expected_group_recall"),
            "quantity_accuracy": _average_metric(scores, "quantity_accuracy"),
            "required_term_recall": _average_metric(scores, "required_term_recall"),
            "forbidden_term_absence": _average_metric(scores, "forbidden_term_absence"),
            "field_term_recall": _average_metric(scores, "field_term_recall"),
        },
        "estimated_cost_total": format(sum(costs, Decimal()), "f") if costs else None,
    }


async def run(args: argparse.Namespace) -> JsonObject:
    manifest, manifest_sha256 = load_generation_manifest(args.manifest)
    endpoint = await _endpoint(args)
    cases = _selected_cases(manifest, args.case)
    reasoning_parameters, structured_output_mode = _request_configuration(
        endpoint,
        args.reasoning_preset,
        args.structured_output_mode,
    )
    semaphore = asyncio.Semaphore(args.concurrency)
    started = time.perf_counter()
    timeout = httpx.Timeout(args.timeout)
    async with httpx.AsyncClient(timeout=timeout) as client:
        results = await asyncio.gather(
            *(
                _run_case(
                    client=client,
                    semaphore=semaphore,
                    endpoint=endpoint,
                    manifest=manifest,
                    case=case,
                    media_root=args.media_root,
                    repetition=repetition,
                    reasoning_parameters=reasoning_parameters,
                    structured_output_mode=structured_output_mode,
                )
                for repetition in range(1, args.repeat + 1)
                for case in cases
            )
        )
    wall_seconds = time.perf_counter() - started
    summary = _summary(results, wall_seconds)
    succeeded = int(summary["succeeded"])
    automatic_passes = int(summary["automatic_passes"])
    quality_gate_passed = automatic_quality_gate_passes(
        succeeded=succeeded,
        automatic_passes=automatic_passes,
        minimum_pass_rate=args.minimum_pass_rate,
    )
    return {
        "schema": "pandary.generation-eval-report.v1",
        "manifest": {
            "schema": manifest.schema_version,
            "name": manifest.name,
            "sha256": manifest_sha256,
            "case_ids": [case.id for case in cases],
            **_contract_hashes(manifest, cases),
        },
        "endpoint": endpoint.summary,
        "reasoning_preset": args.reasoning_preset,
        "structured_output_mode": structured_output_mode,
        "request_configuration": {
            "parameters": _redacted_request_parameters(reasoning_parameters),
            "parameters_sha256": _json_hash(reasoning_parameters),
            "endpoint_defaults_sha256": _json_hash(endpoint.default_parameters),
            "reasoning_mapping_sha256": _json_hash(endpoint.reasoning_mapping),
            "pricing_sha256": _json_hash(endpoint.pricing),
        },
        "concurrency": args.concurrency,
        "repeat": args.repeat,
        "quality_gate": {
            "minimum_automatic_pass_rate": args.minimum_pass_rate,
            "passed": quality_gate_passed,
        },
        "runtime": _runtime_metadata(),
        "summary": summary,
        "results": results,
    }


async def main() -> None:
    args = parse_args()
    try:
        report = await run(args)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    except Exception as error:
        print(
            json.dumps(
                {"error": type(error).__name__, "detail": str(error)[:500]},
                ensure_ascii=False,
            )
        )
        raise SystemExit(2) from None
    print(
        json.dumps(
            {
                "output": str(args.output),
                "manifest_sha256": report["manifest"]["sha256"],
                "endpoint": report["endpoint"],
                "summary": report["summary"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    if report["summary"]["failed"]:
        raise SystemExit(1)
    if report["quality_gate"]["passed"] is not True:
        raise SystemExit(3)


if __name__ == "__main__":
    asyncio.run(main())

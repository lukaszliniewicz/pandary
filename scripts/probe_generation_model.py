#!/usr/bin/env python3
"""Invoke one configured generation endpoint without exposing provider credentials.

The script is intended for operator-run release gates. It reads a provider and model
endpoint from Pandary in a read-only transaction, decrypts credentials only in
memory, sends bounded local evidence, and prints a deliberately small JSON report.
Raw provider responses and credential material are never included in the report.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import mimetypes
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy.exc import SQLAlchemyError

from pandary.ai.configured_endpoint import load_configured_generation_endpoint
from pandary.ai.invoke import (
    InvocationMedia,
    InvocationRequest,
    endpoint_generation_request_parameters,
    invoke_model,
)
from pandary.ai.model_presets import MODEL_PRESETS, ModelPreset
from pandary.ai.usage import metered_usage
from pandary.config import get_settings
from pandary.processing.prompts import (
    CATALOGUE_PROPOSAL_SCHEMA_NAME,
    catalogue_proposal_schema,
)

MAX_MEDIA_BYTES = 50 * 1024 * 1024


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider-id", required=True)
    parser.add_argument("--endpoint-id", required=True)
    parser.add_argument("--media", action="append", type=Path, default=[])
    parser.add_argument("--evidence", default="")
    parser.add_argument(
        "--instruction",
        default=(
            "Identify the principal catalogue object or coherent group in the evidence. "
            "Return title, concise description, likely quantity, visible text, material, "
            "colour, condition, and uncertainty when supported."
        ),
    )
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--preset-key")
    parser.add_argument("--reasoning-preset")
    parser.add_argument(
        "--structured-output-mode",
        choices=("json_object", "json_schema", "prompt_only"),
    )
    return parser.parse_args()


def media_payload(paths: list[Path]) -> tuple[list[InvocationMedia], list[dict[str, Any]]]:
    media: list[InvocationMedia] = []
    manifest: list[dict[str, Any]] = []
    total_bytes = 0
    for path in paths:
        content = path.read_bytes()
        total_bytes += len(content)
        if total_bytes > MAX_MEDIA_BYTES:
            raise ValueError(f"Media exceeds the {MAX_MEDIA_BYTES}-byte diagnostic limit")
        mime_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        media.append(InvocationMedia(mime_type=mime_type, content=content))
        manifest.append(
            {
                "name": path.name,
                "mime_type": mime_type,
                "bytes": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
            }
        )
    return media, manifest


async def run(args: argparse.Namespace) -> dict[str, Any]:
    settings = get_settings()
    configured = await load_configured_generation_endpoint(
        settings,
        provider_id=uuid.UUID(args.provider_id),
        endpoint_id=uuid.UUID(args.endpoint_id),
    )
    config = configured.config
    provider_summary = {
        "provider_id": str(configured.provider_id),
        "provider_type": configured.provider_type,
        "provider_model_id": configured.provider_model_id,
        "endpoint_id": str(configured.endpoint_id),
        "api_dialect": configured.api_dialect,
    }
    pricing = configured.pricing
    reasoning_mapping = configured.reasoning_mapping
    default_parameters = configured.default_parameters

    media, manifest = media_payload(args.media)
    selected_preset: ModelPreset | None = None
    if args.preset_key:
        selected_preset = next(
            (preset for preset in MODEL_PRESETS if preset.key == args.preset_key), None
        )
        if selected_preset is None:
            raise ValueError(f"Unknown model preset: {args.preset_key}")
        if (
            provider_summary["provider_type"] not in selected_preset.provider_types
            or provider_summary["provider_model_id"] not in selected_preset.provider_model_ids
        ):
            raise ValueError("The selected preset does not match the configured provider endpoint")
        pricing = selected_preset.pricing
        reasoning_mapping = selected_preset.reasoning_mapping
        default_parameters = {
            **default_parameters,
            **selected_preset.default_parameters,
        }
    reasoning_parameters: dict[str, object] = dict(default_parameters)
    if args.reasoning_preset:
        mapped = reasoning_mapping.get(args.reasoning_preset)
        if not isinstance(mapped, dict):
            raise ValueError(
                f"Reasoning preset {args.reasoning_preset!r} has no configured mapping"
            )
        reasoning_parameters.update({str(key): value for key, value in mapped.items()})
    reasoning_parameters, structured_output_mode = endpoint_generation_request_parameters(
        configured.provider_type,
        configured.api_dialect,
        reasoning_parameters,
        override=args.structured_output_mode,
    )
    request = InvocationRequest(
        instruction=args.instruction,
        evidence_text=args.evidence,
        media=media,
        reasoning_parameters=reasoning_parameters,
        idempotency_key=f"diagnostic-{uuid.uuid4()}",
        structured_output_mode=structured_output_mode,
        response_schema_name=CATALOGUE_PROPOSAL_SCHEMA_NAME,
        response_schema=catalogue_proposal_schema(),
    )
    started = time.perf_counter()
    timeout = httpx.Timeout(args.timeout)
    async with httpx.AsyncClient(timeout=timeout) as client:
        result = await invoke_model(
            client,
            config,
            provider_model_id=provider_summary["provider_model_id"],
            api_dialect=provider_summary["api_dialect"],
            request=request,
        )
    usage, estimated_cost = metered_usage(result.usage, pricing)
    return {
        **provider_summary,
        "model_preset_key": selected_preset.key if selected_preset else None,
        "reasoning_preset": args.reasoning_preset,
        "structured_output_mode": structured_output_mode,
        "latency_ms": round((time.perf_counter() - started) * 1000),
        "media": manifest,
        "usage": usage,
        "estimated_cost": format(estimated_cost, "f") if estimated_cost is not None else None,
        "content": result.content,
    }


async def main() -> None:
    args = parse_args()
    try:
        report = await run(args)
    except httpx.HTTPStatusError as error:
        report = {
            "error": "provider_http_error",
            "status_code": error.response.status_code,
            "detail": "The provider rejected the configured model invocation.",
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(2) from None
    except (httpx.HTTPError, OSError, ValueError) as error:
        report = {
            "error": type(error).__name__,
            "detail": str(error)[:500],
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(2) from None
    except SQLAlchemyError:
        report = {
            "error": "database_error",
            "detail": "The configured provider or endpoint could not be read.",
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(2) from None
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())

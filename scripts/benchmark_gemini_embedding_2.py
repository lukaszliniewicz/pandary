#!/usr/bin/env python3
"""Benchmark Gemini Embedding 2 against a labelled image retrieval set.

Run this inside the Pandary API runtime so it can use an encrypted Vertex provider
connection without exporting credentials to the host.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import statistics
import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select

from pandary.ai.embeddings import EmbeddingInput, invoke_embedding, normalize_vector
from pandary.ai.provider_probe import ProviderProbeConfig, _vertex_access_token
from pandary.config import get_settings
from pandary.db.models import ProviderConnection
from pandary.db.session import create_engine, create_session_factory
from pandary.search.embeddings import provider_config

IMAGE_PRICE_USD = 0.00012
TEXT_PRICE_USD_PER_MILLION_TOKENS = 0.20
RETRYABLE_STATUS_CODES = {408, 429, 500, 502, 503, 504}


@dataclass(frozen=True, slots=True)
class TimedEmbedding:
    key: str
    vector: list[float]
    latency_seconds: float
    attempts: int
    usage: dict[str, Any]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider-id", required=True)
    parser.add_argument("--image-dir", type=Path, required=True)
    parser.add_argument("--ground-truth", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", default="gemini-embedding-2")
    parser.add_argument("--location", default="global")
    parser.add_argument("--dimensions", type=int, default=3072)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--skip-queries", action="store_true")
    return parser.parse_args()


async def load_provider(provider_id: str) -> ProviderProbeConfig:
    settings = get_settings()
    engine = create_engine(settings)
    try:
        factory = create_session_factory(engine)
        async with factory() as session:
            connection = await session.scalar(
                select(ProviderConnection).where(ProviderConnection.id == uuid.UUID(provider_id))
            )
            if connection is None:
                raise ValueError(f"Provider connection {provider_id} was not found")
            return provider_config(connection, settings)
    finally:
        await engine.dispose()


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    position = (len(ordered) - 1) * fraction
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def speed_summary(records: list[TimedEmbedding], wall_seconds: float) -> dict[str, Any]:
    latencies = [record.latency_seconds for record in records]
    return {
        "successful": len(records),
        "wall_seconds": wall_seconds,
        "throughput_per_second": len(records) / wall_seconds,
        "throughput_per_minute": len(records) * 60 / wall_seconds,
        "latency_mean_seconds": statistics.fmean(latencies),
        "latency_median_seconds": statistics.median(latencies),
        "latency_p90_seconds": percentile(latencies, 0.90),
        "latency_p95_seconds": percentile(latencies, 0.95),
        "latency_min_seconds": min(latencies),
        "latency_max_seconds": max(latencies),
        "total_attempts": sum(record.attempts for record in records),
    }


async def embed_many(
    client: httpx.AsyncClient,
    config: ProviderProbeConfig,
    inputs: list[tuple[str, EmbeddingInput]],
    *,
    model: str,
    location: str,
    dimensions: int,
    concurrency: int,
) -> tuple[list[TimedEmbedding], float]:
    semaphore = asyncio.Semaphore(concurrency)
    completed = 0
    progress_lock = asyncio.Lock()
    defaults: dict[str, object] = {
        "embedding_profile": "gemini_embedding_2",
        "vertex_location": location,
        "native_dimensions": 3072,
        "output_dimensionality": dimensions,
        "query_template": "task: search result | query: {text}",
        "document_template": "title: {title} | text: {text}",
        "license": "Google Cloud service terms",
    }

    async def run_one(key: str, embedding_input: EmbeddingInput) -> TimedEmbedding:
        nonlocal completed
        async with semaphore:
            started = time.perf_counter()
            for attempt in range(1, 6):
                try:
                    result = await invoke_embedding(
                        client,
                        config,
                        provider_model_id=model,
                        api_dialect="vertex_embed_content",
                        default_parameters=defaults,
                        embedding_input=embedding_input,
                    )
                    record = TimedEmbedding(
                        key=key,
                        vector=normalize_vector(result.vector),
                        latency_seconds=time.perf_counter() - started,
                        attempts=attempt,
                        usage=result.usage,
                    )
                    async with progress_lock:
                        completed += 1
                        if completed == 1 or completed % 10 == 0 or completed == len(inputs):
                            print(
                                json.dumps(
                                    {
                                        "completed": completed,
                                        "total": len(inputs),
                                        "latest": key,
                                    }
                                ),
                                flush=True,
                            )
                    return record
                except httpx.HTTPStatusError as error:
                    if error.response.status_code not in RETRYABLE_STATUS_CODES or attempt == 5:
                        raise
                except httpx.TransportError:
                    if attempt == 5:
                        raise
                await asyncio.sleep(min(2 ** (attempt - 1), 8))
        raise AssertionError("unreachable")

    started = time.perf_counter()
    records = await asyncio.gather(*(run_one(key, item) for key, item in inputs))
    return list(records), time.perf_counter() - started


def input_token_count(usage: dict[str, Any]) -> int | None:
    for key in ("promptTokenCount", "inputTokenCount", "totalTokenCount"):
        value = usage.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return None


def retrieval_report(
    queries: list[dict[str, Any]],
    query_records: list[TimedEmbedding],
    image_records: list[TimedEmbedding],
) -> dict[str, Any]:
    image_vectors = {record.key: record.vector for record in image_records}
    results: list[dict[str, Any]] = []
    ranks: list[int] = []
    for query, record in zip(queries, query_records, strict=True):
        expected = {str(item) for item in query["expected"]}
        scored = sorted(
            (
                (name, sum(left * right for left, right in zip(record.vector, vector, strict=True)))
                for name, vector in image_vectors.items()
            ),
            key=lambda item: item[1],
            reverse=True,
        )
        rank = next(index for index, (name, _) in enumerate(scored, start=1) if name in expected)
        ranks.append(rank)
        results.append(
            {
                "key": query["key"],
                "query": query["query"],
                "expected": sorted(expected),
                "first_expected_rank": rank,
                "top10": [{"file": name, "score": score} for name, score in scored[:10]],
            }
        )
    count = len(ranks)
    return {
        "metrics": {
            "top1": sum(rank <= 1 for rank in ranks) / count,
            "top5": sum(rank <= 5 for rank in ranks) / count,
            "top10": sum(rank <= 10 for rank in ranks) / count,
            "mean_reciprocal_rank": statistics.fmean(1 / rank for rank in ranks),
            "median_rank": statistics.median(ranks),
        },
        "results": results,
    }


async def main() -> None:
    args = parse_args()
    if args.concurrency < 1:
        raise ValueError("Concurrency must be positive")
    paths = sorted(path for path in args.image_dir.iterdir() if path.suffix.lower() == ".jpg")
    if args.limit is not None:
        paths = paths[: args.limit]
    image_inputs = [
        (path.name, EmbeddingInput(media_type="image/jpeg", media=path.read_bytes()))
        for path in paths
    ]
    base_config = await load_provider(args.provider_id)
    limits = httpx.Limits(
        max_connections=args.concurrency,
        max_keepalive_connections=args.concurrency,
    )
    timeout = httpx.Timeout(args.timeout)
    async with httpx.AsyncClient(limits=limits, timeout=timeout) as client:
        token = await _vertex_access_token(client, base_config)
        config = replace(
            base_config,
            location=args.location,
            credentials={"access_token": token},
            timeout_seconds=math.ceil(args.timeout),
        )
        image_records, image_wall = await embed_many(
            client,
            config,
            image_inputs,
            model=args.model,
            location=args.location,
            dimensions=args.dimensions,
            concurrency=args.concurrency,
        )
        query_records: list[TimedEmbedding] = []
        query_wall = 0.0
        ground_truth: list[dict[str, Any]] = []
        if args.ground_truth and not args.skip_queries:
            source = json.loads(args.ground_truth.read_text(encoding="utf-8"))
            ground_truth = list(source["results"])
            query_inputs = [
                (
                    str(item["key"]),
                    EmbeddingInput(text=str(item["query"]), purpose="query"),
                )
                for item in ground_truth
            ]
            query_records, query_wall = await embed_many(
                client,
                config,
                query_inputs,
                model=args.model,
                location=args.location,
                dimensions=args.dimensions,
                concurrency=args.concurrency,
            )

    query_tokens = [input_token_count(record.usage) for record in query_records]
    known_query_tokens = sum(value for value in query_tokens if value is not None)
    image_cost = len(image_records) * IMAGE_PRICE_USD
    query_cost = known_query_tokens / 1_000_000 * TEXT_PRICE_USD_PER_MILLION_TOKENS
    report: dict[str, Any] = {
        "model": args.model,
        "location": args.location,
        "dimensions": args.dimensions,
        "concurrency": args.concurrency,
        "image_count": len(image_records),
        "query_count": len(query_records),
        "image_speed": speed_summary(image_records, image_wall),
        "query_speed": speed_summary(query_records, query_wall) if query_records else None,
        "usage": {
            "query_input_tokens": known_query_tokens,
            "query_usage_complete": all(value is not None for value in query_tokens),
            "sample_image_usage": image_records[0].usage if image_records else {},
            "sample_query_usage": query_records[0].usage if query_records else {},
        },
        "list_price_usd": {
            "image_input": image_cost,
            "text_query_input": query_cost,
            "total": image_cost + query_cost,
            "basis": {
                "online_image_input_per_image": IMAGE_PRICE_USD,
                "online_text_input_per_million_tokens": TEXT_PRICE_USD_PER_MILLION_TOKENS,
                "embedding_output": 0,
            },
        },
        "image_calls": [
            {
                "key": record.key,
                "latency_seconds": record.latency_seconds,
                "attempts": record.attempts,
                "usage": record.usage,
            }
            for record in image_records
        ],
        "query_calls": [
            {
                "key": record.key,
                "latency_seconds": record.latency_seconds,
                "attempts": record.attempts,
                "usage": record.usage,
            }
            for record in query_records
        ],
        "retrieval": retrieval_report(ground_truth, query_records, image_records)
        if query_records
        else None,
        "vectors": {
            "images": {record.key: record.vector for record in image_records},
            "queries": {record.key: record.vector for record in query_records},
        },
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "output": str(args.output),
                "image_speed": report["image_speed"],
                "query_speed": report["query_speed"],
                "list_price_usd": report["list_price_usd"],
                "retrieval_metrics": report["retrieval"]["metrics"]
                if report["retrieval"]
                else None,
            },
            indent=2,
        ),
        flush=True,
    )


if __name__ == "__main__":
    asyncio.run(main())

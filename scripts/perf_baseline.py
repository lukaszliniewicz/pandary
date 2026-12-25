"""Seed a disposable Pandary database and measure the M3 performance baseline.

Two steps, run against a database that exists only for this purpose:

    perf_baseline.py seed --records 20000 --media-root DIR
    perf_baseline.py measure --media-root DIR --output DIR

`seed` bootstraps an owner, builds a place tree, and inserts records with
titles, descriptions, attributes, tags and one photo each, then runs the real
catalogue projection so search reads what it would read in use. The newest
records carry phone-sized photos; older ones smaller photos, to keep the disk
footprint reasonable. `measure` runs the API in-process and records search
latency, record-open latency and the dashboard's first-load bytes.

The database URL comes from PANDARY_DATABASE_URL and must name a database
whose name contains "perf"; the script refuses anything else.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import io
import json
import logging
import os
import random
import statistics
import sys
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from PIL import Image, ImageDraw, ImageFilter
from pydantic import SecretStr
from sqlalchemy import select, text, update
from sqlalchemy.engine import make_url

from pandary.config import Settings
from pandary.db.models import (
    MediaAsset,
    Node,
    NodeAttributeValue,
    NodeKind,
    NodeTag,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    OutboxEvent,
    Tag,
)
from pandary.domain.attributes import active_attribute_definition, normalized_attribute_parts
from pandary.domain.projection import project_catalogue_node
from pandary.main import create_app
from pandary.media.image_derivatives import derive_image
from pandary.media.storage import content_addressed_storage_key, safe_media_path

EMAIL = "perf-owner@example.test"
PASSWORD = "a long performance baseline password"
LARGE_PHOTO_RECORDS = 60
BATCH = 250

ADJECTIVES = [
    "blue",
    "red",
    "green",
    "black",
    "white",
    "small",
    "large",
    "vintage",
    "brass",
    "wooden",
    "folding",
    "spare",
    "old",
    "travel",
    "striped",
    "enamel",
    "cast iron",
    "silver",
    "ceramic",
    "glass",
    "leather",
    "linen",
    "copper",
    "plastic",
    "wool",
]
NOUNS = [
    "mug",
    "teapot",
    "lamp",
    "hammer",
    "screwdriver set",
    "extension cable",
    "drill",
    "photo album",
    "camera",
    "lens",
    "tripod",
    "candle holder",
    "vase",
    "bowl",
    "plate",
    "jug",
    "scarf",
    "jacket",
    "boots",
    "umbrella",
    "backpack",
    "tent",
    "sleeping bag",
    "chess set",
    "puzzle",
    "toy train",
    "radio",
    "headphones",
    "charger",
    "keyboard",
    "spirit level",
    "tape measure",
    "saw",
    "paint brushes",
    "sewing kit",
    "iron",
    "kettle",
    "frying pan",
    "cutlery set",
    "picture frame",
    "clock",
    "map",
    "globe",
    "telescope",
    "binoculars",
    "fishing rod",
    "bicycle pump",
    "helmet",
    "tool box",
]
BOOK_WORDS = [
    "history",
    "garden",
    "kitchen",
    "river",
    "mountain",
    "letters",
    "stories",
    "atlas",
    "guide",
    "poems",
    "notes",
    "journey",
    "harbour",
    "winter",
    "summer",
    "birds",
    "trees",
    "stone",
    "light",
    "silence",
    "city",
    "village",
    "sea",
    "night",
]
AUTHORS = [
    "Anna Kowalska",
    "John Smith",
    "Maria Rossi",
    "Lukas Weber",
    "Sofia Nowak",
    "Erik Larsen",
    "Claire Martin",
    "Tomas Novak",
    "Ines Garcia",
    "Henry Clarke",
]
MATERIALS = ["wood", "metal", "glass", "ceramic", "cotton", "wool", "plastic", "leather"]
COLOURS = ["red", "blue", "green", "black", "white", "grey", "brown", "yellow"]
TAGS = [
    "kitchen",
    "tools",
    "camping",
    "winter",
    "fragile",
    "heirloom",
    "lend",
    "repair",
    "sell",
    "photography",
    "music",
    "garden",
    "travel",
    "office",
]


def require_disposable_database() -> str:
    url = os.environ.get("PANDARY_DATABASE_URL", "")
    if not url:
        sys.exit("PANDARY_DATABASE_URL is not set")
    database = make_url(url).database or ""
    if "perf" not in database:
        sys.exit(f"refusing to use database {database!r}: its name must contain 'perf'")
    return url


def settings_for(url: str, media_root: Path) -> Settings:
    return Settings(
        environment="test",
        database_url=SecretStr(url),
        media_root=media_root,
        secret_key=SecretStr("pandary-perf-baseline-not-production"),
    )


# Images ------------------------------------------------------------------------


def photo(rng: random.Random, width: int, height: int, quality: int) -> bytes:
    """A photo-like JPEG: a gradient with soft shapes and sensor-like noise."""

    image = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(image)
    top = tuple(rng.randrange(40, 220) for _ in range(3))
    bottom = tuple(rng.randrange(40, 220) for _ in range(3))
    for y in range(height):
        mix = y / height
        draw.line(
            [(0, y), (width, y)],
            fill=tuple(int(a + (b - a) * mix) for a, b in zip(top, bottom, strict=True)),
        )
    for _ in range(12):
        x, y = rng.randrange(width), rng.randrange(height)
        r = rng.randrange(width // 20, width // 4)
        draw.ellipse([x - r, y - r, x + r, y + r], fill=tuple(rng.randrange(256) for _ in range(3)))
    image = image.filter(ImageFilter.GaussianBlur(radius=width / 200))
    noise = Image.effect_noise((width, height), 24).convert("RGB")
    image = Image.blend(image, noise, 0.12)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=quality)
    return buffer.getvalue()


def unique_jpeg(base: bytes, marker: str) -> bytes:
    """Insert a comment segment after SOI so every record's photo has its own hash."""

    comment = marker.encode()
    segment = b"\xff\xfe" + (len(comment) + 2).to_bytes(2, "big") + comment
    return base[:2] + segment + base[2:]


# Seeding -----------------------------------------------------------------------


@dataclass
class Owner:
    account_id: uuid.UUID
    workspace_id: uuid.UUID
    headers: dict[str, str]


async def bootstrap(client: httpx.AsyncClient) -> Owner:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={"email": EMAIL, "password": PASSWORD, "workspace_name": "Performance"},
    )
    if response.status_code == 409:
        response = await client.post(
            "/api/v1/auth/login",
            json={
                "email": EMAIL,
                "password": PASSWORD,
                "client_kind": "web",
                "device": {
                    "id": str(uuid.uuid7()),
                    "display_name": "Performance harness",
                    "platform": "web",
                    "app_version": "perf",
                    "api_version": "v1",
                },
            },
        )
    response.raise_for_status()
    body = response.json()
    return Owner(
        account_id=uuid.UUID(body["account"]["id"]),
        workspace_id=uuid.UUID(body["workspace"]["id"]),
        headers={"X-CSRF-Token": body["csrf_token"]},
    )


async def create_container(
    client: httpx.AsyncClient, owner: Owner, kind: str, name: str, parent: uuid.UUID | None
) -> uuid.UUID:
    node_id = uuid.uuid7()
    response = await client.post(
        "/api/v1/nodes",
        headers=owner.headers,
        json={
            "id": str(node_id),
            "kind_key": kind,
            "provisional_name": name,
            "parent_id": str(parent) if parent else None,
            "holds_items": True,
        },
    )
    response.raise_for_status()
    return node_id


async def seed(records: int, media_root: Path, rng_seed: int) -> None:
    url = require_disposable_database()
    rng = random.Random(rng_seed)
    app = create_app(settings_for(url, media_root))
    started = time.perf_counter()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://perf") as client:
            owner = await bootstrap(client)
            boxes: list[uuid.UUID] = []
            for p in range(2):
                place = await create_container(client, owner, "place", f"Place {p + 1}", None)
                for r in range(5):
                    room = await create_container(
                        client, owner, "room", f"Room {p + 1}.{r + 1}", place
                    )
                    for s in range(4):
                        shelf = await create_container(
                            client, owner, "shelf", f"Shelf {p + 1}.{r + 1}.{s + 1}", room
                        )
                        for b in range(5):
                            boxes.append(
                                await create_container(
                                    client,
                                    owner,
                                    "box",
                                    f"Box {p + 1}.{r + 1}.{s + 1}.{b + 1}",
                                    shelf,
                                )
                            )
        print(f"{len(boxes)} boxes in {time.perf_counter() - started:.1f}s", flush=True)
        # Records end now, after the containers, so the newest items are records,
        # as they are once a catalogue is in use.
        newest = datetime.now(UTC)

        small_bases = [photo(rng, 1600, 1200, 82) for _ in range(24)]
        large_bases = [photo(rng, 4000, 3000, 90) for _ in range(6)]
        factory = app.state.session_factory
        async with factory() as session:
            kinds = {
                kind.stable_key: kind
                for kind in (
                    await session.scalars(
                        select(NodeKind).where(NodeKind.workspace_id == owner.workspace_id)
                    )
                ).all()
            }
            tags = []
            for name in TAGS:
                tag = Tag(
                    id=uuid.uuid7(),
                    workspace_id=owner.workspace_id,
                    name=name,
                    normalized_name=name,
                )
                session.add(tag)
                tags.append(tag)
            await session.commit()
            definitions = {}
            for kind_key in ("item", "book"):
                for key in ("material", "colour", "brand"):
                    definitions[(kind_key, key)] = await active_attribute_definition(
                        session,
                        workspace_id=owner.workspace_id,
                        attribute_key=key,
                        node_kind_id=kinds[kind_key].id,
                    )

        made = 0
        while made < records:
            async with factory() as session:
                batch_ids: list[uuid.UUID] = []
                for index in range(made, min(made + BATCH, records)):
                    # The newest records get phone-sized photos: they are what the
                    # dashboard shows first.
                    large = index >= records - LARGE_PHOTO_RECORDS
                    batch_ids.append(
                        add_record(
                            session,
                            rng,
                            owner,
                            kinds,
                            definitions,
                            tags,
                            boxes,
                            index,
                            records,
                            newest,
                            (rng.choice(large_bases) if large else rng.choice(small_bases)),
                            media_root,
                        )
                    )
                await session.flush()
                for node_id in batch_ids:
                    await project_catalogue_node(
                        session, workspace_id=owner.workspace_id, node_id=node_id, source_version=1
                    )
                await session.commit()
            made += len(batch_ids)
            if made % 2000 == 0 or made == records:
                print(f"{made} records in {time.perf_counter() - started:.1f}s", flush=True)
        async with factory() as session:
            await session.execute(text("ANALYZE"))
            await session.commit()
    print(f"seeded {records} records in {time.perf_counter() - started:.1f}s")


def add_record(
    session: Any,
    rng: random.Random,
    owner: Owner,
    kinds: dict[str, NodeKind],
    definitions: dict[tuple[str, str], Any],
    tags: list[Tag],
    boxes: list[uuid.UUID],
    index: int,
    records: int,
    newest: datetime,
    base_photo: bytes,
    media_root: Path,
) -> uuid.UUID:
    is_book = index % 5 == 0
    kind_key = "book" if is_book else "item"
    if is_book:
        title = f"{rng.choice(BOOK_WORDS).title()} of {rng.choice(BOOK_WORDS)}"
        description = f"By {rng.choice(AUTHORS)}. Paperback, {rng.randrange(80, 600)} pages."
    else:
        title = f"{rng.choice(ADJECTIVES).capitalize()} {rng.choice(NOUNS)}"
        description = (
            f"{title} kept in the {rng.choice(TAGS)} collection; "
            f"{rng.choice(['works', 'needs repair', 'as new', 'worn'])}."
        )
    node_id = uuid.uuid7()
    payload = unique_jpeg(base_photo, f"pandary-perf-{index}")
    digest = hashlib.sha256(payload).hexdigest()
    key = content_addressed_storage_key(
        workspace_id=owner.workspace_id, namespace="originals", sha256=digest
    )
    path = safe_media_path(media_root, key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    with Image.open(io.BytesIO(payload)) as image:
        width, height = image.size
    asset_id, observation_id = uuid.uuid7(), uuid.uuid7()
    session.add(
        MediaAsset(
            id=asset_id,
            workspace_id=owner.workspace_id,
            sha256=digest,
            storage_key=key,
            mime_type="image/jpeg",
            byte_size=len(payload),
            width=width,
            height=height,
            status="available",
            derivation={},
        )
    )
    session.add(
        Node(
            id=node_id,
            workspace_id=owner.workspace_id,
            kind_id=kinds[kind_key].id,
            parent_id=rng.choice(boxes),
            created_by_account_id=owner.account_id,
            provisional_name=title,
            description=description,
            properties={},
            record_state="ready",
            # One record every 37 minutes up to now, so "newest" is well defined.
            created_at=newest - timedelta(minutes=37 * (records - index)),
            updated_at=newest - timedelta(minutes=37 * (records - index)),
            representative_media_id=asset_id,
            representative_media_source="manual",
        )
    )
    session.add(
        Observation(
            id=observation_id,
            workspace_id=owner.workspace_id,
            kind="photo",
            actor_account_id=owner.account_id,
            client_operation_id=uuid.uuid7(),
        )
    )
    session.add(
        ObservationMedia(
            workspace_id=owner.workspace_id,
            observation_id=observation_id,
            media_asset_id=asset_id,
            role="original",
            position=0,
        )
    )
    session.add(
        ObservationNodeLink(
            workspace_id=owner.workspace_id,
            observation_id=observation_id,
            node_id=node_id,
            role="origin",
            source_kind="user",
        )
    )
    values = {
        "material": rng.choice(MATERIALS),
        "colour": rng.choice(COLOURS),
        "brand": f"Brand {rng.randrange(1, 60)}",
    }
    for attribute, value in values.items():
        definition = definitions[(kind_key, attribute)]
        normalized_text, numeric_value, boolean_value, date_value = normalized_attribute_parts(
            value
        )
        session.add(
            NodeAttributeValue(
                id=uuid.uuid7(),
                workspace_id=owner.workspace_id,
                node_id=node_id,
                attribute_definition_id=definition.id,
                value=value,
                normalized_text=normalized_text,
                numeric_value=numeric_value,
                boolean_value=boolean_value,
                date_value=date_value,
                source_kind="user",
                review_state="accepted",
                is_current=True,
            )
        )
    for tag in rng.sample(tags, rng.randrange(0, 3)):
        session.add(
            NodeTag(
                workspace_id=owner.workspace_id,
                node_id=node_id,
                tag_id=tag.id,
                source_kind="user",
                review_state="accepted",
            )
        )
    return node_id


# Measuring ---------------------------------------------------------------------

SEARCH_QUERIES = {
    "single word": ["mug", "lamp", "camera", "garden", "atlas", "scarf", "kettle", "radio"],
    "two words": ["blue mug", "wooden bowl", "brass lamp", "travel backpack", "folding saw"],
    "prefix or typo": ["camer", "telescop", "binocular", "hammr", "lamb", "kettel"],
    "description words": ["needs repair", "heirloom collection", "pages paperback"],
    "attribute values": ["ceramic", "leather", "Brand 17"],
    "no hit": ["zeppelin", "xylograph"],
}
REPEATS = 5


async def run_derivations(app: Any) -> None:
    """Build every queued image rendition, as the worker does for each event."""

    settings = app.state.settings
    async with app.state.session_factory() as session:
        events = (
            await session.scalars(
                select(OutboxEvent).where(
                    OutboxEvent.topic == "media.derive_image",
                    OutboxEvent.state == "pending",
                )
            )
        ).all()
        work = [(event.id, event.workspace_id, dict(event.payload)) for event in events]
    for event_id, workspace_id, payload in work:
        async with app.state.session_factory() as session:
            await derive_image(
                session,
                workspace_id=workspace_id,
                source_media_id=uuid.UUID(str(payload["source_media_id"])),
                source_sha256=str(payload["source_sha256"]),
                profile_snapshot=payload["profile"],
                media_root=settings.media_root,
                encoding_concurrency=settings.image_encoding_concurrency,
                encoding_threads=settings.image_encoding_threads,
            )
            await session.execute(
                update(OutboxEvent).where(OutboxEvent.id == event_id).values(state="published")
            )
            await session.commit()


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    position = max(0, min(len(ordered) - 1, round(fraction * (len(ordered) - 1))))
    return ordered[position]


async def timed(call: Callable[[], Awaitable[httpx.Response]]) -> tuple[float, httpx.Response]:
    started = time.perf_counter()
    response = await call()
    return (time.perf_counter() - started) * 1000, response


async def measure(media_root: Path) -> dict[str, Any]:
    url = require_disposable_database()
    app = create_app(settings_for(url, media_root))
    results: dict[str, Any] = {}
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://perf") as client:
            owner = await bootstrap(client)
            async with app.state.session_factory() as session:
                results["records"] = await session.scalar(
                    text("SELECT count(*) FROM catalogue_documents")
                )

            search: dict[str, Any] = {}
            everything: list[float] = []
            for group, queries in SEARCH_QUERIES.items():
                timings: list[float] = []
                hits: dict[str, int] = {}
                for query in queries:
                    warm = await client.get("/api/v1/catalogue", params={"q": query, "limit": 24})
                    warm.raise_for_status()
                    hits[query] = len(warm.json()["results"])
                    for _ in range(REPEATS):
                        elapsed, response = await timed(
                            lambda q=query: client.get(
                                "/api/v1/catalogue", params={"q": q, "limit": 24}
                            )
                        )
                        response.raise_for_status()
                        timings.append(elapsed)
                everything += timings
                search[group] = {
                    "p50_ms": round(statistics.median(timings), 1),
                    "p95_ms": round(percentile(timings, 0.95), 1),
                    "hits": hits,
                }
            search["all"] = {
                "p50_ms": round(statistics.median(everything), 1),
                "p95_ms": round(percentile(everything, 0.95), 1),
            }
            browse = []
            for offset in (0, 0, 0, 2400, 2400):
                elapsed, response = await timed(
                    lambda o=offset: client.get(
                        "/api/v1/catalogue", params={"limit": 24, "offset": o}
                    )
                )
                response.raise_for_status()
                browse.append(elapsed)
            search["browse first and deep page ms"] = [round(value, 1) for value in browse]
            results["search"] = search

            listing = (await client.get("/api/v1/catalogue", params={"limit": 50})).json()
            sample = [item["id"] for item in listing["results"][:20]]
            opens: list[float] = []
            for node_id in sample:
                started = time.perf_counter()
                detail = await client.get(f"/api/v1/nodes/{node_id}")
                detail.raise_for_status()
                kind_key = detail.json()["kind"]["key"]
                # The record page reads these in parallel once the detail arrives.
                responses = await asyncio.gather(
                    client.get("/api/v1/locations/tree"),
                    client.get(f"/api/v1/nodes/{node_id}/contents"),
                    client.get(f"/api/v1/metadata/attribute-definitions?kind_key={kind_key}"),
                    client.get("/api/v1/metadata/categories?include_legacy=false"),
                    client.get("/api/v1/nodes/kinds"),
                    client.get(f"/api/v1/transcription/jobs?node_id={node_id}"),
                )
                for response in responses:
                    response.raise_for_status()
                opens.append((time.perf_counter() - started) * 1000)
            tree = await client.get("/api/v1/locations/tree")
            results["record open"] = {
                "p50_ms": round(statistics.median(opens), 1),
                "p95_ms": round(percentile(opens, 0.95), 1),
                "location tree bytes": len(tree.content),
            }

            dashboard: dict[str, Any] = {}
            # Ask for every rendition once and build what that queues, so the
            # timed pass below measures a returning visit, not first encoding.
            warm = await client.get("/api/v1/catalogue", params={"limit": 8})
            for item in warm.json()["results"]:
                for variant in ("preview", "thumbnail"):
                    media_id = item.get("representative_media_id")
                    if media_id:
                        await client.get(f"/api/v1/media/assets/{media_id}?variant={variant}")
            await run_derivations(app)
            for variant in ("original", "preview", "thumbnail"):
                started = time.perf_counter()
                recent, summary, review = await asyncio.gather(
                    client.get("/api/v1/catalogue", params={"limit": 8}),
                    client.get("/api/v1/jobs/summary"),
                    client.get("/api/v1/review", params={"limit": 1}),
                )
                json_bytes = len(recent.content) + len(summary.content) + len(review.content)
                image_bytes = 0
                states: dict[str, int] = {}
                for item in recent.json()["results"]:
                    media_id = item.get("representative_media_id")
                    if not media_id:
                        continue
                    suffix = "" if variant == "original" else f"?variant={variant}"
                    image = await client.get(f"/api/v1/media/assets/{media_id}{suffix}")
                    if image.headers.get("X-Pandary-Derivative-State") == "pending":
                        # The first request queues the rendition; build it as the
                        # worker would, then count what a later visit receives.
                        await run_derivations(app)
                        image = await client.get(f"/api/v1/media/assets/{media_id}{suffix}")
                    state = image.headers.get("X-Pandary-Derivative-State", "original")
                    states[state] = states.get(state, 0) + 1
                    image_bytes += len(image.content)
                dashboard[variant] = {
                    "json_bytes": json_bytes,
                    "image_bytes": image_bytes,
                    "served": states,
                    "ms": round((time.perf_counter() - started) * 1000, 1),
                }
            results["dashboard first load"] = dashboard
            del owner
    return results


def write_results(results: dict[str, Any], output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    (output / "baseline.json").write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps(results, indent=2))


def main() -> None:
    # Per-request client logging would drown the progress lines.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(description="Seed and measure the M3 baseline.")
    commands = parser.add_subparsers(dest="command", required=True)
    seed_command = commands.add_parser("seed")
    seed_command.add_argument("--records", type=int, required=True)
    seed_command.add_argument("--media-root", type=Path, required=True)
    seed_command.add_argument("--seed", type=int, default=7)
    measure_command = commands.add_parser("measure")
    measure_command.add_argument("--media-root", type=Path, required=True)
    measure_command.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    if arguments.command == "seed":
        asyncio.run(seed(arguments.records, arguments.media_root, arguments.seed))
    else:
        write_results(asyncio.run(measure(arguments.media_root)), arguments.output)


if __name__ == "__main__":
    main()

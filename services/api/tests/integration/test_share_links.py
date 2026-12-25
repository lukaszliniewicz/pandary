"""Disposable PostgreSQL acceptance for links that show a record to outsiders."""

from __future__ import annotations

import hashlib
import io
import json
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from PIL import Image
from pydantic import SecretStr
from sqlalchemy import select, text

from pandary.config import Settings
from pandary.db.models import (
    Account,
    MediaAsset,
    Node,
    NodeAttributeValue,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    OutboxEvent,
)
from pandary.main import create_app
from pandary.media.storage import content_addressed_storage_key, safe_media_path
from pandary.worker import _handle_event

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]

OWNER = "owner@share.example.test"
HIDDEN = b"HIDDEN-HOME-ADDRESS"
NOT_WORKING = {
    "detail": {
        "code": "share_link_not_working",
        "message": "This link has expired or was stopped.",
    }
}


def _photo(colour: str) -> bytes:
    """A photo as a phone takes it, with the place in it."""
    exif = Image.Exif()
    exif[0x010E] = HIDDEN.decode()
    exif.get_ifd(0x8825)[1] = "N"
    exif.get_ifd(0x8825)[2] = (52.0, 13.0, 47.0)
    target = io.BytesIO()
    Image.new("RGB", (64, 48), colour).save(target, "JPEG", exif=exif, comment=HIDDEN)
    return target.getvalue()


class World:
    """A signed-in owner and somebody outside, on a fresh database."""

    def __init__(self, app: Any, client: httpx.AsyncClient, outside: httpx.AsyncClient) -> None:
        self.app = app
        self.client = client
        self.outside = outside
        self.headers: dict[str, str] = {}
        self.workspace_id = uuid.UUID(int=0)
        self.settings: Settings = app.state.settings

    async def sign_up(self) -> None:
        response = await self.client.post(
            "/api/v1/auth/bootstrap",
            json={
                "email": OWNER,
                "password": "a long sharing test password",
                "workspace_name": "Home",
            },
        )
        assert response.status_code == 201, response.text
        self.headers = {"X-CSRF-Token": response.json()["csrf_token"]}
        self.workspace_id = uuid.UUID(response.json()["workspace"]["id"])

    async def post(self, path: str, body: object, status: int = 200) -> Any:
        response = await self.client.post(f"/api/v1{path}", headers=self.headers, json=body)
        assert response.status_code == status, response.text
        return response.json()

    async def get(self, path: str) -> Any:
        response = await self.client.get(f"/api/v1{path}")
        assert response.status_code == 200, response.text
        return response.json()

    async def commands(self, *commands: dict[str, object]) -> dict[str, Any]:
        return await self.post(
            "/catalogue/commands",
            {"operation_id": str(uuid.uuid7()), "commands": list(commands)},
        )

    async def create(self, name: str, **values: object) -> str:
        receipt = await self.commands({"op": "create", "name": name, "kind": "item"})
        node: str = receipt["results"][0]["node_id"]
        for key, value in values.items():
            await self.commands({"op": "set_property", "node": node, "key": key, "value": value})
        return node

    async def add_photo(self, node: str, content: bytes, *, position: int = 0) -> uuid.UUID:
        digest = hashlib.sha256(content).hexdigest()
        key = content_addressed_storage_key(
            workspace_id=self.workspace_id, namespace="originals", sha256=digest
        )
        path = safe_media_path(self.settings.media_root, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        photo_id, observation_id = uuid.uuid7(), uuid.uuid7()
        now = datetime.now(UTC) - timedelta(minutes=position)
        async with self.app.state.session_factory() as session:
            session.add_all(
                [
                    MediaAsset(
                        id=photo_id,
                        workspace_id=self.workspace_id,
                        sha256=digest,
                        storage_key=key,
                        mime_type="image/jpeg",
                        byte_size=len(content),
                        status="available",
                        derivation={},
                    ),
                    Observation(
                        id=observation_id,
                        workspace_id=self.workspace_id,
                        node_id=uuid.UUID(node),
                        kind="photo",
                        actor_account_id=await session.scalar(select(Account.id).limit(1)),
                        client_operation_id=uuid.uuid7(),
                        captured_at=now,
                        received_at=now,
                        source_metadata={},
                    ),
                ]
            )
            await session.flush()
            session.add_all(
                [
                    ObservationMedia(
                        workspace_id=self.workspace_id,
                        observation_id=observation_id,
                        media_asset_id=photo_id,
                        position=0,
                        role="evidence",
                    ),
                    ObservationNodeLink(
                        workspace_id=self.workspace_id,
                        observation_id=observation_id,
                        node_id=uuid.UUID(node),
                        role="origin",
                        source_kind="user",
                    ),
                ]
            )
            await session.commit()
        return photo_id

    async def prepare_photos(self) -> int:
        """What the worker does: make the copies that were asked for."""
        async with self.app.state.session_factory() as session:
            events = list(
                await session.scalars(
                    select(OutboxEvent).where(OutboxEvent.topic == "media.derive_image")
                )
            )
            for event in events:
                await _handle_event(session, event, runtime_settings=self.settings)
        return len(events)

    async def share(self, node: str, **choices: object) -> str:
        created = await self.post(f"/nodes/{node}/share-links", choices, 201)
        address, _, secret = created["url"].partition("#")
        assert address.endswith("/shared")
        return str(secret)

    async def open(self, secret: str | None) -> httpx.Response:
        headers = {} if secret is None else {"Authorization": f"Pandary-Share {secret}"}
        return await self.outside.get("/api/v1/shared", headers=headers)

    async def photo(self, secret: str, number: int) -> httpx.Response:
        return await self.outside.get(
            f"/api/v1/shared/photos/{number}", headers={"Authorization": f"Pandary-Share {secret}"}
        )

    async def links(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = (await self.get("/share-links"))["items"]
        return items

    async def sql(self, statement: str, **params: object) -> Any:
        async with self.app.state.session_factory() as session:
            result = await session.execute(text(statement), params)
            rows = result.all() if result.returns_rows else []
            await session.commit()
        return rows


@asynccontextmanager
async def _world(tmp_path: Path) -> AsyncIterator[World]:
    assert DATABASE_URL is not None
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("share-links-test-secret"),
        )
    )
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as client,
        httpx.AsyncClient(transport=transport, base_url="http://test") as outside,
    ):
        world = World(app, client, outside)
        await world.sql("TRUNCATE TABLE accounts CASCADE")
        try:
            await world.sign_up()
            yield world
        finally:
            await world.sql("TRUNCATE TABLE accounts CASCADE")


@pytest.mark.asyncio
async def test_a_link_shows_what_was_ticked_and_nothing_else(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        cupboard = (
            await world.commands({"op": "create", "name": "Safe behind the mirror", "kind": "box"})
        )["results"][0]["node_id"]
        drill = await world.create(
            "Cordless drill",
            brand="Bosch",
            purchase_price={
                "amount": "249.99",
                "currency": "PLN",
                "basis": "user_provided",
                "notes": "Cash from the tin",
            },
            minimum_quantity=2,
        )
        await world.commands(
            {"op": "move", "node": drill, "to": cupboard},
            {"op": "describe", "node": drill, "description": "With two batteries."},
            {"op": "assign_code", "node": drill},
            {"op": "lend", "node": drill, "lent_to": "Anna"},
            {"op": "rename", "node": drill, "name": "Cordless drill 18 V"},
        )
        options = await world.get(f"/nodes/{drill}/share-options")
        assert options["title"] == "Cordless drill 18 V"
        assert options["description"] == "With two batteries."
        # Who has it and what to buy are not even offered; the price waits for a tick.
        assert {item["key"]: item["suggested"] for item in options["properties"]} == {
            "brand": True,
            "purchase_price": False,
        }

        secret = await world.share(drill, description=True, property_keys=["brand"])
        opened = await world.open(secret)
        assert opened.status_code == 200, opened.text
        body = opened.json()
        assert body.pop("expires_at")
        assert body == {
            "title": "Cordless drill 18 V",
            "kind": "Item",
            "description": "With two batteries.",
            "book": None,
            "photo_count": 0,
            "properties": [{"display_name": "Brand", "value_type": "text", "text": "Bosch"}],
        }
        for private in (drill, cupboard, "Safe behind", "Anna", "249.99", str(world.workspace_id)):
            assert private not in opened.text
        assert opened.headers["cache-control"] == "no-store"
        assert opened.headers["x-robots-tag"] == "noindex, nofollow"

        # Corrected values show, new ones do not.
        await world.commands(
            {"op": "set_property", "node": drill, "key": "brand", "value": "Makita"},
            {"op": "set_property", "node": drill, "key": "colour", "value": "Blue"},
        )
        shown = (await world.open(secret)).json()["properties"]
        assert [item["text"] for item in shown] == ["Makita"]

        priced = await world.share(drill, property_keys=["purchase_price"])
        assert (await world.open(priced)).json()["properties"] == [
            {
                "display_name": "Purchase price",
                "value_type": "json",
                "text": "249.99 PLN",
            }
        ]
        assert "tin" not in (await world.client.get(f"/api/v1/nodes/{drill}/share-options")).text

        bare = (await world.open(await world.share(drill))).json()
        assert (bare["description"], bare["properties"]) == (None, [])


@pytest.mark.asyncio
async def test_a_photo_goes_out_without_the_place_it_was_taken_at(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        vase = await world.create("Vase")
        front = await world.add_photo(vase, _photo("navy"))
        receipt = await world.add_photo(vase, _photo("white"), position=1)
        options = await world.get(f"/nodes/{vase}/share-options")
        assert options["photos"] == [
            {"id": str(front), "suggested": True},
            {"id": str(receipt), "suggested": False},
        ]
        secret = await world.share(vase, photo_ids=[str(front)])
        assert (await world.open(secret)).json()["photo_count"] == 1

        # While there is no copy yet, the answer is to wait. It is never the original.
        waiting = await world.photo(secret, 1)
        assert waiting.status_code == 503
        assert waiting.json()["detail"]["code"] == "photo_not_ready"
        assert waiting.headers["retry-after"] == "3"
        for _ in range(3):
            assert (await world.photo(secret, 1)).status_code == 503
        assert await world.prepare_photos() == 1

        shown = await world.photo(secret, 1)
        assert shown.status_code == 200, shown.text
        assert shown.headers["content-type"] == "image/webp"
        assert shown.headers["cache-control"] == "no-store"
        # The file's own time is close to when the photo was taken.
        assert not {"last-modified", "etag"} & set(shown.headers)
        assert int(shown.headers["content-length"]) == len(shown.content)
        assert HIDDEN not in shown.content
        with Image.open(io.BytesIO(shown.content)) as image:
            assert image.size == (64, 48)
            assert not image.getexif()
            assert "exif" not in image.info and "xmp" not in image.info

        # Neither the photo that was not ticked nor one added since.
        await world.add_photo(vase, _photo("green"), position=2)
        assert (await world.open(secret)).json()["photo_count"] == 1
        assert (await world.photo(secret, 2)).status_code == 404

        # A photo taken off the record leaves the link too.
        await world.sql(
            "DELETE FROM observation_node_links WHERE observation_id IN "
            "(SELECT observation_id FROM observation_media WHERE media_asset_id = :photo)",
            photo=front,
        )
        await world.sql("UPDATE nodes SET representative_media_id = NULL")
        assert (await world.photo(secret, 1)).status_code == 404


@pytest.mark.asyncio
async def test_a_suggestion_nobody_confirmed_is_not_shown(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        lamp = await world.create("Lamp", brand="Philips", colour="White")
        secret = await world.share(lamp, property_keys=["brand", "colour"])
        async with world.app.state.session_factory() as session:
            for value in await session.scalars(select(NodeAttributeValue)):
                if value.value == "Philips":
                    value.review_state = "proposed"
            node = await session.get(Node, uuid.UUID(lamp))
            assert node is not None
            await session.commit()
        await world.sql(
            "INSERT INTO node_field_values (id, workspace_id, node_id, field_key, value, "
            "source_kind, review_state, is_current) VALUES "
            "(:id, :workspace, :node, 'title', CAST(:title AS jsonb), 'model', 'proposed', true), "
            "(:other, :workspace, :node, 'description', CAST(:title AS jsonb), 'model', "
            "'proposed', true) ON CONFLICT DO NOTHING",
            id=uuid.uuid7(),
            other=uuid.uuid7(),
            workspace=world.workspace_id,
            node=uuid.UUID(lamp),
            title=json.dumps("A guess by a model"),
        )
        options = await world.get(f"/nodes/{lamp}/share-options")
        assert options["title"] == "Lamp"
        assert options["description"] is None
        assert [item["key"] for item in options["properties"]] == ["colour"]
        opened = await world.open(secret)
        assert "guess" not in opened.text and "Philips" not in opened.text
        assert [item["text"] for item in opened.json()["properties"]] == ["White"]


@pytest.mark.asyncio
async def test_a_note_never_becomes_the_public_name(tmp_path: Path) -> None:
    """The catalogue names an unnamed record after its newest note. A link must not."""
    async with _world(tmp_path) as world:
        ring = await world.create("Ring")
        await world.sql("UPDATE nodes SET provisional_name = NULL")
        secret = await world.share(ring)
        await world.post(
            f"/nodes/{ring}/observations",
            {
                "observation_id": str(uuid.uuid7()),
                "client_operation_id": str(uuid.uuid7()),
                "raw_user_text": "Pawned by Tom, safe code 4431",
            },
        )
        # The catalogue itself does show the note as the name.
        assert "4431" in (await world.client.get("/api/v1/share-links")).text
        opened = await world.open(secret)
        assert opened.json()["title"] is None
        assert "4431" not in opened.text
        assert (await world.get(f"/nodes/{ring}/share-options"))["title"] is None

        # A confirmed title shows, a guess in its place does not.
        await world.sql(
            "INSERT INTO node_field_values (id, workspace_id, node_id, field_key, value, "
            "source_kind, review_state, is_current) VALUES "
            "(:id, :workspace, :node, 'title', CAST(:title AS jsonb), 'user', 'accepted', true)",
            id=uuid.uuid7(),
            workspace=world.workspace_id,
            node=uuid.UUID(ring),
            title=json.dumps("Silver ring"),
        )
        assert (await world.open(secret)).json()["title"] == "Silver ring"
        await world.sql("UPDATE node_field_values SET review_state = 'proposed'")
        assert (await world.open(secret)).json()["title"] is None


@pytest.mark.asyncio
async def test_what_is_left_of_a_supply_is_not_shown(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        chairs = await world.create("Chairs", quantity=6)
        secret = await world.share(chairs, property_keys=["quantity"])
        assert [item["text"] for item in (await world.open(secret)).json()["properties"]] == ["6"]
        await world.commands(
            {"op": "set_property", "node": chairs, "key": "minimum_quantity", "value": 4}
        )
        assert (await world.open(secret)).json()["properties"] == []
        assert (await world.get(f"/nodes/{chairs}/share-options"))["properties"] == []


@pytest.mark.asyncio
async def test_every_way_a_link_ends_looks_the_same(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        lamp = await world.create("Lamp")
        secret = await world.share(lamp)

        async def ended() -> bool:
            opened, photo = await world.open(secret), await world.photo(secret, 1)
            assert photo.status_code == 404
            if opened.status_code == 200:
                return False
            assert (opened.status_code, opened.json()) == (404, NOT_WORKING)
            assert await world.links() == []
            return True

        assert not await ended()
        for wrong in (None, "", "x", secret[:-1], secret + "A", "A" * 43, "é" * 43, "A" * 5000):
            try:
                answer = await world.open(wrong)
            except UnicodeEncodeError:
                continue
            assert (answer.status_code, answer.json()) == (404, NOT_WORKING)

        for scheme in ("Bearer", "Basic", ""):
            other = await world.outside.get(
                "/api/v1/shared", headers={"Authorization": f"{scheme} {secret}".strip()}
            )
            assert (other.status_code, other.json()) == (404, NOT_WORKING)

        for statement, undo in (
            (
                (
                    "UPDATE share_links SET created_at = now() - interval '2 days', "
                    "expires_at = now() - interval '1 second'"
                ),
                "UPDATE share_links SET expires_at = now() + interval '1 day'",
            ),
            (
                "UPDATE nodes SET archived_at = now()",
                "UPDATE nodes SET archived_at = NULL",
            ),
            (
                "UPDATE nodes SET deleted_at = now()",
                "UPDATE nodes SET deleted_at = NULL",
            ),
            (
                "UPDATE workspace_members SET role = 'member'",
                "UPDATE workspace_members SET role = 'admin'",
            ),
            (
                "UPDATE workspace_members SET revoked_at = now()",
                "UPDATE workspace_members SET revoked_at = NULL",
            ),
        ):
            await world.sql(statement)
            if "workspace_members" in statement or "expires_at" in statement:
                assert (await world.open(secret)).json() == NOT_WORKING
            else:
                assert await ended()
            await world.sql(undo)
            assert not await ended()

        (link,) = await world.links()
        stopped = await world.client.delete(
            f"/api/v1/share-links/{link['id']}", headers=world.headers
        )
        assert stopped.status_code == 204
        assert await ended()
        again = await world.client.delete(
            f"/api/v1/share-links/{link['id']}", headers=world.headers
        )
        assert again.status_code == 404
        actions = [row[0] for row in await world.sql("SELECT action FROM audit_events")]
        assert {"share_link.created", "share_link.stopped"} <= set(actions)
        assert await world.sql(
            "SELECT count(*) FROM audit_events WHERE detail::text LIKE :s", s=f"%{secret}%"
        ) == [(0,)]


@pytest.mark.asyncio
async def test_the_secret_is_stored_as_a_fingerprint_and_counts_are_kept(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        lamp = await world.create("Lamp", brand="Philips")
        secret = await world.share(lamp, property_keys=["brand", "brand"], days=30)
        ((stored,),) = await world.sql("SELECT token_hash FROM share_links")
        assert secret.encode() not in bytes(stored) and len(bytes(stored)) == 32
        for _ in range(2):
            assert (await world.open(secret)).status_code == 200
        # A wrong link leaves sign-in for this network alone. Other tests may have left rows.
        throttles = "SELECT * FROM authentication_throttles ORDER BY 1, 2"
        before = await world.sql(throttles)
        for _ in range(30):
            assert (await world.open("A" * 43)).status_code == 404
        assert await world.sql(throttles) == before
        (link,) = await world.links()
        assert (link["opened_count"], link["property_count"], link["title"]) == (2, 1, "Lamp")
        assert link["last_opened_at"] is not None
        lasts = datetime.fromisoformat(link["expires_at"]) - datetime.fromisoformat(
            link["created_at"]
        )
        assert lasts == timedelta(days=30)


@pytest.mark.asyncio
async def test_only_what_is_offered_can_be_shared(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        lamp = await world.create("Lamp", minimum_quantity=2)
        await world.commands({"op": "lend", "node": lamp, "lent_to": "Anna"})
        other = await world.create("Vase")
        foreign = await world.add_photo(other, _photo("navy"))
        for choices in (
            {"property_keys": ["lent_to"]},
            {"property_keys": ["minimum_quantity"]},
            {"property_keys": ["no_such_property"]},
            {"photo_ids": [str(foreign)]},
            {"description": True},
            {"book": True},
        ):
            await world.post(f"/nodes/{lamp}/share-links", choices, 409)
        for choices in ({"days": 365}, {"days": 0}, {"place": True}):
            await world.post(f"/nodes/{lamp}/share-links", choices, 422)
        await world.sql("UPDATE nodes SET archived_at = now() WHERE id = :id", id=uuid.UUID(lamp))
        await world.post(f"/nodes/{lamp}/share-links", {}, 409)
        assert await world.links() == []


@pytest.mark.asyncio
async def test_members_see_links_and_only_administrators_make_them(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        lamp = await world.create("Lamp")
        await world.share(lamp)
        password = "a long member test password"
        await world.post(
            "/identity/members",
            {
                "email": "member@share.example.test",
                "temporary_password": password,
                "display_name": "Member",
                "role": "member",
                "must_change_password": False,
            },
            201,
        )
        signed_in = await world.outside.post(
            "/api/v1/auth/login",
            json={"email": "member@share.example.test", "password": password},
        )
        assert signed_in.status_code == 200, signed_in.text
        headers = {"X-CSRF-Token": signed_in.json()["csrf_token"]}
        listed = await world.outside.get(f"/api/v1/share-links?node_id={lamp}")
        (link,) = listed.json()["items"]
        assert (await world.outside.get(f"/api/v1/nodes/{lamp}/share-options")).status_code == 403
        assert (
            await world.outside.post(f"/api/v1/nodes/{lamp}/share-links", headers=headers, json={})
        ).status_code == 403
        assert (
            await world.outside.delete(f"/api/v1/share-links/{link['id']}", headers=headers)
        ).status_code == 403
        assert len(await world.links()) == 1

"""Things made of other things: fitting, taking out, wearing out and taking from a lot."""

from __future__ import annotations

import hashlib
import io
import os
import uuid
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from sqlalchemy import select

from pandary.db.models import ObservationMedia, OutboxEvent
from pandary.worker import _handle_event

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]


def _money(amount: str) -> dict[str, str]:
    return {"amount": amount, "currency": "EUR", "basis": "user_provided"}


async def test_three_boards_become_a_sensor_and_go_back_to_their_box(
    tmp_path: Path, world_on: Any
) -> None:
    async with world_on(tmp_path) as world:
        room = await world.create("Living room", kind="room")
        box = await world.create("Electronics 1", kind="box")
        boards = [await world.create(name, box) for name in ("ESP32", "DHT22", "BMP180")]
        receipt = await world.commands(
            {"op": "create", "ref": "sensor", "name": "Temperature sensor", "parent": room},
            *(
                {"op": "move", "node": board, "to": "ref:sensor", "as_part": True}
                for board in boards
            ),
        )
        sensor = receipt["results"][0]["node_id"]
        assert receipt["results"][1]["summary"] == "Made 'ESP32' a part of 'Temperature sensor'"
        assert [state["is_part"] for state in receipt["nodes"]].count(True) == 3

        # One answer to where it is, and one to where it goes back to.
        board = await world.node(boards[0])
        assert [place["name"] for place in board["breadcrumb"]][:2] == [
            "Living room",
            "Temperature sensor",
        ]
        assert (board["is_part"], board["kept_before_id"]) == (True, box)
        whole = await world.node(sensor)
        assert (whole["part_count"], whole["is_container"], whole["is_part"]) == (3, False, False)
        assert (whole["had_parts"], board["had_parts"]) == (True, False)
        parts, earlier = await world.parts(sensor)
        assert [part["title"] for part in parts] == ["BMP180", "DHT22", "ESP32"]
        assert {part["kept_before"]["title"] for part in parts} == {"Electronics 1"}
        assert all(part["fitted_at"] for part in parts)
        assert earlier == []

        # The sensor is a thing, so it is no place to put other things.
        tree = await world.get("/locations/tree")
        assert {node["name"] for node in tree["nodes"]} == {"Living room", "Electronics 1"}
        assert (await world.get(f"/nodes/{sensor}/contents"))["total"] == 0
        assert (await world.get(f"/nodes/{box}/contents"))["total"] == 0
        found = await world.found(query="ESP32")
        assert found["ESP32"]["is_part"] is True

        # An ordinary move ends it, and the sensor remembers.
        await world.commands({"op": "move", "node": boards[0], "to": box})
        board = await world.node(boards[0])
        assert (board["is_part"], board["kept_before_id"], board["parent_id"]) == (False, None, box)
        parts, earlier = await world.parts(sensor)
        assert [part["title"] for part in parts] == ["BMP180", "DHT22"]
        assert [(part["title"], part["now_in"]["title"]) for part in earlier] == [
            ("ESP32", "Electronics 1")
        ]
        assert earlier[0]["left_at"] >= earlier[0]["fitted_at"]


async def test_what_cannot_be_a_part(tmp_path: Path, world_on: Any) -> None:
    async with world_on(tmp_path) as world:
        room = await world.create("Workshop", kind="room")
        printer = await world.create("Printer", room)
        hotend = await world.create("Hotend", room)

        def fit(part: str, whole: str | None) -> dict[str, Any]:
            return {"op": "move", "node": part, "to": whole, "as_part": True}

        assert "fixed place" in await world.refused(fit(hotend, room), status=422)
        assert "a part of" in await world.refused(fit(hotend, None), status=422)
        await world.fit(printer, hotend)
        assert "inside itself" in await world.refused(fit(printer, hotend), status=409)
        # Nothing but parts can be in it, so an ordinary move into it is still refused.
        nozzle = await world.create("Nozzle", room)
        assert "not a container" in await world.refused(
            {"op": "move", "node": nozzle, "to": printer}, status=422
        )
        again = await world.fit(printer, hotend)
        assert again["results"][0]["changed"] is False
        same = await world.commands({"op": "move", "node": hotend, "to": printer})
        assert same["results"][0]["changed"] is False
        assert (await world.node(hotend))["is_part"] is True

        # A printer with a drawer has parts and holds spares at the same time.
        await world.commands(
            {"op": "set_container", "node": printer, "value": True},
            {"op": "move", "node": nozzle, "to": printer},
        )
        assert (await world.get(f"/nodes/{printer}/contents"))["total"] == 1
        assert [part["title"] for part in (await world.parts(printer))[0]] == ["Hotend"]
        await world.commands({"op": "move", "node": nozzle, "to": printer, "as_part": True})
        await world.commands({"op": "set_container", "node": printer, "value": False})
        assert (await world.node(printer))["part_count"] == 2


async def test_a_worn_part_leaves_and_a_thing_takes_its_parts_along(
    tmp_path: Path, world_on: Any
) -> None:
    async with world_on(tmp_path) as world:
        room = await world.create("Workshop", kind="room")
        printer = await world.create("Printer", room)
        hotend = await world.create("Hotend", room)
        nozzles = [await world.create(name, room) for name in ("Old nozzle", "New nozzle")]
        await world.fit(printer, hotend)
        await world.fit(hotend, nozzles[0])

        await world.commands(
            {"op": "archive", "node": nozzles[0], "reason": "worn_out"},
            {"op": "move", "node": nozzles[1], "to": hotend, "as_part": True},
        )
        parts, earlier = await world.parts(hotend)
        assert [part["title"] for part in parts] == ["New nozzle"]
        assert [(part["title"], part["left_as"], part["archived"]) for part in earlier] == [
            ("Old nozzle", "worn_out", True)
        ]
        assert earlier[0]["left_at"] is not None and earlier[0]["now_in"] is None
        assert "Old nozzle" not in await world.found(query="nozzle")

        assert "1 part is still fitted" in await world.refused(
            {"op": "archive", "node": printer, "reason": "taken_apart"}, status=409
        )
        receipt = await world.commands({"op": "archive", "node": printer, "reason": "sold"})
        assert receipt["results"][0]["summary"].endswith("as sold, with its 2 parts")
        assert {state["title"] for state in receipt["nodes"] if state["archived"]} == {
            "Printer",
            "Hotend",
            "New nozzle",
        }
        assert (await world.node(nozzles[1]))["left_as"] == "sold"

        # Restoring brings back what went with it, and not what wore out before.
        await world.commands({"op": "unarchive", "node": printer})
        assert (await world.node(nozzles[1]))["archived_at"] is None
        assert (await world.node(nozzles[1]))["left_as"] is None
        assert (await world.node(nozzles[0]))["left_as"] == "worn_out"
        # Somebody can say later what became of an archived thing.
        await world.commands({"op": "archive", "node": nozzles[0], "reason": "lost"})
        assert (await world.node(nozzles[0]))["left_as"] == "lost"

        # The same goes for what wore out in the very batch that archived the thing.
        await world.commands(
            {"op": "archive", "node": nozzles[1], "reason": "worn_out"},
            {"op": "archive", "node": printer},
        )
        assert "restore it" in await world.refused(
            {"op": "archive", "node": printer, "reason": "taken_apart"}, status=409
        )
        await world.commands({"op": "unarchive", "node": printer})
        assert (await world.node(hotend))["archived_at"] is None
        assert (await world.node(nozzles[1]))["left_as"] == "worn_out"


async def test_a_thing_with_parts_can_change_its_kind_but_not_into_a_room(
    tmp_path: Path, world_on: Any
) -> None:
    async with world_on(tmp_path) as world:
        sensor = await world.create("Sensor", kind="box")
        await world.fit(sensor, await world.create("Board"))
        await world.commands({"op": "set_kind", "node": sensor, "kind": "item"})
        assert "has no parts" in await world.refused(
            {"op": "set_kind", "node": sensor, "kind": "room"}, status=409
        )


async def test_a_part_goes_back_to_a_place_that_can_hold_it(tmp_path: Path, world_on: Any) -> None:
    async with world_on(tmp_path) as world:
        printer = await world.create("Printer", kind="box")
        sensor, other = await world.create("Sensor"), await world.create("Other sensor")
        # A spare that was kept in the printer goes back to being a spare in it.
        spare = await world.create("Spare nozzle", printer)
        await world.fit(printer, spare)
        assert (await world.node(spare))["kept_before_id"] == printer
        await world.commands({"op": "move", "node": spare, "to": printer})
        assert (await world.node(spare))["is_part"] is False

        # A screw out of the screws in one thing has no place of its own to go back to.
        screws = await world.create("Screw")
        await world.set(screws, quantity=4)
        await world.fit(sensor, screws)
        receipt = await world.commands({"op": "take", "node": screws, "to": other, "as_part": True})
        screw = await world.node(receipt["results"][0]["node_id"])
        assert (screw["is_part"], screw["parent_id"], screw["kept_before_id"]) == (
            True,
            other,
            None,
        )


async def test_the_routes_of_the_phone_know_parts_too(tmp_path: Path, world_on: Any) -> None:
    async with world_on(tmp_path) as world:
        box = await world.create("Box", kind="box")
        sensor = await world.create("Sensor")
        board = await world.create("Board", box)
        move = {
            "operation_id": str(uuid.uuid7()),
            "expected_version": 1,
            "new_parent_id": sensor,
            "as_part": True,
        }
        fitted = await world.post(f"/nodes/{board}/move", move)
        assert (fitted["is_part"], fitted["kept_before_id"]) == (True, box)
        assert (await world.post(f"/nodes/{board}/move", move))["version"] == fitted["version"]
        other = await world.client.post(
            f"/api/v1/nodes/{board}/move", headers=world.headers, json={**move, "as_part": False}
        )
        assert other.status_code == 409

        operation = str(uuid.uuid7())
        path = f"/nodes/{sensor}/archive?expected_version=1&operation_id={operation}"
        archived = await world.post(f"{path}&reason=thrown_away")
        assert archived["left_as"] == "thrown_away"
        assert (await world.node(board))["left_as"] == "thrown_away"
        assert await world.post(f"{path}&reason=thrown_away") == archived
        restored = await world.post(
            f"/nodes/{sensor}/restore?expected_version={archived['version']}"
        )
        assert restored["left_as"] is None
        assert (await world.node(board))["archived_at"] is None


async def test_one_nozzle_out_of_ten(tmp_path: Path, world_on: Any) -> None:
    async with world_on(tmp_path) as world:
        drawer = await world.create("Drawer", kind="box")
        printer = await world.create("Printer")
        lot = await world.create("Brass nozzle", drawer)
        await world.set(
            lot,
            quantity=10,
            minimum_quantity=4,
            material="Brass",
            purchase_price=_money("12.00"),
        )
        await world.commands(
            {"op": "describe", "node": lot, "description": "0.4 mm"},
            {"op": "add_tags", "node": lot, "tags": ["spare"]},
        )
        receipt = await world.commands(
            {"op": "take", "node": lot, "ref": "nozzle", "to": printer, "as_part": True},
            {"op": "rename", "node": "ref:nozzle", "name": "Nozzle in use"},
        )
        assert receipt["results"][0]["summary"] == "Took 1 from 'Brass nozzle', 9 left"
        nozzle = receipt["results"][0]["node_id"]
        taken = await world.node(nozzle)
        assert (taken["display_title"], taken["description"]) == ("Nozzle in use", "0.4 mm")
        assert (taken["is_part"], taken["kept_before_id"]) == (True, drawer)
        assert [tag["name"] for tag in taken["tags"]] == ["spare"]
        properties = await world.properties(nozzle)
        assert properties.pop("material") == (await world.properties(lot))["material"]
        assert properties == {"quantity": 1}
        assert (await world.properties(lot))["quantity"] == 9
        assert (await world.node(lot))["archived_at"] is None
        assert taken["lineage_events"][0]["detail"]["taken"] == 1

        assert "all of it" in await world.refused(
            {"op": "take", "node": lot, "count": 9, "to": None}, status=409
        )
        assert (await world.found(query="Brass"))["Brass nozzle"]["quantity"] == 9
        # Nobody counted these, so there is no count to lower.
        loose = await world.create("Assorted screws", drawer)
        await world.commands({"op": "take", "node": loose, "count": 3, "to": drawer})
        assert "quantity" not in await world.properties(loose)
        assert (await world.get(f"/nodes/{drawer}/contents"))["total"] == 3
        holding = await world.refused({"op": "take", "node": drawer, "to": None}, status=409)
        assert "holds other records" in holding

        # A model's guess is no count: it would leave the same thing in two places.
        await world.sql(
            "UPDATE node_attribute_values SET review_state = 'proposed', source_kind = 'model' "
            "WHERE node_id = :node AND numeric_value = 9",
            node=uuid.UUID(lot),
        )
        assert "only a suggestion" in await world.refused(
            {"op": "take", "node": lot, "to": None}, status=409
        )


async def test_what_is_taken_shows_the_cropped_photo_of_the_lot(
    tmp_path: Path, world_on: Any
) -> None:
    async with world_on(tmp_path) as world:
        lot = str(uuid.uuid7())
        observation = str(uuid.uuid7())
        await world.post(
            "/ingestion-batches",
            {
                "client_operation_id": str(uuid.uuid7()),
                "mode": "manual",
                "entries": [
                    {
                        "id": str(uuid.uuid7()),
                        "client_entry_id": str(uuid.uuid7()),
                        "node_id": lot,
                        "observation_id": observation,
                        "kind": "note",
                        "provisional_name": "Nozzles",
                    }
                ],
            },
            201,
        )
        buffer = io.BytesIO()
        Image.new("RGB", (16, 10), "orange").save(buffer, "PNG")
        content = buffer.getvalue()
        upload = await world.post(
            "/media/uploads",
            {
                "client_upload_id": str(uuid.uuid7()),
                "expected_sha256": hashlib.sha256(content).hexdigest(),
                "expected_size": len(content),
                "mime_type": "image/png",
            },
            201,
        )
        stored = await world.client.put(
            upload["upload_url"],
            headers={**world.headers, "Content-Length": str(len(content))},
            content=content,
        )
        photo = stored.json()["media"]["id"]
        async with world.app.state.session_factory() as session:
            session.add(
                ObservationMedia(
                    workspace_id=world.workspace_id,
                    observation_id=uuid.UUID(observation),
                    media_asset_id=uuid.UUID(photo),
                    role="original",
                    position=0,
                )
            )
            await session.commit()
        await world.post(
            f"/nodes/{lot}/crop",
            {
                "operation_id": str(uuid.uuid7()),
                "expected_version": 1,
                "crop": {
                    "source_media_id": photo,
                    "coordinate_space": "normalized_orientation_v1",
                    "rect": {"x": 0, "y": 0, "width": "0.5", "height": 1},
                },
            },
        )
        async with world.app.state.session_factory() as session:
            event = await session.scalar(
                select(OutboxEvent).where(OutboxEvent.topic == "media.derive_crop")
            )
            await _handle_event(session, event, runtime_settings=world.app.state.settings)
            await session.commit()
        cover = (await world.node(lot))["representative_media_id"]
        assert cover not in (None, photo)

        receipt = await world.commands({"op": "take", "node": lot, "to": None})
        taken = await world.node(receipt["results"][0]["node_id"])
        assert taken["representative_media_id"] == cover
        assert taken["crop_derivative_status"]["state"] == "ready"
        assert [item["id"] for item in taken["observations"][0]["media"]] == [photo]
        found = (await world.get("/catalogue", query="Nozzles"))["results"]
        assert {result["id"]: result["representative_media_id"] for result in found}[
            taken["id"]
        ] == cover


async def test_the_whole_is_worth_what_it_is_worth(tmp_path: Path, world_on: Any) -> None:
    async with world_on(tmp_path) as world:
        room = await world.create("Room", kind="room")
        sensor = await world.create("Sensor", room)
        case = await world.create("Case", room)
        board = await world.create("Board", room)
        await world.set(case, purchase_price=_money("3.00"))
        await world.set(board, purchase_price=_money("5.00"), resale_value=_money("4.00"))
        await world.fit(sensor, case)
        await world.fit(case, board)

        async def totals() -> tuple[str, str]:
            total = (await world.get("/catalogue/values", location_id=room))["total"]
            return tuple(
                total[key]["amounts"][0]["amount"] for key in ("purchase_price", "resale_value")
            )

        assert await totals() == ("8.00", "4.00")
        # The nearest valued thing around a part stands for it, and so on upwards.
        await world.set(case, resale_value=_money("2.00"))
        assert await totals() == ("8.00", "2.00")
        await world.set(sensor, resale_value=_money("30.00"))
        assert await totals() == ("8.00", "30.00")
        # Sold in one piece, it takes its value along; what is still here counts again.
        await world.commands({"op": "archive", "node": sensor, "reason": "sold"})
        await world.commands({"op": "unarchive", "node": board})
        total = (await world.get("/catalogue/values", location_id=room))["total"]
        assert total["resale_value"]["amounts"][0]["amount"] == "4.00"
        await world.commands({"op": "archive", "node": board}, {"op": "unarchive", "node": sensor})
        await world.commands({"op": "unarchive", "node": board})
        assert await totals() == ("8.00", "30.00")
        records = (await world.get("/catalogue/values/records", location_id=room))["items"]
        assert {record["name"]: record["resale_value"] is not None for record in records} == {
            "Sensor": True,
            "Case": False,
            "Board": False,
        }


async def test_splits_and_merges_keep_what_is_fitted_straight(
    tmp_path: Path, world_on: Any
) -> None:
    async with world_on(tmp_path) as world:
        box = await world.create("Box", kind="box")
        sensor = await world.create("Sensor")
        pair, twin = await world.create("Two boards", box), await world.create("Board", box)
        await world.fit(sensor, pair)
        results = [str(uuid.uuid7()), str(uuid.uuid7())]
        await world.post(
            f"/nodes/{pair}/split",
            {
                "operation_id": str(uuid.uuid7()),
                "expected_version": (await world.node(pair))["version"],
                "inherit_source_facts": True,
                "parts": [
                    {"id": result, "provisional_name": name}
                    for result, name in zip(results, ("Left", "Right"), strict=True)
                ],
            },
        )
        parts, earlier = await world.parts(sensor)
        assert [part["title"] for part in parts] == ["Left", "Right"]
        assert [part["title"] for part in earlier] == ["Two boards"]
        places = (await world.get("/locations/tree"))["nodes"]
        assert [place["id"] for place in places] == [box]
        await world.post(
            f"/nodes/{results[0]}/merge",
            {
                "operation_id": str(uuid.uuid7()),
                "expected_version": 1,
                "sources": [{"id": twin, "expected_version": 1}],
            },
        )
        assert (await world.node(results[0]))["is_part"] is True
        assert [part["title"] for part in (await world.parts(sensor))[0]] == ["Left", "Right"]

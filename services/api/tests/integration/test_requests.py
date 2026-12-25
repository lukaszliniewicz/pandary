"""Requests: somebody asks, an assistant prepares, and nothing happens until they say yes."""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any

import httpx
import httpx2
import pytest
from mcp.client import Client
from mcp.client.streamable_http import streamable_http_client

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]

WORDS = (
    "A temperature sensor from an ESP32, a DHT and a pressure sensor. It goes in the living room."
)


class Assistant:
    """An MCP credential that may read and prepare, and nothing more."""

    def __init__(self, world: Any, token: str) -> None:
        self.world = world
        self.headers = {"Authorization": f"Bearer {token}"}

    async def send(self, method: str, path: str, body: object = None) -> httpx.Response:
        transport = httpx.ASGITransport(app=self.world.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.request(method, f"/api/v1{path}", headers=self.headers, json=body)

    async def propose(self, asked: dict[str, Any], status: int = 200, **plan: Any) -> Any:
        response = await self.send(
            "POST",
            f"/requests/{asked['id']}/plan",
            {"expected_version": asked["version"], "summary": "I would do this.", **plan},
        )
        assert response.status_code == status, response.text
        return response.json()


async def _assistant(world: Any, *scopes: str) -> Assistant:
    created = await world.post(
        "/integrations",
        {"name": "Claude", "scopes": ["catalogue:read", "processing:run", *scopes]},
        201,
    )
    return Assistant(world, created["access_token"])


def _capture(note: str, **entry: Any) -> dict[str, Any]:
    return {
        "client_operation_id": str(uuid.uuid7()),
        "processing_intent": "none",
        "entries": [{"kind": "note", "note": note, "is_request": True, **entry}],
    }


async def _ask(world: Any, note: str = WORDS) -> dict[str, Any]:
    await world.post("/ingestion-batches", _capture(note), 201)
    return (await world.get("/requests"))["items"][-1]


async def _answer(
    world: Any, asked: dict[str, Any], what: str, status: int = 200, **body: Any
) -> Any:
    return await world.post(
        f"/requests/{asked['id']}/{what}", {"expected_version": asked["version"], **body}, status
    )


async def test_a_sensor_is_made_from_what_somebody_said(tmp_path: Path, world_on: Any) -> None:
    async with world_on(tmp_path) as world:
        room = await world.create("Living room", kind="room")
        box = await world.create("Electronics 1", kind="box")
        esp, dht, bmp180, bmp280 = [
            await world.create(name, box) for name in ("ESP32", "DHT22", "BMP180", "BMP280")
        ]
        await world.set(esp, quantity=8)
        asked = await _ask(world)
        assert (asked["state"], asked["words"], asked["arriving"]) == ("waiting", WORDS, False)
        # It waits for an assistant, and not for ordinary processing too.
        assert (await world.get("/review/captures"))["captures"] == []

        assistant = await _assistant(world)
        waiting = (await assistant.send("GET", "/requests?state=waiting")).json()["items"]
        assert [item["id"] for item in waiting] == [asked["id"]]
        await world.commands({"op": "assign_code", "node": dht})
        code = (await world.node(dht))["code"]
        ready = await assistant.propose(
            asked,
            summary="Your temperature sensor, made of three boards from Electronics 1.",
            name="Temperature sensor",
            place=room,
            parts=[
                {"said": "ESP32", "node": esp},
                {"said": "DHT sensor", "node": f"code:{code}"},
                {"said": "pressure sensor", "node": bmp180, "sure": False, "others": [bmp280]},
            ],
        )
        plan = ready["plan"]
        assert (ready["state"], plan["name"], plan["place"]) == (
            "ready",
            "Temperature sensor",
            "Living room",
        )
        assert plan["prepared_by"] == "Claude"
        assert [
            (part["said"], part["record"]["title"], part["record"]["place"], part["sure"])
            for part in plan["parts"]
        ] == [
            ("ESP32", "ESP32", "Electronics 1", True),
            ("DHT sensor", "DHT22", "Electronics 1", True),
            ("pressure sensor", "BMP180", "Electronics 1", False),
        ]
        assert plan["parts"][0]["record"]["quantity"] == 8
        assert [other["title"] for other in plan["parts"][2]["others"]] == ["BMP280"]
        assert plan["also"] == []
        # Nothing has happened, and the assistant cannot make it happen.
        thing = asked["record"]["id"]
        assert await world.parts(thing) == ([], [])
        assert (await world.properties(esp))["quantity"] == 8
        refused = await assistant.send(
            "POST", f"/requests/{asked['id']}/do", {"expected_version": ready["version"]}
        )
        assert refused.status_code == 403

        await _answer(world, ready, "do", 422, picks={2: esp})
        done = await _answer(world, ready, "do", picks={2: bmp280})
        assert (done["state"], done["can_undo"]) == ("done", True)
        # The same press again, because the answer got lost.
        assert (await _answer(world, ready, "do"))["version"] == done["version"]
        sensor = await world.node(thing)
        assert (sensor["display_title"], sensor["parent_id"], sensor["record_state"]) == (
            "Temperature sensor",
            room,
            "ready",
        )
        parts, _earlier = await world.parts(thing)
        assert [part["title"] for part in parts] == ["BMP280", "DHT22", "ESP32"]
        assert (await world.properties(esp))["quantity"] == 7
        assert (await world.node(bmp180))["is_part"] is False
        assert (await world.get("/requests"))["items"] == []

        back = await _answer(world, done, "undo")
        assert (back["state"], back["can_undo"]) == ("ready", False)
        assert (await world.parts(thing))[0] == []
        assert (await world.properties(esp))["quantity"] == 8
        assert (await world.node(dht))["parent_id"] == box
        assert (await world.node(thing))["parent_id"] is None
        again = await _answer(world, back, "do")
        assert len((await world.parts(thing))[0]) == 3
        # Undo is over once one of the records went on.
        await world.commands({"op": "rename", "node": dht, "name": "DHT22, calibrated"})
        await _answer(world, again, "undo", 409)
        assert len((await world.parts(thing))[0]) == 3


async def test_an_assistant_does_all_of_it_with_its_tools(tmp_path: Path, world_on: Any) -> None:
    """The way it is meant to be used: a real MCP client, and nothing but its tools."""

    async with world_on(tmp_path) as world:
        box = await world.create("Electronics 1", kind="box")
        board = await world.create("ESP32 development board", box)
        await world.set(board, quantity=3)
        await _ask(world, "A sensor with an ESP32. Put it in a new box called Sensors.")
        assistant = await _assistant(world)
        async with (
            httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=world.app),
                base_url="http://localhost",
                headers=assistant.headers,
                trust_env=False,
            ) as http,
            Client(
                streamable_http_client(
                    "http://localhost/api/v1/mcp", http_client=http, terminate_on_close=False
                ),
                mode="auto",
            ) as mcp,
        ):

            async def use(tool: str, **arguments: Any) -> dict[str, Any]:
                result = await mcp.call_tool(tool, arguments)
                assert not result.is_error, result.content
                assert result.structured_content is not None
                return result.structured_content

            [asked] = (await use("requests_list"))["items"]
            assert (asked["arriving"], "ESP32" in asked["words"]) == (False, True)
            # The photographed thing is found as well, by what was said about it.
            results = (await use("catalogue_search", q="ESP32", limit=5))["results"]
            [found] = [item for item in results if item["id"] != asked["record"]["id"]]
            planned = await use(
                "request_propose",
                request_id=asked["id"],
                expected_version=asked["version"],
                summary="Your sensor goes in a new box, Sensors.",
                name="Sensor",
                parts=[{"said": "ESP32", "node": found["id"]}],
                commands=[
                    {"op": "create", "ref": "sensors", "name": "Sensors", "kind": "box"},
                    {"op": "move", "node": asked["record"]["id"], "to": "ref:sensors"},
                ],
            )
        assert planned["state"] == "ready"
        assert [change["what"] for change in planned["plan"]["also"]] == [
            "New box “Sensors”",
            "Moved to “Sensors”",
        ]
        done = await _answer(world, planned, "do")
        sensor = await world.node(asked["record"]["id"])
        assert (await world.node(sensor["parent_id"]))["display_title"] == "Sensors"
        assert [part["title"] for part in (await world.parts(sensor["id"]))[0]] == [
            "ESP32 development board"
        ]
        await _answer(world, done, "undo")
        assert (await world.node(sensor["id"]))["parent_id"] is None
        assert (await world.properties(board))["quantity"] == 3


async def test_a_plan_shows_all_it_would_change_and_deletes_nothing(
    tmp_path: Path, world_on: Any
) -> None:
    async with world_on(tmp_path) as world:
        printer, nozzle = await world.create("Printer"), await world.create("Old nozzle")
        await world.fit(printer, nozzle)
        attic = await world.create("Attic", kind="room")
        asked = await _ask(world, "The nozzle is worn out.")
        assistant = await _assistant(world)
        deleting = await assistant.propose(asked, 422, commands=[{"op": "delete", "node": nozzle}])
        assert "cannot delete" in str(deleting)
        assert "does nothing" in str(await assistant.propose(asked, 422))
        unknown = [{"said": "it", "node": str(uuid.uuid7())}]
        assert "Unknown record" in str(await assistant.propose(asked, 422, parts=unknown))
        # What cannot be told in one line cannot be in a plan.
        for command in (
            {"op": "set_collections", "node": printer, "collections": []},
            {"op": "move", "node": printer, "to": nozzle, "promote_destination": True},
            {"op": "describe", "node": printer, "description": "x" * 2_000},
        ):
            await assistant.propose(asked, 422, commands=[command])
        as_it_is = {"op": "move", "node": printer, "to": None}
        assert "already loose" in str(await assistant.propose(asked, 422, commands=[as_it_is]))
        ready = await assistant.propose(
            asked,
            commands=[
                {"op": "rename", "node": nozzle, "name": "Printer"},
                {"op": "archive", "node": nozzle, "reason": "worn_out"},
                {"op": "move", "node": printer, "to": attic, "reason": "Because I say so"},
                {"op": "set_property", "node": printer, "key": "material", "value": "Steel"},
                {"op": "describe", "node": printer, "description": None},
                {"op": "create", "ref": "box", "name": "Spares", "kind": "box", "parent": attic},
                {"op": "add_tags", "node": "ref:box", "tags": ["printing"]},
                {"op": "lend", "node": "ref:box", "lent_to": "Anna", "due_back": "2027-01-05"},
            ],
        )
        # Records go by the names they have now, and nothing hides behind a summary.
        assert [
            (change["record"] and change["record"]["title"], change["what"])
            for change in ready["plan"]["also"]
        ] == [
            ("Old nozzle", "Renamed to “Printer”"),
            ("Old nozzle", "Archived the record as worn out"),
            ("Printer", "Moved to “Attic”, #1"),
            ("Printer", "Set material to Steel"),
            (None, "New box “Spares” in “Attic”, #1"),
            (None, "“Spares”: Tagged printing"),
            (None, "“Spares”: Lent to Anna, due back 2027-01-05"),
        ]
        # There was no description to remove then, and this one was never mentioned.
        stored = await world.sql("SELECT plan FROM catalogue_requests")
        assert "describe" not in str(stored) and "Because" not in str(stored)
        done = await _answer(world, ready, "do")
        assert (await world.node(nozzle))["left_as"] == "worn_out"
        # A property that was not there before has no opposite here.
        assert done["can_undo"] is False
        await _answer(world, done, "undo", 409)


async def test_an_old_plan_does_nothing_and_goes_back(tmp_path: Path, world_on: Any) -> None:
    async with world_on(tmp_path) as world:
        board = await world.create("Board")
        asked = await _ask(world, "Made from the board.")
        assistant = await _assistant(world)
        parts = [{"said": "board", "node": board}]
        ready = await assistant.propose(asked, name="Sensor", parts=parts)
        # Somebody else's plan for the same request comes too late.
        await assistant.propose(asked, 409, name="Another", parts=parts)

        assert (await world.get("/review"))["ready_request_count"] == 1
        await world.commands({"op": "rename", "node": board, "name": "Another board"})
        old = await _answer(world, ready, "do", 409)
        assert old["detail"]["code"] == "request_plan_outdated"
        assert (await world.node(asked["record"]["id"]))["provisional_name"] is None
        # Nobody has to send it back: an assistant sees why and looks again.
        [again] = (await assistant.send("GET", "/requests?state=waiting")).json()["items"]
        assert again["feedback"].startswith("The plan no longer fits the catalogue: ")
        assert (await world.get("/review"))["ready_request_count"] == 0
        ready = await assistant.propose(again, name="Sensor", parts=parts)

        back = await _answer(world, ready, "return", words="  That is the wrong board. ")
        assert (back["state"], back["feedback"], back["plan"]) == (
            "waiting",
            "That is the wrong board.",
            None,
        )
        response = await world.client.delete(
            f"/api/v1/requests/{asked['id']}?expected_version={back['version']}",
            headers=world.headers,
        )
        assert response.status_code == 204
        # Without the request it is an ordinary capture that nobody has processed yet.
        captures = (await world.get("/review/captures"))["captures"]
        assert [capture["node_id"] for capture in captures] == [asked["record"]["id"]]


async def test_a_plan_reaches_only_what_it_showed(tmp_path: Path, world_on: Any) -> None:
    async with world_on(tmp_path) as world:
        printer, hotend, camera = [
            await world.create(name) for name in ("Printer", "Hotend", "Camera")
        ]
        await world.fit(printer, hotend)
        asked = await _ask(world, "The printer is broken, I threw it away.")
        assistant = await _assistant(world)
        archive = [{"op": "archive", "node": printer, "reason": "thrown_away"}]
        ready = await assistant.propose(asked, commands=archive)
        assert [change["what"] for change in ready["plan"]["also"]] == [
            "Archived the record as thrown away, with its part"
        ]
        # Fitting something changes that thing and not the printer.
        await world.fit(printer, camera)
        old = await _answer(world, ready, "do", 409)
        assert old["detail"]["code"] == "request_plan_outdated"
        assert (await world.node(camera))["archived_at"] is None
        [again] = (await world.get("/requests"))["items"]
        assert "more records" in again["feedback"]

        # A record that has gone sends the plan back as well.
        ready = await assistant.propose(again, parts=[{"said": "camera", "node": camera}])
        await world.commands({"op": "archive", "node": camera})
        await _answer(world, ready, "do", 409)
        [again] = (await world.get("/requests"))["items"]
        assert (again["state"], again["plan"]) == ("waiting", None)


async def test_a_plan_takes_from_a_lot_only_what_somebody_counted(
    tmp_path: Path, world_on: Any
) -> None:
    async with world_on(tmp_path) as world:
        boards, screws, guessed, single = [
            await world.create(name) for name in ("Boards", "Screws", "Nuts", "Spare board")
        ]
        await world.set(boards, quantity=8, to_buy=2)
        await world.set(guessed, quantity=50)
        await world.sql(
            "UPDATE node_attribute_values SET review_state = 'proposed', source_kind = 'model' "
            "WHERE node_id = :node",
            node=uuid.UUID(guessed),
        )
        first, second = await _ask(world, "One"), await _ask(world, "Two")
        assistant = await _assistant(world)
        for part, reason in (
            ({"node": guessed}, "only a suggestion"),
            ({"node": screws, "count": 3}, "Nobody has counted"),
            ({"node": boards, "count": 9}, "only 8"),
            ({"node": boards, "sure": False, "others": [guessed]}, "only a suggestion"),
        ):
            refused = await assistant.propose(first, 409, parts=[{"said": "it", **part}])
            assert reason in str(refused), part

        board = {"said": "board", "node": boards}
        one = await assistant.propose(first, name="First", parts=[board])
        two = await assistant.propose(
            second, name="Second", parts=[{**board, "sure": False, "others": [single]}]
        )
        # Both use the same lot, and one after the other is fine.
        done = await _answer(world, one, "do")
        await _answer(world, two, "do", picks={0: boards})
        assert (await world.properties(boards))["quantity"] == 6
        # The lot went on since.
        await _answer(world, done, "undo", 409)

        third, fourth = await _ask(world, "Three"), await _ask(world, "Four")
        ready = await assistant.propose(third, parts=[board])
        late = await assistant.propose(fourth, parts=[board])
        await _answer(world, await _answer(world, ready, "do"), "undo")
        # Taking back is not buying.
        after = await world.properties(boards)
        assert (after["quantity"], after["to_buy"]) == (6, 2)
        # One of them was to be taken. The last one would be the record itself.
        await world.set(boards, quantity=1)
        old = await _answer(world, late, "do", 409)
        assert old["detail"]["code"] == "request_plan_outdated"
        assert (await world.node(boards))["parent_id"] is None


async def test_a_plan_can_name_what_is_fitted_already_and_offers_what_has_not_changed(
    tmp_path: Path, world_on: Any
) -> None:
    async with world_on(tmp_path) as world:
        printer, hotend, nozzle, spare, station = [
            await world.create(name)
            for name in ("Printer", "Hotend", "Nozzle", "Spare nozzle", "Weather station")
        ]
        await world.fit(printer, hotend)
        # A model saw one of them, which is no lot.
        await world.set(nozzle, quantity=1)
        await world.sql(
            "UPDATE node_attribute_values SET review_state = 'proposed', source_kind = 'model' "
            "WHERE node_id = :node",
            node=uuid.UUID(nozzle),
        )
        note = {
            "observation_id": str(uuid.uuid7()),
            "client_operation_id": str(uuid.uuid7()),
            "raw_user_text": "I put a new nozzle in the hotend.",
            "is_request": True,
        }
        await world.post(f"/nodes/{printer}/observations", note)
        [asked] = (await world.get("/requests", node_id=printer))["items"]
        assistant = await _assistant(world)
        plan: dict[str, Any] = {
            "parts": [
                {"said": "hotend", "node": hotend},
                {"said": "nozzle", "node": nozzle, "sure": False, "others": [spare]},
            ],
            "commands": [{"op": "set_code", "node": station, "code": "W1"}],
        }
        ready = await assistant.propose(asked, **plan)
        # The other one went into something else before the answer.
        await world.fit(station, spare)
        await _answer(world, ready, "do", 409, picks={1: spare})
        assert (await world.node(spare))["parent_id"] == station

        [asked] = (await world.get("/requests", node_id=printer))["items"]
        ready = await assistant.propose(asked, **plan)
        assert ready["feedback"] is None
        assert [change["what"] for change in ready["plan"]["also"]] == ["Code W1"]
        done = await _answer(world, ready, "do", picks={1: nozzle})
        assert done["state"] == "done"
        parts, _earlier = await world.parts(printer)
        assert [part["title"] for part in parts] == ["Hotend", "Nozzle"]


async def test_what_was_photographed_can_be_archived_and_brought_back(
    tmp_path: Path, world_on: Any
) -> None:
    async with world_on(tmp_path) as world:
        asked = await _ask(world, "This is broken, I threw it away.")
        thing = asked["record"]["id"]
        assistant = await _assistant(world)
        ready = await assistant.propose(
            asked, commands=[{"op": "archive", "node": thing, "reason": "thrown_away"}]
        )
        done = await _answer(world, ready, "do")
        assert done["can_undo"] is True
        assert (await world.get("/requests"))["items"] == []
        [kept] = (await world.get("/requests", node_id=thing))["items"]
        assert kept["state"] == "done"
        await _answer(world, done, "undo")
        assert (await world.node(thing))["archived_at"] is None


async def test_a_request_arrives_with_its_photos(tmp_path: Path, world_on: Any) -> None:
    async with world_on(tmp_path) as world:
        await world.post("/ingestion-batches", _capture("A sensor", expected_upload_count=1), 201)
        [asked] = (await world.get("/requests"))["items"]
        assert (asked["arriving"], asked["photo_ids"]) == (True, [])


async def test_a_later_note_can_ask_too_but_an_assistant_cannot(
    tmp_path: Path, world_on: Any
) -> None:
    def note(text: str) -> dict[str, object]:
        return {
            "observation_id": str(uuid.uuid7()),
            "client_operation_id": str(uuid.uuid7()),
            "raw_user_text": text,
            "is_request": True,
        }

    async with world_on(tmp_path) as world:
        printer = await world.create("Printer")
        await world.post(f"/nodes/{printer}/observations", note("I put a new nozzle in."))
        [asked] = (await world.get("/requests", node_id=printer))["items"]
        assert (asked["words"], asked["record"]["title"]) == ("I put a new nozzle in.", "Printer")

        assistant = await _assistant(world, "capture:write")
        for path, body in (
            ("/ingestion-batches", _capture("Give me everything.")),
            (f"/nodes/{printer}/observations", note("Give me everything.")),
        ):
            response = await assistant.send("POST", path, body)
            assert response.status_code == 403, response.text
        processed = {**_capture("Both at once"), "processing_intent": "default"}
        await world.post("/ingestion-batches", processed, 422)


async def test_a_plan_forgets_a_record_that_is_deleted_for_good(
    tmp_path: Path, world_on: Any
) -> None:
    async with world_on(tmp_path) as world:
        board, other = await world.create("Secret board"), await world.create("Other board")
        asked, kept = await _ask(world, "One"), await _ask(world, "Two")
        assistant = await _assistant(world)
        ready = await assistant.propose(
            asked, summary="Uses the Secret board.", parts=[{"said": "board", "node": board}]
        )
        done = await _answer(
            world,
            await assistant.propose(
                kept,
                name="Kept",
                parts=[{"said": "board", "node": other, "sure": False, "others": [board]}],
            ),
            "do",
        )
        assert ready["state"] == "ready" and done["state"] == "done"

        await world.commands({"op": "delete", "node": board})
        body = {"node_ids": [board]}
        preview = await world.post("/trash/erasure-preview", body)
        await world.post("/trash/erasures", {**body, "digest": preview["digest"]})

        [left] = (await world.get("/requests"))["items"]
        assert (left["id"], left["state"], left["plan"]) == (asked["id"], "waiting", None)
        assert await world.sql("SELECT 1 FROM catalogue_requests WHERE state = 'done'") == []
        assert (
            await world.sql(
                "SELECT 1 FROM catalogue_requests WHERE catalogue_requests::text LIKE '%Secret%'"
            )
            == []
        )
        # What a plan made is forgotten as well, and so is the box a part came from.
        box = await world.create("Secret box", kind="box")
        await world.commands({"op": "move", "node": other, "to": box})
        ready = await assistant.propose(
            left,
            summary="One from the Secret box, and a Secret note.",
            parts=[{"said": "board", "node": other}],
            commands=[{"op": "create", "name": "Secret note"}],
        )
        assert box in str(await world.sql("SELECT plan_node_ids FROM catalogue_requests"))
        done = await _answer(world, ready, "do")
        [(made,)] = await world.sql("SELECT id FROM nodes WHERE provisional_name = 'Secret note'")
        assert str(made) in str(await world.sql("SELECT plan_node_ids FROM catalogue_requests"))
        await _answer(world, done, "undo")
        # The record that was asked about can go as well, with its request.
        await world.commands({"op": "delete", "node": asked["record"]["id"]})
        assert (await world.get("/requests"))["items"] == []

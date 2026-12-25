import runpy
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.testclient import TestClient

from pandary import texts
from pandary.texts import error_answer, install_translated_errors, message_of, phrase

PO = """
msgid "Record not found"
msgstr "Nie ma takiego wpisu"

msgid "This workspace already has a view called {name}."
msgstr "Widok o nazwie {name} już istnieje."

msgid "Not translated yet"
msgstr ""

msgid "“{part}”: {reason}"
msgstr "„{part}”: {reason}"
"""


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    (tmp_path / "pl.po").write_text(PO, encoding="utf-8")
    monkeypatch.setattr(texts, "LOCALES", tmp_path)
    texts._catalogue.cache_clear()
    texts._languages.cache_clear()
    monkeypatch.setattr(texts, "_catalogue", texts._catalogue.__wrapped__)
    monkeypatch.setattr(texts, "_languages", texts._languages.__wrapped__)
    details = {
        "plain": "Record not found",
        "values": phrase("This workspace already has a view called {name}.", name="{Drills}"),
        "object": {"code": "gone", "message": "Record not found", "id": 7},
        "missing": "Not translated yet",
        # A refusal that explains itself with another refusal.
        "nested": phrase(
            "“{part}”: {reason}",
            part="Record not found",
            reason=message_of(
                {"message": phrase("This workspace already has a view called {name}.", name="B")}
            ),
        ),
    }
    application = FastAPI()
    install_translated_errors(application)

    @application.get("/answer")
    async def answer(request: Request) -> Response:
        return error_answer(request, 409, "gone", "Record not found", retry_after=5)

    @application.get("/{kind}")
    async def refuse(kind: str) -> None:
        raise HTTPException(409, details[kind], headers={"Retry-After": "5"})

    return TestClient(application)


def _detail(client: TestClient, kind: str, language: str) -> object:
    response = client.get(f"/{kind}", headers={"Accept-Language": language})
    assert response.status_code == 409
    assert response.headers["Retry-After"] == "5"
    return response.json()["detail"]


def test_an_error_comes_in_the_language_the_client_asks_for(client: TestClient) -> None:
    assert _detail(client, "plain", "pl-PL,pl;q=0.9,en;q=0.8") == "Nie ma takiego wpisu"
    assert _detail(client, "values", "pl") == "Widok o nazwie {Drills} już istnieje."
    assert _detail(client, "object", "pl") == {
        "code": "gone",
        "message": "Nie ma takiego wpisu",
        "id": 7,
    }
    assert _detail(client, "nested", "pl") == "„Record not found”: Widok o nazwie B już istnieje."
    assert _detail(client, "answer", "pl") == {"code": "gone", "message": "Nie ma takiego wpisu"}


def test_english_stays_the_answer_for_everyone_else(client: TestClient) -> None:
    english = "This workspace already has a view called {Drills}."
    assert _detail(client, "values", "de,en;q=0.5") == english
    assert _detail(client, "values", "en-GB,pl;q=0.5") == english
    assert _detail(client, "plain", "") == "Record not found"
    assert _detail(client, "missing", "pl") == "Not translated yet"


def test_the_collector_follows_a_message_through_a_helper(tmp_path: Path) -> None:
    (tmp_path / "routes.py").write_text(
        """
def refused(detail: str) -> HTTPException:
    return conflict(409, "a code with spaces", detail)

def conflict(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code, {"code": code, "message": message})

raise refused("It is lent out")
log("Nobody reads this one")
""",
        encoding="utf-8",
    )
    collector = runpy.run_path(str(Path(__file__).parents[3] / "scripts/collect_texts.py"))
    collected = collector["collect_server"](tmp_path)
    assert "It is lent out" in collected
    assert "Nobody reads this one" not in collected

"""Error messages in the reader's language.

The English message stands in the code and is the key of its translation, so
``HTTPException(404, "The record does not exist")`` needs nothing more. A message with values in
it is written ``phrase("There is already a view called {name}.", name=name)``.

Only answers to a client that asks for the language are translated. Logs, stored failures and
MCP stay English.
"""

from functools import cache
from pathlib import Path
from typing import Any, cast

import polib
from fastapi import FastAPI, Request, Response
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

LOCALES = Path(__file__).parent / "locales"


class _Text(str):
    """A finished English message that remembers what it was made from."""

    __slots__ = ("template", "values")
    template: str
    values: dict[str, object]


def phrase(template: str, **values: object) -> str:
    message = _Text(template.format(**values))
    message.template = template
    message.values = values
    return message


def message_of(detail: object) -> str:
    """The message of an error detail, for use as a value in another ``phrase``."""
    if isinstance(detail, dict):
        detail = cast(dict[str, object], detail).get("message", detail)
    return detail if isinstance(detail, str) else str(detail)


@cache
def _catalogue(language: str) -> dict[str, str]:
    file = polib.pofile(str(LOCALES / f"{language}.po"))
    return {entry.msgid: entry.msgstr for entry in file if entry.msgstr}


@cache
def _languages() -> frozenset[str]:
    return frozenset({"en", *(file.stem for file in LOCALES.glob("*.po"))})


def language_of(request: Request) -> str:
    """The first language of ``Accept-Language`` that Pandary has. Clients list them in order."""
    for part in request.headers.get("accept-language", "").split(","):
        language = part.partition(";")[0].partition("-")[0].strip().lower()
        if language in _languages():
            return language
    return "en"


def translated(detail: Any, language: str) -> Any:
    """An error detail in a language: the message itself, or the ``message`` of an object."""
    if language == "en":
        return detail
    if isinstance(detail, _Text):
        found = _catalogue(language).get(detail.template)
        if not found:
            return str(detail)
        return found.format(
            **{
                name: translated(value, language) if isinstance(value, _Text) else value
                for name, value in detail.values.items()
            }
        )
    if isinstance(detail, str):
        return _catalogue(language).get(detail, detail)
    if isinstance(detail, dict) and isinstance(detail.get("message"), str):
        return {**detail, "message": translated(detail["message"], language)}
    return detail


async def _http_error(request: Request, error: Exception) -> Response:
    refused = cast(HTTPException, error)
    refused.detail = translated(refused.detail, language_of(request))
    return await http_exception_handler(request, refused)


def error_answer(
    request: Request,
    status_code: int,
    code: str,
    message: str,
    *,
    retry_after: int | None = None,
    **more: object,
) -> JSONResponse:
    """The answer to an error that is caught outside the routes, where nothing is raised."""
    detail = translated({"code": code, "message": message, **more}, language_of(request))
    headers = None if retry_after is None else {"Retry-After": str(retry_after)}
    return JSONResponse({"detail": detail}, status_code, headers)


def install_translated_errors(application: FastAPI) -> None:
    application.add_exception_handler(HTTPException, _http_error)

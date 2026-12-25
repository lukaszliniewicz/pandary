"""One HTTP answer for database integrity violations that reach the request boundary.

Handlers that can replay or explain a clash still catch ``IntegrityError`` themselves.
Anything they leave is mapped here: a unique violation is a 409 whose code is derived
from the constraint's columns, so clients get a stable code and never a 500. Other
violations (NOT NULL, CHECK) mean validation let bad input through; they stay 500s.
A deadlock is a 503, so that clients which repeat failed requests, such as the phone, do.
"""

import logging

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.sql.schema import ColumnCollectionConstraint

from pandary.db.base import Base
from pandary.texts import error_answer, phrase

logger = logging.getLogger(__name__)

UNIQUE_VIOLATION = "23505"
FOREIGN_KEY_VIOLATION = "23503"
DEADLOCK_DETECTED = "40P01"

# The first matching column names what is duplicated. Ordered from most to least specific.
_DUPLICATE_KINDS: tuple[tuple[frozenset[str], str, str], ...] = (
    (
        frozenset({"stable_key", "stable_name", "pack_key", "code_key"}),
        "duplicate_key",
        phrase("This key is already in use."),
    ),
    (
        frozenset({"display_name", "normalized_name", "display_alias", "slug", "human_code"}),
        "duplicate_name",
        phrase("This name is already in use."),
    ),
    (
        frozenset(
            {"idempotency_key", "client_operation_id", "operation_id", "client_upload_id"},
        ),
        "duplicate_operation",
        phrase("This operation identifier was already used for a different request."),
    ),
    (
        frozenset({"normalized_email"}),
        "duplicate_email",
        phrase("This email address is already in use."),
    ),
    (frozenset({"id"}), "duplicate_id", phrase("This identifier is already in use.")),
)
_DEFAULT_DUPLICATE = ("duplicate", phrase("This already exists."))
# Partial unique indexes that allow one current, active or in-progress row: a clash is
# two writers racing, not a duplicate the user typed.
_SINGLE_STATE_MARKERS = ("_current", "_active", "_generating", "_building", "_default")


def _constraint_columns() -> dict[str, frozenset[str]]:
    """Every named unique constraint, unique index and primary key, by its columns."""
    import pandary.db.models  # noqa: F401 - registers every table

    columns: dict[str, frozenset[str]] = {}
    for table in Base.metadata.tables.values():
        for constraint in table.constraints:
            if constraint.name and isinstance(constraint, ColumnCollectionConstraint):
                columns[str(constraint.name)] = frozenset(
                    column.name for column in constraint.columns
                )
        for index in table.indexes:
            if index.unique and index.name:
                columns[str(index.name)] = frozenset(
                    getattr(expression, "name", "") for expression in index.expressions
                )
    return columns


_COLUMNS = _constraint_columns()


def duplicate_code(constraint: str | None) -> tuple[str, str]:
    """The stable code and message for a unique violation of ``constraint``."""
    if constraint and any(marker in constraint for marker in _SINGLE_STATE_MARKERS):
        return (
            "concurrent_change",
            phrase("This changed at the same time somewhere else. Reload and try again."),
        )
    names = _COLUMNS.get(constraint or "", frozenset())
    if constraint and constraint.startswith("pk_"):
        names = names | {"id"}
    for markers, code, message in _DUPLICATE_KINDS:
        if names & markers:
            return code, message
    return _DEFAULT_DUPLICATE


def _violation(error: IntegrityError) -> tuple[str | None, str | None]:
    original = error.orig
    diagnostics = getattr(original, "diag", None)
    return getattr(original, "sqlstate", None), getattr(diagnostics, "constraint_name", None)


async def integrity_error_handler(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, IntegrityError)
    sqlstate, constraint = _violation(error)
    if sqlstate == UNIQUE_VIOLATION:
        code, message = duplicate_code(constraint)
        return error_answer(request, status.HTTP_409_CONFLICT, code, message, constraint=constraint)
    if sqlstate == FOREIGN_KEY_VIOLATION:
        # A photo that a concurrent permanent deletion removed between an
        # append's read and its link is a normal conflict, not a server fault.
        if constraint and "observation_media" in constraint and "media_assets" in constraint:
            return error_answer(
                request,
                status.HTTP_409_CONFLICT,
                "media_not_found",
                "The photo is no longer there.",
            )
        if constraint and "upload_sessions" in constraint and "media_assets" in constraint:
            # The same photo was deleted for good while its upload began.  A
            # second try stores it anew, so the phone must not take this as final.
            return error_answer(
                request,
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "concurrent_change",
                "This photo was being deleted. Try again.",
                retry_after=1,
            )
        return error_answer(
            request,
            status.HTTP_409_CONFLICT,
            "reference_conflict",
            "Something this refers to was changed or removed. Reload and try again.",
            constraint=constraint,
        )
    logger.error(
        "Unhandled integrity violation on %s %s",
        request.method,
        request.url.path,
        exc_info=error,
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "Internal Server Error"},
    )


async def deadlock_handler(request: Request, error: Exception) -> JSONResponse:
    if getattr(getattr(error, "orig", None), "sqlstate", None) != DEADLOCK_DETECTED:
        raise error
    logger.warning("Deadlock on %s %s", request.method, request.url.path)
    return error_answer(
        request,
        status.HTTP_503_SERVICE_UNAVAILABLE,
        "concurrent_change",
        "Another change was being saved at the same moment, so this one was not. Try again.",
        retry_after=1,
    )


def install_integrity_handler(application: FastAPI) -> None:
    application.add_exception_handler(IntegrityError, integrity_error_handler)
    application.add_exception_handler(OperationalError, deadlock_handler)

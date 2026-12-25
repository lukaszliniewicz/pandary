"""One HTTP answer for a request that cannot get a database connection in time.

When every main-pool connection is checked out for longer than the pool's checkout
timeout, SQLAlchemy raises its pool ``TimeoutError``. That is overload, not a server
fault, so it is answered here as a 503 with a stable code and ``Retry-After`` and
never reaches the client as a 500. An exhausted lock pool and a lost upload lock get the
same treatment, each with its own code.
"""

import logging

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from pandary.db.locks import LockCapacityExhausted, LockLost
from pandary.texts import error_answer

logger = logging.getLogger(__name__)

DATABASE_BUSY_CODE = "database_busy"
RETRY_AFTER_SECONDS = 2


async def pool_timeout_handler(request: Request, error: Exception) -> JSONResponse:
    logger.warning(
        "Database connection pool exhausted on %s %s",
        request.method,
        request.url.path,
        exc_info=error,
    )
    return _unavailable(request, DATABASE_BUSY_CODE, "The server is busy. Try again in a moment.")


def _unavailable(request: Request, code: str, message: str) -> JSONResponse:
    return error_answer(
        request,
        status.HTTP_503_SERVICE_UNAVAILABLE,
        code,
        message,
        retry_after=RETRY_AFTER_SECONDS,
    )


async def lock_capacity_handler(request: Request, error: Exception) -> JSONResponse:
    logger.warning("Lock pool exhausted on %s %s", request.method, request.url.path)
    return _unavailable(request, LockCapacityExhausted.code, LockCapacityExhausted.message)


async def lock_lost_handler(request: Request, error: Exception) -> JSONResponse:
    logger.warning("Advisory lock lost on %s %s", request.method, request.url.path)
    return _unavailable(
        request,
        "upload_lock_lost",
        "The upload lost its lock while it was received. Send it again.",
    )


def install_capacity_handler(application: FastAPI) -> None:
    application.add_exception_handler(PoolTimeoutError, pool_timeout_handler)
    application.add_exception_handler(LockCapacityExhausted, lock_capacity_handler)
    application.add_exception_handler(LockLost, lock_lost_handler)

import json
import logging
import re
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, cast

from starlette.types import ASGIApp, Message, Receive, Scope, Send

OperationalLogLevel = Literal["info", "warning", "error"]

_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
_QUIET_ROUTES = {
    "/api/v1/health",
    "/api/v1/ready",
    "/api/v1/diagnostics/logs",
}


def quiet_http_client_logging() -> None:
    """Keep request addresses, which can carry a token in a path or query, out of INFO logs."""

    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)


@dataclass(frozen=True, slots=True)
class OperationalLogEntry:
    sequence: int
    workspace_id: uuid.UUID | None
    occurred_at: datetime
    level: OperationalLogLevel
    component: str
    summary: str
    detail: dict[str, Any]


class OperationalLogBuffer:
    """A bounded process-local ledger containing only explicitly safe fields."""

    def __init__(self, capacity: int = 500) -> None:
        if capacity < 1:
            raise ValueError("Operational log capacity must be positive")
        self._entries: deque[OperationalLogEntry] = deque(maxlen=capacity)
        self._lock = threading.Lock()
        self._next_sequence = 1

    def record(
        self,
        *,
        workspace_id: uuid.UUID | None = None,
        level: OperationalLogLevel,
        component: str,
        summary: str,
        detail: dict[str, Any],
    ) -> OperationalLogEntry:
        with self._lock:
            entry = OperationalLogEntry(
                sequence=self._next_sequence,
                workspace_id=workspace_id,
                occurred_at=datetime.now(UTC),
                level=level,
                component=component[:80],
                summary=summary[:500],
                detail=detail,
            )
            self._next_sequence += 1
            self._entries.append(entry)
            return entry

    def snapshot(
        self,
        *,
        workspace_id: uuid.UUID | None = None,
        before_sequence: int | None = None,
        level: OperationalLogLevel | None = None,
        component: str | None = None,
        search: str | None = None,
        limit: int = 100,
    ) -> tuple[list[OperationalLogEntry], int | None]:
        needle = search.casefold().strip() if search else ""
        with self._lock:
            entries = list(reversed(self._entries))
        matches: list[OperationalLogEntry] = []
        for entry in entries:
            if workspace_id is not None and entry.workspace_id != workspace_id:
                continue
            if before_sequence is not None and entry.sequence >= before_sequence:
                continue
            if level is not None and entry.level != level:
                continue
            if component is not None and entry.component != component:
                continue
            if needle:
                haystack = "\n".join(
                    (
                        entry.component,
                        entry.summary,
                        json.dumps(entry.detail, sort_keys=True, default=str),
                    )
                ).casefold()
                if needle not in haystack:
                    continue
            matches.append(entry)
            if len(matches) > limit:
                break
        has_more = len(matches) > limit
        page = matches[:limit]
        return page, page[-1].sequence if has_more and page else None


class OperationalLoggingMiddleware:
    """Records method, route template, status, timing, and a correlation ID—never payloads."""

    def __init__(self, app: ASGIApp, *, buffer: OperationalLogBuffer) -> None:
        self.app = app
        self.buffer = buffer

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        method = str(scope.get("method", "GET")).upper()
        raw_request_id = _header(scope, b"x-request-id")
        request_id = (
            raw_request_id
            if raw_request_id and _REQUEST_ID.fullmatch(raw_request_id)
            else uuid.uuid4().hex
        )
        status_code = 500
        started_at = time.perf_counter()
        exception_name: str | None = None

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                headers = list(message.get("headers", []))
                headers.append((b"x-request-id", request_id.encode("ascii")))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except BaseException as error:
            exception_name = type(error).__name__
            raise
        finally:
            route = scope.get("route")
            route_template = getattr(route, "path", "<unmatched route>")
            if route_template not in _QUIET_ROUTES:
                duration_ms = round((time.perf_counter() - started_at) * 1000, 2)
                level: OperationalLogLevel = (
                    "error"
                    if exception_name is not None or status_code >= 500
                    else "warning"
                    if status_code >= 400
                    else "info"
                )
                summary = (
                    f"{method} {route_template} raised {exception_name}"
                    if exception_name is not None
                    else f"{method} {route_template} returned {status_code}"
                )
                detail: dict[str, Any] = {
                    "request_id": request_id,
                    "method": method,
                    "route": route_template,
                    "status_code": status_code,
                    "duration_ms": duration_ms,
                }
                if exception_name is not None:
                    detail["exception_type"] = exception_name
                self.buffer.record(
                    workspace_id=_workspace_id(scope),
                    level=level,
                    component="api",
                    summary=summary,
                    detail=detail,
                )


def _header(scope: Scope, key: bytes) -> str | None:
    for name, value in scope.get("headers", []):
        if name.lower() == key:
            return cast(str, value.decode("ascii", errors="ignore"))
    return None


def _workspace_id(scope: Scope) -> uuid.UUID | None:
    state = scope.get("state")
    if not isinstance(state, dict):
        return None
    value = state.get("operational_workspace_id")
    return value if isinstance(value, uuid.UUID) else None

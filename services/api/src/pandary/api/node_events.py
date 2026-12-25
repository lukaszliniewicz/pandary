"""Keep the historical event helper import working from the API layer."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from pandary.db.models import Node
from pandary.dependencies import CsrfPrincipal, DatabaseSession
from pandary.domain.node_events import record_node_change as _record_node_change


def record_node_change(
    session: DatabaseSession,
    *,
    node: Node,
    principal: CsrfPrincipal,
    operation: str,
    operation_id: uuid.UUID,
    changed_fields: dict[str, object],
) -> None:
    _record_node_change(
        session,
        workspace_id=principal.workspace_id,
        actor_account_id=principal.account_id,
        device_id=principal.device_id,
        node=node,
        operation=operation,
        operation_id=operation_id,
        changed_fields=changed_fields,
        now=datetime.now(UTC),
    )

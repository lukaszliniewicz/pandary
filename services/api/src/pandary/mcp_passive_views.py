"""Shared frozen contracts and focused review receipts for MCP batches."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from typing import Any

from pandary.mcp_views import compact_review_inbox

_CONTRACT_FIELDS = (
    "schema",
    "instruction",
    "response_schema",
    "attribute_definitions",
    "allowed_output_fields",
)


def compact_batch_claim(response: dict[str, Any]) -> dict[str, Any]:
    contracts: dict[str, Any] = {}
    items: list[dict[str, Any]] = []
    for claim in response.get("items", []):
        item = claim["item"]
        packet = item["packet"]
        frozen = {key: packet[key] for key in _CONTRACT_FIELDS if key in packet}
        identity = hashlib.sha256(
            json.dumps(frozen, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        if identity not in contracts:
            contract = deepcopy(frozen)
            definitions = contract.pop("attribute_definitions", [])
            contract["definition_revisions"] = {
                entry["key"]: {"id": entry["id"], "revision": entry["revision"]}
                for entry in definitions
            }
            contracts[identity] = contract
        focused = {
            key: deepcopy(value)
            for key, value in packet.items()
            if key not in _CONTRACT_FIELDS and key != "media_manifest"
        }
        # Descriptors are the one representation of attachment order and lineage.
        manifests = packet.get("media_manifest", [])
        focused["media"] = [
            {**(deepcopy(manifests[index]) if index < len(manifests) else {}), **descriptor}
            for index, descriptor in enumerate(packet.get("media", []))
        ]
        if isinstance(focused.get("evidence_text"), str):
            focused["evidence_text"] = "\n".join(
                line
                for line in focused["evidence_text"].splitlines()
                if not line.startswith("Attachment manifest (provider media order;")
            )
        items.append(
            {
                **{
                    key: item[key]
                    for key in ("id", "run_id", "stage_run_id", "state", "lease_until")
                    if key in item
                },
                "claim_token": claim["claim_token"],
                "contract_id": identity,
                **focused,
            }
        )
    return {"operation_id": response["operation_id"], "contracts": contracts, "items": items}


def grouped_batch_review(response: dict[str, Any]) -> dict[str, Any]:
    compact = compact_review_inbox(response)
    nodes: dict[str, Any] = deepcopy(compact.pop("evidence_by_node", {}))
    for proposal in compact.get("proposals", []):
        context = nodes.setdefault(str(proposal["node_id"]), {})
        for field in ("node_title", "node_kind"):
            if field in proposal:
                context.setdefault(field, proposal.pop(field))
        note = proposal.pop("evidence_note", None)
        if note:
            notes = context.setdefault("evidence_notes", [])
            if note not in notes:
                notes.append(note)
    compact["nodes"] = nodes
    return compact

"""Pure tests for compact MCP response projections."""

from __future__ import annotations

import json
from copy import deepcopy

import pytest

from pandary.mcp_views import (
    compact_capture_append_receipt,
    compact_catalogue_command_receipt,
    compact_catalogue_response,
    compact_catalogue_result,
    compact_categories,
    compact_code_settings,
    compact_collections,
    compact_document_view,
    compact_kinds,
    compact_node_detail,
    compact_places_tree,
    compact_processing_list,
    compact_profiles,
    compact_review_decision_receipt,
    compact_review_inbox,
)


def encoded_size(value: object) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


def _document_revision(*, page_count: int = 1, include_body: bool = True) -> dict[str, object]:
    page: dict[str, object] = {"page_id": "media-1:p1", "status": "readable"}
    if include_body:
        page.update(
            {
                "html": "<p>private body</p>",
                "markdown": "private body",
                "plain_text": "private body",
                "uncertainties": ["private uncertainty"],
            }
        )
    return {
        "id": "revision-1",
        "review_state": "proposed",
        "completeness": "complete",
        "is_current": True,
        "source_kind": "model",
        "supersedes_id": None,
        "page_count": page_count,
        "pages": [page] if include_body else [],
        "metadata": {"issuer": {"value": "Example issuer", "source_page_ids": ["media-1:p1"]}},
        "plain_text": "private body",
        "source_manifest": [{"page_id": "media-1:p1", "observation_id": "private"}],
    }


def test_document_projection_keeps_provenance_and_page_count_without_bodies() -> None:
    document = {
        "current": _document_revision(),
        "revisions": [_document_revision(include_body=False)],
        "pending_revisions": [_document_revision(include_body=False)],
    }

    compact = compact_document_view(document)

    assert compact["current"]["pages"] == [{"page_id": "media-1:p1", "status": "readable"}]
    assert compact["revisions"][0]["pages"] == []
    assert compact["revisions"][0]["page_count"] == 1
    assert compact["pending_revisions"][0]["metadata"]["issuer"] == {
        "value": "Example issuer",
        "source_page_ids": ["media-1:p1"],
    }
    for revision in [compact["current"], *compact["revisions"], *compact["pending_revisions"]]:
        assert "plain_text" not in revision
        assert "source_manifest" not in revision
        assert all("html" not in page and "markdown" not in page for page in revision["pages"])


def test_document_projection_rejects_unknown_metadata_shape() -> None:
    revision = _document_revision(include_body=False)
    revision["metadata"] = {"unexpected": {"value": "x", "source_page_ids": []}}
    with pytest.raises(ValueError, match="metadata schema"):
        compact_document_view({"current": revision, "revisions": [], "pending_revisions": []})


def test_compact_node_detail_includes_metadata_only_document_view() -> None:
    document = {
        "current": _document_revision(),
        "revisions": [_document_revision(include_body=False)],
        "pending_revisions": [],
    }

    compact = compact_node_detail({"id": "node-1", "document": document})

    assert compact["document"]["current"]["id"] == "revision-1"
    assert compact["document"]["current"]["page_count"] == 1
    assert compact["document"]["current"]["metadata"]["issuer"]["value"] == "Example issuer"
    assert "plain_text" not in compact["document"]["current"]


def test_catalogue_projection_preserves_query_and_result_values() -> None:
    response = {
        "query": "item",
        "requested_mode": "text",
        "applied_mode": "text",
        "semantic_state": "degraded",
        "semantic_model_revision_id": None,
        "semantic_detail": "Unavailable",
        "limit": 0,
        "offset": 0,
        "has_more": False,
        "debug": "x" * 1000,
        "results": [
            {
                "id": "node-1",
                "parent_id": None,
                "kind": {
                    "id": "kind-1",
                    "key": "item",
                    "display_name": "Item",
                    "suggests_children": False,
                    "icon": "box",
                    "is_system": True,
                },
                "title": "Exact title",
                "description": "Exact description",
                "record_state": "active",
                "version": 0,
                "breadcrumb": [{"id": "root", "name": "Root", "kind_key": "place", "private": "x"}],
                "representative_media_id": None,
                "matched_media_id": "media-1",
                "taxonomy_paths": [],
                "attributes": {"count": 0, "enabled": False},
                "attribute_units": {"count": "pcs"},
                "tags": [],
                "bibliographic": {},
                "score": 0.0,
                "match_reasons": [],
                "created_at": "created",
                "updated_at": "updated",
            }
        ],
    }
    original = deepcopy(response)

    compact = compact_catalogue_response(response)

    assert response == original
    assert compact["query"] == "item"
    assert compact["limit"] == 0
    assert compact["offset"] == 0
    assert compact["has_more"] is False
    result = compact["results"][0]
    assert result["kind"] == {
        "key": "item",
        "display_name": "Item",
        "suggests_children": False,
    }
    assert result["score"] == 0.0
    assert result["version"] == 0
    assert result["attributes"] == {"count": 0, "enabled": False}
    assert result["attribute_units"] == {"count": "pcs"}
    assert result["breadcrumb"] == [{"id": "root", "name": "Root", "kind_key": "place"}]
    assert "created_at" not in result and "updated_at" not in result
    assert "debug" not in compact and "bibliographic" not in result
    assert encoded_size(compact) < encoded_size(response)


def test_node_projection_keeps_verbatim_values_and_omits_history_and_urls() -> None:
    transcription = "OCR/transcription text must remain verbatim. " * 400
    raw_text = "User source text remains exact. " * 300
    node = {
        "id": "node-1",
        "parent_id": None,
        "kind": {
            "id": "kind-1",
            "key": "item",
            "display_name": "Item",
            "suggests_children": False,
            "icon": "box",
        },
        "provisional_name": "Name",
        "description": "Description",
        "record_state": "active",
        "version": 2,
        "collection_membership_version": 0,
        "properties": {"enabled": False, "zero": 0},
        "representative_media_id": "media-1",
        "representative_media_source": "manual",
        "breadcrumb": [{"id": "root", "name": "Root", "kind_key": "place", "hidden": True}],
        "direct_child_count": 0,
        "processing_summary": {"has_unrepresented_active_run": False},
        "crop_derivative_status": {"state": "ready", "failure_code": None},
        "collections": [],
        "book": None,
        "archived_at": None,
        "attributes": [
            {
                "id": "attribute-1",
                "key": "verified",
                "display_name": "Verified",
                "value": False,
                "source_kind": "human",
                "confidence": 0.0,
                "review_state": "rejected",
                "created_at": "old",
            }
        ],
        "taxons": [
            {
                "id": "taxon-value-1",
                "taxon_id": "taxon-1",
                "display_name": "Proposed taxon",
                "full_path": ["root", "leaf"],
                "stable_key": "leaf",
                "archived_at": None,
                "governance_state": "proposed",
                "origin": "suggested",
                "source_kind": "model",
                "confidence": 0.0,
                "review_state": "rejected",
            }
        ],
        "tags": [
            {"id": "tag-1", "name": "tag", "source_kind": "manual", "review_state": "accepted"}
        ],
        "field_values": [
            {
                "id": "field-1",
                "field_key": "transcription",
                "value": transcription,
                "source_kind": "transcription",
                "confidence": 0.0,
                "review_state": "proposed",
                "evidence_observation_id": "observation-1",
                "stage_run_id": "private-stage",
                "supersedes_id": "private-previous",
            }
        ],
        "observations": [
            {
                "id": "observation-1",
                "kind": "capture",
                "raw_user_text": raw_text,
                "barcode_value": None,
                "captured_at": None,
                "received_at": "omit",
                "media": [
                    {
                        "id": "media-1",
                        "mime_type": "image/jpeg",
                        "byte_size": 10,
                        "width": 1,
                        "height": 2,
                        "role": "evidence",
                        "position": 0,
                        "url": "https://example.invalid/private",
                    }
                ],
            }
        ],
        "transcript_history": [{"value": "old transcript" * 500}],
        "lineage_events": [{"detail": {"large": "x" * 5000}}],
        "labels": [{"token": "secret"}],
        "created_at": "created",
        "updated_at": "updated",
    }
    original = deepcopy(node)

    compact = compact_node_detail(node)

    assert node == original
    assert compact["kind"] == {
        "key": "item",
        "display_name": "Item",
        "suggests_children": False,
    }
    assert compact["direct_child_count"] == 0
    assert compact["properties"] == {"enabled": False, "zero": 0}
    assert compact["attributes"][0]["value"] is False
    assert compact["attributes"][0]["confidence"] == 0.0
    assert compact["attributes"][0]["review_state"] == "rejected"
    assert compact["taxons"][0]["governance_state"] == "proposed"
    assert compact["taxons"][0]["review_state"] == "rejected"
    assert compact["tags"][0]["review_state"] == "accepted"
    assert compact["field_values"][0]["value"] == transcription
    assert compact["field_values"][0]["source_kind"] == "transcription"
    assert "stage_run_id" not in compact["field_values"][0]
    assert "supersedes_id" not in compact["field_values"][0]
    assert compact["observations"][0]["raw_user_text"] == raw_text
    assert compact["observations"][0]["media"][0]["position"] == 0
    assert "url" not in compact["observations"][0]["media"][0]
    assert (
        not {"transcript_history", "lineage_events", "labels", "created_at", "updated_at"}
        & compact.keys()
    )
    assert encoded_size(compact) < encoded_size(node)
    compact["properties"]["zero"] = 9
    assert node["properties"]["zero"] == 0
    empty_shape = compact_node_detail(
        {"attributes": [], "taxons": [], "tags": [], "field_values": [], "observations": []}
    )
    for field in ("attributes", "taxons", "tags", "field_values", "observations"):
        assert empty_shape[field] == []


@pytest.mark.parametrize("empty_value", [[], {}])
def test_node_projection_preserves_empty_attribute_and_field_values(empty_value: object) -> None:
    node = {
        "attributes": [
            {
                "id": "attribute-1",
                "key": "structured",
                "display_name": "Structured",
                "value": empty_value,
                "source_kind": "manual",
                "review_state": "accepted",
            }
        ],
        "field_values": [
            {
                "id": "field-1",
                "field_key": "value",
                "value": empty_value,
                "source_kind": "manual",
                "review_state": "accepted",
            }
        ],
    }

    compact = compact_node_detail(node)

    for collection in ("attributes", "field_values"):
        assert "value" in compact[collection][0]
        assert compact[collection][0]["value"] == empty_value


def test_review_projection_preserves_null_values_and_deduplicates_evidence() -> None:
    media = [{"id": "media-1", "mime_type": "image/jpeg", "url": "omit"}]
    inbox = {
        "affected_record_count": 1,
        "private_diagnostic": "x" * 3000,
        "proposals": [
            {
                "id": "proposal-1",
                "node_id": "node-1",
                "node_title": "Item",
                "node_kind": "item",
                "representative_media_id": "representative-1",
                "subject_type": "field",
                "field_key": "title",
                "value": False,
                "value_type": "boolean",
                "value_schema": {},
                "previous_value": None,
                "source_kind": "human",
                "confidence": 0.0,
                "evidence_note": "source note",
                "evidence_media": media,
                "created_at": "created",
            },
            {
                "id": "proposal-2",
                "node_id": "node-1",
                "node_title": "Item",
                "node_kind": "item",
                "representative_media_id": "representative-1",
                "subject_type": "attribute",
                "field_key": "count",
                "value": 0,
                "value_type": "number",
                "value_schema": {"type": "number"},
                "previous_value": 0,
                "source_kind": "ocr",
                "confidence": 0.0,
                "evidence_note": "another source note",
                "evidence_media": media,
                "created_at": "created",
            },
        ],
    }
    original = deepcopy(inbox)

    compact = compact_review_inbox(inbox)

    assert inbox == original
    assert compact["affected_record_count"] == 1
    first, second = compact["proposals"]
    assert first["value"] is False
    assert first["previous_value"] is None
    assert first["value_schema"] == {}
    assert first["confidence"] == 0.0
    assert second["value"] == 0
    assert second["previous_value"] == 0
    assert second["source_kind"] == "ocr"
    assert "created_at" not in first and "evidence_media" not in first
    assert compact["evidence_by_node"] == {
        "node-1": {
            "representative_media_id": "representative-1",
            "evidence_media": [{"id": "media-1", "mime_type": "image/jpeg"}],
        }
    }
    assert "private_diagnostic" not in compact
    assert encoded_size(compact) < encoded_size(inbox)


@pytest.mark.parametrize("empty_value", [[], {}])
def test_review_projection_preserves_empty_proposal_and_previous_values(
    empty_value: object,
) -> None:
    inbox = {
        "proposals": [
            {
                "id": "proposal-1",
                "node_id": "node-1",
                "value": empty_value,
                "value_schema": {},
                "previous_value": empty_value,
            }
        ]
    }

    compact = compact_review_inbox(inbox)
    proposal = compact["proposals"][0]

    assert "value" in proposal
    assert proposal["value"] == empty_value
    assert "previous_value" in proposal
    assert proposal["previous_value"] == empty_value


def test_processing_projection_retains_failed_validation_without_artifact_payloads() -> None:
    validation = {"passed": False, "errors": ["invalid output"]}
    run = {
        "id": "run-1",
        "profile_revision_id": "revision-1",
        "observation_id": "observation-1",
        "ingestion_entry_id": None,
        "state": "failed_permanent",
        "priority": 0,
        "input_manifest": {"evidence": "x" * 5000},
        "started_at": "started",
        "completed_at": "completed",
        "failure_code": "validation_failed",
        "failure_detail": "stage failure detail remains verbatim",
        "retry_idempotency_supported": False,
        "stages": [
            {
                "id": "stage-1",
                "stage_revision_id": "stage-revision-1",
                "stage_key": "classify",
                "endpoint_id": None,
                "attempt": 0,
                "retry_generation": 0,
                "state": "failed_permanent",
                "started_at": "started",
                "completed_at": "completed",
                "validation_report": validation,
                "failure_code": "invalid_output",
                "failure_detail": "stage validation failed",
                "latency_ms": 0,
                "usage": {"input": 1},
                "estimated_cost": "0.0",
                "artifacts": [
                    {
                        "id": "artifact-1",
                        "artifact_type": "classification",
                        "revision": 1,
                        "content": {"raw": "x" * 5000},
                        "content_checksum": "private-checksum",
                        "schema_revision": "private-schema",
                        "is_valid": False,
                        "validation_report": validation,
                        "created_at": "created",
                    }
                ],
            }
        ],
    }
    original = deepcopy(run)

    compact = compact_processing_list({"runs": [run]})
    projected_run = compact["runs"][0]
    stage = projected_run["stages"][0]
    artifact = stage["artifacts"][0]

    assert run == original
    assert compact["runs"][0]["retry_idempotency_supported"] is False
    assert projected_run["failure_detail"] == "stage failure detail remains verbatim"
    assert stage["validation_report"] == validation
    assert stage["failure_detail"] == "stage validation failed"
    assert artifact["is_valid"] is False
    assert artifact["validation_report"] == validation
    assert not {"content", "content_checksum", "schema_revision", "created_at"} & artifact.keys()
    assert "input_manifest" not in projected_run
    assert encoded_size(compact) < encoded_size({"runs": [run]})
    assert compact_processing_list({"runs": [{"id": "empty-run"}]})["runs"][0]["stages"] == []


def test_profile_projection_keeps_all_revisions_and_actual_stage_fields() -> None:
    profiles = [
        {
            "id": "profile-1",
            "key": "catalogue",
            "display_name": "Catalogue",
            "description": "A profile",
            "is_capture_default": False,
            "revisions": [
                {
                    "id": "revision-2",
                    "revision": 2,
                    "execution_mode": "passive",
                    "execution_policy": "unified",
                    "decomposition_policy": "off",
                    "lifecycle_state": "draft",
                    "resource_policy": {"large": "x" * 5000},
                    "created_at": "created",
                    "stages": [
                        {
                            "id": "stage-1",
                            "key": "classify",
                            "position": 0,
                            "role_revision_id": None,
                            "task_contracts": [
                                {
                                    "id": "task-1",
                                    "key": "catalogue.classify",
                                    "display_name": "Classify",
                                    "input_schema": {"large": "x" * 5000},
                                    "output_schema": {"large": "y" * 5000},
                                    "resource_policy": {"large": "z" * 5000},
                                }
                            ],
                            "prompt_revision": "private-prompt",
                            "schema_revision": "private-schema",
                            "stage_policy": {"private": True},
                        }
                    ],
                },
                {
                    "id": "revision-1",
                    "revision": 1,
                    "execution_mode": "provider",
                    "execution_policy": "adaptive",
                    "decomposition_policy": "suggest",
                    "lifecycle_state": "retired",
                    "resource_policy": {},
                    "stages": [],
                },
            ],
            "updated_at": "updated",
        }
    ]
    original = deepcopy(profiles)

    compact = compact_profiles(profiles)

    assert profiles == original
    profile = compact[0]
    assert profile["is_capture_default"] is False
    assert [revision["id"] for revision in profile["revisions"]] == ["revision-2", "revision-1"]
    assert profile["revisions"][0]["execution_mode"] == "passive"
    assert profile["revisions"][1]["lifecycle_state"] == "retired"
    stage = profile["revisions"][0]["stages"][0]
    assert stage == {
        "id": "stage-1",
        "key": "classify",
        "position": 0,
        "task_contracts": [
            {"id": "task-1", "key": "catalogue.classify", "display_name": "Classify"}
        ],
    }
    assert encoded_size(compact) < encoded_size(profiles)


def test_review_decision_receipt_requires_real_node_detail_fields() -> None:
    receipt = compact_review_decision_receipt(
        {"id": "node-1", "version": 0, "record_state": "active", "private": "omit"},
        operation_id="operation-1",
        proposal_id="proposal-1",
        subject_type="field",
        decision="edit",
    )
    assert receipt == {
        "operation_id": "operation-1",
        "proposal_id": "proposal-1",
        "subject_type": "field",
        "decision": "edit",
        "node_id": "node-1",
        "version": 0,
        "record_state": "active",
    }


def test_command_receipt_keeps_outcomes_and_final_node_state_only() -> None:
    receipt = {
        "operation_id": "operation-1",
        "dry_run": False,
        "applied": True,
        "results": [
            {
                "index": 0,
                "op": "create",
                "node_id": "node-1",
                "ref": "pets",
                "changed": True,
                "summary": "Created 'Pet box'",
                "code": "box_1",
                "previous_code": None,
            },
            {
                "index": 1,
                "op": "move",
                "node_id": "node-2",
                "ref": None,
                "changed": False,
                "summary": "No change: already in 'Pet box'",
                "code": None,
                "previous_code": None,
            },
        ],
        "nodes": [
            {
                "id": "node-1",
                "title": "Pet box",
                "kind_key": "box",
                "parent_id": "node-2",
                "version": 2,
                "code": "box_1",
                "is_container": True,
                "record_state": "active",
                "archived": False,
                "deleted": False,
            },
            {
                "id": "node-2",
                "title": None,
                "kind_key": "item",
                "parent_id": None,
                "version": 5,
                "code": None,
                "is_container": False,
                "record_state": "active",
                "archived": True,
                "deleted": False,
            },
        ],
        "diagnostics": {"private": "x" * 1000},
    }
    original = deepcopy(receipt)

    compact = compact_catalogue_command_receipt(receipt)

    assert receipt == original
    assert compact == {
        "operation_id": "operation-1",
        "dry_run": False,
        "applied": True,
        "results": [
            {
                "index": 0,
                "op": "create",
                "node_id": "node-1",
                "ref": "pets",
                "changed": True,
                "summary": "Created 'Pet box'",
                "code": "box_1",
            },
            {
                "index": 1,
                "op": "move",
                "node_id": "node-2",
                "changed": False,
                "summary": "No change: already in 'Pet box'",
            },
        ],
        "nodes": [
            {
                "id": "node-1",
                "title": "Pet box",
                "code": "box_1",
                "parent_id": "node-2",
                "version": 2,
                "is_container": True,
                "kind_key": "box",
            },
            {
                "id": "node-2",
                "version": 5,
                "is_container": False,
                "kind_key": "item",
                "archived": True,
            },
        ],
    }
    assert "diagnostics" not in compact


def test_command_receipt_keeps_confirmation_flags_and_previous_version() -> None:
    receipt = {
        "operation_id": "operation-1",
        "dry_run": True,
        "applied": False,
        "results": [
            {
                "index": 0,
                "op": "set_property",
                "node_id": "node-1",
                "ref": None,
                "changed": False,
                "summary": "No change: quantity already has a confirmed value",
                "code": None,
                "previous_code": None,
                "kept_confirmed": True,
                "replaced_confirmed": False,
                "replaced_suggestion": False,
            }
        ],
        "nodes": [
            {
                "id": "node-1",
                "title": "Thing",
                "kind_key": "item",
                "parent_id": None,
                "version": 1,
                "previous_version": 1,
                "code": None,
                "is_container": False,
                "record_state": "ready",
                "archived": False,
                "deleted": False,
            }
        ],
    }

    compact = compact_catalogue_command_receipt(receipt)

    assert compact == {
        "operation_id": "operation-1",
        "dry_run": True,
        "applied": False,
        "results": [
            {
                "index": 0,
                "op": "set_property",
                "node_id": "node-1",
                "changed": False,
                "summary": "No change: quantity already has a confirmed value",
                "kept_confirmed": True,
                "replaced_confirmed": False,
                "replaced_suggestion": False,
            }
        ],
        "nodes": [
            {
                "id": "node-1",
                "title": "Thing",
                "previous_version": 1,
                "version": 1,
                "is_container": False,
                "kind_key": "item",
            }
        ],
    }


def test_catalogue_result_adds_codes_and_container_only_when_true() -> None:
    base = {
        "id": "node-1",
        "parent_id": "node-2",
        "kind": {"key": "box", "display_name": "Box", "suggests_children": True},
        "title": "Electronics",
        "record_state": "active",
        "version": 1,
        "breadcrumb": [
            {"id": "node-2", "name": "Room", "kind_key": "room", "code": "12", "private": "x"}
        ],
        "code": "box_1",
        "is_container": True,
        "matched_former_code": "old_box",
    }

    compact = compact_catalogue_result(base)

    assert compact["code"] == "box_1"
    assert compact["is_container"] is True
    assert compact["matched_former_code"] == "old_box"
    assert compact["breadcrumb"] == [
        {"id": "node-2", "name": "Room", "kind_key": "room", "code": "12"}
    ]
    plain = compact_catalogue_result(
        {**base, "code": None, "is_container": False, "matched_former_code": None}
    )
    assert "code" not in plain
    assert "is_container" not in plain
    assert "matched_former_code" not in plain


def test_node_projection_adds_code_container_and_the_active_label() -> None:
    node = {
        "id": "node-1",
        "kind": {"key": "box", "display_name": "Box", "suggests_children": True},
        "provisional_name": "Electronics",
        "record_state": "active",
        "version": 4,
        "code": "box_1",
        "former_codes": ["box_0"],
        "holds_items": True,
        "is_container": True,
        "breadcrumb": [
            {"id": "node-2", "name": "Room", "kind_key": "room", "code": "12", "private": "x"}
        ],
        "labels": [
            {
                "id": "label-old",
                "token": "secret",
                "human_code": "8P7K2-MQ4S1-H",
                "marking_method": "printed",
                "version": 1,
                "status": "retired",
            },
            {
                "id": "label-1",
                "token": "secret",
                "human_code": "8P7K2-MQ4S1-H",
                "template_revision": "v1",
                "marking_method": "handwritten",
                "version": 3,
                "status": "active",
            },
        ],
    }

    compact = compact_node_detail(node)

    assert compact["code"] == "box_1"
    assert compact["former_codes"] == ["box_0"]
    assert compact["holds_items"] is True
    assert compact["is_container"] is True
    assert compact["label"] == {
        "human_code": "8P7K2-MQ4S1-H",
        "marking_method": "handwritten",
        "version": 3,
    }
    assert compact["breadcrumb"] == [
        {"id": "node-2", "name": "Room", "kind_key": "room", "code": "12"}
    ]
    assert "labels" not in compact
    assert "token" not in compact["label"]
    empty = compact_node_detail({"id": "node-1", "labels": [], "former_codes": []})
    assert "label" not in empty
    assert "former_codes" not in empty


def _tree() -> dict[str, object]:
    return {
        "roots": ["box", "room"],
        "nodes": [
            {
                "id": "box",
                "parent_id": None,
                "name": "Electronics 1",
                "kind": {"key": "box", "suggests_children": True, "is_structural": False},
                "code": "12",
                "direct_child_count": 2,
                "is_container": True,
            },
            {
                "id": "cables",
                "parent_id": "box",
                "name": "Cables",
                "kind": {"key": "item", "suggests_children": False, "is_structural": False},
                "code": None,
                "direct_child_count": 0,
                "is_container": False,
            },
            {
                "id": "room",
                "parent_id": None,
                "name": "Kitchen",
                "kind": {"key": "room", "suggests_children": True, "is_structural": True},
                "code": None,
                "direct_child_count": 0,
                "is_container": True,
            },
        ],
    }


def test_places_tree_view_orders_by_roots_and_limits_depth() -> None:
    whole = compact_places_tree(_tree())
    assert whole["outline"] == "Electronics 1 [box] #12 (2)\n  Cables [item]\nKitchen [room]"
    assert [node["id"] for node in whole["nodes"]] == ["box", "cables", "room"]
    assert whole["nodes"][1]["code"] is None
    assert whole["nodes"][1]["children"] == 0

    shallow = compact_places_tree(_tree(), root_id="box", depth=0)
    assert shallow["outline"] == "Electronics 1 [box] #12 (2)"
    assert [node["id"] for node in shallow["nodes"]] == ["box"]

    with pytest.raises(ValueError, match="requested root"):
        compact_places_tree(_tree(), root_id="absent")
    with pytest.raises(ValueError, match="invalid schema"):
        compact_places_tree({"nodes": []})


def test_vocabulary_projections_drop_archived_and_legacy_detail() -> None:
    assert compact_kinds(
        [
            {
                "key": "room",
                "display_name": "Room",
                "suggests_children": True,
                "is_structural": True,
                "icon": "door",
            },
            {
                "key": "item",
                "display_name": "Item",
                "suggests_children": False,
                "is_structural": False,
            },
        ]
    ) == [
        {"key": "room", "name": "Room", "container": True, "structural": True},
        {"key": "item", "name": "Item", "container": False, "structural": False},
    ]
    assert compact_categories(
        [
            {
                "id": "category-1",
                "stable_key": "tools",
                "display_name": "Tools",
                "full_path": ["Home", "Tools"],
                "archived_at": None,
                "governance_state": "governed",
            },
            {
                "id": "category-2",
                "stable_key": "old",
                "display_name": "Old",
                "full_path": ["Old"],
                "archived_at": "2026-01-01T00:00:00Z",
            },
        ]
    ) == [{"id": "category-1", "key": "tools", "path": "Home \u203a Tools"}]
    assert compact_collections(
        [
            {"id": "collection-1", "display_name": "Favourites", "archived_at": None},
            {"id": "collection-2", "display_name": "Old", "archived_at": "2026-01-01"},
        ]
    ) == [{"id": "collection-1", "name": "Favourites"}]
    assert compact_code_settings(
        {"default_style": "number", "auto_assign_containers": False, "version": 2}
    ) == {"default_style": "number", "auto_assign_containers": False}


def test_capture_append_receipt_keeps_the_stored_observation_only() -> None:
    node = {
        "id": "node-1",
        "version": 6,
        "record_state": "ready",
        "code": "12",
        "attributes": [{"id": "attribute-1", "key": "noise"}],
        "observations": [
            {
                "id": "observation-1",
                "kind": "photo",
                "raw_user_text": "Shelf in the hall",
                "barcode_value": None,
                "captured_at": "2026-12-01T10:00:00Z",
                "received_at": "omit",
                "media": [
                    {
                        "id": "media-1",
                        "mime_type": "image/jpeg",
                        "byte_size": 4,
                        "width": 1,
                        "height": 1,
                        "role": "original",
                        "position": 0,
                        "url": "https://example.invalid/private",
                    }
                ],
            }
        ],
    }

    compact = compact_capture_append_receipt(node, observation_id="observation-1")

    assert compact == {
        "id": "node-1",
        "version": 6,
        "record_state": "ready",
        "code": "12",
        "observation": {
            "id": "observation-1",
            "kind": "photo",
            "raw_user_text": "Shelf in the hall",
            "captured_at": "2026-12-01T10:00:00Z",
            "media": [
                {
                    "id": "media-1",
                    "mime_type": "image/jpeg",
                    "byte_size": 4,
                    "width": 1,
                    "height": 1,
                    "role": "original",
                    "position": 0,
                }
            ],
        },
    }
    assert "attributes" not in compact
    assert "url" not in compact["observation"]["media"][0]
    missing = compact_capture_append_receipt(node, observation_id="observation-2")
    assert "observation" not in missing

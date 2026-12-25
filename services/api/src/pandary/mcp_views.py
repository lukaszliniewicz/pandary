"""Compact, read-only projections for the Pandary MCP surface."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from typing import Any

type Record = Mapping[str, Any]
type ProjectedRecord = dict[str, Any]


def _select_fields(
    record: Record,
    fields: tuple[str, ...],
    *,
    preserve_null: frozenset[str] = frozenset(),
    preserve_empty: frozenset[str] = frozenset(),
) -> ProjectedRecord:
    """Copy selected values while dropping absent, null, and empty structure."""
    selected: ProjectedRecord = {}
    for field in fields:
        if field not in record:
            continue
        value = record[field]
        if value is None and field not in preserve_null:
            continue
        if (
            isinstance(value, (dict, list, tuple, set))
            and not value
            and field not in preserve_empty
        ):
            continue
        selected[field] = deepcopy(value)
    return selected


def _kind_view(kind: Any) -> Any:
    if not isinstance(kind, Mapping):
        return deepcopy(kind)
    return _select_fields(kind, ("key", "display_name", "suggests_children"))


def _breadcrumb_view(breadcrumb: Any) -> Any:
    if not isinstance(breadcrumb, list):
        return deepcopy(breadcrumb)
    return [
        _select_fields(part, ("id", "name", "kind_key", "code"))
        if isinstance(part, Mapping)
        else deepcopy(part)
        for part in breadcrumb
    ]


def compact_catalogue_response(response: Record) -> ProjectedRecord:
    """Return search results without vocabulary details or record timestamps."""
    compact = _select_fields(
        response,
        (
            "query",
            "requested_mode",
            "applied_mode",
            "semantic_state",
            "semantic_model_revision_id",
            "semantic_detail",
            "limit",
            "offset",
            "has_more",
        ),
    )
    results = response.get("results")
    compact["results"] = (
        [compact_catalogue_result(result) for result in results]
        if isinstance(results, list)
        else []
    )
    return compact


def compact_catalogue_result(result: Record) -> ProjectedRecord:
    """Select the catalogue result fields useful for search and triage."""
    compact = _select_fields(
        result,
        (
            "id",
            "parent_id",
            "title",
            "description",
            "record_state",
            "version",
            "representative_media_id",
            "matched_media_id",
            "taxonomy_paths",
            "attributes",
            "attribute_units",
            "tags",
            "bibliographic",
            "score",
            "match_reasons",
            "code",
            "is_container",
            "is_part",
            "left_as",
            "quantity",
            "matched_former_code",
        ),
        preserve_empty=frozenset({"taxonomy_paths", "attributes", "tags", "match_reasons"}),
    )
    for flag in ("is_container", "is_part"):
        if compact.get(flag) is not True:
            compact.pop(flag, None)
    kind = result.get("kind")
    if "kind" in result:
        compact["kind"] = _kind_view(kind)
    breadcrumb = result.get("breadcrumb")
    if isinstance(breadcrumb, list):
        compact["breadcrumb"] = _breadcrumb_view(breadcrumb)
    return compact


def _attribute_view(attribute: Record) -> ProjectedRecord:
    return _select_fields(
        attribute,
        ("id", "key", "display_name", "value", "unit", "source_kind", "confidence", "review_state"),
        preserve_null=frozenset({"value"}),
        preserve_empty=frozenset({"value"}),
    )


def _taxon_view(taxon: Record) -> ProjectedRecord:
    return _select_fields(
        taxon,
        (
            "id",
            "taxon_id",
            "display_name",
            "full_path",
            "stable_key",
            "archived_at",
            "governance_state",
            "origin",
            "source_kind",
            "confidence",
            "review_state",
        ),
        preserve_empty=frozenset({"full_path"}),
    )


def _tag_view(tag: Record) -> ProjectedRecord:
    return _select_fields(tag, ("id", "name", "source_kind", "review_state"))


def _field_value_view(field_value: Record) -> ProjectedRecord:
    return _select_fields(
        field_value,
        (
            "id",
            "field_key",
            "value",
            "source_kind",
            "confidence",
            "review_state",
            "evidence_observation_id",
        ),
        preserve_null=frozenset({"value"}),
        preserve_empty=frozenset({"value"}),
    )


def _observation_media_view(media: Record) -> ProjectedRecord:
    return _select_fields(
        media,
        ("id", "mime_type", "byte_size", "width", "height", "role", "position"),
    )


def _observation_view(observation: Record) -> ProjectedRecord:
    compact = _select_fields(
        observation,
        ("id", "kind", "raw_user_text", "barcode_value", "captured_at"),
    )
    media = observation.get("media")
    if isinstance(media, list):
        compact["media"] = [
            _observation_media_view(item) if isinstance(item, Mapping) else deepcopy(item)
            for item in media
        ]
    return compact


_DOCUMENT_METADATA_KEYS = frozenset(
    {
        "document_date",
        "issuer",
        "reference",
        "invoice_number",
        "due_date",
        "total",
        "currency",
        "document_type",
    }
)


def compact_document_revision(revision: Record) -> ProjectedRecord:
    """Keep document provenance and status while excluding every body field."""
    required = {
        "id",
        "review_state",
        "completeness",
        "is_current",
        "pages",
        "source_kind",
        "supersedes_id",
        "metadata",
    }
    if not required <= revision.keys():
        raise ValueError("Document revision has an invalid schema")
    if (
        not isinstance(revision["id"], str)
        or not isinstance(revision["review_state"], str)
        or not isinstance(revision["completeness"], str)
        or not isinstance(revision["source_kind"], str)
        or not isinstance(revision["is_current"], bool)
        or (
            revision["supersedes_id"] is not None and not isinstance(revision["supersedes_id"], str)
        )
        or not isinstance(revision["pages"], list)
        or not isinstance(revision["metadata"], Mapping)
    ):
        raise ValueError("Document revision has an invalid schema")
    page_count = revision.get("page_count", len(revision["pages"]))
    if (
        isinstance(page_count, bool)
        or not isinstance(page_count, int)
        or page_count < 0
        or (revision["pages"] and len(revision["pages"]) != page_count)
    ):
        raise ValueError("Document revision has an invalid page count")
    pages: list[ProjectedRecord] = []
    for page in revision["pages"]:
        if (
            not isinstance(page, Mapping)
            or not isinstance(page.get("page_id"), str)
            or not page.get("page_id")
            or page.get("status") not in {"readable", "blank", "unreadable"}
        ):
            raise ValueError("Document revision has an invalid page schema")
        pages.append({"page_id": page["page_id"], "status": page["status"]})
    metadata: ProjectedRecord = {}
    for key, field in revision["metadata"].items():
        if (
            not isinstance(key, str)
            or key not in _DOCUMENT_METADATA_KEYS
            or not isinstance(field, Mapping)
            or set(field) != {"value", "source_page_ids"}
            or not isinstance(field.get("value"), str)
            or not isinstance(field.get("source_page_ids"), list)
            or not field["source_page_ids"]
            or any(not isinstance(page_id, str) for page_id in field["source_page_ids"])
            or len(set(field["source_page_ids"])) != len(field["source_page_ids"])
        ):
            raise ValueError("Document revision has an invalid metadata schema")
        metadata[key] = {
            "value": deepcopy(field["value"]),
            "source_page_ids": deepcopy(field["source_page_ids"]),
        }
    return {
        "id": revision["id"],
        "review_state": revision["review_state"],
        "completeness": revision["completeness"],
        "is_current": revision["is_current"],
        "pages": pages,
        "page_count": page_count,
        "source_kind": revision["source_kind"],
        "supersedes_id": revision["supersedes_id"],
        "metadata": metadata,
    }


def compact_document_view(document: Record) -> ProjectedRecord:
    """Project revision history without raw HTML, Markdown, or plain-text bodies."""
    if not {"current", "revisions", "pending_revisions"} <= document.keys():
        raise ValueError("Document view has an invalid schema")
    current = document["current"]
    revisions = document["revisions"]
    pending = document["pending_revisions"]
    if (
        (current is not None and not isinstance(current, Mapping))
        or not isinstance(revisions, list)
        or not isinstance(pending, list)
    ):
        raise ValueError("Document view has an invalid schema")

    def project_revisions(values: list[Any]) -> list[ProjectedRecord]:
        result: list[ProjectedRecord] = []
        for revision in values:
            if not isinstance(revision, Mapping):
                raise ValueError("Document revision has an invalid schema")
            result.append(compact_document_revision(revision))
        return result

    return {
        "current": compact_document_revision(current) if isinstance(current, Mapping) else None,
        "revisions": project_revisions(revisions),
        "pending_revisions": project_revisions(pending),
    }


def compact_node_detail(node: Record) -> ProjectedRecord:
    """Return focused node details while omitting history and media URLs."""
    compact = _select_fields(
        node,
        (
            "id",
            "parent_id",
            "provisional_name",
            "description",
            "record_state",
            "version",
            "properties",
            "representative_media_id",
            "representative_media_source",
            "breadcrumb",
            "direct_child_count",
            "processing_summary",
            "crop_derivative_status",
            "collections",
            "collection_membership_version",
            "book",
            "archived_at",
            "code",
            "former_codes",
            "holds_items",
            "is_container",
            "is_part",
            "kept_before_id",
            "part_count",
            "left_as",
        ),
    )
    if "kind" in node:
        compact["kind"] = _kind_view(node["kind"])
    if isinstance(node.get("breadcrumb"), list):
        compact["breadcrumb"] = _breadcrumb_view(node["breadcrumb"])
    labels = node.get("labels")
    if isinstance(labels, list):
        for label in labels:
            if isinstance(label, Mapping) and label.get("status") == "active":
                compact["label"] = _select_fields(
                    label, ("human_code", "marking_method", "version")
                )
                break
    if "document" in node and node["document"] is not None:
        if not isinstance(node["document"], Mapping):
            raise ValueError("Document view has an invalid schema")
        compact["document"] = compact_document_view(node["document"])

    collection_fields = {
        "attributes": _attribute_view,
        "taxons": _taxon_view,
        "tags": _tag_view,
        "field_values": _field_value_view,
        "observations": _observation_view,
    }
    for field, project in collection_fields.items():
        values = node.get(field)
        if isinstance(values, list):
            compact[field] = [
                project(value) if isinstance(value, Mapping) else deepcopy(value)
                for value in values
            ]
    return compact


def compact_review_inbox(inbox: Record) -> ProjectedRecord:
    """Project proposals and de-duplicate evidence once for each affected node."""
    compact = _select_fields(inbox, ("affected_record_count",))
    proposals = inbox.get("proposals")
    if not isinstance(proposals, list):
        compact["proposals"] = []
        return compact

    proposal_fields = (
        "id",
        "node_id",
        "node_title",
        "node_kind",
        "subject_type",
        "field_key",
        "value",
        "unit",
        "value_type",
        "value_schema",
        "previous_value",
        "source_kind",
        "confidence",
        "evidence_note",
    )
    compact_proposals: list[ProjectedRecord] = []
    evidence_by_node: dict[str, ProjectedRecord] = {}
    evidence_ids_by_node: dict[str, set[str]] = {}

    for proposal in proposals:
        if not isinstance(proposal, Mapping):
            compact_proposals.append(deepcopy(proposal))
            continue
        projected = _select_fields(
            proposal,
            proposal_fields,
            preserve_null=frozenset({"value", "previous_value", "value_schema"}),
            preserve_empty=frozenset({"value", "previous_value", "value_schema"}),
        )
        projected.setdefault("value", None)
        projected.setdefault("previous_value", None)
        projected.setdefault("value_schema", {})
        compact_proposals.append(projected)

        node_id = proposal.get("node_id")
        if node_id is None:
            continue
        node_key = str(node_id)
        evidence = evidence_by_node.setdefault(node_key, {})
        representative_id = proposal.get("representative_media_id")
        if representative_id is not None:
            evidence.setdefault("representative_media_id", deepcopy(representative_id))

        media_items = proposal.get("evidence_media")
        if not isinstance(media_items, list):
            continue
        seen_ids = evidence_ids_by_node.setdefault(node_key, set())
        selected_media = evidence.setdefault("evidence_media", [])
        for media in media_items:
            if not isinstance(media, Mapping) or "id" not in media:
                continue
            media_id = str(media["id"])
            if media_id in seen_ids:
                continue
            seen_ids.add(media_id)
            selected_media.append(_select_fields(media, ("id", "mime_type")))

    compact["proposals"] = compact_proposals
    evidence_by_node = {
        node_id: evidence
        for node_id, evidence in evidence_by_node.items()
        if evidence.get("representative_media_id") is not None or evidence.get("evidence_media")
    }
    if evidence_by_node:
        compact["evidence_by_node"] = evidence_by_node
    return compact


def _artifact_view(artifact: Record) -> ProjectedRecord:
    return _select_fields(
        artifact,
        ("id", "artifact_type", "revision", "is_valid", "validation_report"),
        preserve_empty=frozenset({"validation_report"}),
    )


def _stage_run_view(stage: Record) -> ProjectedRecord:
    compact = _select_fields(
        stage,
        (
            "id",
            "stage_revision_id",
            "stage_key",
            "endpoint_id",
            "attempt",
            "retry_generation",
            "state",
            "started_at",
            "completed_at",
            "validation_report",
            "failure_code",
            "failure_detail",
        ),
        preserve_empty=frozenset({"validation_report"}),
    )
    report = stage.get("validation_report")
    if isinstance(report, Mapping):
        compact["validation_report"] = _select_fields(
            report,
            (
                "issues",
                "warnings",
                "proposals_applied",
                "proposals_proposed",
                "execution_mode",
                "valid",
                "passed",
                "errors",
            ),
        )
    artifacts = stage.get("artifacts")
    if isinstance(artifacts, list):
        compact["artifacts"] = [
            _artifact_view(artifact) if isinstance(artifact, Mapping) else deepcopy(artifact)
            for artifact in artifacts
        ]
    return compact


def compact_processing_run(run: Record) -> ProjectedRecord:
    """Return run state, validation, and failure details without raw manifests."""
    compact = _select_fields(
        run,
        (
            "id",
            "profile_revision_id",
            "observation_id",
            "ingestion_entry_id",
            "state",
            "started_at",
            "completed_at",
            "failure_code",
            "failure_detail",
            "retry_idempotency_supported",
        ),
    )
    stages = run.get("stages")
    compact["stages"] = (
        [
            _stage_run_view(stage) if isinstance(stage, Mapping) else deepcopy(stage)
            for stage in stages
        ]
        if isinstance(stages, list)
        else []
    )
    return compact


def compact_processing_list(response: Record) -> ProjectedRecord:
    """Keep the processing-list envelope and compact each run in place."""
    compact = _select_fields(response, tuple(field for field in response if field != "runs"))
    runs = response.get("runs")
    compact["runs"] = (
        [compact_processing_run(run) for run in runs] if isinstance(runs, list) else []
    )
    return compact


def _profile_task_view(task: Record) -> ProjectedRecord:
    return _select_fields(task, ("id", "key", "display_name"))


def _profile_stage_view(stage: Record) -> ProjectedRecord:
    compact = _select_fields(stage, ("id", "key", "position"))
    task_contracts = stage.get("task_contracts")
    if isinstance(task_contracts, list):
        compact["task_contracts"] = [
            _profile_task_view(task) if isinstance(task, Mapping) else deepcopy(task)
            for task in task_contracts
        ]
    return compact


def _profile_revision_view(revision: Record) -> ProjectedRecord:
    compact = _select_fields(
        revision,
        (
            "id",
            "revision",
            "execution_mode",
            "execution_policy",
            "decomposition_policy",
            "lifecycle_state",
        ),
    )
    stages = revision.get("stages")
    if isinstance(stages, list):
        compact["stages"] = [
            _profile_stage_view(stage) if isinstance(stage, Mapping) else deepcopy(stage)
            for stage in stages
        ]
    return compact


def compact_profiles(profiles: Sequence[Record]) -> list[ProjectedRecord]:
    """Return every profile revision with only its execution summary."""
    compact_profiles_list: list[ProjectedRecord] = []
    for profile in profiles:
        compact = _select_fields(
            profile,
            ("id", "key", "display_name", "description", "is_capture_default"),
        )
        revisions = profile.get("revisions")
        compact["revisions"] = (
            [
                _profile_revision_view(revision)
                if isinstance(revision, Mapping)
                else deepcopy(revision)
                for revision in revisions
            ]
            if isinstance(revisions, list)
            else []
        )
        compact_profiles_list.append(compact)
    return compact_profiles_list


def compact_review_decision_receipt(
    response: Record,
    *,
    operation_id: str,
    proposal_id: str,
    subject_type: str,
    decision: str,
) -> ProjectedRecord:
    """Build the compact receipt from a real node-detail response."""
    if not all(field in response for field in ("id", "version", "record_state")):
        raise ValueError("Pandary API returned an incomplete review decision response")
    return {
        "operation_id": operation_id,
        "proposal_id": proposal_id,
        "subject_type": subject_type,
        "decision": decision,
        "node_id": deepcopy(response["id"]),
        "version": deepcopy(response["version"]),
        "record_state": deepcopy(response["record_state"]),
    }


def compact_capture_append_receipt(node: Record, *, observation_id: str) -> ProjectedRecord:
    """Return the stored observation and the record's new version without the whole node."""
    compact = _select_fields(node, ("id", "version", "record_state", "code"))
    observations = node.get("observations")
    if isinstance(observations, list):
        for observation in observations:
            if isinstance(observation, Mapping) and str(observation.get("id")) == observation_id:
                compact["observation"] = _observation_view(observation)
                break
    return compact


def compact_catalogue_command_receipt(receipt: Record) -> ProjectedRecord:
    """Keep command outcomes and final node state without repeated API fields."""
    compact = _select_fields(receipt, ("operation_id", "dry_run", "applied"))
    results = receipt.get("results")
    compact["results"] = (
        [
            _select_fields(
                result,
                (
                    "index",
                    "op",
                    "node_id",
                    "ref",
                    "changed",
                    "summary",
                    "code",
                    "previous_code",
                    "kept_confirmed",
                    "replaced_confirmed",
                    "replaced_suggestion",
                ),
            )
            if isinstance(result, Mapping)
            else deepcopy(result)
            for result in results
        ]
        if isinstance(results, list)
        else []
    )
    nodes = receipt.get("nodes")
    compact["nodes"] = (
        [
            _compact_command_node(node) if isinstance(node, Mapping) else deepcopy(node)
            for node in nodes
        ]
        if isinstance(nodes, list)
        else []
    )
    return compact


def _compact_command_node(node: Record) -> ProjectedRecord:
    compact = _select_fields(
        node,
        (
            "id",
            "title",
            "code",
            "parent_id",
            "version",
            "previous_version",
            "is_container",
            "kind_key",
        ),
    )
    # Archived and deleted are worth a token only when they are true.
    for flag in ("is_part", "archived", "deleted"):
        if node.get(flag) is True:
            compact[flag] = True
    return compact


def _tree_kind_key(node: Record) -> str | None:
    kind = node.get("kind")
    if isinstance(kind, Mapping):
        key = kind.get("key")
        return key if isinstance(key, str) else None
    return kind if isinstance(kind, str) else None


def _tree_is_container(node: Record) -> bool:
    declared = node.get("is_container")
    if isinstance(declared, bool):
        return declared
    kind = node.get("kind")
    return bool(
        node.get("holds_items")
        or (
            isinstance(kind, Mapping)
            and (kind.get("suggests_children") or kind.get("is_structural"))
        )
    )


def compact_places_tree(
    tree: Record, *, root_id: str | None = None, depth: int | None = None
) -> ProjectedRecord:
    """Flatten a locations tree into a readable outline and a depth-first list."""
    raw_nodes = tree.get("nodes")
    raw_roots = tree.get("roots")
    if not isinstance(raw_nodes, list) or not isinstance(raw_roots, list):
        raise ValueError("Locations tree has an invalid schema")
    nodes: dict[str, Record] = {}
    order: list[str] = []
    for node in raw_nodes:
        if not isinstance(node, Mapping) or not isinstance(node.get("id"), str):
            raise ValueError("Locations tree has an invalid node")
        nodes[node["id"]] = node
        order.append(node["id"])
    children: dict[str | None, list[str]] = {}
    for node_id in order:
        parent_id = nodes[node_id].get("parent_id")
        children.setdefault(parent_id if isinstance(parent_id, str) else None, []).append(node_id)
    if root_id is not None:
        if root_id not in nodes:
            raise ValueError("Locations tree does not contain the requested root record")
        top: list[str] = [root_id]
    else:
        top = [node_id for node_id in raw_roots if node_id in nodes]
        listed = set(top)
        top.extend(
            node_id
            for node_id in order
            if node_id not in listed and nodes[node_id].get("parent_id") not in nodes
        )
    flat: list[ProjectedRecord] = []
    lines: list[str] = []
    visited: set[str] = set()

    def visit(node_id: str, level: int) -> None:
        if node_id in visited:
            return
        visited.add(node_id)
        node = nodes[node_id]
        kind_key = _tree_kind_key(node)
        code = node.get("code") if isinstance(node.get("code"), str) else None
        count = node.get("direct_child_count")
        child_count = count if isinstance(count, int) and not isinstance(count, bool) else 0
        name = node.get("name") if isinstance(node.get("name"), str) else None
        flat.append(
            {
                "id": node_id,
                "parent_id": node.get("parent_id"),
                "name": name,
                "code": code,
                "kind": kind_key,
                "is_container": _tree_is_container(node),
                "children": child_count,
            }
        )
        line = f"{'  ' * level}{name or '(unnamed)'} [{kind_key or 'unknown'}]"
        if code:
            line += f" #{code}"
        if child_count > 0:
            line += f" ({child_count})"
        lines.append(line)
        if depth is not None and level >= depth:
            return
        for child_id in children.get(node_id, []):
            visit(child_id, level + 1)

    for node_id in top:
        visit(node_id, 0)
    return {"outline": "\n".join(lines), "nodes": flat}


def compact_kinds(kinds: Sequence[Record]) -> list[ProjectedRecord]:
    """Return place and item kinds with their container capability only."""
    return [
        {
            "key": deepcopy(kind.get("key")),
            "name": deepcopy(kind.get("display_name")),
            "container": bool(kind.get("suggests_children") or kind.get("is_structural")),
            "structural": bool(kind.get("is_structural")),
        }
        for kind in kinds
    ]


def compact_categories(categories: Sequence[Record]) -> list[ProjectedRecord]:
    """Return active categories as ids, stable keys and readable paths."""
    compact: list[ProjectedRecord] = []
    for category in categories:
        if category.get("archived_at") is not None:
            continue
        path = category.get("full_path")
        parts = [str(part) for part in path] if isinstance(path, list) else []
        if not parts:
            display_name = category.get("display_name")
            parts = [display_name] if isinstance(display_name, str) else []
        compact.append(
            {
                "id": deepcopy(category.get("id")),
                "key": deepcopy(category.get("stable_key")),
                "path": " \u203a ".join(parts),
            }
        )
    return compact


def compact_collections(collections: Sequence[Record]) -> list[ProjectedRecord]:
    """Return active collections by id and display name only."""
    return [
        {"id": deepcopy(collection.get("id")), "name": deepcopy(collection.get("display_name"))}
        for collection in collections
        if collection.get("archived_at") is None
    ]


def compact_code_settings(settings: Record) -> ProjectedRecord:
    """Return the workspace record-code defaults without its revision fence."""
    compact: ProjectedRecord = {}
    for field in ("default_style", "auto_assign_containers"):
        if field in settings:
            compact[field] = deepcopy(settings[field])
    return compact


def compact_split_receipt(
    lineage: Record,
    *,
    source: Record,
    results: Sequence[Record],
) -> ProjectedRecord:
    """Return the split outcome with each result's readable name and version."""
    source_ids = lineage.get("source_node_ids")
    result_ids = lineage.get("result_node_ids")
    if (
        not isinstance(source_ids, list)
        or len(source_ids) != 1
        or not isinstance(result_ids, list)
        or len(results) != len(result_ids)
    ):
        raise ValueError("Pandary API returned an invalid split result")
    details = {str(result.get("id")): result for result in results}
    compact_results: list[ProjectedRecord] = []
    for result_id in result_ids:
        detail = details.get(str(result_id))
        if detail is None or detail.get("id") != result_id:
            raise ValueError("Pandary API returned an invalid split result")
        compact_results.append(
            {
                "id": deepcopy(result_id),
                "name": deepcopy(detail.get("display_title") or detail.get("provisional_name")),
                "version": deepcopy(detail.get("version")),
            }
        )
    return {
        "event_id": deepcopy(lineage.get("event_id")),
        "source": {
            "id": deepcopy(source_ids[0]),
            "archived": (
                source.get("archived_at") is not None or source.get("record_state") == "archived"
            ),
        },
        "results": compact_results,
    }

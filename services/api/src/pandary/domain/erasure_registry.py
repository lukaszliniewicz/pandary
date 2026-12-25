"""What permanent deletion does to every table in the schema.

A record that is erased for good keeps its ``nodes`` row as an empty shell,
because containment, lineage, reclassification and capture-recovery history
point at it.  Everything that belonged to the record is either removed or
blanked in place.

Every table in ``Base.metadata`` has exactly one decision here.  A test fails
when a model gains a table without one, as the export registry does.  The
registry is a declaration of intent; the plan decides which rows qualify (for
example, shared media is kept even though ``media_assets`` is a delete table).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True, slots=True)
class Delete:
    """Rows that exist only for the erased records are removed."""

    note: str = ""


@dataclass(frozen=True, slots=True)
class Blank:
    """Rows stay for history, but these content columns are emptied."""

    columns: tuple[str, ...]
    note: str = ""


@dataclass(frozen=True, slots=True)
class Keep:
    """Rows are never changed, with the reason they must survive."""

    reason: str


ErasureAction = Delete | Blank | Keep


def _keep(reason: str) -> Keep:
    return Keep(reason)


def _delete(note: str = "") -> Delete:
    return Delete(note)


def _blank(*columns: str, note: str = "") -> Blank:
    return Blank(tuple(columns), note)


ERASURE_REGISTRY: Final[dict[str, ErasureAction]] = {
    # Identity, sessions and workspace configuration: not the record's content.
    "accounts": _keep("account identity and history outlive any record they created"),
    "account_recovery_codes": _keep("account credential"),
    "account_second_factors": _keep("account credential"),
    "auth_sessions": _keep("session credential"),
    "authentication_throttles": _keep("shared pre-authentication state"),
    "bootstrap_capabilities": _keep("installation authorization"),
    "integration_authorizations": _keep("integration consent history"),
    "integration_tokens": _keep("integration credential"),
    "pairing_grants": _keep("pairing capability history"),
    "password_reset_tokens": _keep("account credential"),
    "retired_refresh_tokens": _keep("refresh-token replay ledger"),
    "spent_verifications": _keep("human-verification replay ledger"),
    "workspaces": _keep("workspace settings, including trash_auto_empty"),
    "workspace_members": _keep("membership and roles"),
    "devices": _keep("device registration"),
    "notification_channels": _keep("a person's delivery settings"),
    "saved_views": _keep("workspace-wide saved searches"),
    "collections": _keep("a person made it; it must not vanish because its last record went"),
    "tags": _delete("only when no surviving record uses it; there is no tag screen of its own"),
    "taxons": _keep("workspace category tree"),
    "taxon_attributes": _keep("category configuration"),
    "attribute_definitions": _keep("workspace property definitions"),
    "node_kinds": _keep("workspace place types"),
    "node_kind_attributes": _keep("place-type configuration"),
    "category_pack_installations": _keep("category pack provenance"),
    "record_code_settings": _keep("workspace code style"),
    "record_code_counters": _keep(
        "the counter only moves forward, so a retired code's number is not handed out again"
    ),
    # Processing, model and tool configuration is workspace-wide.
    "capability_declarations": _keep("model configuration"),
    "embedding_model_revisions": _keep("embedding model configuration"),
    "embedding_projection_builds": _keep("workspace-wide projection build ledger"),
    "model_endpoints": _keep("model configuration"),
    "model_role_revisions": _keep("model configuration"),
    "model_roles": _keep("model configuration"),
    "processing_profiles": _keep("processing configuration"),
    "processing_profile_revisions": _keep("processing configuration"),
    "processing_stage_revisions": _keep("processing configuration"),
    "stage_tasks": _keep("processing configuration"),
    "task_contract_revisions": _keep("AI task contracts"),
    "tool_definition_revisions": _keep("tool configuration"),
    "tool_connections": _keep("AI tool connections"),
    "tool_policy_grants": _keep("AI tool policy"),
    "tool_policy_revisions": _keep("AI tool policy"),
    "provider_connections": _keep("AI provider configuration"),
    "label_template_revisions": _keep("label design configuration"),
    "printer_media_profiles": _keep("printing configuration"),
    "printer_profiles": _keep("printing configuration"),
    "printing_policies": _keep("printing configuration"),
    "print_agents": _keep("printing agent registration"),
    # Shared bibliographic authority is not owned by one record.
    "book_contributors": _keep("shared bibliographic authority"),
    "book_edition_contributors": _keep("shared bibliographic authority"),
    "book_editions": _keep("shared bibliographic authority"),
    "book_identifiers": _keep("shared bibliographic authority"),
    "book_works": _keep("shared bibliographic authority"),
    "transcription_settings": _keep("workspace ASR preferences"),
    # The record's own content.
    "node_attribute_values": _delete("the record's property values"),
    "node_book_bindings": _delete("the record's book links"),
    "node_collection_memberships": _delete("the record's collection memberships"),
    "node_decomposition_proposals": _delete("proposal content for the record"),
    "node_field_values": _delete("the record's core field values"),
    "node_tags": _delete("the record's tag links"),
    "share_links": _delete("links that show the record to outsiders"),
    "catalogue_requests": _delete("what somebody asked for, and a plan that names the record"),
    "node_taxon_values": _delete("the record's category values"),
    "document_revisions": _delete("every extracted document revision of the record"),
    "catalogue_documents": _delete("the record's search projection"),
    "embeddings": _delete("embeddings of the record and of its removed media"),
    "embedding_projection_build_nodes": _delete("the record's place in a projection build"),
    "external_evidence_artifacts": _delete("evidence fetched by the record's tool runs"),
    "external_metadata_assertions": _delete("metadata assertions about the record"),
    "observation_media": _delete("media links of evidence that goes"),
    "observation_node_links": _delete("links to the erased record"),
    "observations": _delete("evidence that no surviving record uses"),
    "media_assets": _delete("media that no surviving row uses"),
    "passive_work_items": _delete("work packets for runs that go"),
    "processing_run_commands": _delete("out-of-band commands for runs that go"),
    "processing_run_leases": _delete("leases for runs that go"),
    "processing_runs": _delete("processing runs that worked only for the erased records"),
    "stage_runs": _delete("stages of those processing runs"),
    "artifacts": _delete("model and tool artefacts produced by those stages"),
    "transcription_jobs": _delete("transcripts of removed recordings"),
    # Rows that history points at: kept, with content removed in place.
    "nodes": _blank(
        "parent_id",
        "is_part",
        "left_as",
        "provisional_name",
        "description",
        "properties",
        "photo_order_ids",
        "representative_media_id",
        "representative_media_source",
        note="the empty shell; purged_at is stamped by the erasure",
    ),
    "node_tombstones": _keep("the tombstone is the non-resurrection marker for backups"),
    "node_codes": _keep("retired in place: its unique code key reserves the code forever"),
    "labels": _keep(
        "detached and revoked in place: its printed code never resolves to another record"
    ),
    "print_jobs": _blank(
        "document_snapshot", "last_error_detail", note="the printed page content and its error text"
    ),
    "print_attempts": _blank(
        "error_detail",
        "diagnostics",
        note="a driver or renderer can quote label text here; counts and times stay",
    ),
    "containment_events": _blank("reason", note="append-only history; guard allows this one blank"),
    "audit_events": _blank("detail", note="append-only audit; guard allows this one blank"),
    "change_events": _blank("changed_fields", note="append-only feed; guard allows this one blank"),
    "node_lineage_events": _blank(
        "detail", note="a merge or split note can quote the erased record"
    ),
    "node_lineage_members": _blank("snapshot", note="snapshots quote the record's title"),
    "node_reclassification_sets": _blank(
        "correction_note",
        "evidence_manifest",
        "baseline_snapshot",
        "candidate_snapshot",
        "validation_report",
        "failure_detail",
        "resolution",
        note="the review record stays; its before and after content goes",
    ),
    "review_decisions": _blank(
        "before_value",
        "after_value",
        "note",
        note="the decision history stays; the values it quoted go",
    ),
    "capture_recovery_receipts": _keep(
        "durable recovery replay boundary; keeps ids, digests and times"
    ),
    "capture_recovery_media_expectations": _keep(
        "upload expectations keep digests and sizes, not names"
    ),
    "ingestion_batches": _blank(
        "title", "manifest", note="a batch title and summary are user text"
    ),
    "ingestion_entries": _blank(
        "note", "source_manifest", "error_detail", note="entry text and captured metadata"
    ),
    "upload_sessions": _keep(
        "history once attached; only an unexpired, unattached upload of a surviving "
        "entry still protects its bytes"
    ),
    "idempotency_records": _blank(
        "response_body", note="a replay receipt must not repeat the record's names"
    ),
    "outbox_events": _blank(
        "payload", "last_error", note="queued payloads and errors that carry names"
    ),
    "outbox_delivery_attempts": _keep("delivery bookkeeping keeps counts and times"),
    "provider_invocations": _blank(
        "failure_detail", note="the cost figures stay; the failure text can quote the record"
    ),
    "tool_runs": _blank(
        "arguments_redacted",
        "failure_detail",
        note="tool arguments and errors can quote the record",
    ),
    # The erasure ledger itself outlives the records it names.
    "erasures": _keep("the erasure ledger keeps ids, media keys and state"),
    "erasure_jobs": _keep("progress record for a running erasure keeps ids and counts"),
}

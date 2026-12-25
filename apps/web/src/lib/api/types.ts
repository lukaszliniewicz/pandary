interface Account {
  id: string;
  email: string;
  display_name: string | null;
  must_change_password: boolean;
}

interface Workspace {
  id: string;
  name: string;
  slug: string;
}

export interface AuthResponse {
  account: Account;
  workspace: Workspace;
  device_id: string | null;
  expires_at: string;
  refresh_expires_at: string | null;
  role: "owner" | "admin" | "member";
  csrf_token: string | null;
  access_token: string | null;
  refresh_token: string | null;
  token_type: "bearer" | null;
}

export interface WorkspaceMembership extends Workspace {
  role: "owner" | "admin" | "member";
  membership_id: string;
  membership_version: number;
  current: boolean;
}

export interface DeviceInput {
  id: string;
  display_name: string;
  platform: "android" | "web" | "other";
  app_version: string | null;
  api_version: string | null;
}

export interface Session {
  account_id: string;
  workspace_id: string;
  session_id: string;
  device_id: string | null;
  role: "owner" | "admin" | "member";
  client_kind: "web" | "mobile" | "integration";
  expires_at: string;
  account: Account;
  workspace: Workspace;
}

export interface WorkspaceMember {
  id: string;
  account_id: string;
  email: string;
  display_name: string | null;
  role: "owner" | "admin" | "member";
  version: number;
  active: boolean;
  must_change_password: boolean;
  created_at: string;
  updated_at: string;
}

export interface IdentitySession {
  id: string;
  account_id: string;
  account_email: string;
  device_id: string | null;
  device_name: string | null;
  client_kind: "web" | "mobile" | "integration";
  created_at: string;
  last_used_at: string | null;
  expires_at: string;
  refresh_expires_at: string | null;
  revoked_at: string | null;
  active: boolean;
  current: boolean;
}

export interface IdentityDevice {
  id: string;
  account_id: string;
  account_email: string;
  display_name: string;
  platform: string;
  app_version: string | null;
  api_version: string | null;
  last_seen_at: string | null;
  revoked_at: string | null;
  created_at: string;
  current: boolean;
}

export interface IdentitySessionPage {
  items: IdentitySession[];
  total: number;
  next_cursor: string | null;
  has_more: boolean;
}

export interface IdentityDevicePage {
  items: IdentityDevice[];
  total: number;
  next_cursor: string | null;
  has_more: boolean;
}

export interface IdentityAuditEvent {
  id: string;
  actor_account_id: string | null;
  device_id: string | null;
  action: string;
  subject_type: string;
  subject_id: string | null;
  detail: Record<string, unknown>;
  occurred_at: string;
}

export interface NodeKind {
  id: string;
  key: string;
  display_name: string;
  icon: string | null;
  suggests_children: boolean;
  label_by_default: boolean;
  usually_portable: boolean;
  is_structural: boolean;
}

export type AttributeValueType =
  | "text"
  | "number"
  | "boolean"
  | "enum"
  | "taxon"
  | "date"
  | "interval"
  | "measurement"
  | "identifier"
  | "json";

export type EditableAttributeValueType = Exclude<
  AttributeValueType,
  "taxon" | "interval" | "measurement" | "json"
>;

export interface AttributeDefinition {
  id: string;
  key: string;
  revision: number;
  display_name: string;
  value_type: AttributeValueType;
  value_schema: Record<string, unknown>;
  facetable: boolean;
  searchable: boolean;
  display_priority: number;
  search_weight: number;
  applicable_kind_keys: string[];
  is_system: boolean;
  retired_at: string | null;
  mutation_pin_supported: boolean;
}

/** Server-governed category metadata. IDs are the only assignable value. */
export interface Category {
  id: string;
  parent_id: string | null;
  stable_key: string;
  display_name: string;
  full_path: string[];
  revision: number;
  sort_order: number;
  archived_at: string | null;
  origin: string;
  governance_state: string;
}

interface CategoryPackInstallation {
  manifest_revision: string;
  manifest_digest: string;
  ledger_revision: number;
  installed_at: string;
  updated_at: string;
  last_operation_id: string | null;
}

export interface CategoryPack {
  key: string;
  display_name: string;
  description: string;
  manifest_revision: string;
  manifest_digest: string;
  category_count: number;
  installation: CategoryPackInstallation | null;
}

export type CategoryPackEntryAction =
  "create" | "reuse" | "noop" | "conflict" | "restore" | "leave_archived";

interface CategoryPackPreviewEntry {
  stable_key: string;
  display_name: string;
  category_id: string;
  parent_stable_key: string | null;
  parent_id: string | null;
  path: string[];
  action: CategoryPackEntryAction;
  reason: string | null;
  remediation: string | null;
}

interface CategoryPackConflict {
  stable_key?: string;
  reason: string;
  remediation: string;
}

export interface CategoryPackPreview {
  key: string;
  display_name: string;
  description: string;
  manifest_revision: string;
  manifest_digest: string;
  can_import: boolean;
  installed: boolean;
  entries: CategoryPackPreviewEntry[];
  conflicts: CategoryPackConflict[];
}

export interface CategoryPackImportResult extends CategoryPackPreview {
  outcome: "imported" | "noop";
  created_category_ids: string[];
  reused_category_ids: string[];
  noop_category_ids: string[];
  installation: CategoryPackInstallation;
}

export interface CategoryPackChangeEntry {
  stable_key: string;
  display_name: string;
  category_id: string;
  parent_stable_key: string | null;
  parent_id: string | null;
  path: string[];
  reason: string | null;
  count: number | null;
}

interface CategoryPackChangeResult {
  key: string;
  display_name: string;
  description: string;
  manifest_revision: string;
  manifest_digest: string;
  plan_digest: string;
  dry_run: boolean;
  applied: boolean;
  installed: boolean;
  installation: CategoryPackInstallation | null;
}

export interface CategoryPackUpdateResult extends CategoryPackChangeResult {
  added: CategoryPackChangeEntry[];
  left_alone: CategoryPackChangeEntry[];
}

export interface CategoryPackRemovalResult extends CategoryPackChangeResult {
  archived: CategoryPackChangeEntry[];
  kept: CategoryPackChangeEntry[];
}

/** A workspace-owned virtual grouping; it never changes physical placement. */
export interface Collection {
  id: string;
  display_name: string;
  normalized_name: string;
  revision: number;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
  member_count: number;
}

/** Collection membership as returned with a node, including archived history. */
export interface NodeCollection {
  id: string;
  display_name: string;
  normalized_name: string;
  revision: number;
  archived_at: string | null;
}

export interface NodeCollectionsView {
  node_id: string;
  collection_membership_version: number;
  collections: NodeCollection[];
}

export interface BreadcrumbPart {
  id: string;
  name: string | null;
  kind_key: string;
  /** The place's current record code; older payloads omit it. */
  code?: string | null;
}

export interface NodeListItem {
  id: string;
  parent_id: string | null;
  kind: NodeKind;
  /** The title shown everywhere (see recordTitle), not only the record's own name. */
  title: string | null;
  /** True while that title is a suggestion nobody has accepted yet. */
  title_suggested?: boolean;
  record_state: string;
  version: number;
  representative_media_id: string | null;
  created_at: string;
  updated_at: string;
}

/** One page of what is directly inside a record. */
export interface NodeContents {
  nodes: NodeListItem[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
}

export interface ObservationMedia {
  id: string;
  mime_type: string;
  byte_size: number;
  width: number | null;
  height: number | null;
  role: string;
  position: number;
  url: string;
}

/** Media metadata returned by upload and crop-source verification endpoints. */
export interface MediaAssetView {
  id: string;
  sha256: string;
  mime_type: string;
  byte_size: number;
  width: number | null;
  height: number | null;
  derivation: Record<string, unknown> | null;
  status: string;
}

export interface TranscriptHistoryEntry {
  id: string;
  observation_id: string | null;
  value: string;
  source_kind: string;
  confidence: number | null;
  review_state: string;
  stage_run_id: string | null;
  supersedes_id: string | null;
  is_current: boolean;
  created_at: string;
  transcript_kind: "generated" | "user_correction" | "other";
}

/**
 * The server-owned operational state for a crop requested while splitting a
 * record. It intentionally describes a completed request, never a proposed
 * crop in an editor.
 */
export interface CropDerivativeStatus {
  state: "pending" | "ready" | "fallback" | "superseded";
  lineage_event_id: string | null;
  source_media_id: string | null;
  derivative_media_id: string | null;
  active_representative: boolean;
  outbox_event_id: string | null;
  outbox_state:
    | "pending"
    | "publishing"
    | "published"
    | "completed"
    | "retry_wait"
    | "dead_letter"
    | null;
  attempts: number;
  retry_generation: number;
  next_attempt_at: string | null;
  failure_code: string | null;
  retryable: boolean;
}

export interface DocumentPage {
  page_id: string;
  status: "readable" | "blank" | "unreadable";
  html: string;
  markdown: string;
  plain_text: string;
  uncertainties: string[];
}

export interface DocumentRevision {
  page_count: number;
  id: string;
  node_id: string;
  supersedes_id: string | null;
  stage_run_id: string | null;
  source_kind: string;
  review_state: string;
  is_current: boolean;
  completeness: "complete" | "partial";
  created_at: string;
  source_digest: string;
  recipe: string;
  source_manifest: Array<{
    page_id: string;
    observation_id: string;
    media_asset_id: string;
    original_sha256: string;
    position: number;
    pdf_page_number?: number | null;
  }>;
  metadata: Record<string, { value: string; source_page_ids: string[] }>;
  pages: DocumentPage[];
  plain_text: string;
}

interface DocumentView {
  current: DocumentRevision | null;
  revisions: DocumentRevision[];
  pending_revisions: DocumentRevision[];
}

export interface NodeDetail {
  document?: DocumentView | null;
  id: string;
  parent_id: string | null;
  kind: NodeKind;
  /** The record's own editable name; may be empty while a title is suggested. */
  provisional_name: string | null;
  /** The title shown everywhere else; older payloads omit it. */
  display_title?: string | null;
  display_title_suggested?: boolean;
  description: string | null;
  /** The description shown, which may be an unreviewed suggestion; older payloads omit it. */
  display_description?: string | null;
  display_description_suggested?: boolean;
  record_state: string;
  version: number;
  /** Kept optional for older cached detail payloads during the web rollout. */
  collection_membership_version?: number;
  /** Includes retained archived memberships for an honest history view. */
  collections?: NodeCollection[];
  properties: Record<string, unknown>;
  representative_media_id: string | null;
  representative_media_source: "manual" | "automatic" | "unknown" | null;
  /** Effective gallery order; older cached payloads fall back to capture order. */
  photo_order?: string[];
  crop_derivative_status: CropDerivativeStatus | null;
  breadcrumb: BreadcrumbPart[];
  direct_child_count: number;
  /**
   * Container capability and record codes (ADR 0020). Optional for older
   * cached detail payloads during the web rollout.
   */
  holds_items?: boolean;
  is_container?: boolean;
  /** Fitted in the record it is inside, rather than kept in it. */
  is_part?: boolean;
  /** Where a part goes when it is taken out. */
  kept_before_id?: string | null;
  part_count?: number;
  /** Something is or was a part of it. */
  had_parts?: boolean;
  /** What became of an archived record, if somebody said so. */
  left_as?: LeftAs | null;
  code?: string | null;
  /** Retired codes that still find this record, newest first. */
  former_codes?: string[];
  observations: Array<{
    id: string;
    kind: string;
    raw_user_text: string | null;
    barcode_value: string | null;
    captured_at: string | null;
    received_at: string;
    media: ObservationMedia[];
  }>;
  attributes: Array<{
    id: string;
    key: string;
    display_name: string;
    value: unknown;
    unit?: string | null;
    source_kind: string;
    confidence: number | null;
    review_state: string;
  }>;
  taxons: Array<{
    id: string;
    taxon_id: string;
    display_name: string;
    full_path: string[];
    stable_key: string;
    archived_at: string | null;
    governance_state: string;
    origin: string;
    source_kind: string;
    confidence: number | null;
    review_state: string;
  }>;
  tags: Array<{
    id: string;
    name: string;
    source_kind: string;
    review_state: string;
  }>;
  field_values: Array<{
    id: string;
    field_key: string;
    value: unknown;
    source_kind: string;
    confidence: number | null;
    review_state: string;
    evidence_observation_id: string | null;
    stage_run_id: string | null;
    supersedes_id: string | null;
  }>;
  transcript_history_count: number;
  transcript_history_truncated: boolean;
  transcript_history: TranscriptHistoryEntry[];
  labels: Array<{
    id: string;
    token: string;
    human_code: string;
    /** The scannable payload printed in the QR code, such as `P1:…`. */
    payload: string;
    template_revision: string;
    marking_method: "unrecorded" | "printed" | "handwritten";
    version: number;
    status: string;
  }>;
  book: {
    binding_id: string;
    edition_id: string;
    work_id: string | null;
    title: string | null;
    subtitle: string | null;
    work_title: string | null;
    source_kind: string;
    review_state: string;
  } | null;
  lineage_events: Array<{
    id: string;
    event_type: "split" | "merge" | "crop";
    occurred_at: string;
    detail: Record<string, unknown>;
    members: Array<{
      node_id: string;
      role: "source" | "target" | "result";
      position: number;
      snapshot: Record<string, unknown>;
    }>;
  }>;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
}

export interface CatalogueResult {
  id: string;
  parent_id: string | null;
  kind: NodeKind;
  title: string | null;
  description: string | null;
  record_state: string;
  version: number;
  breadcrumb: BreadcrumbPart[];
  representative_media_id: string | null;
  matched_media_id: string | null;
  taxonomy_paths: Array<{
    id?: string;
    stable_key?: string;
    full_path?: string[];
    governance_state?: string;
    origin?: string;
  }>;
  attributes: Record<string, unknown>;
  /** Explicit units; older cached catalogue results may omit the map. */
  attribute_units?: Record<string, string>;
  tags: unknown[];
  bibliographic: Record<string, unknown>;
  score: number;
  match_reasons: string[];
  /** Record code fields; older cached catalogue results may omit them. */
  code?: string | null;
  is_container?: boolean;
  is_part?: boolean;
  left_as?: LeftAs | null;
  /** The confirmed count; `attributes` also has suggested ones. */
  quantity?: number | null;
  /** Set when an exact search matched one of the record's former codes. */
  matched_former_code?: string | null;
  created_at: string;
  updated_at: string;
}

export interface CatalogueResponse {
  query: string | null;
  requested_mode: string;
  applied_mode: "lexical" | "hybrid" | "semantic" | "image";
  semantic_state: "not_requested" | "ready" | "unavailable" | "degraded";
  semantic_model_revision_id: string | null;
  semantic_detail: string | null;
  results: CatalogueResult[];
  limit: number;
  offset: number;
  has_more: boolean;
}

export interface LocationNode {
  id: string;
  parent_id: string | null;
  name: string | null;
  kind: NodeKind;
  record_state: string;
  version: number;
  direct_child_count: number;
  /** Optional while older servers omit container and code fields. */
  holds_items?: boolean;
  is_container?: boolean;
  code?: string | null;
  /** The place's effective cover photo; absent on older servers. */
  representative_media_id?: string | null;
}

export interface LocationTree {
  nodes: LocationNode[];
  roots: string[];
}

export interface RecordCodeSettings {
  default_style: "number" | "prefixed";
  auto_assign_containers: boolean;
  version: number;
}

/**
 * A node reference in a catalogue command: a node UUID, `code:<code>` for a
 * current or former record code, or `ref:<name>` for a record created earlier
 * in the same batch.
 */
/** What became of an archived record. */
export type LeftAs =
  "worn_out" | "thrown_away" | "sold" | "given_away" | "lost" | "taken_apart";

interface PartPlace {
  id: string;
  title: string | null;
}

interface Part {
  id: string;
  title: string | null;
  kind_key: string;
  code: string | null;
  version: number;
  representative_media_id: string | null;
  part_count: number;
  fitted_at: string | null;
}

export interface FittedPart extends Part {
  /** Where it goes when it is taken out; null when it never had a place. */
  kept_before: PartPlace | null;
}

export interface EarlierPart extends Part {
  left_at: string | null;
  left_as: LeftAs | null;
  now_in: PartPlace | null;
  archived: boolean;
}

export interface NodeParts {
  parts: FittedPart[];
  earlier: EarlierPart[];
}

type CatalogueNodeRef = string;

interface CatalogueNodeCommandBase {
  node: CatalogueNodeRef;
  expected_version?: number;
}

export type CatalogueCommand =
  | {
      op: "create";
      ref?: string;
      id?: string;
      name: string;
      kind?: string;
      parent?: CatalogueNodeRef | null;
      description?: string | null;
      container?: boolean;
      /** Omitted: automatic when enabled; "auto", "none" or a custom code. */
      code?: string;
      promote_parent?: boolean;
      /** Fitted in the parent instead of kept in it. */
      as_part?: boolean;
    }
  | (CatalogueNodeCommandBase & { op: "rename"; name: string })
  | (CatalogueNodeCommandBase & {
      op: "describe";
      description: string | null;
    })
  | (CatalogueNodeCommandBase & { op: "set_kind"; kind: string })
  | (CatalogueNodeCommandBase & { op: "set_container"; value: boolean })
  | (CatalogueNodeCommandBase & {
      op: "move";
      to: CatalogueNodeRef | null;
      promote_destination?: boolean;
      /** Fits the record in the destination. Every other move ends a fitting. */
      as_part?: boolean;
      reason?: string;
    })
  | (CatalogueNodeCommandBase & {
      /** Some of a counted lot, as a new record. The lot counts fewer. */
      op: "take";
      count?: number;
      ref?: string;
      id?: string;
      to: CatalogueNodeRef | null;
      as_part?: boolean;
    })
  | (CatalogueNodeCommandBase & {
      op: "assign_code";
      style?: RecordCodeSettings["default_style"];
      prefix?: string;
      if_missing?: boolean;
    })
  | (CatalogueNodeCommandBase & {
      op: "set_code";
      code: string;
      exact?: boolean;
    })
  | (CatalogueNodeCommandBase & { op: "clear_code" })
  | (CatalogueNodeCommandBase & {
      op: "set_property";
      key: string;
      value: unknown;
      unit?: string | null;
      expected_definition_revision?: number;
      /** Leave a record alone that already has a confirmed value. */
      only_if_empty?: boolean;
    })
  | (CatalogueNodeCommandBase & { op: "clear_property"; key: string })
  | (CatalogueNodeCommandBase & {
      /** Replaces an earlier loan whole; a date left out is cleared. */
      op: "lend";
      lent_to: string;
      lent_on?: string | null;
      due_back?: string | null;
    })
  | (CatalogueNodeCommandBase & { op: "return" })
  | (CatalogueNodeCommandBase & {
      /** Units added, or used when negative. The count stops at 0. */
      op: "change_quantity";
      by: number;
    })
  | (CatalogueNodeCommandBase & {
      op: "add_tags" | "remove_tags";
      tags: string[];
    })
  | (CatalogueNodeCommandBase & {
      op: "set_categories";
      categories: string[];
    })
  | (CatalogueNodeCommandBase & {
      op: "add_category" | "remove_category";
      category: string;
    })
  | (CatalogueNodeCommandBase & {
      op: "set_collections";
      collections: string[];
    })
  | (CatalogueNodeCommandBase & {
      op: "add_to_collection" | "remove_from_collection";
      collection: string;
    })
  | (CatalogueNodeCommandBase & {
      op: "unarchive" | "delete" | "restore_deleted";
    })
  | (CatalogueNodeCommandBase & {
      /** Takes the fitted parts along. */
      op: "archive";
      reason?: LeftAs | null;
    })
  | (CatalogueNodeCommandBase & {
      op: "set_label_marking";
      marking: "unrecorded" | "printed" | "handwritten";
    });

export interface CatalogueCommandResult {
  index: number;
  op: CatalogueCommand["op"];
  node_id: string;
  ref?: string | null;
  changed: boolean;
  summary: string;
  code?: string | null;
  previous_code?: string | null;
  /** `only_if_empty` left another confirmed value alone. */
  kept_confirmed?: boolean;
  /** A confirmed value was removed or overwritten. */
  replaced_confirmed?: boolean;
  /** A suggestion was confirmed, removed or overwritten. */
  replaced_suggestion?: boolean;
}

interface CatalogueCommandNode {
  id: string;
  title: string | null;
  kind_key: string;
  parent_id: string | null;
  version: number;
  /** The version before the batch; null for a record it created. */
  previous_version?: number | null;
  code: string | null;
  is_container: boolean;
  is_part?: boolean;
  record_state: string;
  archived: boolean;
  left_as?: LeftAs | null;
  deleted: boolean;
}

export interface CatalogueCommandReceipt {
  operation_id: string;
  dry_run: boolean;
  applied: boolean;
  results: CatalogueCommandResult[];
  nodes: CatalogueCommandNode[];
}

export interface ReviewProposal {
  id: string;
  node_id: string;
  node_title: string;
  node_kind: string;
  representative_media_id: string | null;
  subject_type:
    | "field"
    | "attribute"
    | "taxon"
    | "tag"
    | "book_binding"
    | "decomposition"
    | "document";
  field_key: string;
  value: unknown;
  unit?: string | null;
  value_type: string;
  value_schema: Record<string, unknown>;
  previous_value: unknown | null;
  source_kind: string;
  confidence: number | null;
  evidence_note: string | null;
  evidence_media: Array<{ id: string; mime_type: string }>;
  created_at: string;
}

export interface RequestRecord {
  id: string;
  title: string | null;
  code: string | null;
  photo_id: string | null;
  place: string | null;
  /** The confirmed count of a lot. */
  quantity: number | null;
}

/** One thing somebody named, and the record an assistant takes it for. */
export interface RequestPart {
  said: string;
  sure: boolean;
  count: number;
  record: RequestRecord;
  others: RequestRecord[];
}

interface RequestPlan {
  summary: string;
  name: string | null;
  place: string | null;
  parts: RequestPart[];
  /** Every other change, in the server's words. */
  also: Array<{ record: RequestRecord | null; what: string }>;
  prepared_by: string | null;
  prepared_at: string | null;
}

export interface CatalogueRequest {
  id: string;
  state: "waiting" | "ready" | "done";
  version: number;
  created_at: string;
  asked_by: string | null;
  record: RequestRecord;
  photo_ids: string[];
  recording_ids: string[];
  /** What was typed and what was heard. */
  words: string;
  arriving: boolean;
  feedback: string | null;
  plan: RequestPlan | null;
  answered_at: string | null;
  can_undo: boolean;
}

export interface CatalogueRequestList {
  items: CatalogueRequest[];
}

export interface ReviewInbox {
  proposals: ReviewProposal[];
  affected_record_count: number;
  /** Every pending suggestion, beyond the page returned. */
  pending_count: number;
  /** Plans for requests that wait for a yes. */
  ready_request_count?: number;
  next_cursor: string | null;
  has_more: boolean;
}

export interface ReviewBatchResult {
  operation_id: string;
  decided: number;
  affected_node_ids: string[];
}

interface DeferredReviewMedia {
  media_asset_id: string;
  mime_type: string;
  role: string;
  position: number;
  content_url: string;
}

interface DeferredReviewProcessingRun {
  run_id: string;
  state: string;
  active: boolean;
  requested_at: string;
  finished_at: string | null;
}

export interface DeferredReviewCapture {
  node_id: string;
  observation_id: string;
  node_title: string;
  node_title_suggested?: boolean;
  node_kind: string;
  node_created_at: string;
  node_version: number;
  observed_at: string | null;
  received_at: string;
  raw_user_text: string | null;
  barcode_value: string | null;
  media: DeferredReviewMedia[];
  processing_run: DeferredReviewProcessingRun | null;
}

export interface DeferredReviewCaptureInbox {
  captures: DeferredReviewCapture[];
}

export type FocusReviewFilter = "later" | "needs_review" | "all_editable";

interface FocusReviewMedia {
  media_asset_id: string;
  mime_type: string;
  byte_size: number;
  width: number | null;
  height: number | null;
  role: string;
  position: number;
  content_url: string;
}

interface FocusReviewProcessingRun {
  run_id: string;
  state: string;
  active: boolean;
  terminal: boolean;
  requested_at: string;
  finished_at: string | null;
}

/**
 * A bounded multi-item suggestion associated with one Focus Review slide.
 * Item fields deliberately remain extensible: processing profiles may add
 * proposal-only hints without changing the Focus queue's cursor contract.
 */
export interface FocusReviewDecompositionProposal {
  id: string;
  evidence_observation_id: string;
  items: Array<Record<string, unknown>>;
  evidence_media_ids: string[];
  confidence: number | null;
  source_kind: string;
  created_at: string;
}

/** Bounded, cursor-paginated projection used only by the Focus Review workspace. */
export interface FocusReviewSlide {
  slide_id: string;
  node_id: string;
  observation_id: string;
  fifo_at: string;
  observed_at: string | null;
  received_at: string;
  node_version: number;
  node_state: string;
  node_kind: string;
  node_title: string;
  /** The title is an unreviewed proposal, shown until one is accepted. */
  node_title_suggested?: boolean;
  node_description: string | null;
  node_description_truncated: boolean;
  node_description_suggested?: boolean;
  node_properties: Record<string, unknown>;
  node_properties_truncated: boolean;
  parent_id: string | null;
  representative_media_id: string | null;
  raw_user_text: string | null;
  raw_user_text_truncated: boolean;
  barcode_value: string | null;
  media: FocusReviewMedia[];
  available_media_count: number;
  available_media_truncated: boolean;
  processing_run?: FocusReviewProcessingRun | null;
  decomposition_proposal: FocusReviewDecompositionProposal | null;
  pending_document_revision_count?: number;
  latest_document_revision_id?: string | null;
  manual_split_allowed: boolean;
}

export interface FocusReviewInbox {
  slides: FocusReviewSlide[];
  next_cursor: string | null;
  /** Every slide in the queue, on the first page only; older servers omit it. */
  total?: number | null;
  /** Requested records with no evidence, from the records endpoint. */
  skipped_node_ids?: string[];
}

export interface FocusReviewEvidenceUploadManifest {
  client_upload_id: string;
  expected_sha256: string;
  expected_size: number;
  mime_type: string;
  node_id: string;
  observation_id: string;
}

export interface FocusReviewEvidenceUploadSession {
  id: string;
  client_upload_id: string;
  ingestion_entry_id: string | null;
  expected_sha256: string;
  expected_size: number;
  committed_size: number;
  mime_type: string;
  status: string;
  expires_at: string;
  upload_url: string | null;
}

export interface NodeProcessResult {
  run_id: string;
  state: string;
  profile_revision_id: string;
  observation_id: string;
  reused: boolean;
}

type ReclassificationState =
  "generating" | "proposed" | "accepted" | "rejected" | "stale" | "failed";

interface ReclassificationEvidenceMedia {
  media_asset_id: string;
  mime_type: string;
  role: string;
  position: number;
  /** Present on list/detail responses once the API can safely expose the media link. */
  content_url?: string;
}

/**
 * The correction envelope deliberately keeps JSON snapshots rather than current
 * catalogue facts. A missing candidate entry means “not addressed”, never “delete”.
 */
export interface NodeReclassificationView {
  id: string;
  node_id: string;
  source_observation_id: string;
  source_processing_run_id: string | null;
  processing_run_id: string;
  profile_revision_id: string;
  state: ReclassificationState;
  correction_note: string | null;
  evidence_media: ReclassificationEvidenceMedia[];
  baseline_node_version: number;
  baseline_snapshot: Record<string, unknown>;
  candidate_snapshot: Record<string, unknown>;
  validation_report: Record<string, unknown>;
  failure_code: string | null;
  failure_detail: string | null;
  version: number;
  created_at: string;
  updated_at: string;
  reused: boolean;
  /** Denormalised display data on enriched list/detail responses. */
  node_title?: string | null;
  node_kind?: string | null;
  representative_media_id?: string | null;
  representative_media_url?: string | null;
}

export interface NodeReclassificationList {
  reclassifications: NodeReclassificationView[];
  total: number;
  next_cursor: string | null;
  has_more: boolean;
}

interface ReclassificationAttributeOverride {
  key: string;
  value: unknown;
  unit?: string | null;
}

export interface ReclassificationDecisionOverrides {
  /** Nullable field values deliberately express a reviewer-selected removal. */
  fields?: Record<string, string | null>;
  attributes?: ReclassificationAttributeOverride[];
  taxonomy_paths?: string[][];
  tags?: string[];
}

export interface NodeLineageResult {
  event_id: string;
  operation_id: string;
  event_type: "split" | "merge" | "crop";
  source_node_ids: string[];
  result_node_ids: string[];
  target_node_id: string | null;
}

export interface ActivityEvent {
  id: string;
  action: string;
  subject_type: string;
  subject_id: string | null;
  detail: Record<string, unknown>;
  occurred_at: string;
}

export interface ActivityFeed {
  events: ActivityEvent[];
  next_before: string | null;
  next_cursor: string | null;
}

export interface OperationalLogEntry {
  sequence: number;
  occurred_at: string;
  level: "info" | "warning" | "error";
  component: string;
  summary: string;
  detail: Record<string, unknown>;
}

export interface OperationalLogFeed {
  entries: OperationalLogEntry[];
  next_before_sequence: number | null;
  scope: "current_api_process";
  retention: "bounded_memory";
}

export interface Job {
  id: string;
  record_type: "outbox_event" | "processing_run";
  kind: string;
  state: string;
  priority: number;
  subject_type: string;
  subject_id: string;
  created_at: string;
  available_at: string | null;
  failure_code: string | null;
  failure_detail: string | null;
  stage_count: number | null;
  latency_ms: number | null;
  estimated_cost: string | null;
  cost_currency: string | null;
  delivery_attempts: number | null;
  retry_generation: number | null;
  current_delivery_attempt_id: string | null;
  retryable: boolean;
  retry_guidance: string | null;
  /** The processing profile behind a run; older servers omit it. */
  profile_name?: string | null;
  execution_mode?: "provider" | "passive" | null;
}

export interface JobList {
  jobs: Job[];
  total: number;
  next_cursor: string | null;
  has_more: boolean;
}

export interface JobSummary {
  /** Runs the worker will do itself: pending, runnable, running or retrying. */
  active: number;
  /** Runs parked until an outside agent claims their work. */
  waiting_external: number;
  oldest_waiting_external_at: string | null;
  failed: number;
  waiting_external_profiles: Array<{
    profile_name: string | null;
    count: number;
    oldest_at: string;
  }>;
}

export interface DeliveryAttempt {
  id: string;
  retry_generation: number;
  attempt_number: number;
  state: string;
  failure_code: string | null;
  failure_detail: string | null;
  claimed_at: string;
  published_at: string | null;
  started_at: string | null;
  heartbeat_at: string | null;
  completed_at: string | null;
}

export interface ProviderBudgetPolicy {
  enforcement_mode: "observe" | "enforce";
  requests_per_minute?: number | null;
  tokens_per_minute?: number | null;
  daily_spend_limit_usd?: string | null;
  monthly_spend_limit_usd?: string | null;
  minimum_cost_reservation_usd: string;
  default_output_token_reservation: number;
  media_token_reservation: number;
  deny_unpriced_when_capped: boolean;
}

export interface ProviderBudgetUsage {
  requests_last_minute: number;
  tokens_last_minute: number;
  spent_today_usd: string;
  spent_month_usd: string;
  remaining_today_usd: string | null;
  remaining_month_usd: string | null;
  active_reservations: number;
  denied_today: number;
  daily_resets_at: string;
  monthly_resets_at: string;
  recent_denials: Array<{
    id: string;
    purpose: string;
    failure_code: string | null;
    failure_detail: string | null;
    reserved_at: string;
  }>;
}

export interface ProviderBudgetView {
  provider_id: string;
  version: number;
  policy: ProviderBudgetPolicy;
  usage: ProviderBudgetUsage;
}

export interface Provider {
  id: string;
  version: number;
  provider_type: string;
  display_name: string;
  base_url: string | null;
  project: string | null;
  location: string | null;
  auth_strategy: string;
  credential_present: boolean;
  transport_settings: Record<string, unknown>;
  budget_policy: ProviderBudgetPolicy;
  privacy_notes: string | null;
  timeout_seconds: number;
  concurrency_limit: number;
  lifecycle_state: string;
  health_state: string;
  last_tested_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface DiscoveredProviderModel {
  provider_model_id: string;
  display_name: string;
  suggested_api_dialect: string | null;
  owned_by: string | null;
  lifecycle_state: string | null;
  metadata: Record<string, unknown>;
  image_policy?: ImagePolicyDescriptor;
}

export interface ModelDiscoveryResult {
  success: boolean;
  detail: string;
  latency_ms: number;
  status_code: number | null;
  models: DiscoveredProviderModel[];
  truncated: boolean;
  diagnostics: Record<string, unknown>;
}

export interface Capability {
  id: string;
  key: string;
  declared_value: unknown;
  observed_value: unknown;
  effective_value: unknown;
  administrator_override: boolean;
  test_status: string;
  last_verified_at: string | null;
  test_detail: Record<string, unknown>;
}

export interface ImagePolicyDescriptor {
  allowed_intents: Array<"native" | "low" | "balanced" | "high">;
  default_intent: "native" | "low" | "balanced" | "high";
  current_intent: "native" | "low" | "balanced" | "high";
  scope: "global" | "per_part" | "provider_native";
  surface: "request" | "runtime" | "native";
  explanation: string;
}

export interface ModelEndpoint {
  id: string;
  version: number;
  connection_id: string;
  provider_model_id: string;
  display_alias: string;
  revision: number;
  api_dialect: string;
  lifecycle_state: string;
  context_limit: number | null;
  output_limit: number | null;
  pricing: Record<string, unknown>;
  rate_limits: Record<string, unknown>;
  reasoning_mapping: Record<string, unknown>;
  default_parameters: Record<string, unknown>;
  image_policy?: ImagePolicyDescriptor;
  capabilities: Capability[];
  activated_at: string | null;
  retired_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ModelPreset {
  key: string;
  display_name: string;
  provider_types: string[];
  provider_model_ids: string[];
  api_dialect: string;
  context_limit: number | null;
  output_limit: number | null;
  capabilities: Record<string, unknown>;
  pricing: Record<string, unknown>;
  rate_limits: Record<string, unknown>;
  reasoning_mapping: Record<string, unknown>;
  default_parameters: Record<string, unknown>;
  image_policy?: ImagePolicyDescriptor;
  evidence: Record<string, unknown>;
}

export interface EmbeddingModelRevision {
  id: string;
  stable_key: string;
  revision: number;
  endpoint_id: string | null;
  endpoint_alias: string | null;
  model_identifier: string;
  modality: "text" | "image" | "multimodal";
  dimensions: number;
  normalized: boolean;
  distance_metric: "cosine" | "inner_product" | "l2";
  license_metadata: Record<string, unknown>;
  lifecycle_state: string;
  test_status: string;
  test_detail: string | null;
  active_generation: number | null;
  build_id: string | null;
  build_status:
    "building" | "serving" | "failed" | "retired" | "superseded" | null;
  build_generation: number | null;
  build_progress_known: boolean;
  expected_nodes: number;
  completed_nodes: number;
  failed_nodes: number;
  build_purged_at: string | null;
  indexed_nodes: number;
  indexed_media: number;
  activated_at: string | null;
  retired_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface RoleRevision {
  id: string;
  revision: number;
  primary_endpoint_id: string;
  fallback_endpoint_ids: string[];
  lifecycle_state: string;
  activated_at: string | null;
  retired_at: string | null;
  created_at: string;
}

export interface ModelRole {
  id: string;
  key: string;
  display_name: string;
  description: string | null;
  revisions: RoleRevision[];
}

export interface TaskContract {
  id: string;
  key: string;
  revision: number;
  display_name: string;
  capability_requirements: Record<string, unknown>;
  privacy_class: string;
}

interface ProfileStage {
  id: string;
  key: string;
  position: number;
  role_revision_id: string | null;
  task_contracts: TaskContract[];
  tool_policy_revision_id: string | null;
  reasoning_preset: string;
  prompt_revision: string;
  schema_revision: string;
  timeout_seconds: number;
  maximum_attempts: number;
  stage_policy: Record<string, unknown>;
}

interface ProcessingProfileRevision {
  execution_mode?: "provider" | "passive";
  id: string;
  revision: number;
  execution_policy: "unified" | "decomposed" | "adaptive";
  /**
   * `suggest` permits reviewable multi-item proposals only. It never splits a
   * record automatically; `off` prevents those proposals from being stored.
   */
  decomposition_policy: "off" | "suggest";
  lifecycle_state: string;
  resource_policy: Record<string, unknown>;
  stages: ProfileStage[];
  activated_at: string | null;
  retired_at: string | null;
  created_at: string;
}

export interface ProcessingProfile {
  id: string;
  key: string;
  display_name: string;
  description: string | null;
  is_capture_default: boolean;
  revisions: ProcessingProfileRevision[];
}

export interface ToolConnection {
  id: string;
  version: number;
  adapter_type: string;
  display_name: string;
  endpoint: string | null;
  credential_present: boolean;
  options: Record<string, unknown>;
  rate_limits: Record<string, unknown>;
  cache_policy: Record<string, unknown>;
  attribution_requirements: string | null;
  privacy_notes: string | null;
  lifecycle_state: string;
  health_state: string;
  last_tested_at: string | null;
}

export interface ToolPolicy {
  id: string;
  stable_key: string;
  revision: number;
  display_name: string;
  maximum_calls: number;
  maximum_wall_time_ms: number;
  maximum_input_bytes: number;
  maximum_output_bytes: number;
  maximum_estimated_cost: string | null;
  permitted_domains: unknown[];
  privacy_rules: Record<string, unknown>;
  lifecycle_state: string;
  grants: Array<{
    tool: { stable_name: string; description: string; privacy_class: string };
    tool_connection_id: string | null;
    execution_mode: string;
  }>;
  activated_at: string | null;
}

export interface PrinterCapability {
  available: boolean;
  default?: number | string | null;
  min?: number | null;
  max?: number | null;
  values?: string[];
}

export interface PrinterModel {
  key: string;
  display_name: string;
  marketing_name: string | null;
  vendor: string;
  android_support: string;
  protocol: { family: string; variant: string | null };
  transport: {
    kind: string;
    chunk_size: number | null;
    delay_ms: number | null;
  };
  geometry: {
    dpi: number;
    head_width_dots: number;
    printable_width_dots: number;
    left_offset_dots: number;
    max_feed_dots: number | null;
  };
  image_pipeline: { encoding: string; formats: string[] };
  capabilities: Record<string, PrinterCapability>;
  media_preset_keys: string[];
  detection_rules: Array<{
    display_name: string | null;
    exact_names: string[];
    prefixes: string[];
    mac_suffixes: string[];
  }>;
}

export interface PrinterMediaPreset {
  key: string;
  name: string;
  description: string | null;
  vendor: string;
  media_type: string;
  shape: string;
  width_mm: number;
  height_mm: number | null;
  rotation: string;
  validation_by_model?: Record<
    string,
    {
      status: "physically_verified" | "manufacturer_listed_calculated" | string;
      note: string;
      source_url: string | null;
    }
  >;
}

export interface PrinterCatalogue {
  schema_version: number;
  catalog_revision: string;
  models: PrinterModel[];
  media_presets: PrinterMediaPreset[];
  stats: Record<string, number>;
}

export interface CustomPrinterMedia {
  id: string;
  stable_key: string;
  display_name: string;
  media_type: "continuous" | "die_cut";
  shape: "rectangle" | "round";
  width_mm: number;
  height_mm: number | null;
  gap_mm: number;
  preferred_rotation: string;
  source_catalog_key: string | null;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface PrinterMediaCatalogue {
  built_in: PrinterMediaPreset[];
  custom: CustomPrinterMedia[];
}

export interface PrintAgent {
  id: string;
  device_id: string;
  display_name: string;
  catalog_revision: string;
  supported_driver_keys: string[];
  capabilities: Record<string, unknown>;
  status: string;
  last_seen_at: string | null;
  revoked_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface LabelTemplateSpecification {
  schema_version: 1;
  layout: "adaptive" | "compact" | "standard" | "large";
  code: {
    format: "qr" | "code128" | "data_matrix" | "none";
    payload: "label_token" | "human_code";
    error_correction: "L" | "M" | "Q" | "H";
    quiet_zone_modules: number;
    minimum_module_dots: number;
    preferred_module_dots: number;
  };
  fields: {
    human_code: boolean;
    code: boolean;
    name: boolean;
    kind: boolean;
    breadcrumb: boolean;
  };
  margins_mm: number;
  orientation: "auto" | "portrait" | "landscape";
}

export interface LabelTemplateRevision {
  id: string;
  stable_key: string;
  revision: number;
  display_name: string;
  layout_family: string;
  specification: LabelTemplateSpecification;
  lifecycle_state: string;
  activated_at: string | null;
  retired_at: string | null;
  created_at: string;
}

export interface PrinterProfile {
  id: string;
  display_name: string;
  catalog_model_key: string;
  catalog_revision: string;
  media_profile_id: string | null;
  catalog_media_key: string | null;
  assigned_agent_id: string | null;
  default_template_key: string;
  default_template_revision: number;
  setting_overrides: Record<string, unknown>;
  version: number;
  lifecycle_state: string;
  last_test_status: string;
  last_tested_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface PrintingPolicy {
  id: string;
  default_profile_id: string | null;
  default_template_key: string;
  default_template_revision: number;
  on_label_create: "ask" | "queue" | "never";
  default_copies: number;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface PrintJob {
  id: string;
  label_id: string | null;
  printer_profile_id: string | null;
  target_agent_id: string | null;
  client_operation_id: string;
  kind: "label" | "test";
  copies: number;
  state: string;
  document_snapshot: Record<string, unknown>;
  template_snapshot: Record<string, unknown>;
  media_snapshot: Record<string, unknown>;
  profile_snapshot: Record<string, unknown>;
  content_sha256: string;
  attempt_count: number;
  printed_at: string | null;
  last_error_code: string | null;
  last_error_detail: string | null;
  created_at: string;
  updated_at: string;
}

/** What a full export would hold, counted with the export's own rules. */
export interface WorkspaceExportSummary {
  records: number;
  archived_records: number;
  evidence: number;
  files: number;
  /** Identical files are stored once, so they count once. */
  file_bytes: number;
}

export type MoneyKey = "purchase_price" | "resale_value";

/** One total: exact decimal strings, the most used currency first. */
export interface ValueSum {
  amounts: { currency: string; amount: string }[];
  records: number;
  estimates: number;
}

interface ValueTotals extends Record<MoneyKey, ValueSum> {
  records: number;
}

export interface ValueGroup extends ValueTotals {
  /** "self" is the chosen place itself, "rest" what belongs to no other row. */
  kind: "group" | "self" | "rest";
  id: string | null;
  name: string | null;
}

interface ValueTrailPart {
  id: string;
  name: string | null;
}

export interface CatalogueValues {
  columns: { key: MoneyKey; name: string }[];
  total: ValueTotals;
  groups: ValueGroup[];
  /** Some records count in several groups, which then add up to more. */
  overlapping: boolean;
  missing: number;
  suggested: number;
  place: ValueTrailPart[];
  category: ValueTrailPart[];
  collection: ValueTrailPart | null;
}

export interface RecordValue {
  amount: string;
  currency: string;
  basis: string;
  as_of: string | null;
}

export interface ValuedRecord extends Record<MoneyKey, RecordValue | null> {
  node_id: string;
  name: string | null;
  kind_key: string;
  kind_name: string;
  code: string | null;
  place: (string | null)[];
  representative_media_id: string | null;
  brand: string | null;
  model: string | null;
  serial_number: string | null;
  purchase_date: string | null;
}

export interface ValuedRecordPage {
  items: ValuedRecord[];
  total: number;
}

export type DueReason = "warranty" | "expiry" | "service" | "loan";

/** One record with a date that needs attention. */
export interface DueItem {
  node_id: string;
  title: string | null;
  kind: { key: string; display_name: string };
  place: string | null;
  representative_media_id: string | null;
  reason: DueReason;
  /** A calendar date, YYYY-MM-DD. */
  due_on: string;
  /** Who has it and since when, for a loan that is due back. */
  lent_to: string | null;
  lent_on: string | null;
  node_revision: number;
}

export interface DueList {
  items: DueItem[];
  total: number;
  overdue: number;
}

/** One record kept in stock or put on the shopping list. */
export interface StockItem {
  node_id: string;
  title: string | null;
  kind: { key: string; display_name: string };
  place: string | null;
  representative_media_id: string | null;
  quantity: number;
  minimum: number | null;
  /** What a person put on the list, whatever the minimum says. */
  to_buy: number | null;
  /** How many to buy now; 0 when there is enough. */
  buy: number;
  node_revision: number;
}

export interface StockList {
  items: StockItem[];
  total: number;
  total_to_buy: number;
}

/** One record somebody else has at the moment. */
export interface LoanItem {
  node_id: string;
  title: string | null;
  kind: { key: string; display_name: string };
  place: string | null;
  representative_media_id: string | null;
  lent_to: string;
  lent_on: string | null;
  due_back: string | null;
  node_revision: number;
}

export interface LoanList {
  items: LoanItem[];
  total: number;
  /** Names used for loans so far, the latest first. */
  borrowers: string[];
}

/** A book's own details, as a link shows them. */
interface SharedBook {
  subtitle: string | null;
  authors: string[];
  publisher: string | null;
  published: string | null;
  isbn: string | null;
}

/** What a link to a record could show; `suggested` parts start ticked. */
export interface ShareOptions {
  title: string | null;
  kind: string;
  description: string | null;
  book: SharedBook | null;
  photos: { id: string; suggested: boolean }[];
  properties: {
    key: string;
    display_name: string;
    value_type: string;
    /** What is shown, word for word; a date is in ISO form. */
    text: string;
    suggested: boolean;
  }[];
}

export interface ShareLinkCreate {
  description: boolean;
  book: boolean;
  photo_ids: string[];
  property_keys: string[];
  days: 1 | 7 | 30 | 90;
}

export interface ShareLink {
  id: string;
  node_id: string;
  title: string | null;
  created_by: string | null;
  created_at: string;
  expires_at: string;
  description: boolean;
  book: boolean;
  photo_count: number;
  property_count: number;
  opened_count: number;
  last_opened_at: string | null;
}

export interface ShareLinkCreated {
  link: ShareLink;
  /** The whole address, which the server cannot show again. */
  url: string;
}

export interface ShareLinkList {
  items: ShareLink[];
}

/** One record as somebody with a link sees it. */
export interface SharedRecord {
  title: string | null;
  kind: string;
  description: string | null;
  book: SharedBook | null;
  photo_count: number;
  properties: { display_name: string; value_type: string; text: string }[];
  expires_at: string;
}

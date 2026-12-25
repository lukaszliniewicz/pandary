package io.github.lukaszliniewicz.pandary.data.local

import androidx.room.ColumnInfo
import androidx.room.Entity
import androidx.room.ForeignKey
import androidx.room.Index
import androidx.room.PrimaryKey

@Entity(
    tableName = "locations",
    indices = [
        Index(value = ["workspace_id", "parent_scope", "normalized_name"], unique = true),
        Index(value = ["short_code"], unique = true),
        Index(value = ["parent_id"]),
        Index(value = ["workspace_id"]),
    ],
)
data class LocationEntity(
    @PrimaryKey val id: String,
    @ColumnInfo(name = "workspace_id") val workspaceId: String? = null,
    @ColumnInfo(name = "parent_id") val parentId: String?,
    @ColumnInfo(name = "parent_scope") val parentScope: String,
    val name: String,
    @ColumnInfo(name = "normalized_name") val normalizedName: String,
    val kind: String,
    @ColumnInfo(name = "marker_strategy") val markerStrategy: String,
    @ColumnInfo(name = "short_code") val shortCode: String,
    @ColumnInfo(name = "created_at") val createdAt: Long,
    @ColumnInfo(name = "updated_at", defaultValue = "0") val updatedAt: Long = createdAt,
    @ColumnInfo(name = "server_version") val serverVersion: Int? = null,
    @ColumnInfo(name = "archived_at") val archivedAt: Long? = null,
    @ColumnInfo(name = "sync_state", defaultValue = "'Pending'") val syncState: String = "Pending",
)

@Entity(
    tableName = "captures",
    indices = [
        Index(value = ["location_id"]),
        Index(value = ["workspace_id"]),
        Index(value = ["workspace_id", "persistence_state"]),
    ],
)
data class CaptureEntity(
    @PrimaryKey val id: String,
    @ColumnInfo(name = "workspace_id") val workspaceId: String? = null,
    @ColumnInfo(name = "location_id") val locationId: String,
    val mode: String,
    val title: String,
    @ColumnInfo(name = "text_note") val textNote: String?,
    @ColumnInfo(name = "photo_path") val photoPath: String?,
    @ColumnInfo(name = "audio_path") val audioPath: String?,
    val quantity: Int?,
    @ColumnInfo(name = "created_at") val createdAt: Long,
    @ColumnInfo(name = "updated_at") val updatedAt: Long,
    @ColumnInfo(name = "sync_state") val syncState: String,
    @ColumnInfo(name = "ingestion_batch_id") val ingestionBatchId: String? = null,
    @ColumnInfo(name = "ingestion_entry_id") val ingestionEntryId: String? = null,
    @ColumnInfo(name = "client_entry_id") val clientEntryId: String? = null,
    @ColumnInfo(name = "observation_id") val observationId: String? = null,
    @ColumnInfo(name = "server_version") val serverVersion: Int? = null,
    @ColumnInfo(name = "archived_at") val archivedAt: Long? = null,
    /** Draft rows are locally durable but must not have sync work or ingestion identities. */
    @ColumnInfo(name = "persistence_state", defaultValue = "'Finalized'")
    val persistenceState: String = "Finalized",
    @ColumnInfo(name = "processing_timing", defaultValue = "'Now'")
    val processingTiming: String = "Now",
    @ColumnInfo(name = "processing_intent", defaultValue = "'default'")
    val processingIntent: String = "default",
    @ColumnInfo(name = "target_node_id") val targetNodeId: String? = null,
    @ColumnInfo(name = "target_node_title") val targetNodeTitle: String? = null,
    @ColumnInfo(name = "target_authority_key") val targetAuthorityKey: String? = null,
)

@Entity(
    tableName = "capture_photos",
    primaryKeys = ["capture_id", "position"],
    foreignKeys = [
        ForeignKey(
            entity = CaptureEntity::class,
            parentColumns = ["id"],
            childColumns = ["capture_id"],
            onDelete = ForeignKey.CASCADE,
        ),
    ],
    indices = [
        Index(value = ["capture_id"]),
        Index(value = ["path"], unique = true),
    ],
)
data class CapturePhotoEntity(
    @ColumnInfo(name = "capture_id") val captureId: String,
    val position: Int,
    val path: String,
)

@Entity(
    tableName = "outbox",
    indices = [
        Index(value = ["aggregate_id"]),
        Index(value = ["created_at"]),
        Index(value = ["workspace_id", "state", "available_at"]),
        Index(value = ["dependency_id"]),
    ],
)
data class OutboxEntity(
    @PrimaryKey val id: String,
    @ColumnInfo(name = "workspace_id") val workspaceId: String? = null,
    @ColumnInfo(name = "aggregate_type", defaultValue = "'unknown'")
    val aggregateType: String = "unknown",
    @ColumnInfo(name = "aggregate_id") val aggregateId: String,
    val operation: String,
    @ColumnInfo(name = "schema_version", defaultValue = "1") val schemaVersion: Int = 1,
    @ColumnInfo(name = "payload_json", defaultValue = "'{}'") val payloadJson: String = "{}",
    @ColumnInfo(name = "dependency_id") val dependencyId: String? = null,
    @ColumnInfo(name = "created_at") val createdAt: Long,
    @ColumnInfo(name = "available_at", defaultValue = "0") val availableAt: Long = createdAt,
    val state: String,
    @ColumnInfo(name = "attempt_count") val attemptCount: Int = 0,
    @ColumnInfo(name = "last_attempt_at") val lastAttemptAt: Long? = null,
    @ColumnInfo(name = "error_code") val errorCode: String? = null,
    @ColumnInfo(name = "last_error") val lastError: String? = null,
    @ColumnInfo(name = "acknowledged_at") val acknowledgedAt: Long? = null,
)

/** A change that will not be sent until somebody looks at it. */
data class OutboxAttention(val id: String, val state: String)

@Entity(
    tableName = "media_uploads",
    foreignKeys = [
        ForeignKey(
            entity = CaptureEntity::class,
            parentColumns = ["id"],
            childColumns = ["capture_id"],
            onDelete = ForeignKey.CASCADE,
        ),
    ],
    indices = [
        Index(value = ["capture_id", "media_kind", "position"], unique = true),
        Index(value = ["workspace_id", "state"]),
        Index(value = ["path"], unique = true),
    ],
)
data class MediaUploadEntity(
    @PrimaryKey val id: String,
    @ColumnInfo(name = "workspace_id") val workspaceId: String? = null,
    @ColumnInfo(name = "capture_id") val captureId: String,
    @ColumnInfo(name = "media_kind") val mediaKind: String,
    val position: Int,
    val path: String,
    @ColumnInfo(name = "mime_type") val mimeType: String,
    val sha256: String? = null,
    @ColumnInfo(name = "byte_size") val byteSize: Long? = null,
    @ColumnInfo(name = "server_upload_id") val serverUploadId: String? = null,
    @ColumnInfo(name = "server_media_id") val serverMediaId: String? = null,
    val state: String = "Pending",
    @ColumnInfo(name = "created_at") val createdAt: Long,
    @ColumnInfo(name = "updated_at") val updatedAt: Long,
)

@Entity(
    tableName = "synced_nodes",
    primaryKeys = ["workspace_id", "id"],
    indices = [
        Index(value = ["workspace_id", "parent_id"]),
        Index(value = ["workspace_id", "record_state"]),
    ],
)
data class SyncedNodeEntity(
    val id: String,
    @ColumnInfo(name = "workspace_id") val workspaceId: String,
    @ColumnInfo(name = "parent_id") val parentId: String?,
    @ColumnInfo(name = "kind_key") val kindKey: String,
    val title: String?,
    @ColumnInfo(name = "record_state") val recordState: String,
    val version: Int,
    @ColumnInfo(name = "representative_media_id") val representativeMediaId: String? = null,
    @ColumnInfo(name = "detail_json") val detailJson: String,
    @ColumnInfo(name = "archived_at") val archivedAt: Long? = null,
    @ColumnInfo(name = "deleted_at") val deletedAt: Long? = null,
    /** Non-null only for an authoritative active server deletion cycle. */
    @ColumnInfo(name = "tombstone_id") val tombstoneId: String? = null,
    @ColumnInfo(name = "tombstone_deletion_version") val tombstoneDeletionVersion: Int? = null,
    @ColumnInfo(name = "tombstone_purge_after") val tombstonePurgeAfter: Long? = null,
    @ColumnInfo(name = "updated_at") val updatedAt: Long,
    /** Independent server revision for the node's virtual collection memberships. */
    @ColumnInfo(name = "collection_membership_version", defaultValue = "0")
    val collectionMembershipVersion: Int = 0,
)

/** A server-governed virtual collection cached for one authority/workspace pair. */
@Entity(
    tableName = "collections",
    primaryKeys = ["authority_key", "workspace_id", "id"],
    indices = [
        Index(value = ["authority_key", "workspace_id", "archived_at"]),
        Index(value = ["authority_key", "workspace_id", "display_name"]),
    ],
)
data class CollectionEntity(
    @ColumnInfo(name = "authority_key") val authorityKey: String,
    @ColumnInfo(name = "workspace_id") val workspaceId: String,
    val id: String,
    @ColumnInfo(name = "display_name") val displayName: String,
    val version: Int,
    @ColumnInfo(name = "archived_at") val archivedAt: Long? = null,
    @ColumnInfo(name = "updated_at") val updatedAt: Long,
)

/** Accepted server membership; never replaced by an unacknowledged local intent. */
@Entity(
    tableName = "node_collection_memberships",
    primaryKeys = ["authority_key", "workspace_id", "node_id", "collection_id"],
    indices = [
        Index(value = ["authority_key", "workspace_id", "node_id"]),
        Index(value = ["authority_key", "workspace_id", "collection_id"]),
    ],
)
data class NodeCollectionMembershipEntity(
    @ColumnInfo(name = "authority_key") val authorityKey: String,
    @ColumnInfo(name = "workspace_id") val workspaceId: String,
    @ColumnInfo(name = "node_id") val nodeId: String,
    @ColumnInfo(name = "collection_id") val collectionId: String,
    @ColumnInfo(name = "collection_name") val collectionName: String,
    @ColumnInfo(name = "collection_archived_at") val collectionArchivedAt: Long? = null,
    @ColumnInfo(name = "accepted_at") val acceptedAt: Long,
)

/** Durable desired set for one node. The accepted projection remains authoritative. */
@Entity(
    tableName = "node_collection_intents",
    primaryKeys = ["authority_key", "workspace_id", "node_id"],
    indices = [
        Index(value = ["authority_key", "workspace_id", "state"]),
        Index(value = ["outbox_id"], unique = true),
    ],
)
data class NodeCollectionIntentEntity(
    @ColumnInfo(name = "authority_key") val authorityKey: String,
    @ColumnInfo(name = "workspace_id") val workspaceId: String,
    @ColumnInfo(name = "node_id") val nodeId: String,
    @ColumnInfo(name = "desired_collection_ids_json") val desiredCollectionIdsJson: String,
    @ColumnInfo(name = "expected_membership_version") val expectedMembershipVersion: Int,
    val state: String = "Pending",
    @ColumnInfo(name = "outbox_id") val outboxId: String,
    @ColumnInfo(name = "last_error") val lastError: String? = null,
    @ColumnInfo(name = "updated_at") val updatedAt: Long,
)

/**
 * Current server attribute definitions, isolated by workspace and stable key. The
 * server only exposes active revisions here; a successful refresh replaces this
 * workspace's complete active set atomically.
 */
@Entity(
    tableName = "attribute_definitions",
    primaryKeys = ["workspace_id", "stable_key"],
    indices = [
        Index(value = ["workspace_id", "display_priority", "display_name"]),
    ],
)
data class AttributeDefinitionEntity(
    @ColumnInfo(name = "workspace_id") val workspaceId: String,
    @ColumnInfo(name = "stable_key") val stableKey: String,
    @ColumnInfo(name = "definition_id") val definitionId: String,
    val revision: Int,
    @ColumnInfo(name = "display_name") val displayName: String,
    @ColumnInfo(name = "value_type") val valueType: String,
    @ColumnInfo(name = "value_schema_json") val valueSchemaJson: String,
    val facetable: Boolean,
    val searchable: Boolean,
    @ColumnInfo(name = "display_priority") val displayPriority: Int,
    @ColumnInfo(name = "search_weight") val searchWeight: Double,
    @ColumnInfo(name = "applicable_kind_keys_json") val applicableKindKeysJson: String,
    @ColumnInfo(name = "is_system") val isSystem: Boolean,
    @ColumnInfo(name = "retired_at") val retiredAt: String?,
    @ColumnInfo(name = "mutation_pin_supported") val mutationPinSupported: Boolean,
)

/**
 * A workspace-scoped cache of an exact server processing run.  Outbox rows describe
 * whether this phone delivered a request; this table records the server's independent
 * queued/running/terminal state across process death and workspace changes.
 */
@Entity(
    tableName = "processing_runs",
    indices = [
        Index(value = ["workspace_id", "node_id", "updated_at"]),
        Index(value = ["workspace_id", "source_operation_id"], unique = true),
    ],
)
data class ProcessingRunEntity(
    @PrimaryKey val id: String,
    @ColumnInfo(name = "workspace_id") val workspaceId: String,
    @ColumnInfo(name = "node_id") val nodeId: String,
    @ColumnInfo(name = "observation_id") val observationId: String,
    @ColumnInfo(name = "profile_revision_id") val profileRevisionId: String,
    val state: String,
    @ColumnInfo(name = "failure_code") val failureCode: String? = null,
    @ColumnInfo(name = "failure_detail") val failureDetail: String? = null,
    @ColumnInfo(
        name = "retry_idempotency_supported",
    ) val retryIdempotencySupported: Boolean = false,
    @ColumnInfo(name = "source_operation_id") val sourceOperationId: String? = null,
    @ColumnInfo(name = "requested_at") val requestedAt: Long,
    @ColumnInfo(name = "started_at") val startedAt: Long? = null,
    @ColumnInfo(name = "completed_at") val completedAt: Long? = null,
    @ColumnInfo(name = "updated_at") val updatedAt: Long,
)

/**
 * A durable, workspace-scoped correction envelope. Delivery lives in outbox; this
 * row records the server's independent generation/review state and exact response.
 */
@Entity(
    tableName = "node_reclassifications",
    indices = [
        Index(value = ["workspace_id", "node_id", "updated_at"]),
        Index(value = ["workspace_id", "source_operation_id"], unique = true),
    ],
)
data class NodeReclassificationEntity(
    @PrimaryKey val id: String,
    @ColumnInfo(name = "workspace_id") val workspaceId: String,
    @ColumnInfo(name = "node_id") val nodeId: String,
    @ColumnInfo(name = "source_observation_id") val sourceObservationId: String,
    @ColumnInfo(name = "processing_run_id") val processingRunId: String,
    val state: String,
    @ColumnInfo(name = "correction_note") val correctionNote: String? = null,
    @ColumnInfo(name = "failure_code") val failureCode: String? = null,
    @ColumnInfo(name = "failure_detail") val failureDetail: String? = null,
    val version: Int,
    @ColumnInfo(name = "source_operation_id") val sourceOperationId: String? = null,
    @ColumnInfo(name = "detail_json") val detailJson: String,
    @ColumnInfo(name = "created_at") val createdAt: Long,
    @ColumnInfo(name = "updated_at") val updatedAt: Long,
)

@Entity(
    tableName = "sync_change_events",
    indices = [
        Index(value = ["workspace_id", "created_at"]),
        Index(value = ["workspace_id", "entity_id"]),
    ],
)
data class SyncChangeEntity(
    @PrimaryKey val id: String,
    @ColumnInfo(name = "workspace_id") val workspaceId: String,
    @ColumnInfo(name = "entity_type") val entityType: String,
    @ColumnInfo(name = "entity_id") val entityId: String,
    val operation: String,
    @ColumnInfo(name = "entity_version") val entityVersion: Int?,
    @ColumnInfo(name = "changed_fields_json") val changedFieldsJson: String,
    @ColumnInfo(name = "operation_id") val operationId: String?,
    @ColumnInfo(name = "created_at") val createdAt: Long,
    @ColumnInfo(name = "applied_at") val appliedAt: Long,
)

@Entity(tableName = "app_settings")
data class SettingEntity(@PrimaryKey val key: String, val value: String)

/**
 * Last successful read-only server category metadata for one authenticated authority
 * and workspace. It is cleared on sign-out and is never an offline authoring cache.
 */
@Entity(
    tableName = "category_cache",
    primaryKeys = ["authority_key", "workspace_id", "id"],
    indices = [
        Index(value = ["authority_key", "workspace_id", "sort_order"]),
    ],
)
data class CategoryCacheEntity(
    @ColumnInfo(name = "authority_key") val authorityKey: String,
    @ColumnInfo(name = "workspace_id") val workspaceId: String,
    val id: String,
    @ColumnInfo(name = "parent_id") val parentId: String?,
    @ColumnInfo(name = "stable_key") val stableKey: String,
    @ColumnInfo(name = "display_name") val displayName: String,
    @ColumnInfo(name = "full_path_json") val fullPathJson: String,
    val revision: Int,
    @ColumnInfo(name = "sort_order") val sortOrder: Int,
    @ColumnInfo(name = "archived_at") val archivedAt: String?,
    val origin: String,
    @ColumnInfo(name = "governance_state") val governanceState: String,
)

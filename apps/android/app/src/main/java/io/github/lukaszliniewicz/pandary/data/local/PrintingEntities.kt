package io.github.lukaszliniewicz.pandary.data.local

import androidx.room.ColumnInfo
import androidx.room.Entity
import androidx.room.ForeignKey
import androidx.room.Index
import androidx.room.PrimaryKey

@Entity(
    tableName = "printer_media_profiles",
    indices = [
        Index(value = ["workspace_id", "id"], unique = true),
        Index(value = ["workspace_id", "stable_key"], unique = true),
    ],
)
data class PrinterMediaEntity(
    @PrimaryKey val id: String,
    @ColumnInfo(name = "workspace_id") val workspaceId: String,
    @ColumnInfo(name = "stable_key") val stableKey: String,
    @ColumnInfo(name = "display_name") val displayName: String,
    @ColumnInfo(name = "media_type") val mediaType: String,
    val shape: String,
    @ColumnInfo(name = "width_mm") val widthMm: Double,
    @ColumnInfo(name = "height_mm") val heightMm: Double?,
    @ColumnInfo(name = "gap_mm") val gapMm: Double,
    @ColumnInfo(name = "preferred_rotation") val preferredRotation: String,
    @ColumnInfo(name = "source_catalog_key") val sourceCatalogKey: String?,
    @ColumnInfo(name = "archived_at") val archivedAt: Long?,
    @ColumnInfo(name = "sync_state") val syncState: String,
    @ColumnInfo(name = "updated_at") val updatedAt: Long,
)

@Entity(
    tableName = "label_template_revisions",
    indices = [Index(value = ["workspace_id", "stable_key", "revision"], unique = true)],
)
data class LabelTemplateEntity(
    @PrimaryKey val id: String,
    @ColumnInfo(name = "workspace_id") val workspaceId: String,
    @ColumnInfo(name = "stable_key") val stableKey: String,
    val revision: Int,
    @ColumnInfo(name = "display_name") val displayName: String,
    @ColumnInfo(name = "layout_family") val layoutFamily: String,
    @ColumnInfo(name = "specification_json") val specificationJson: String,
    @ColumnInfo(name = "lifecycle_state") val lifecycleState: String,
    @ColumnInfo(name = "sync_state") val syncState: String,
    @ColumnInfo(name = "created_at") val createdAt: Long,
)

@Entity(
    tableName = "print_agents",
    indices = [
        Index(value = ["workspace_id", "id"], unique = true),
        Index(value = ["workspace_id", "device_id"], unique = true),
    ],
)
data class PrintAgentEntity(
    @PrimaryKey val id: String,
    @ColumnInfo(name = "workspace_id") val workspaceId: String,
    @ColumnInfo(name = "device_id") val deviceId: String,
    @ColumnInfo(name = "display_name") val displayName: String,
    @ColumnInfo(name = "catalog_revision") val catalogRevision: String,
    @ColumnInfo(name = "supported_driver_keys_json") val supportedDriverKeysJson: String,
    @ColumnInfo(name = "capabilities_json") val capabilitiesJson: String,
    val status: String,
    @ColumnInfo(name = "last_seen_at") val lastSeenAt: Long?,
    @ColumnInfo(name = "sync_state") val syncState: String,
)

@Entity(
    tableName = "printer_profiles",
    foreignKeys = [
        ForeignKey(
            entity = PrinterMediaEntity::class,
            parentColumns = ["workspace_id", "id"],
            childColumns = ["workspace_id", "media_profile_id"],
            onDelete = ForeignKey.NO_ACTION,
        ),
        ForeignKey(
            entity = PrintAgentEntity::class,
            parentColumns = ["workspace_id", "id"],
            childColumns = ["workspace_id", "assigned_agent_id"],
            onDelete = ForeignKey.NO_ACTION,
        ),
    ],
    indices = [
        Index(value = ["workspace_id", "id"], unique = true),
        Index(value = ["media_profile_id"]),
        Index(value = ["assigned_agent_id"]),
        Index(value = ["workspace_id", "media_profile_id"]),
        Index(value = ["workspace_id", "assigned_agent_id"]),
    ],
)
data class PrinterProfileEntity(
    @PrimaryKey val id: String,
    @ColumnInfo(name = "workspace_id") val workspaceId: String,
    @ColumnInfo(name = "display_name") val displayName: String,
    @ColumnInfo(name = "catalog_model_key") val catalogModelKey: String,
    @ColumnInfo(name = "catalog_revision") val catalogRevision: String,
    @ColumnInfo(name = "media_profile_id") val mediaProfileId: String?,
    @ColumnInfo(name = "catalog_media_key") val catalogMediaKey: String?,
    @ColumnInfo(name = "assigned_agent_id") val assignedAgentId: String?,
    @ColumnInfo(name = "default_template_key") val defaultTemplateKey: String,
    @ColumnInfo(name = "default_template_revision") val defaultTemplateRevision: Int,
    @ColumnInfo(name = "setting_overrides_json") val settingOverridesJson: String,
    val version: Int,
    @ColumnInfo(name = "lifecycle_state") val lifecycleState: String,
    @ColumnInfo(name = "last_test_status") val lastTestStatus: String,
    @ColumnInfo(name = "last_tested_at") val lastTestedAt: Long?,
    @ColumnInfo(name = "simulation_only") val simulationOnly: Boolean,
    @ColumnInfo(name = "sync_state") val syncState: String,
    @ColumnInfo(name = "created_at") val createdAt: Long,
    @ColumnInfo(name = "updated_at") val updatedAt: Long,
)

@Entity(
    tableName = "printer_bindings",
    foreignKeys = [
        ForeignKey(
            entity = PrinterProfileEntity::class,
            parentColumns = ["workspace_id", "id"],
            childColumns = ["workspace_id", "profile_id"],
            onDelete = ForeignKey.NO_ACTION,
        ),
    ],
    indices = [
        Index(value = ["profile_id"]),
        Index(value = ["workspace_id", "device_address"], unique = true),
        Index(value = ["workspace_id", "profile_id"], unique = true),
    ],
)
data class PrinterBindingEntity(
    @PrimaryKey val id: String,
    @ColumnInfo(name = "workspace_id") val workspaceId: String,
    @ColumnInfo(name = "profile_id") val profileId: String?,
    val transport: String,
    @ColumnInfo(name = "device_address") val deviceAddress: String,
    @ColumnInfo(name = "display_name") val displayName: String?,
    @ColumnInfo(name = "association_id") val associationId: Int?,
    @ColumnInfo(name = "bond_state") val bondState: Int,
    @ColumnInfo(name = "lifecycle_state") val lifecycleState: String,
    @ColumnInfo(name = "inspection_status") val inspectionStatus: String,
    @ColumnInfo(name = "diagnostic_json") val diagnosticJson: String?,
    @ColumnInfo(name = "candidate_model_keys_json") val candidateModelKeysJson: String,
    @ColumnInfo(name = "last_error") val lastError: String?,
    @ColumnInfo(name = "last_seen_at") val lastSeenAt: Long?,
    @ColumnInfo(name = "created_at") val createdAt: Long,
    @ColumnInfo(name = "updated_at") val updatedAt: Long,
)

@Entity(
    tableName = "labels",
    indices = [
        Index(value = ["workspace_id", "id"], unique = true),
        Index(value = ["workspace_id", "token"], unique = true),
        Index(value = ["workspace_id", "human_code"], unique = true),
        Index(value = ["workspace_id", "node_id", "status"]),
    ],
)
data class LabelEntity(
    @PrimaryKey val id: String,
    @ColumnInfo(name = "workspace_id") val workspaceId: String,
    @ColumnInfo(name = "node_id") val nodeId: String?,
    val token: String,
    @ColumnInfo(name = "human_code") val humanCode: String,
    val payload: String,
    @ColumnInfo(name = "payload_version") val payloadVersion: Int,
    @ColumnInfo(name = "template_revision") val templateRevision: String,
    val status: String,
    @ColumnInfo(name = "sync_state") val syncState: String,
    @ColumnInfo(name = "created_at") val createdAt: Long,
    @ColumnInfo(name = "revoked_at") val revokedAt: Long?,
)

@Entity(
    tableName = "print_jobs",
    foreignKeys = [
        ForeignKey(
            entity = LabelEntity::class,
            parentColumns = ["workspace_id", "id"],
            childColumns = ["workspace_id", "label_id"],
            onDelete = ForeignKey.NO_ACTION,
        ),
        ForeignKey(
            entity = PrinterProfileEntity::class,
            parentColumns = ["workspace_id", "id"],
            childColumns = ["workspace_id", "printer_profile_id"],
            onDelete = ForeignKey.NO_ACTION,
        ),
    ],
    indices = [
        Index(value = ["workspace_id", "id"], unique = true),
        Index(value = ["label_id"]),
        Index(value = ["printer_profile_id"]),
        Index(value = ["workspace_id", "label_id"]),
        Index(value = ["workspace_id", "printer_profile_id"]),
        Index(value = ["workspace_id", "state", "created_at"]),
        Index(value = ["workspace_id", "client_operation_id"], unique = true),
        Index(value = ["workspace_id", "server_id"], unique = true),
    ],
)
data class PrintJobEntity(
    @PrimaryKey val id: String,
    @ColumnInfo(name = "workspace_id") val workspaceId: String,
    @ColumnInfo(name = "server_id") val serverId: String?,
    @ColumnInfo(name = "label_id") val labelId: String?,
    @ColumnInfo(name = "printer_profile_id") val printerProfileId: String?,
    @ColumnInfo(name = "client_operation_id") val clientOperationId: String,
    val kind: String,
    val copies: Int,
    val state: String,
    @ColumnInfo(name = "document_snapshot_json") val documentSnapshotJson: String,
    @ColumnInfo(name = "template_snapshot_json") val templateSnapshotJson: String,
    @ColumnInfo(name = "media_snapshot_json") val mediaSnapshotJson: String,
    @ColumnInfo(name = "profile_snapshot_json") val profileSnapshotJson: String,
    @ColumnInfo(name = "content_sha256") val contentSha256: String,
    @ColumnInfo(name = "attempt_count") val attemptCount: Int,
    @ColumnInfo(name = "lease_token") val leaseToken: String?,
    @ColumnInfo(name = "lease_expires_at") val leaseExpiresAt: Long?,
    @ColumnInfo(name = "printed_at") val printedAt: Long?,
    @ColumnInfo(name = "last_error_code") val lastErrorCode: String?,
    @ColumnInfo(name = "last_error_detail") val lastErrorDetail: String?,
    @ColumnInfo(name = "sync_state") val syncState: String,
    @ColumnInfo(name = "created_at") val createdAt: Long,
    @ColumnInfo(name = "updated_at") val updatedAt: Long,
)

@Entity(
    tableName = "print_attempts",
    foreignKeys = [
        ForeignKey(
            entity = PrintJobEntity::class,
            parentColumns = ["workspace_id", "id"],
            childColumns = ["workspace_id", "job_id"],
            onDelete = ForeignKey.CASCADE,
        ),
    ],
    indices = [
        Index(value = ["job_id"]),
        Index(value = ["workspace_id", "job_id", "sequence"], unique = true),
        Index(value = ["workspace_id", "job_id"]),
    ],
)
data class PrintAttemptEntity(
    @PrimaryKey val id: String,
    @ColumnInfo(name = "workspace_id") val workspaceId: String,
    @ColumnInfo(name = "job_id") val jobId: String,
    val sequence: Int,
    val state: String,
    @ColumnInfo(name = "driver_key") val driverKey: String,
    @ColumnInfo(name = "driver_version") val driverVersion: String,
    @ColumnInfo(name = "started_at") val startedAt: Long,
    @ColumnInfo(name = "finished_at") val finishedAt: Long?,
    @ColumnInfo(name = "bytes_sent") val bytesSent: Int,
    @ColumnInfo(name = "completion_confidence") val completionConfidence: String,
    @ColumnInfo(name = "error_code") val errorCode: String?,
    @ColumnInfo(name = "error_detail") val errorDetail: String?,
    @ColumnInfo(name = "diagnostics_json") val diagnosticsJson: String,
)

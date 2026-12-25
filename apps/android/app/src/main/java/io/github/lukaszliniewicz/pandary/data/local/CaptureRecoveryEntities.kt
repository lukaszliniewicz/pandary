package io.github.lukaszliniewicz.pandary.data.local

import androidx.room.ColumnInfo
import androidx.room.Entity
import androidx.room.ForeignKey
import androidx.room.Index
import androidx.room.PrimaryKey

/**
 * An immutable, local plan for copying one finalized capture into another
 * workspace.  This is deliberately not an outbox row: the eventual target
 * operation is created only after the user accepts the plan and the server
 * contract for recovery is available.
 */
@Entity(
    tableName = "capture_recovery_plans",
    indices = [
        Index(
            value = ["target_workspace_id", "source_workspace_id", "source_capture_id"],
            unique = true,
        ),
        Index(value = ["target_workspace_id", "state", "created_at"]),
    ],
)
data class CaptureRecoveryPlanEntity(
    @PrimaryKey val id: String,
    @ColumnInfo(name = "target_workspace_id") val targetWorkspaceId: String,
    @ColumnInfo(name = "target_location_id") val targetLocationId: String,
    @ColumnInfo(name = "source_workspace_id") val sourceWorkspaceId: String,
    @ColumnInfo(name = "source_capture_id") val sourceCaptureId: String,
    @ColumnInfo(name = "source_location_id") val sourceLocationId: String,
    @ColumnInfo(name = "source_mode") val sourceMode: String,
    @ColumnInfo(name = "source_title") val sourceTitle: String,
    @ColumnInfo(name = "source_text_note") val sourceTextNote: String?,
    @ColumnInfo(name = "source_quantity") val sourceQuantity: Int?,
    @ColumnInfo(name = "source_created_at") val sourceCreatedAt: Long,
    @ColumnInfo(name = "source_manifest_sha256") val sourceManifestSha256: String,
    @ColumnInfo(name = "target_batch_id") val targetBatchId: String,
    @ColumnInfo(name = "target_client_operation_id") val targetClientOperationId: String,
    @ColumnInfo(name = "target_entry_id") val targetEntryId: String,
    @ColumnInfo(name = "target_client_entry_id") val targetClientEntryId: String,
    @ColumnInfo(name = "target_node_id") val targetNodeId: String,
    @ColumnInfo(name = "target_observation_id") val targetObservationId: String,
    @ColumnInfo(name = "processing_intent") val processingIntent: String,
    val state: String,
    @ColumnInfo(name = "created_at") val createdAt: Long,
    @ColumnInfo(name = "updated_at") val updatedAt: Long,
)

/**
 * The exact source media manifest captured during recovery preflight.  The
 * source path is intentionally kept only here, in this app-private table; it
 * is never part of a queue projection or the eventual server payload.
 */
@Entity(
    tableName = "capture_recovery_media",
    foreignKeys = [
        ForeignKey(
            entity = CaptureRecoveryPlanEntity::class,
            parentColumns = ["id"],
            childColumns = ["plan_id"],
            onDelete = ForeignKey.CASCADE,
        ),
    ],
    indices = [
        Index(value = ["plan_id", "media_kind", "position"], unique = true),
        Index(value = ["plan_id"]),
        Index(value = ["client_upload_id"], unique = true),
    ],
)
data class CaptureRecoveryMediaEntity(
    @PrimaryKey val id: String,
    @ColumnInfo(name = "plan_id") val planId: String,
    @ColumnInfo(name = "source_media_id") val sourceMediaId: String,
    @ColumnInfo(name = "client_upload_id") val clientUploadId: String,
    @ColumnInfo(name = "media_kind") val mediaKind: String,
    val position: Int,
    @ColumnInfo(name = "source_path") val sourcePath: String,
    @ColumnInfo(name = "mime_type") val mimeType: String,
    val sha256: String,
    @ColumnInfo(name = "byte_size") val byteSize: Long,
    @ColumnInfo(name = "created_at") val createdAt: Long,
)

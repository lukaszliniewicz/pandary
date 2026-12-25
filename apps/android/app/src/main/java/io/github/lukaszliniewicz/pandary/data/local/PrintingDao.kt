package io.github.lukaszliniewicz.pandary.data.local

import androidx.room.Dao
import androidx.room.Query
import androidx.room.Upsert
import kotlinx.coroutines.flow.Flow

@Dao
interface PrintingDao {
    @Query(
        "SELECT * FROM printer_profiles WHERE workspace_id = :workspaceId " +
            "ORDER BY lifecycle_state, display_name",
    )
    fun observePrinterProfiles(workspaceId: String): Flow<List<PrinterProfileEntity>>

    @Query(
        "SELECT * FROM label_template_revisions WHERE workspace_id = :workspaceId " +
            "ORDER BY stable_key, revision DESC",
    )
    fun observeLabelTemplates(workspaceId: String): Flow<List<LabelTemplateEntity>>

    @Query("SELECT * FROM print_agents WHERE workspace_id = :workspaceId ORDER BY display_name")
    fun observePrintAgents(workspaceId: String): Flow<List<PrintAgentEntity>>

    @Query(
        "SELECT * FROM printer_bindings WHERE workspace_id = :workspaceId " +
            "AND lifecycle_state = 'active' ORDER BY created_at",
    )
    fun observePrinterBindings(workspaceId: String): Flow<List<PrinterBindingEntity>>

    @Query("SELECT * FROM print_jobs WHERE workspace_id = :workspaceId ORDER BY created_at DESC")
    fun observePrintJobs(workspaceId: String): Flow<List<PrintJobEntity>>

    @Query(
        "SELECT * FROM print_attempts WHERE workspace_id = :workspaceId ORDER BY started_at DESC",
    )
    fun observePrintAttempts(workspaceId: String): Flow<List<PrintAttemptEntity>>

    @Query(
        "SELECT * FROM app_settings WHERE `key` = 'printing/' || :workspaceId || '/' || :baseKey " +
            "LIMIT 1",
    )
    fun observePrintSetting(workspaceId: String, baseKey: String): Flow<SettingEntity?>

    @Query("SELECT * FROM locations WHERE workspace_id = :workspaceId AND id = :id LIMIT 1")
    suspend fun getLocation(workspaceId: String, id: String): LocationEntity?

    @Query(
        "SELECT * FROM locations WHERE workspace_id = :workspaceId " +
            "AND marker_strategy = 'PrintLabel'",
    )
    suspend fun getLocationsNeedingLabels(workspaceId: String): List<LocationEntity>

    @Query(
        "SELECT * FROM labels WHERE workspace_id = :workspaceId AND node_id = :nodeId " +
            "AND status = 'active' LIMIT 1",
    )
    suspend fun getActiveLabel(workspaceId: String, nodeId: String): LabelEntity?

    @Query(
        "UPDATE labels SET status = 'revoked', revoked_at = :revokedAt " +
            "WHERE workspace_id = :workspaceId AND node_id = :nodeId AND status = 'active' " +
            "AND id != :retainedId",
    )
    suspend fun revokeOtherActiveLabels(
        workspaceId: String,
        nodeId: String,
        retainedId: String,
        revokedAt: Long,
    )

    @Query(
        "SELECT * FROM labels WHERE workspace_id = :workspaceId AND token = :token " +
            "AND status = 'active' LIMIT 1",
    )
    suspend fun getActiveLabelByToken(workspaceId: String, token: String): LabelEntity?

    @Query(
        "SELECT * FROM labels WHERE workspace_id = :workspaceId AND human_code = :humanCode " +
            "AND status = 'active' LIMIT 1",
    )
    suspend fun getActiveLabelByHumanCode(workspaceId: String, humanCode: String): LabelEntity?

    @Query("SELECT * FROM labels WHERE workspace_id = :workspaceId AND id = :id LIMIT 1")
    suspend fun getLabel(workspaceId: String, id: String): LabelEntity?

    @Query(
        "SELECT * FROM printer_profiles WHERE workspace_id = :workspaceId AND id = :id LIMIT 1",
    )
    suspend fun getPrinterProfile(workspaceId: String, id: String): PrinterProfileEntity?

    @Query("SELECT * FROM printer_profiles WHERE workspace_id = :workspaceId ORDER BY created_at")
    suspend fun getPrinterProfiles(workspaceId: String): List<PrinterProfileEntity>

    @Query("SELECT * FROM print_agents WHERE workspace_id = :workspaceId AND id = :id LIMIT 1")
    suspend fun getPrintAgent(workspaceId: String, id: String): PrintAgentEntity?

    @Query(
        "SELECT * FROM printer_bindings WHERE workspace_id = :workspaceId AND id = :id LIMIT 1",
    )
    suspend fun getPrinterBinding(workspaceId: String, id: String): PrinterBindingEntity?

    @Query(
        "SELECT * FROM printer_bindings WHERE workspace_id = :workspaceId " +
            "AND device_address = :address LIMIT 1",
    )
    suspend fun getPrinterBindingByAddress(
        workspaceId: String,
        address: String,
    ): PrinterBindingEntity?

    @Query(
        "SELECT * FROM printer_bindings WHERE workspace_id = :workspaceId " +
            "AND profile_id = :profileId LIMIT 1",
    )
    suspend fun getPrinterBindingForProfile(
        workspaceId: String,
        profileId: String,
    ): PrinterBindingEntity?

    @Query(
        "SELECT * FROM printer_profiles WHERE workspace_id = :workspaceId " +
            "AND lifecycle_state = 'active' ORDER BY created_at LIMIT 1",
    )
    suspend fun getFirstActivePrinterProfile(workspaceId: String): PrinterProfileEntity?

    @Query(
        "SELECT * FROM label_template_revisions WHERE workspace_id = :workspaceId " +
            "AND stable_key = :stableKey AND revision = :revision LIMIT 1",
    )
    suspend fun getLabelTemplate(
        workspaceId: String,
        stableKey: String,
        revision: Int,
    ): LabelTemplateEntity?

    @Query(
        "SELECT * FROM printer_media_profiles WHERE workspace_id = :workspaceId AND id = :id LIMIT 1",
    )
    suspend fun getPrinterMedia(workspaceId: String, id: String): PrinterMediaEntity?

    @Query("SELECT * FROM print_jobs WHERE workspace_id = :workspaceId AND id = :id LIMIT 1")
    suspend fun getPrintJob(workspaceId: String, id: String): PrintJobEntity?

    @Query(
        "SELECT * FROM print_jobs WHERE workspace_id = :workspaceId AND server_id = :serverId " +
            "LIMIT 1",
    )
    suspend fun getPrintJobByServerId(workspaceId: String, serverId: String): PrintJobEntity?

    @Query(
        "SELECT * FROM print_jobs WHERE workspace_id = :workspaceId " +
            "AND client_operation_id = :operationId LIMIT 1",
    )
    suspend fun getPrintJobByClientOperationId(
        workspaceId: String,
        operationId: String,
    ): PrintJobEntity?

    @Query(
        "SELECT id FROM print_jobs WHERE workspace_id = :workspaceId AND label_id = :labelId " +
            "ORDER BY created_at DESC LIMIT 1",
    )
    suspend fun getLatestPrintJobIdForLabel(workspaceId: String, labelId: String): String?

    @Query(
        "SELECT * FROM print_attempts WHERE workspace_id = :workspaceId AND id = :id LIMIT 1",
    )
    suspend fun getPrintAttempt(workspaceId: String, id: String): PrintAttemptEntity?

    @Query(
        "SELECT * FROM print_attempts WHERE workspace_id = :workspaceId AND job_id = :jobId " +
            "ORDER BY sequence",
    )
    suspend fun getPrintAttemptsForJob(
        workspaceId: String,
        jobId: String,
    ): List<PrintAttemptEntity>

    @Query(
        "SELECT * FROM print_jobs WHERE workspace_id = :workspaceId " +
            "AND state = 'waiting_for_printer' ORDER BY created_at",
    )
    suspend fun getWaitingPrintJobs(workspaceId: String): List<PrintJobEntity>

    @Query(
        "SELECT * FROM print_jobs WHERE workspace_id = :workspaceId AND server_id IS NOT NULL " +
            "AND lease_token IS NOT NULL ORDER BY created_at",
    )
    suspend fun getLeasedRemotePrintJobs(workspaceId: String): List<PrintJobEntity>

    @Query(
        "UPDATE print_jobs SET state = 'outcome_unknown', " +
            "last_error_code = 'interrupted_after_start', " +
            "last_error_detail = :detail, " +
            "updated_at = :updatedAt WHERE workspace_id = :workspaceId " +
            "AND state IN ('connecting', 'sending', 'awaiting_completion')",
    )
    suspend fun markInterruptedPrintJobsUnknown(
        workspaceId: String,
        updatedAt: Long,
        detail: String,
    ): Int

    @Query(
        "UPDATE print_attempts SET state = 'outcome_unknown', finished_at = :finishedAt, " +
            "completion_confidence = 'unknown', error_code = 'interrupted_after_start', " +
            "error_detail = 'The app stopped while this physical attempt was active.' " +
            "WHERE workspace_id = :workspaceId AND state = 'started'",
    )
    suspend fun markInterruptedPrintAttemptsUnknown(workspaceId: String, finishedAt: Long): Int

    @Query(
        "SELECT * FROM app_settings WHERE `key` = 'printing/' || :workspaceId || '/' || :baseKey " +
            "LIMIT 1",
    )
    suspend fun getPrintSetting(workspaceId: String, baseKey: String): SettingEntity?

    /**
     * This is the only printing value intentionally shared by every workspace:
     * it identifies the physical Android installation while registering agents.
     */
    @Query("SELECT value FROM app_settings WHERE `key` = 'printing_device_id' LIMIT 1")
    suspend fun getInstallationPrintDeviceId(): String?

    @Upsert
    suspend fun upsertPrinterMedia(value: PrinterMediaEntity)

    @Upsert
    suspend fun upsertLabelTemplate(value: LabelTemplateEntity)

    @Upsert
    suspend fun upsertPrintAgent(value: PrintAgentEntity)

    @Upsert
    suspend fun upsertPrinterProfile(value: PrinterProfileEntity)

    @Upsert
    suspend fun upsertPrinterBinding(value: PrinterBindingEntity)

    @Query(
        "UPDATE printer_bindings SET profile_id = NULL, updated_at = :updatedAt " +
            "WHERE workspace_id = :workspaceId AND profile_id = :profileId",
    )
    suspend fun clearPrinterBindingForProfile(
        workspaceId: String,
        profileId: String,
        updatedAt: Long,
    )

    @Query("DELETE FROM printer_bindings WHERE workspace_id = :workspaceId AND id = :id")
    suspend fun deletePrinterBinding(workspaceId: String, id: String)

    @Upsert
    suspend fun upsertLabel(value: LabelEntity)

    @Upsert
    suspend fun upsertPrintJob(value: PrintJobEntity)

    @Upsert
    suspend fun upsertPrintAttempt(value: PrintAttemptEntity)

    @Query("DELETE FROM app_settings WHERE `key` = 'printing/' || :workspaceId || '/' || :baseKey")
    suspend fun deletePrintSetting(workspaceId: String, baseKey: String)

    @Query(
        "INSERT OR REPLACE INTO app_settings(`key`, value) " +
            "VALUES ('printing/' || :workspaceId || '/' || :baseKey, :value)",
    )
    suspend fun upsertPrintSetting(workspaceId: String, baseKey: String, value: String)

    @Query(
        "INSERT OR REPLACE INTO app_settings(`key`, value) VALUES ('printing_device_id', :value)",
    )
    suspend fun upsertInstallationPrintDeviceId(value: String)
}

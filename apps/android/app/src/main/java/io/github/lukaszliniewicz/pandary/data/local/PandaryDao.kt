package io.github.lukaszliniewicz.pandary.data.local

import androidx.room.Dao
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.Query
import androidx.room.Transaction
import androidx.room.Upsert
import kotlinx.coroutines.flow.Flow

@Dao
interface PandaryDao {
    @Query(
        "SELECT * FROM locations WHERE " +
            "((:workspaceId IS NULL AND workspace_id IS NULL) OR workspace_id = :workspaceId) " +
            "ORDER BY created_at, name",
    )
    fun observeLocations(workspaceId: String?): Flow<List<LocationEntity>>

    @Query(
        "SELECT * FROM captures WHERE " +
            "((:workspaceId IS NULL AND workspace_id IS NULL) OR workspace_id = :workspaceId) " +
            "ORDER BY created_at DESC",
    )
    fun observeCaptures(workspaceId: String?): Flow<List<CaptureEntity>>

    @Query(
        "SELECT capture_photos.* FROM capture_photos " +
            "JOIN captures ON captures.id = capture_photos.capture_id " +
            "WHERE ((:workspaceId IS NULL AND captures.workspace_id IS NULL) " +
            "OR captures.workspace_id = :workspaceId) " +
            "ORDER BY capture_photos.capture_id, capture_photos.position",
    )
    fun observeCapturePhotos(workspaceId: String?): Flow<List<CapturePhotoEntity>>

    @Query(
        "SELECT * FROM outbox WHERE " +
            "((:workspaceId IS NULL AND workspace_id IS NULL) OR workspace_id = :workspaceId) " +
            "ORDER BY created_at DESC",
    )
    fun observeOutbox(workspaceId: String?): Flow<List<OutboxEntity>>

    /**
     * Counts only opaque, non-terminal work retained for a different workspace.
     * The capture/media branches are a defensive fallback for legacy rows that
     * were finalized before their outbox entries were written; the NOT EXISTS
     * clauses keep them from being counted alongside their operation rows.
     */
    @Query(
        "SELECT COUNT(*) FROM (" +
            "SELECT id FROM outbox " +
            "WHERE workspace_id IS NOT NULL " +
            "AND (:workspaceId IS NULL OR workspace_id != :workspaceId) " +
            "AND state IN ('Pending', 'Syncing', 'Retrying', 'Failed', 'Conflict') " +
            "UNION " +
            "SELECT 'capture:' || id FROM captures AS capture " +
            "WHERE capture.workspace_id IS NOT NULL " +
            "AND (:workspaceId IS NULL OR capture.workspace_id != :workspaceId) " +
            "AND capture.persistence_state = 'Finalized' " +
            "AND capture.sync_state IN ('Pending', 'Syncing', 'Retrying', 'Failed', 'Conflict') " +
            "AND NOT EXISTS (" +
            "SELECT 1 FROM outbox AS operation " +
            "WHERE operation.workspace_id = capture.workspace_id " +
            "AND operation.aggregate_id = capture.id " +
            "AND operation.state IN ('Pending', 'Syncing', 'Retrying', 'Failed', 'Conflict')" +
            ") " +
            "UNION " +
            "SELECT 'media:' || id FROM media_uploads AS media " +
            "WHERE media.workspace_id IS NOT NULL " +
            "AND (:workspaceId IS NULL OR media.workspace_id != :workspaceId) " +
            "AND media.state IN ('Pending', 'Syncing', 'Retrying', 'Failed', 'Conflict') " +
            "AND NOT EXISTS (" +
            "SELECT 1 FROM outbox AS operation " +
            "WHERE operation.workspace_id = media.workspace_id " +
            "AND operation.aggregate_id = media.id " +
            "AND operation.state IN ('Pending', 'Syncing', 'Retrying', 'Failed', 'Conflict')" +
            ")" +
            ")",
    )
    fun observeInactiveWorkspaceRetainedCount(workspaceId: String?): Flow<Int>

    @Query(
        "SELECT * FROM sync_change_events WHERE workspace_id = :workspaceId " +
            "ORDER BY created_at DESC LIMIT :limit",
    )
    fun observeSyncChanges(workspaceId: String, limit: Int = 50): Flow<List<SyncChangeEntity>>

    @Query(
        "SELECT * FROM synced_nodes WHERE workspace_id = :workspaceId " +
            "ORDER BY updated_at DESC, id",
    )
    fun observeSyncedNodes(workspaceId: String): Flow<List<SyncedNodeEntity>>

    @Query(
        "SELECT * FROM collections WHERE authority_key = :authorityKey " +
            "AND workspace_id = :workspaceId " +
            "ORDER BY archived_at IS NOT NULL, display_name, id",
    )
    fun observeCollections(authorityKey: String, workspaceId: String): Flow<List<CollectionEntity>>

    @Query(
        "SELECT * FROM node_collection_memberships WHERE authority_key = :authorityKey " +
            "AND workspace_id = :workspaceId AND node_id = :nodeId ORDER BY collection_name, collection_id",
    )
    suspend fun getNodeCollectionMemberships(
        authorityKey: String,
        workspaceId: String,
        nodeId: String,
    ): List<NodeCollectionMembershipEntity>

    @Query(
        "SELECT * FROM node_collection_memberships WHERE authority_key = :authorityKey " +
            "AND workspace_id = :workspaceId ORDER BY node_id, collection_name, collection_id",
    )
    fun observeNodeCollectionMemberships(
        authorityKey: String,
        workspaceId: String,
    ): Flow<List<NodeCollectionMembershipEntity>>

    @Query(
        "SELECT * FROM node_collection_intents WHERE authority_key = :authorityKey " +
            "AND workspace_id = :workspaceId ORDER BY updated_at DESC, node_id",
    )
    fun observeNodeCollectionIntents(
        authorityKey: String,
        workspaceId: String,
    ): Flow<List<NodeCollectionIntentEntity>>

    @Query(
        "SELECT * FROM node_collection_intents WHERE authority_key = :authorityKey " +
            "AND workspace_id = :workspaceId AND node_id = :nodeId LIMIT 1",
    )
    suspend fun getNodeCollectionIntent(
        authorityKey: String,
        workspaceId: String,
        nodeId: String,
    ): NodeCollectionIntentEntity?

    @Query("SELECT * FROM node_collection_intents WHERE outbox_id = :outboxId LIMIT 1")
    suspend fun getNodeCollectionIntentByOutboxId(outboxId: String): NodeCollectionIntentEntity?

    @Query(
        "SELECT * FROM attribute_definitions WHERE workspace_id = :workspaceId " +
            "ORDER BY display_priority DESC, display_name, stable_key",
    )
    fun observeAttributeDefinitions(workspaceId: String): Flow<List<AttributeDefinitionEntity>>

    @Query(
        "SELECT * FROM processing_runs WHERE workspace_id = :workspaceId " +
            "ORDER BY updated_at DESC, id",
    )
    fun observeProcessingRuns(workspaceId: String): Flow<List<ProcessingRunEntity>>

    @Query(
        "SELECT * FROM node_reclassifications WHERE workspace_id = :workspaceId " +
            "ORDER BY updated_at DESC, id",
    )
    fun observeNodeReclassifications(workspaceId: String): Flow<List<NodeReclassificationEntity>>

    @Query(
        "SELECT * FROM media_uploads WHERE " +
            "((:workspaceId IS NULL AND workspace_id IS NULL) OR workspace_id = :workspaceId) " +
            "ORDER BY capture_id, media_kind, position",
    )
    fun observeMediaUploads(workspaceId: String?): Flow<List<MediaUploadEntity>>

    @Query("SELECT * FROM app_settings WHERE `key` = :key LIMIT 1")
    fun observeSetting(key: String): Flow<SettingEntity?>

    @Query("SELECT * FROM app_settings WHERE `key` = :key LIMIT 1")
    suspend fun getSetting(key: String): SettingEntity?

    @Query("DELETE FROM app_settings WHERE `key` = :key")
    suspend fun deleteSetting(key: String): Int

    @Query(
        "SELECT COUNT(*) FROM locations WHERE " +
            "(:workspaceId IS NULL AND workspace_id IS NULL) OR workspace_id = :workspaceId",
    )
    suspend fun countLocations(workspaceId: String?): Int

    @Query("SELECT * FROM locations WHERE id = :id LIMIT 1")
    suspend fun getLocation(id: String): LocationEntity?

    @Query(
        "SELECT * FROM locations WHERE id = :id AND " +
            "((:workspaceId IS NULL AND workspace_id IS NULL) OR workspace_id = :workspaceId) LIMIT 1",
    )
    suspend fun getLocationInWorkspace(workspaceId: String?, id: String): LocationEntity?

    @Query(
        "SELECT * FROM locations WHERE " +
            "((:workspaceId IS NULL AND workspace_id IS NULL) OR workspace_id = :workspaceId) " +
            "ORDER BY created_at, id LIMIT 1",
    )
    suspend fun firstLocation(workspaceId: String?): LocationEntity?

    @Query(
        "SELECT * FROM locations WHERE workspace_id = :workspaceId ORDER BY created_at, id",
    )
    suspend fun locationsInWorkspace(workspaceId: String): List<LocationEntity>

    @Query("DELETE FROM locations WHERE id = :id")
    suspend fun deleteLocation(id: String): Int

    /** Whether a capture, a place inside it or a queued change needs this place. */
    @Query(
        "SELECT EXISTS(SELECT 1 FROM captures WHERE location_id = :id) " +
            "OR EXISTS(SELECT 1 FROM locations WHERE parent_id = :id) " +
            "OR EXISTS(SELECT 1 FROM capture_recovery_plans WHERE target_location_id = :id) " +
            "OR EXISTS(SELECT 1 FROM outbox WHERE dependency_id = :creationId " +
            "OR (aggregate_id != :id AND instr(payload_json, :id) > 0))",
    )
    suspend fun isPlaceReferredTo(id: String, creationId: String): Boolean

    @Query("SELECT * FROM captures WHERE id = :id LIMIT 1")
    suspend fun getCapture(id: String): CaptureEntity?

    /** Finalized captures retained by a different workspace are candidates only
     * for the explicit recovery flow; ordinary active-workspace projections do
     * not use this query. */
    @Query(
        "SELECT * FROM captures WHERE workspace_id IS NOT NULL " +
            "AND workspace_id != :targetWorkspaceId " +
            "AND persistence_state = 'Finalized' " +
            "ORDER BY created_at DESC, id DESC",
    )
    suspend fun finalizedCapturesForRecovery(targetWorkspaceId: String): List<CaptureEntity>

    @Query(
        "SELECT * FROM captures WHERE id = :id AND " +
            "((:workspaceId IS NULL AND workspace_id IS NULL) OR workspace_id = :workspaceId) LIMIT 1",
    )
    suspend fun getCaptureInWorkspace(workspaceId: String?, id: String): CaptureEntity?

    @Query(
        "SELECT * FROM captures WHERE persistence_state = 'Draft' AND " +
            "((:workspaceId IS NULL AND workspace_id IS NULL) OR workspace_id = :workspaceId) " +
            "ORDER BY updated_at DESC, id DESC LIMIT 1",
    )
    suspend fun activeCaptureDraft(workspaceId: String?): CaptureEntity?

    @Query("SELECT id FROM captures WHERE persistence_state = 'Draft' ORDER BY id")
    suspend fun captureDraftIds(): List<String>

    @Query("SELECT * FROM capture_photos WHERE capture_id = :captureId ORDER BY position")
    suspend fun getCapturePhotos(captureId: String): List<CapturePhotoEntity>

    @Query("SELECT * FROM media_uploads WHERE id = :id LIMIT 1")
    suspend fun getMediaUpload(id: String): MediaUploadEntity?

    @Query(
        "SELECT * FROM media_uploads WHERE id = :id AND " +
            "((:workspaceId IS NULL AND workspace_id IS NULL) OR workspace_id = :workspaceId) LIMIT 1",
    )
    suspend fun getMediaUploadInWorkspace(workspaceId: String?, id: String): MediaUploadEntity?

    @Query(
        "SELECT * FROM media_uploads WHERE capture_id = :captureId ORDER BY media_kind, position",
    )
    suspend fun getMediaUploads(captureId: String): List<MediaUploadEntity>

    @Query(
        "SELECT * FROM media_uploads WHERE capture_id = :captureId AND " +
            "((:workspaceId IS NULL AND workspace_id IS NULL) OR workspace_id = :workspaceId) " +
            "ORDER BY media_kind, position",
    )
    suspend fun getMediaUploadsInWorkspace(
        workspaceId: String?,
        captureId: String,
    ): List<MediaUploadEntity>

    @Query(
        "SELECT * FROM capture_recovery_plans WHERE " +
            "target_workspace_id = :targetWorkspaceId AND " +
            "source_workspace_id = :sourceWorkspaceId AND " +
            "source_capture_id = :sourceCaptureId LIMIT 1",
    )
    suspend fun getCaptureRecoveryPlan(
        targetWorkspaceId: String,
        sourceWorkspaceId: String,
        sourceCaptureId: String,
    ): CaptureRecoveryPlanEntity?

    @Query("SELECT * FROM capture_recovery_plans WHERE id = :planId LIMIT 1")
    suspend fun getCaptureRecoveryPlan(planId: String): CaptureRecoveryPlanEntity?

    @Query(
        "SELECT * FROM capture_recovery_media WHERE plan_id = :planId " +
            "ORDER BY media_kind, position",
    )
    suspend fun getCaptureRecoveryMedia(planId: String): List<CaptureRecoveryMediaEntity>

    @Query(
        "UPDATE capture_recovery_plans SET state = :state, updated_at = :updatedAt " +
            "WHERE id = :planId AND state IN (:expectedStates)",
    )
    suspend fun updateCaptureRecoveryState(
        planId: String,
        expectedStates: List<String>,
        state: String,
        updatedAt: Long,
    ): Int

    @Query(
        "SELECT path FROM capture_photos " +
            "UNION SELECT photo_path AS path FROM captures " +
            "WHERE photo_path IS NOT NULL AND trim(photo_path) != '' " +
            "UNION SELECT audio_path AS path FROM captures " +
            "WHERE audio_path IS NOT NULL AND trim(audio_path) != '' " +
            "UNION SELECT path FROM media_uploads WHERE trim(path) != ''",
    )
    suspend fun referencedCaptureMediaPaths(): List<String>

    @Query("SELECT * FROM synced_nodes WHERE id = :id AND workspace_id = :workspaceId LIMIT 1")
    suspend fun getSyncedNode(workspaceId: String, id: String): SyncedNodeEntity?

    @Query("SELECT * FROM synced_nodes WHERE workspace_id = :workspaceId AND parent_id IS NULL")
    suspend fun topLevelSyncedNodes(workspaceId: String): List<SyncedNodeEntity>

    @Query(
        "SELECT id FROM synced_nodes WHERE workspace_id = :workspaceId AND " +
            "(deleted_at IS NOT NULL OR lower(trim(record_state)) IN ('deleted', 'missing'))",
    )
    suspend fun locallySuppressedNodeIds(workspaceId: String): List<String>

    @Query(
        "SELECT * FROM attribute_definitions WHERE workspace_id = :workspaceId " +
            "AND stable_key = :stableKey LIMIT 1",
    )
    suspend fun getAttributeDefinition(
        workspaceId: String,
        stableKey: String,
    ): AttributeDefinitionEntity?

    @Query("SELECT * FROM processing_runs WHERE workspace_id = :workspaceId AND id = :id LIMIT 1")
    suspend fun getProcessingRun(workspaceId: String, id: String): ProcessingRunEntity?

    @Query(
        "SELECT * FROM node_reclassifications WHERE workspace_id = :workspaceId AND id = :id LIMIT 1",
    )
    suspend fun getNodeReclassification(
        workspaceId: String,
        id: String,
    ): NodeReclassificationEntity?

    @Query(
        "SELECT * FROM node_reclassifications WHERE workspace_id = :workspaceId " +
            "AND node_id = :nodeId " +
            "ORDER BY updated_at DESC, id DESC LIMIT 1",
    )
    suspend fun latestNodeReclassification(
        workspaceId: String,
        nodeId: String,
    ): NodeReclassificationEntity?

    @Query(
        "SELECT * FROM processing_runs WHERE workspace_id = :workspaceId AND node_id = :nodeId " +
            "AND state IN ('pending', 'runnable', 'running', 'retry_wait') " +
            "ORDER BY updated_at DESC, id DESC LIMIT 1",
    )
    suspend fun latestActiveProcessingRun(
        workspaceId: String,
        nodeId: String,
    ): ProcessingRunEntity?

    @Query(
        "SELECT id, state FROM outbox WHERE workspace_id = :workspaceId " +
            "AND state IN ('Failed', 'Conflict')",
    )
    suspend fun outboxNeedingAttention(workspaceId: String): List<OutboxAttention>

    @Query("SELECT * FROM outbox WHERE id = :id LIMIT 1")
    suspend fun getOutbox(id: String): OutboxEntity?

    @Query("SELECT * FROM outbox WHERE aggregate_id = :aggregateId")
    suspend fun operationsFor(aggregateId: String): List<OutboxEntity>

    @Query("DELETE FROM outbox WHERE aggregate_id = :aggregateId")
    suspend fun deleteOperationsFor(aggregateId: String): Int

    @Query(
        "SELECT * FROM outbox WHERE aggregate_id = :aggregateId AND operation = :operation " +
            "AND state NOT IN ('Synced', 'Superseded') ORDER BY created_at DESC LIMIT 1",
    )
    suspend fun latestOpenOperation(aggregateId: String, operation: String): OutboxEntity?

    @Query(
        "SELECT * FROM outbox WHERE aggregate_id = :aggregateId " +
            "AND operation IN ('CreateLocation', 'UpsertLocation', 'EditNode', " +
            "'SetNodeAttribute', " +
            "'ClearNodeAttribute', 'SetNodeLoan', 'SetNodeStock', 'ChangeNodeQuantity', " +
            "'MoveNode', 'SplitNode', 'SetRepresentativeMedia', 'ArchiveNode', 'RestoreNode') " +
            "AND state NOT IN ('Synced', 'Superseded') ORDER BY created_at DESC, id DESC LIMIT 1",
    )
    suspend fun latestOpenNodeOperation(aggregateId: String): OutboxEntity?

    @Query(
        "SELECT COUNT(*) FROM outbox WHERE aggregate_id = :aggregateId " +
            "AND operation IN ('EditNode', 'SetNodeAttribute', 'ClearNodeAttribute', " +
            "'SetNodeLoan', 'SetNodeStock', 'ChangeNodeQuantity', 'MoveNode', " +
            "'ArchiveNode', 'RestoreNode') " +
            "AND state NOT IN ('Synced', 'Superseded')",
    )
    suspend fun countOpenVersionMutations(aggregateId: String): Int

    @Query(
        "SELECT * FROM locations " +
            "WHERE ((:workspaceId IS NULL AND workspace_id IS NULL) OR " +
            "workspace_id = :workspaceId) " +
            "AND parent_scope = :parentScope AND normalized_name = :normalizedName LIMIT 1",
    )
    suspend fun findSibling(
        workspaceId: String?,
        parentScope: String,
        normalizedName: String,
    ): LocationEntity?

    @Query("SELECT COUNT(*) FROM locations WHERE short_code = :shortCode")
    suspend fun countShortCode(shortCode: String): Int

    @Insert(onConflict = OnConflictStrategy.ABORT)
    suspend fun insertLocation(location: LocationEntity)

    @Upsert
    suspend fun upsertLocation(location: LocationEntity)

    @Upsert
    suspend fun upsertCapture(capture: CaptureEntity)

    @Query("DELETE FROM captures WHERE id = :captureId")
    suspend fun deleteCapture(captureId: String)

    @Query("DELETE FROM capture_photos WHERE capture_id = :captureId")
    suspend fun deleteCapturePhotos(captureId: String)

    @Upsert
    suspend fun upsertCapturePhotos(photos: List<CapturePhotoEntity>)

    @Insert(onConflict = OnConflictStrategy.ABORT)
    suspend fun insertOutbox(entry: OutboxEntity)

    @Insert(onConflict = OnConflictStrategy.ABORT)
    suspend fun insertCaptureRecoveryPlan(plan: CaptureRecoveryPlanEntity)

    @Insert(onConflict = OnConflictStrategy.ABORT)
    suspend fun insertCaptureRecoveryMedia(media: List<CaptureRecoveryMediaEntity>)

    @Upsert
    suspend fun upsertMediaUpload(media: MediaUploadEntity)

    @Upsert
    suspend fun upsertSyncedNode(node: SyncedNodeEntity)

    @Upsert
    suspend fun upsertCollections(collections: List<CollectionEntity>)

    @Query(
        "DELETE FROM collections WHERE authority_key = :authorityKey AND workspace_id = :workspaceId",
    )
    suspend fun deleteCollections(authorityKey: String, workspaceId: String)

    @Transaction
    suspend fun replaceCollections(
        authorityKey: String,
        workspaceId: String,
        collections: List<CollectionEntity>,
    ) {
        require(
            collections.all {
                it.authorityKey == authorityKey && it.workspaceId == workspaceId
            },
        ) {
            "Collection cache rows must stay within their authority and workspace."
        }
        deleteCollections(authorityKey, workspaceId)
        if (collections.isNotEmpty()) upsertCollections(collections)
    }

    @Upsert
    suspend fun upsertNodeCollectionMemberships(memberships: List<NodeCollectionMembershipEntity>)

    @Query(
        "DELETE FROM node_collection_memberships WHERE authority_key = :authorityKey " +
            "AND workspace_id = :workspaceId AND node_id = :nodeId",
    )
    suspend fun deleteNodeCollectionMemberships(
        authorityKey: String,
        workspaceId: String,
        nodeId: String,
    )

    @Query(
        "UPDATE synced_nodes SET collection_membership_version = :version " +
            "WHERE workspace_id = :workspaceId AND id = :nodeId",
    )
    suspend fun updateNodeCollectionMembershipVersion(
        workspaceId: String,
        nodeId: String,
        version: Int,
    )

    @Transaction
    suspend fun replaceAcceptedNodeCollections(
        authorityKey: String,
        workspaceId: String,
        nodeId: String,
        membershipVersion: Int,
        memberships: List<NodeCollectionMembershipEntity>,
    ) {
        require(
            memberships.all {
                it.authorityKey == authorityKey && it.workspaceId == workspaceId &&
                    it.nodeId == nodeId
            },
        ) { "Collection memberships must stay within their node authority and workspace." }
        deleteNodeCollectionMemberships(authorityKey, workspaceId, nodeId)
        if (memberships.isNotEmpty()) upsertNodeCollectionMemberships(memberships)
        updateNodeCollectionMembershipVersion(workspaceId, nodeId, membershipVersion)
    }

    @Upsert
    suspend fun upsertNodeCollectionIntent(intent: NodeCollectionIntentEntity)

    @Query(
        "DELETE FROM node_collection_intents WHERE authority_key = :authorityKey " +
            "AND workspace_id = :workspaceId AND node_id = :nodeId",
    )
    suspend fun clearNodeCollectionIntent(authorityKey: String, workspaceId: String, nodeId: String)

    @Query(
        "DELETE FROM node_collection_intents WHERE authority_key = :authorityKey " +
            "AND workspace_id = :workspaceId AND node_id = :nodeId AND outbox_id = :outboxId",
    )
    suspend fun clearNodeCollectionIntentIfOutboxMatches(
        authorityKey: String,
        workspaceId: String,
        nodeId: String,
        outboxId: String,
    ): Int

    @Query(
        "DELETE FROM node_collection_intents WHERE workspace_id = :workspaceId " +
            "AND node_id = :nodeId " +
            "AND outbox_id IN (SELECT id FROM outbox WHERE workspace_id = :workspaceId " +
            "AND aggregate_id = :nodeId AND operation = 'ReplaceNodeCollections' AND state = 'Superseded')",
    )
    suspend fun clearSupersededNodeCollectionIntent(workspaceId: String, nodeId: String): Int

    @Query(
        "UPDATE node_collection_intents SET state = :state, last_error = :lastError, " +
            "updated_at = :updatedAt " +
            "WHERE authority_key = :authorityKey AND workspace_id = :workspaceId AND node_id = :nodeId",
    )
    suspend fun updateNodeCollectionIntentState(
        authorityKey: String,
        workspaceId: String,
        nodeId: String,
        state: String,
        lastError: String?,
        updatedAt: Long,
    )

    @Transaction
    suspend fun clearCollectionState(authorityKey: String, workspaceId: String) {
        deleteCollections(authorityKey, workspaceId)
        deleteNodeCollectionMembershipsForWorkspace(authorityKey, workspaceId)
        deleteNodeCollectionIntentsForWorkspace(authorityKey, workspaceId)
    }

    @Query(
        "DELETE FROM node_collection_memberships WHERE authority_key = :authorityKey " +
            "AND workspace_id = :workspaceId",
    )
    suspend fun deleteNodeCollectionMembershipsForWorkspace(
        authorityKey: String,
        workspaceId: String,
    )

    @Query(
        "DELETE FROM node_collection_intents WHERE authority_key = :authorityKey " +
            "AND workspace_id = :workspaceId",
    )
    suspend fun deleteNodeCollectionIntentsForWorkspace(authorityKey: String, workspaceId: String)

    @Upsert
    suspend fun upsertAttributeDefinitions(definitions: List<AttributeDefinitionEntity>)

    @Query("DELETE FROM attribute_definitions WHERE workspace_id = :workspaceId")
    suspend fun deleteAttributeDefinitions(workspaceId: String)

    @Query(
        "SELECT * FROM category_cache WHERE authority_key = :authorityKey " +
            "AND workspace_id = :workspaceId ORDER BY sort_order, display_name, id",
    )
    suspend fun getCachedCategories(
        authorityKey: String,
        workspaceId: String,
    ): List<CategoryCacheEntity>

    @Upsert
    suspend fun upsertCachedCategories(categories: List<CategoryCacheEntity>)

    @Query(
        "DELETE FROM category_cache WHERE authority_key = :authorityKey " +
            "AND workspace_id = :workspaceId",
    )
    suspend fun deleteCachedCategories(authorityKey: String, workspaceId: String)

    @Transaction
    suspend fun replaceCachedCategories(
        authorityKey: String,
        workspaceId: String,
        categories: List<CategoryCacheEntity>,
    ) {
        require(
            categories.all {
                it.authorityKey == authorityKey && it.workspaceId == workspaceId
            },
        ) { "Category cache rows must stay within their authority and workspace." }
        deleteCachedCategories(authorityKey, workspaceId)
        if (categories.isNotEmpty()) upsertCachedCategories(categories)
    }

    @Query("DELETE FROM category_cache")
    suspend fun deleteAllCachedCategories()

    /** A failed fetch leaves this workspace's last known server definition set intact. */
    @Transaction
    suspend fun replaceAttributeDefinitions(
        workspaceId: String,
        definitions: List<AttributeDefinitionEntity>,
    ) {
        require(definitions.all { definition -> definition.workspaceId == workspaceId }) {
            "Attribute definitions must stay within their workspace."
        }
        deleteAttributeDefinitions(workspaceId)
        if (definitions.isNotEmpty()) upsertAttributeDefinitions(definitions)
    }

    @Upsert
    suspend fun upsertNodeReclassification(record: NodeReclassificationEntity)

    @Upsert
    suspend fun upsertProcessingRun(run: ProcessingRunEntity)

    @Upsert
    suspend fun upsertSyncChanges(changes: List<SyncChangeEntity>)

    @Query(
        "SELECT operation.* FROM outbox AS operation " +
            "LEFT JOIN outbox AS dependency ON dependency.id = operation.dependency_id " +
            "WHERE operation.workspace_id = :workspaceId " +
            "AND operation.state IN ('Pending', 'Retrying') " +
            "AND operation.available_at <= :now " +
            "AND NOT EXISTS (SELECT 1 FROM captures AS supplement " +
            "WHERE supplement.target_node_id IS NOT NULL AND (" +
            "supplement.id = operation.aggregate_id OR supplement.id IN (" +
            "SELECT capture_id FROM media_uploads WHERE id = operation.aggregate_id) OR " +
            "supplement.id IN (SELECT append_operation.aggregate_id " +
            "FROM outbox AS append_operation " +
            "WHERE append_operation.id = operation.dependency_id " +
            "AND append_operation.operation = 'AppendObservation')) " +
            "AND (supplement.target_authority_key IS NULL OR " +
            "supplement.target_authority_key != :authorityKey)) " +
            "AND (operation.dependency_id IS NULL OR dependency.state = 'Synced') " +
            // A count stops at 0, so a later one must not overtake one that waits to retry.
            "AND (operation.operation != 'ChangeNodeQuantity' OR NOT EXISTS (" +
            "SELECT 1 FROM outbox AS earlier " +
            "WHERE earlier.aggregate_id = operation.aggregate_id " +
            "AND earlier.operation = 'ChangeNodeQuantity' AND earlier.state = 'Retrying' " +
            "AND earlier.available_at > :now AND (earlier.created_at < operation.created_at " +
            "OR (earlier.created_at = operation.created_at AND earlier.id < operation.id)))) " +
            "AND (operation.operation != 'ReplaceNodeCollections' OR EXISTS (" +
            "SELECT 1 FROM node_collection_intents AS intent " +
            "WHERE intent.outbox_id = operation.id " +
            "AND intent.authority_key = :authorityKey " +
            "AND intent.workspace_id = :workspaceId)) " +
            "ORDER BY operation.created_at, operation.id LIMIT :limit",
    )
    suspend fun eligibleOperations(
        workspaceId: String,
        authorityKey: String,
        now: Long,
        limit: Int,
    ): List<OutboxEntity>

    @Query(
        "UPDATE outbox SET state = 'Retrying', available_at = :now " +
            "WHERE workspace_id = :workspaceId AND state = 'Syncing' " +
            "AND NOT EXISTS (SELECT 1 FROM captures AS supplement " +
            "WHERE supplement.target_node_id IS NOT NULL AND (" +
            "supplement.id = outbox.aggregate_id OR supplement.id IN (" +
            "SELECT capture_id FROM media_uploads WHERE id = outbox.aggregate_id) OR " +
            "supplement.id IN (SELECT append_operation.aggregate_id " +
            "FROM outbox AS append_operation " +
            "WHERE append_operation.id = outbox.dependency_id " +
            "AND append_operation.operation = 'AppendObservation')) " +
            "AND (supplement.target_authority_key IS NULL OR " +
            "supplement.target_authority_key != :authorityKey)) " +
            "AND (operation != 'ReplaceNodeCollections' OR EXISTS (" +
            "SELECT 1 FROM node_collection_intents AS intent " +
            "WHERE intent.outbox_id = outbox.id " +
            "AND intent.authority_key = :authorityKey " +
            "AND intent.workspace_id = :workspaceId))",
    )
    suspend fun recoverInterruptedSyncingOperations(
        workspaceId: String,
        authorityKey: String,
        now: Long,
    ): Int

    @Query(
        "UPDATE outbox SET state = 'Syncing', attempt_count = attempt_count + 1, " +
            "last_attempt_at = :now, error_code = NULL, last_error = NULL WHERE id = :id " +
            "AND workspace_id = :workspaceId AND state IN ('Pending', 'Retrying') " +
            "AND NOT EXISTS (SELECT 1 FROM captures AS supplement " +
            "WHERE supplement.target_node_id IS NOT NULL AND (" +
            "supplement.id = outbox.aggregate_id OR supplement.id IN (" +
            "SELECT capture_id FROM media_uploads WHERE id = outbox.aggregate_id) OR " +
            "supplement.id IN (SELECT append_operation.aggregate_id " +
            "FROM outbox AS append_operation " +
            "WHERE append_operation.id = outbox.dependency_id " +
            "AND append_operation.operation = 'AppendObservation')) " +
            "AND (supplement.target_authority_key IS NULL OR " +
            "supplement.target_authority_key != :authorityKey)) " +
            "AND (SELECT value FROM app_settings " +
            "WHERE `key` = 'active_authority_key') = :authorityKey " +
            "AND (operation != 'ReplaceNodeCollections' OR EXISTS (" +
            "SELECT 1 FROM node_collection_intents AS intent " +
            "WHERE intent.outbox_id = outbox.id " +
            "AND intent.authority_key = :authorityKey " +
            "AND intent.workspace_id = :workspaceId " +
            "AND (SELECT value FROM app_settings WHERE `key` = 'active_authority_key') = :authorityKey))",
    )
    suspend fun markOperationSyncing(
        id: String,
        workspaceId: String,
        authorityKey: String,
        now: Long,
    ): Int

    @Query(
        "UPDATE outbox SET state = 'Synced', acknowledged_at = :now, available_at = :now, " +
            "error_code = NULL, last_error = NULL WHERE id = :id AND state = 'Syncing'",
    )
    suspend fun acknowledgeOperation(id: String, now: Long)

    @Query(
        "UPDATE outbox SET state = :state, available_at = :availableAt, " +
            "error_code = :errorCode, last_error = :lastError WHERE id = :id AND state = 'Syncing'",
    )
    suspend fun deferOperation(
        id: String,
        state: String,
        availableAt: Long,
        errorCode: String?,
        lastError: String?,
    )

    @Query("UPDATE outbox SET payload_json = :payloadJson WHERE id = :id AND state = 'Syncing'")
    suspend fun freezeSyncingOperationPayload(id: String, payloadJson: String): Int

    /** Explicit "Try again" for work the queue has stopped delivering. */
    @Query(
        "UPDATE outbox SET state = 'Pending', available_at = :now, error_code = NULL, " +
            "last_error = NULL, acknowledged_at = NULL WHERE id = :id " +
            "AND workspace_id = :workspaceId AND state IN ('Failed', 'Retrying')",
    )
    suspend fun requeueFailedOperation(id: String, workspaceId: String, now: Long): Int

    @Query(
        "UPDATE outbox SET payload_json = :payloadJson, state = 'Pending', available_at = :now, " +
            "error_code = NULL, last_error = NULL, acknowledged_at = NULL " +
            "WHERE id = :id",
    )
    suspend fun requeueOutboxWithPayload(id: String, payloadJson: String, now: Long): Int

    @Query("UPDATE outbox SET state = 'Superseded', acknowledged_at = :now WHERE id = :id")
    suspend fun supersedeOperation(id: String, now: Long)

    /**
     * Do not rewrite an operation that might already have reached the server. Those
     * rows need one authoritative 404 reconciliation after process recovery.
     */
    @Query(
        "UPDATE outbox SET state = 'Superseded', acknowledged_at = :now, available_at = :now, " +
            "error_code = :reason, last_error = :message " +
            "WHERE workspace_id = :workspaceId AND aggregate_id = :nodeId " +
            "AND operation IN ('CreateLocation', 'UpsertLocation', 'CreateObservation', " +
            "'UpsertCapture', " +
            "'EditNode', 'SetNodeAttribute', 'ClearNodeAttribute', 'SetNodeLoan', " +
            "'SetNodeStock', 'ChangeNodeQuantity', 'MoveNode', " +
            "'SplitNode', 'ReplaceNodeCollections', " +
            "'SetRepresentativeMedia', 'ArchiveNode', 'RestoreNode', 'ProcessNode', " +
            "'RequestReclassification') AND state IN ('Pending', 'Retrying') AND attempt_count = 0",
    )
    suspend fun supersedeUnattemptedNodeMutations(
        workspaceId: String,
        nodeId: String,
        now: Long,
        reason: String,
        message: String,
    ): Int

    /** Tombstone reconciliation must not leave a stale collection intent behind. */
    @Transaction
    suspend fun supersedeUnattemptedNodeMutationsAndClearCollectionIntent(
        workspaceId: String,
        nodeId: String,
        now: Long,
        reason: String,
        message: String,
    ): Int {
        val changed = supersedeUnattemptedNodeMutations(
            workspaceId = workspaceId,
            nodeId = nodeId,
            now = now,
            reason = reason,
            message = message,
        )
        clearSupersededNodeCollectionIntent(workspaceId, nodeId)
        return changed
    }

    @Query(
        "UPDATE outbox SET state = 'Superseded', acknowledged_at = :now, available_at = :now, " +
            "error_code = :reason, last_error = :message WHERE id = :id AND workspace_id = :workspaceId",
    )
    suspend fun supersedeNodeMutation(
        id: String,
        workspaceId: String,
        now: Long,
        reason: String,
        message: String,
    ): Int

    /**
     * A conflicted operation that cannot be reissued is failed visibly instead of being
     * silently superseded. The local capture rows and app-private files are untouched.
     */
    @Query(
        "UPDATE outbox SET state = 'Failed', available_at = :now, error_code = :reason, " +
            "last_error = :message WHERE id = :id AND workspace_id = :workspaceId",
    )
    suspend fun failOperation(
        id: String,
        workspaceId: String,
        now: Long,
        reason: String,
        message: String,
    ): Int

    @Query(
        "UPDATE outbox SET state = 'Superseded', acknowledged_at = :now, available_at = :now, " +
            "error_code = :reason, last_error = :message WHERE id = :id AND workspace_id = :workspaceId",
    )
    suspend fun supersedeOperationWithReason(
        id: String,
        workspaceId: String,
        now: Long,
        reason: String,
        message: String,
    ): Int

    /** Still-queued work that waits for one operation; used for transitive discard. */
    @Query(
        "SELECT * FROM outbox WHERE workspace_id = :workspaceId " +
            "AND dependency_id = :dependencyId AND state IN ('Pending', 'Retrying')",
    )
    suspend fun operationsDependingOn(
        workspaceId: String,
        dependencyId: String,
    ): List<OutboxEntity>

    /**
     * A supplement is one intent: its unsent media, its append and any dependent
     * processing request are dropped together when the target record cannot receive it.
     */
    @Query(
        "UPDATE outbox SET state = 'Superseded', acknowledged_at = :now, available_at = :now, " +
            "error_code = :reason, last_error = :message WHERE workspace_id = :workspaceId " +
            "AND state IN ('Pending', 'Retrying') AND (" +
            "(operation = 'AppendObservation' AND aggregate_id = :captureId) OR " +
            "(operation = 'UploadMedia' AND aggregate_id IN (" +
            "SELECT id FROM media_uploads WHERE workspace_id = :workspaceId " +
            "AND capture_id = :captureId)) OR " +
            "(operation = 'ProcessNode' AND dependency_id IN (" +
            "SELECT id FROM outbox WHERE workspace_id = :workspaceId " +
            "AND operation = 'AppendObservation' AND aggregate_id = :captureId)))",
    )
    suspend fun supersedeUnsentSupplementEvidence(
        workspaceId: String,
        captureId: String,
        now: Long,
        reason: String,
        message: String,
    ): Int

    @Query("UPDATE outbox SET workspace_id = :workspaceId WHERE workspace_id IS NULL")
    suspend fun claimUnscopedOperations(workspaceId: String)

    @Query("UPDATE locations SET workspace_id = :workspaceId WHERE workspace_id IS NULL")
    suspend fun claimUnscopedLocations(workspaceId: String)

    @Query("UPDATE captures SET workspace_id = :workspaceId WHERE workspace_id IS NULL")
    suspend fun claimUnscopedCaptures(workspaceId: String)

    @Query("UPDATE media_uploads SET workspace_id = :workspaceId WHERE workspace_id IS NULL")
    suspend fun claimUnscopedMedia(workspaceId: String)

    @Query(
        "UPDATE locations SET server_version = :version, sync_state = :syncState, " +
            "updated_at = :updatedAt, archived_at = :archivedAt WHERE id = :id",
    )
    suspend fun updateLocationRemoteState(
        id: String,
        version: Int,
        syncState: String,
        updatedAt: Long,
        archivedAt: Long?,
    )

    @Query(
        "UPDATE captures SET server_version = :version, sync_state = :syncState, " +
            "updated_at = :updatedAt, archived_at = :archivedAt WHERE id = :id",
    )
    suspend fun updateCaptureRemoteState(
        id: String,
        version: Int,
        syncState: String,
        updatedAt: Long,
        archivedAt: Long?,
    )

    @Upsert
    suspend fun upsertSetting(setting: SettingEntity)
}

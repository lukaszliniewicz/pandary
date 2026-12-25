package io.github.lukaszliniewicz.pandary.data

import android.database.sqlite.SQLiteConstraintException
import androidx.room.withTransaction
import io.github.lukaszliniewicz.pandary.data.local.AttributeDefinitionEntity
import io.github.lukaszliniewicz.pandary.data.local.CaptureEntity
import io.github.lukaszliniewicz.pandary.data.local.CapturePhotoEntity
import io.github.lukaszliniewicz.pandary.data.local.CaptureRecoveryMediaEntity
import io.github.lukaszliniewicz.pandary.data.local.CaptureRecoveryPlanEntity
import io.github.lukaszliniewicz.pandary.data.local.LocationEntity
import io.github.lukaszliniewicz.pandary.data.local.MediaUploadEntity
import io.github.lukaszliniewicz.pandary.data.local.NodeReclassificationEntity
import io.github.lukaszliniewicz.pandary.data.local.OutboxEntity
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import io.github.lukaszliniewicz.pandary.data.local.ProcessingRunEntity
import io.github.lukaszliniewicz.pandary.data.local.SettingEntity
import io.github.lukaszliniewicz.pandary.data.local.SyncedNodeEntity
import io.github.lukaszliniewicz.pandary.domain.AttributeChange
import io.github.lukaszliniewicz.pandary.domain.AttributeDefinition
import io.github.lukaszliniewicz.pandary.domain.CaptureDestination
import io.github.lukaszliniewicz.pandary.domain.CaptureDraft
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CapturePersistenceState
import io.github.lukaszliniewicz.pandary.domain.CapturePhotoPreviewSource
import io.github.lukaszliniewicz.pandary.domain.CaptureProcessingTiming
import io.github.lukaszliniewicz.pandary.domain.CaptureRecord
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryCandidate
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryEligibility
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryManifestConflictException
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryMediaManifest
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryPlan
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryPlanState
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryPreflightException
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryPreflightFailure
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryPreflightFailureCode
import io.github.lukaszliniewicz.pandary.domain.CatalogueCollection
import io.github.lukaszliniewicz.pandary.domain.DuplicateLocationNameException
import io.github.lukaszliniewicz.pandary.domain.LENT_TO_KEY
import io.github.lukaszliniewicz.pandary.domain.LeftAs
import io.github.lukaszliniewicz.pandary.domain.Loan
import io.github.lukaszliniewicz.pandary.domain.LocationKind
import io.github.lukaszliniewicz.pandary.domain.LocationNames
import io.github.lukaszliniewicz.pandary.domain.LocationNode
import io.github.lukaszliniewicz.pandary.domain.MAX_BORROWER_LENGTH
import io.github.lukaszliniewicz.pandary.domain.MAX_QUANTITY
import io.github.lukaszliniewicz.pandary.domain.MarkerStrategy
import io.github.lukaszliniewicz.pandary.domain.MissingParentLocationException
import io.github.lukaszliniewicz.pandary.domain.NewLocationRequest
import io.github.lukaszliniewicz.pandary.domain.NodeKindDefinition
import io.github.lukaszliniewicz.pandary.domain.NodeReclassificationRecord
import io.github.lukaszliniewicz.pandary.domain.OutboxOperation
import io.github.lukaszliniewicz.pandary.domain.OutboxRecord
import io.github.lukaszliniewicz.pandary.domain.PandaryIdentity
import io.github.lukaszliniewicz.pandary.domain.PandarySnapshot
import io.github.lukaszliniewicz.pandary.domain.ProcessingRunRecord
import io.github.lukaszliniewicz.pandary.domain.QUANTITY_KEY
import io.github.lukaszliniewicz.pandary.domain.RETRY_ELIGIBLE_PROCESSING_RUN_STATES
import io.github.lukaszliniewicz.pandary.domain.STOCK_KEYS
import io.github.lukaszliniewicz.pandary.domain.SplitDraft
import io.github.lukaszliniewicz.pandary.domain.SyncActivityRecord
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.domain.SyncedCatalogueNode
import io.github.lukaszliniewicz.pandary.domain.canonicalLocationKindKey
import io.github.lukaszliniewicz.pandary.domain.captureFinalizationPlan
import io.github.lukaszliniewicz.pandary.domain.displayKey
import io.github.lukaszliniewicz.pandary.domain.isDescendantIn
import io.github.lukaszliniewicz.pandary.domain.loanChanges
import io.github.lukaszliniewicz.pandary.domain.mergeCaptureDestinations
import io.github.lukaszliniewicz.pandary.domain.outboxWaitsForFailedStep
import io.github.lukaszliniewicz.pandary.domain.placeTree
import io.github.lukaszliniewicz.pandary.domain.requireValidSplit
import io.github.lukaszliniewicz.pandary.domain.toCaptureDestinationLocation
import io.github.lukaszliniewicz.pandary.domain.validateMobileAttributeValue
import io.github.lukaszliniewicz.pandary.media.SplitCropFileManifest
import io.github.lukaszliniewicz.pandary.media.SplitCropLocalSource
import io.github.lukaszliniewicz.pandary.media.verifySplitCropLocalSource
import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import io.github.lukaszliniewicz.pandary.sync.AppendObservationOperationPayload
import io.github.lukaszliniewicz.pandary.sync.CaptureOperationPayload
import io.github.lukaszliniewicz.pandary.sync.ConflictResolutionOperationPayload
import io.github.lukaszliniewicz.pandary.sync.LOCAL_OPERATION_SCHEMA_VERSION
import io.github.lukaszliniewicz.pandary.sync.LocationOperationPayload
import io.github.lukaszliniewicz.pandary.sync.NodeAttributeOperationPayload
import io.github.lukaszliniewicz.pandary.sync.NodeEditOperationPayload
import io.github.lukaszliniewicz.pandary.sync.NodeLifecycleOperationPayload
import io.github.lukaszliniewicz.pandary.sync.NodeLoanOperationPayload
import io.github.lukaszliniewicz.pandary.sync.NodeMoveOperationPayload
import io.github.lukaszliniewicz.pandary.sync.NodeQuantityOperationPayload
import io.github.lukaszliniewicz.pandary.sync.NodeRepresentativeMediaOperationPayload
import io.github.lukaszliniewicz.pandary.sync.NodeSplitOperationPart
import io.github.lukaszliniewicz.pandary.sync.NodeSplitOperationPayload
import io.github.lukaszliniewicz.pandary.sync.NodeStockOperationPayload
import io.github.lukaszliniewicz.pandary.sync.ProcessNodeOperationPayload
import io.github.lukaszliniewicz.pandary.sync.RemoteNodeDetail
import io.github.lukaszliniewicz.pandary.sync.RemoteNodeKind
import io.github.lukaszliniewicz.pandary.sync.RequestNodeReclassificationOperationPayload
import io.github.lukaszliniewicz.pandary.sync.RetryProcessingRunOperationPayload
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.text.tc
import java.io.File
import java.nio.charset.StandardCharsets
import java.security.MessageDigest
import java.text.Normalizer
import java.time.LocalDate
import java.util.UUID
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.conflate
import kotlinx.coroutines.flow.flatMapLatest
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.withContext
import kotlinx.serialization.SerializationException
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

private const val LEGACY_CURRENT_LOCATION_KEY = "current_location_id"

/** The place this phone started with, until [PandaryRepository.settleFirstPlace] has decided about it. */
private const val FIRST_PLACE_KEY = "first_place_id"
private const val CURRENT_LOCATION_KEY_PREFIX = "current_location_id:"
const val ACTIVE_WORKSPACE_KEY = "active_workspace_id"
const val ACTIVE_AUTHORITY_KEY = "active_authority_key"

/** Monotonic local session boundary; distinguishes A → B → A response races. */
const val ACTIVE_SESSION_GENERATION = "active_session_generation"
private const val MAX_LOCATION_NAME_LENGTH = 100
const val MAX_CANONICAL_NODE_NAME_LENGTH = 320
const val MAX_CANONICAL_NODE_DESCRIPTION_LENGTH = 100_000
const val MAX_MOBILE_CANONICAL_DESCRIPTION_LENGTH = 10_000
const val MAX_PROCESS_CONTEXT_NOTE_LENGTH = 2_000

private fun currentLocationKey(workspaceId: String?): String = workspaceId
    ?.trim()
    ?.takeIf(String::isNotEmpty)
    ?.let { "$CURRENT_LOCATION_KEY_PREFIX$it" }
    ?: LEGACY_CURRENT_LOCATION_KEY

/** Local-only dispatch material. The source path is intentionally not part of
 * the recovery domain/request models and is consumed only immediately before a
 * binary upload. */
internal data class CaptureRecoveryDispatchMedia(
    val manifest: CaptureRecoveryMediaManifest,
    val sourcePath: String,
)

internal data class CaptureRecoveryDispatchPlan(
    val plan: CaptureRecoveryPlan,
    val media: List<CaptureRecoveryDispatchMedia>,
)

class PandaryRepository(
    private val database: PandaryDatabase,
    /** Needed only when queueing a local crop; absent test/legacy construction fails closed. */
    private val appFilesDir: File? = null,
) {
    private val dao = database.pandaryDao()
    private val documentProjectionCache = DocumentProjectionCache()

    @OptIn(ExperimentalCoroutinesApi::class)
    fun observeSnapshot(): Flow<PandarySnapshot> = combine(
        dao.observeSetting(ACTIVE_WORKSPACE_KEY),
        dao.observeSetting(ACTIVE_AUTHORITY_KEY),
    ) { workspaceSetting, authoritySetting ->
        workspaceSetting?.value to authoritySetting?.value
    }.flatMapLatest { (workspaceId, authoritySetting) ->
        val activeAuthorityKey = authoritySetting?.trim()?.takeIf(String::isNotEmpty)
        val authorityKey = activeAuthorityKey
            ?: workspaceId?.trim()?.takeIf(String::isNotEmpty).orEmpty()
        val nodeKindSettings = activeAuthorityKey?.let { activeAuthority ->
            workspaceId?.trim()?.takeIf(String::isNotEmpty)?.let { activeWorkspace ->
                dao.observeSetting(NodeKindCache.settingKey(activeAuthority, activeWorkspace))
            }
        } ?: flowOf(null)
        val core = combine(
            dao.observeLocations(workspaceId),
            dao.observeCaptures(workspaceId),
            dao.observeCapturePhotos(workspaceId),
            dao.observeOutbox(workspaceId),
            dao.observeSetting(currentLocationKey(workspaceId)),
        ) { locations, captures, photos, outbox, current ->
            SnapshotCore(locations, captures, photos, outbox, current?.value)
        }
        val serverWork = combine(
            dao.observeProcessingRuns(workspaceId.orEmpty()),
            dao.observeNodeReclassifications(workspaceId.orEmpty()),
            dao.observeAttributeDefinitions(workspaceId.orEmpty()),
        ) { processingRuns, reclassifications, definitions ->
            Triple(processingRuns, reclassifications, definitions)
        }
        val serverState = combine(serverWork, nodeKindSettings) { work, nodeKindSetting ->
            work to NodeKindCache.decodeOrEmpty(nodeKindSetting?.value)
        }
        val unscopedQueue = combine(
            dao.observeLocations(null),
            dao.observeCaptures(null),
            dao.observeOutbox(null),
        ) { locations, captures, outbox ->
            UnscopedQueueState(locations, captures, outbox)
        }
        val coreWithChanges = combine(
            core,
            dao.observeSyncChanges(workspaceId.orEmpty()),
        ) { state, changes -> state to changes }
        val collectionState = combine(
            dao.observeCollections(authorityKey, workspaceId.orEmpty()),
            combine(
                dao.observeNodeCollectionMemberships(authorityKey, workspaceId.orEmpty()),
                dao.observeNodeCollectionIntents(authorityKey, workspaceId.orEmpty()),
            ) { memberships, intents -> memberships to intents },
        ) { collections, membershipsAndIntents -> collections to membershipsAndIntents }
        val activeSnapshot = combine(
            coreWithChanges,
            dao.observeSyncedNodes(workspaceId.orEmpty()),
            dao.observeMediaUploads(workspaceId),
            collectionState,
            serverState,
        ) { coreChange, syncedNodes, mediaUploads, collectionStateValue, serverState ->
            val (state, changes) = coreChange
            val (collectionEntities, membershipsAndIntents) = collectionStateValue
            val (collectionMemberships, collectionIntents) = membershipsAndIntents
            mapSnapshot(
                workspaceId,
                state.locations,
                state.captures,
                state.photos,
                state.outbox,
                state.currentLocationId,
                changes.map {
                    SyncActivityRecord(it.id, it.entityId, it.operation, it.createdAt)
                },
                syncedNodes,
                mediaUploads,
                collectionEntities,
                collectionMemberships,
                collectionIntents,
                serverState.first.first,
                serverState.first.second,
                serverState.first.third,
                nodeKinds = serverState.second,
                authorityKey = activeAuthorityKey,
                documentCache = documentProjectionCache,
            )
        }
        combine(
            activeSnapshot,
            unscopedQueue,
            dao.observeInactiveWorkspaceRetainedCount(workspaceId),
        ) { snapshot, unscoped, inactiveWorkspaceRetainedCount ->
            snapshot.copy(
                unscopedOutbox = if (workspaceId == null) {
                    snapshot.outbox
                } else {
                    mapUnscopedOutbox(unscoped)
                },
                inactiveWorkspaceRetainedCount = inactiveWorkspaceRetainedCount,
            )
        }
            // mapSnapshot resolves paths and decodes every cached detail, which
            // is real CPU work. Collectors are view-model scoped (Main), so the
            // projection itself must not run there.
            .flowOn(Dispatchers.Default)
            .conflate()
    }

    suspend fun activateWorkspace(workspaceId: String, authorityKey: String? = null) {
        require(workspaceId.isNotBlank()) { "The server omitted the workspace identity" }
        database.withTransaction {
            val previousWorkspaceId = dao.getSetting(ACTIVE_WORKSPACE_KEY)?.value
                ?.trim()
                ?.takeIf(String::isNotEmpty)
            val firstAuthenticatedWorkspace = previousWorkspaceId == null
            if (firstAuthenticatedWorkspace) {
                dao.claimUnscopedLocations(workspaceId)
                dao.claimUnscopedCaptures(workspaceId)
                dao.claimUnscopedMedia(workspaceId)
                dao.claimUnscopedOperations(workspaceId)
            }
            dao.upsertSetting(SettingEntity(ACTIVE_WORKSPACE_KEY, workspaceId))
            val suppliedAuthority = authorityKey?.trim()?.takeIf(String::isNotEmpty)
            if (suppliedAuthority != null) {
                val previousAuthority = dao.getSetting(ACTIVE_AUTHORITY_KEY)?.value
                    ?.trim()
                    ?.takeIf(String::isNotEmpty)
                if (previousAuthority != suppliedAuthority) {
                    val generation = dao.getSetting(ACTIVE_SESSION_GENERATION)?.value
                        ?.toLongOrNull()
                        ?: 0L
                    dao.upsertSetting(
                        SettingEntity(ACTIVE_SESSION_GENERATION, (generation + 1L).toString()),
                    )
                }
                dao.upsertSetting(SettingEntity(ACTIVE_AUTHORITY_KEY, suppliedAuthority))
            } else if (dao.getSetting(ACTIVE_AUTHORITY_KEY) == null) {
                // Legacy/offline initialization only. Authenticated callers must
                // supply their full identity namespace and never inherit a prior one.
                dao.upsertSetting(SettingEntity(ACTIVE_AUTHORITY_KEY, workspaceId))
            }
            if (firstAuthenticatedWorkspace) {
                ensureInitializedInsideTransaction(workspaceId)
            }
            reconcileCurrentLocationInsideTransaction(workspaceId)
        }
    }

    /** Replaces the active node-kind setting only if its captured session is still current. */
    suspend fun cacheNodeKinds(
        workspaceId: String,
        authorityKey: String,
        sessionGeneration: Long,
        kinds: List<NodeKindDefinition>,
    ): Boolean {
        val encodedKinds = NodeKindCache.encode(kinds)
        val expectedWorkspace = workspaceId.trim()
        val expectedAuthority = authorityKey.trim()
        val settingKey = NodeKindCache.settingKey(expectedAuthority, expectedWorkspace)
        return database.withTransaction {
            val activeWorkspace = dao.getSetting(ACTIVE_WORKSPACE_KEY)?.value
                ?.trim()
                ?.takeIf(String::isNotEmpty)
            val activeAuthority = dao.getSetting(ACTIVE_AUTHORITY_KEY)?.value
                ?.trim()
                ?.takeIf(String::isNotEmpty)
                ?: activeWorkspace
            val activeGeneration = dao.getSetting(ACTIVE_SESSION_GENERATION)?.value
                ?.toLongOrNull()
                ?: 0L
            if (
                activeWorkspace != expectedWorkspace ||
                activeAuthority != expectedAuthority ||
                activeGeneration != sessionGeneration
            ) {
                return@withTransaction false
            }
            dao.upsertSetting(SettingEntity(settingKey, encodedKinds))
            true
        }
    }

    /** Returns only definitions saved under this exact authority/workspace namespace. */
    suspend fun cachedNodeKinds(
        workspaceId: String,
        authorityKey: String,
    ): List<NodeKindDefinition> = NodeKindCache.decodeOrEmpty(
        dao.getSetting(NodeKindCache.settingKey(authorityKey, workspaceId))?.value,
    )

    fun allocateCaptureId(): String = PandaryIdentity.newUuidV7().toString()

    /**
     * Returns one summary per finalized logical capture retained by another
     * workspace. This is intentionally separate from [PandarySnapshot] and the
     * opaque Queue count; callers must already be authenticated for the target
     * workspace before asking for source identities.
     */
    suspend fun captureRecoveryCandidates(
        targetWorkspaceId: String,
    ): List<CaptureRecoveryCandidate> {
        require(targetWorkspaceId.isNotBlank()) { "A target workspace is required for recovery." }
        require(activeWorkspaceId() == targetWorkspaceId) {
            "The target workspace must be active before reviewing recovery candidates."
        }
        return dao.finalizedCapturesForRecovery(targetWorkspaceId).mapNotNull { capture ->
            val sourceWorkspaceId = capture.workspaceId ?: return@mapNotNull null
            val location = dao.getLocationInWorkspace(sourceWorkspaceId, capture.locationId)
                ?: return@mapNotNull null
            val sourceMedia = recoverySourceMedia(capture)
            val structuralFailure = recoveryStructuralFailure(capture, location, sourceMedia)
            if (structuralFailure != null) {
                // Orphan, malformed, and incomplete records are not candidates.
                return@mapNotNull null
            }
            val preflight = preflightCaptureRecoveryMediaOffMain(
                sourceMedia,
                appFilesDir,
            )
            val failure = when (preflight) {
                is CaptureRecoveryPreflightResult.Ready -> null

                is CaptureRecoveryPreflightResult.Rejected -> CaptureRecoveryPreflightFailure(
                    code = preflight.code,
                    mediaKind = preflight.mediaKind,
                    position = preflight.position,
                )
            }
            CaptureRecoveryCandidate(
                sourceWorkspaceId = sourceWorkspaceId,
                sourceCaptureId = capture.id,
                sourceLocationId = location.id,
                title = capture.title,
                mode = enumValueOf(capture.mode),
                createdAt = capture.createdAt,
                mediaCount = sourceMedia.size,
                eligibility = if (failure == null) {
                    CaptureRecoveryEligibility.Candidate
                } else {
                    CaptureRecoveryEligibility.PreflightFailed
                },
                preflightFailure = failure,
            )
        }
    }

    /**
     * Creates an immutable copy plan after a complete source-media preflight.
     * No capture, media-upload, sync-state, or ordinary outbox row is updated.
     * Repeating the exact source manifest returns the original plan; a changed
     * manifest is a conflict and leaves the database untouched.
     */
    suspend fun createCaptureRecoveryPlan(
        sourceWorkspaceId: String,
        sourceCaptureId: String,
        targetWorkspaceId: String,
        targetLocationId: String,
    ): CaptureRecoveryPlan = database.withTransaction {
        require(sourceWorkspaceId.isNotBlank() && targetWorkspaceId.isNotBlank()) {
            "Both source and target workspaces are required for recovery."
        }
        require(sourceWorkspaceId != targetWorkspaceId) {
            "A capture can only be recovered into a different workspace."
        }
        require(activeWorkspaceId() == targetWorkspaceId) {
            "The target workspace must be active before creating a recovery plan."
        }
        check(dao.getLocationInWorkspace(targetWorkspaceId, targetLocationId) != null) {
            "Choose a location in the active target workspace."
        }
        val capture = dao.getCaptureInWorkspace(sourceWorkspaceId, sourceCaptureId)
            ?: throw CaptureRecoveryPreflightException(
                CaptureRecoveryPreflightFailure(CaptureRecoveryPreflightFailureCode.OrphanCapture),
            )
        check(capture.persistenceState == CapturePersistenceState.Finalized.name) {
            "Only a finalized capture can be recovered."
        }
        val sourceLocation = dao.getLocationInWorkspace(sourceWorkspaceId, capture.locationId)
            ?: throw CaptureRecoveryPreflightException(
                CaptureRecoveryPreflightFailure(CaptureRecoveryPreflightFailureCode.OrphanCapture),
            )
        val sourceMedia = recoverySourceMedia(capture)
        recoveryStructuralFailure(capture, sourceLocation, sourceMedia)?.let { failure ->
            throw CaptureRecoveryPreflightException(failure)
        }
        val preflight = preflightCaptureRecoveryMediaOffMain(sourceMedia, appFilesDir)
        val verifiedMedia = when (preflight) {
            is CaptureRecoveryPreflightResult.Ready -> preflight.media

            is CaptureRecoveryPreflightResult.Rejected -> throw CaptureRecoveryPreflightException(
                CaptureRecoveryPreflightFailure(
                    code = preflight.code,
                    mediaKind = preflight.mediaKind,
                    position = preflight.position,
                ),
            )
        }
        val manifestSha256 = recoveryManifestSha256(capture, sourceLocation.id, verifiedMedia)
        val existing = dao.getCaptureRecoveryPlan(
            targetWorkspaceId,
            sourceWorkspaceId,
            sourceCaptureId,
        )
        if (existing != null) {
            if (existing.sourceManifestSha256 != manifestSha256) {
                throw CaptureRecoveryManifestConflictException(existing.id)
            }
            return@withTransaction existing.toDomain(
                dao.getCaptureRecoveryMedia(existing.id),
                wasExisting = true,
            )
        }

        val now = System.currentTimeMillis()
        val plan = CaptureRecoveryPlanEntity(
            id = PandaryIdentity.newUuidV7().toString(),
            targetWorkspaceId = targetWorkspaceId,
            targetLocationId = targetLocationId,
            sourceWorkspaceId = sourceWorkspaceId,
            sourceCaptureId = sourceCaptureId,
            sourceLocationId = sourceLocation.id,
            sourceMode = capture.mode,
            sourceTitle = capture.title,
            sourceTextNote = capture.textNote,
            sourceQuantity = capture.quantity,
            sourceCreatedAt = capture.createdAt,
            sourceManifestSha256 = manifestSha256,
            targetBatchId = PandaryIdentity.newUuidV7().toString(),
            targetClientOperationId = PandaryIdentity.newUuidV7().toString(),
            targetEntryId = PandaryIdentity.newUuidV7().toString(),
            targetClientEntryId = PandaryIdentity.newUuidV7().toString(),
            targetNodeId = PandaryIdentity.newUuidV7().toString(),
            targetObservationId = PandaryIdentity.newUuidV7().toString(),
            processingIntent = CaptureProcessingTiming.Later.processingIntent,
            state = CaptureRecoveryPlanState.Planned.name,
            createdAt = now,
            updatedAt = now,
        )
        dao.insertCaptureRecoveryPlan(plan)
        dao.insertCaptureRecoveryMedia(
            verifiedMedia.map { source ->
                CaptureRecoveryMediaEntity(
                    id = PandaryIdentity.newUuidV7().toString(),
                    planId = plan.id,
                    sourceMediaId = source.sourceMediaId,
                    clientUploadId = PandaryIdentity.newUuidV7().toString(),
                    mediaKind = source.mediaKind,
                    position = source.position,
                    sourcePath = source.path,
                    mimeType = source.mimeType,
                    sha256 = requireNotNull(source.storedSha256),
                    byteSize = requireNotNull(source.storedByteSize),
                    createdAt = now,
                )
            },
        )
        plan.toDomain(dao.getCaptureRecoveryMedia(plan.id), wasExisting = false)
    }

    /** Returns only the persisted plan projection; it does not expose paths. */
    suspend fun captureRecoveryPlan(planId: String): CaptureRecoveryPlan? {
        val entity = dao.getCaptureRecoveryPlan(planId) ?: return null
        return entity.toDomain(dao.getCaptureRecoveryMedia(planId), wasExisting = false)
    }

    /**
     * Revalidates the exact immutable recovery manifest immediately before a
     * recovery network operation. Paths remain local to the recovery-media row
     * and this local dispatch projection; callers must not serialize them.
     */
    internal suspend fun prepareCaptureRecoveryDispatch(
        planId: String,
    ): CaptureRecoveryDispatchPlan {
        val planEntity = dao.getCaptureRecoveryPlan(planId)
            ?: throw IllegalArgumentException("Capture recovery plan was not found")
        val entities = dao.getCaptureRecoveryMedia(planId)
        val sourceMedia = entities.map { media ->
            CaptureRecoverySourceMedia(
                sourceMediaId = media.sourceMediaId,
                workspaceId = planEntity.sourceWorkspaceId,
                mediaKind = media.mediaKind,
                position = media.position,
                path = media.sourcePath,
                mimeType = media.mimeType,
                storedSha256 = media.sha256,
                storedByteSize = media.byteSize,
            )
        }
        val verifiedMedia = when (
            val result = preflightCaptureRecoveryMediaOffMain(
                sourceMedia,
                appFilesDir,
            )
        ) {
            is CaptureRecoveryPreflightResult.Ready -> result.media

            is CaptureRecoveryPreflightResult.Rejected -> throw CaptureRecoveryPreflightException(
                CaptureRecoveryPreflightFailure(
                    code = result.code,
                    mediaKind = result.mediaKind,
                    position = result.position,
                ),
            )
        }
        require(verifiedMedia.size == entities.size) {
            "Capture recovery media changed while the plan was being prepared"
        }
        val manifestMedia = entities.map { media ->
            media.toRecoveryManifest()
        }
        require(verifiedMedia.map { it.sourceMediaId } == entities.map { it.sourceMediaId }) {
            "Capture recovery media ordering changed while the plan was being prepared"
        }
        return CaptureRecoveryDispatchPlan(
            plan = planEntity.toDomain(entities, wasExisting = false),
            media = verifiedMedia.zip(manifestMedia).map { (verified, manifest) ->
                CaptureRecoveryDispatchMedia(manifest = manifest, sourcePath = verified.path)
            },
        )
    }

    /**
     * Re-verifies only the single media file about to be uploaded. The full
     * manifest was checked when the plan was prepared; re-hashing every file
     * before each upload made an N-file recovery hash N+1 passes. Re-checking
     * just this media keeps the time-of-check/time-of-use guarantee: a file
     * changed since the first preflight is still rejected before its bytes are
     * sent.
     */
    internal suspend fun verifyCaptureRecoveryMediaForUpload(
        planId: String,
        manifestId: String,
    ): CaptureRecoveryDispatchMedia {
        val planEntity = dao.getCaptureRecoveryPlan(planId)
            ?: throw IllegalArgumentException("Capture recovery plan was not found")
        val entities = dao.getCaptureRecoveryMedia(planId)
        val entity = entities.firstOrNull { it.id == manifestId }
            ?: throw CaptureRecoveryPreflightException(
                CaptureRecoveryPreflightFailure(
                    CaptureRecoveryPreflightFailureCode.UnexpectedMedia,
                ),
            )
        val sourceMedia = entities.map { media ->
            CaptureRecoverySourceMedia(
                sourceMediaId = media.sourceMediaId,
                workspaceId = planEntity.sourceWorkspaceId,
                mediaKind = media.mediaKind,
                position = media.position,
                path = media.sourcePath,
                mimeType = media.mimeType,
                storedSha256 = media.sha256,
                storedByteSize = media.byteSize,
            )
        }
        val verified = when (
            val result = withContext(Dispatchers.IO) {
                verifyRecoveryMediaBeforeUpload(
                    sourceMedia,
                    entity.sourceMediaId,
                    appFilesDir,
                )
            }
        ) {
            is CaptureRecoveryPreflightResult.Ready -> result.media.singleOrNull()
                ?: throw CaptureRecoveryPreflightException(
                    CaptureRecoveryPreflightFailure(
                        CaptureRecoveryPreflightFailureCode.UnexpectedMedia,
                    ),
                )

            is CaptureRecoveryPreflightResult.Rejected -> throw CaptureRecoveryPreflightException(
                CaptureRecoveryPreflightFailure(
                    code = result.code,
                    mediaKind = result.mediaKind,
                    position = result.position,
                ),
            )
        }
        return CaptureRecoveryDispatchMedia(
            manifest = entity.toRecoveryManifest(),
            sourcePath = verified.path,
        )
    }

    private fun CaptureRecoveryMediaEntity.toRecoveryManifest() = CaptureRecoveryMediaManifest(
        id = id,
        sourceMediaId = sourceMediaId,
        clientUploadId = clientUploadId,
        mediaKind = mediaKind,
        position = position,
        mimeType = mimeType.trim().lowercase(),
        sha256 = sha256.trim().lowercase(),
        byteSize = byteSize,
    )

    private suspend fun preflightCaptureRecoveryMediaOffMain(
        sourceMedia: List<CaptureRecoverySourceMedia>,
        appFilesDir: File?,
    ): CaptureRecoveryPreflightResult = withContext(Dispatchers.IO) {
        preflightCaptureRecoveryMedia(sourceMedia, appFilesDir)
    }

    /** Atomic compare-and-set state transition for process-death-safe retries. */
    internal suspend fun updateCaptureRecoveryState(
        planId: String,
        expectedStates: Set<CaptureRecoveryPlanState>,
        state: CaptureRecoveryPlanState,
        updatedAt: Long = System.currentTimeMillis(),
    ): Boolean {
        require(expectedStates.isNotEmpty()) { "At least one expected recovery state is required" }
        return dao.updateCaptureRecoveryState(
            planId = planId,
            expectedStates = expectedStates.map(CaptureRecoveryPlanState::name),
            state = state.name,
            updatedAt = updatedAt,
        ) == 1
    }

    suspend fun referencedCaptureMediaPaths(): Set<String> =
        dao.referencedCaptureMediaPaths().toSet()

    /** Draft identities protect deterministic pending-audio recovery files at startup. */
    suspend fun captureDraftIds(): Set<String> = dao.captureDraftIds().toSet()

    suspend fun ensureInitialized() {
        database.withTransaction {
            val workspaceId = dao.getSetting(ACTIVE_WORKSPACE_KEY)?.value
            if (workspaceId == null) {
                ensureInitializedInsideTransaction(null)
            } else {
                reconcileCurrentLocationInsideTransaction(workspaceId)
            }
        }
    }

    /**
     * Reconciles presentation state after a server pull has populated a newly
     * activated workspace. It never creates or uploads a guessed location.
     */
    suspend fun reconcileActiveWorkspace() {
        database.withTransaction {
            dao.getSetting(ACTIVE_WORKSPACE_KEY)?.value
                ?.trim()
                ?.takeIf(String::isNotEmpty)
                ?.let { workspaceId -> reconcileCurrentLocationInsideTransaction(workspaceId) }
        }
    }

    private suspend fun ensureInitializedInsideTransaction(workspaceId: String?) {
        if (dao.countLocations(workspaceId) != 0) return
        val home = buildLocationEntity(
            request = NewLocationRequest(
                parentId = null,
                name = t("Home"),
                kind = LocationKind.House,
                markerStrategy = MarkerStrategy.MarkLater,
            ),
            workspaceId = workspaceId,
        )
        dao.insertLocation(home)
        queueLocationOperations(home)
        dao.upsertSetting(SettingEntity(currentLocationKey(workspaceId), home.id))
        dao.upsertSetting(SettingEntity(FIRST_PLACE_KEY, home.id))
    }

    /**
     * Whether the place this phone started with has to wait for a look at the household. One
     * that somebody has used stays in any case, so nothing waits for that.
     */
    suspend fun hasUnsettledFirstPlace(workspaceId: String): Boolean = database.withTransaction {
        val place = firstPlace(workspaceId) ?: return@withTransaction false
        val used = isUsed(place)
        if (used) dao.deleteSetting(FIRST_PLACE_KEY)
        !used
    }

    /**
     * A phone starts with a place of its own, so that something can be put away before there is
     * a server. A household that has places does not need another one, so it goes, unless
     * somebody has used it by then. Returns false while the household has not been seen whole.
     */
    suspend fun settleFirstPlace(workspaceId: String, sawEverything: Boolean): Boolean =
        database.withTransaction {
            val place = firstPlace(workspaceId) ?: return@withTransaction true
            if (!sawEverything) return@withTransaction false
            val household = projectSyncedCatalogueNodes(
                dao.topLevelSyncedNodes(workspaceId),
                emptyList(),
            ).mapNotNull(SyncedCatalogueNode::toCaptureDestinationLocation)
            if (household.isNotEmpty() && !isUsed(place)) {
                dao.deleteOperationsFor(place.id)
                dao.deleteLocation(place.id)
                val key = currentLocationKey(workspaceId)
                if (dao.getSetting(key)?.value == place.id) {
                    // With several to choose from, the person is asked for a place.
                    when (val only = household.singleOrNull()) {
                        null -> dao.deleteSetting(key)
                        else -> dao.upsertSetting(SettingEntity(key, only.id))
                    }
                }
            }
            dao.deleteSetting(FIRST_PLACE_KEY)
            true
        }

    private suspend fun firstPlace(workspaceId: String): LocationEntity? =
        dao.getSetting(FIRST_PLACE_KEY)?.value
            ?.let { dao.getLocationInWorkspace(workspaceId, it) }

    private suspend fun isUsed(place: LocationEntity): Boolean {
        val creation = dao.operationsFor(place.id).singleOrNull()
            ?.takeIf { it.operation == OutboxOperation.CreateLocation.name && it.attemptCount == 0 }
        return creation == null || place.serverVersion != null ||
            place.updatedAt != place.createdAt || dao.isPlaceReferredTo(place.id, creation.id)
    }

    private suspend fun reconcileCurrentLocationInsideTransaction(workspaceId: String) {
        val key = currentLocationKey(workspaceId)
        val places = dao.locationsInWorkspace(workspaceId)
        val unavailable = dao.locallySuppressedNodeIds(workspaceId).toSet() +
            places.filter { it.archivedAt != null }.map(LocationEntity::id)
        val currentId = dao.getSetting(key)?.value
        // A chosen canonical container is a capture destination even though it has no
        // locations row, so it must survive workspace activation and every drain.
        // An archived one stays too. Nothing is saved into it: the person is asked for a place.
        val currentResolves = currentId != null && (
            captureDestinationInWorkspace(workspaceId, currentId) != null ||
                dao.getSyncedNode(workspaceId, currentId)?.archivedAt != null
            )
        val legacyId = dao.getSetting(LEGACY_CURRENT_LOCATION_KEY)?.value
            ?.let { locationId -> dao.getLocationInWorkspace(workspaceId, locationId) }
            ?.takeUnless { it.id in unavailable }
            ?.id
        val fallbackId = places.firstOrNull { it.id !in unavailable }?.id
        when (val decision = currentLocationDecision(currentResolves, legacyId, fallbackId)) {
            CurrentLocationDecision.Keep -> Unit

            is CurrentLocationDecision.Replace ->
                dao.upsertSetting(SettingEntity(key, decision.id))

            CurrentLocationDecision.Clear -> dao.deleteSetting(key)
        }
    }

    /**
     * The place that holds this name under this parent. An archived one gives the name up and
     * gets a key of its own, since nobody can see what would be in the way.
     */
    private suspend fun siblingInUse(
        workspaceId: String?,
        parentScope: String,
        normalizedName: String,
    ): LocationEntity? {
        val holder = dao.findSibling(workspaceId, parentScope, normalizedName) ?: return null
        if (holder.archivedAt == null) return holder
        dao.upsertLocation(holder.copy(normalizedName = "$normalizedName#${holder.id}"))
        return null
    }

    private suspend fun visibleLocationInWorkspace(
        workspaceId: String?,
        locationId: String,
    ): LocationEntity? = dao.getLocationInWorkspace(workspaceId, locationId)
        ?.takeUnless {
            workspaceId != null &&
                dao.getSyncedNode(workspaceId, locationId).suppressesLocalProjection()
        }

    /**
     * Resolves a capture destination. A local place row wins whenever one exists, so its
     * stored name and workspace stay authoritative and existing drafts behave exactly as
     * before. Otherwise an active, fully cached canonical container is accepted without
     * creating a local location row.
     */
    private suspend fun captureDestinationInWorkspace(
        workspaceId: String?,
        destinationId: String,
    ): CaptureDestination? {
        val location = visibleLocationInWorkspace(workspaceId, destinationId)
        if (location != null) {
            return resolveCaptureDestination(location, null, workspaceId)
        }
        if (workspaceId == null) return null
        val entity = dao.getSyncedNode(workspaceId, destinationId) ?: return null
        // Its cached ancestors come too, so a parent known only by its suggested name is
        // named in this path exactly as in the capture sheet's list.
        val lineage = buildList {
            add(entity)
            val seen = mutableSetOf(entity.id)
            var parentId = entity.parentId
            while (parentId != null && seen.add(parentId)) {
                val parent = dao.getSyncedNode(workspaceId, parentId) ?: break
                add(parent)
                parentId = parent.parentId
            }
        }
        val node = projectSyncedCatalogueNodes(lineage, emptyList())
            .firstOrNull { projected -> projected.id == destinationId }
        return resolveCaptureDestination(null, node, workspaceId)
    }

    /** Walks cached parent links (synced node rows, then local place rows) to refuse a cycle. */
    private suspend fun isCachedDescendantOf(
        workspaceId: String,
        candidateId: String,
        ancestorId: String,
    ): Boolean = isDescendantIn(candidateId, ancestorId) { id ->
        dao.getSyncedNode(workspaceId, id)?.parentId
            ?: dao.getLocationInWorkspace(workspaceId, id)?.parentId
    }

    suspend fun selectLocation(locationId: String) {
        database.withTransaction {
            val workspaceId = activeWorkspaceId()
            captureDestinationInWorkspace(workspaceId, locationId)
                ?: throw MissingParentLocationException()
            dao.upsertSetting(SettingEntity(currentLocationKey(workspaceId), locationId))
        }
    }

    suspend fun createLocation(
        request: NewLocationRequest,
        makeCurrent: Boolean = true,
    ): LocationNode = database.withTransaction {
        val displayName = LocationNames.displayName(request.name)
        require(displayName.isNotBlank()) { t("Give this location a name.") }
        require(displayName.length <= MAX_LOCATION_NAME_LENGTH) {
            t(
                "Location names must be {max} characters or fewer.",
                "max" to MAX_LOCATION_NAME_LENGTH,
            )
        }
        val activeWorkspaceId = activeWorkspaceId()
        val activeAuthority = activeAuthorityKey(activeWorkspaceId)
        val activeNodeKinds = if (activeWorkspaceId != null && activeAuthority != null) {
            cachedNodeKinds(activeWorkspaceId, activeAuthority)
        } else {
            emptyList()
        }
        request.canonicalKindKey?.let { requestedKindKey ->
            val definition = activeNodeKinds.firstOrNull { it.key == requestedKindKey }
            require(definition?.isContainer == true) {
                t("Refresh place types before choosing this type.")
            }
        }
        // The parent may be a local place or a synced container, exactly as for a
        // capture: standing at a scanned box and adding a place inside it must work.
        // Its id is the server's node id either way, so the queued create can name it.
        val parent = request.parentId?.let { parentId ->
            captureDestinationInWorkspace(activeWorkspaceId, parentId)
                ?: throw MissingParentLocationException()
        }
        val workspaceId = parent?.workspaceId ?: activeWorkspaceId
        val scope = LocationNames.parentScope(request.parentId)
        val normalizedName = LocationNames.normalizedName(displayName)
        if (siblingInUse(workspaceId, scope, normalizedName) != null) {
            throw DuplicateLocationNameException(displayName)
        }

        var inserted: LocationEntity? = null
        repeat(5) {
            if (inserted != null) return@repeat
            val candidate = buildLocationEntity(request.copy(name = displayName), workspaceId)
            if (dao.countShortCode(candidate.shortCode) != 0) return@repeat
            try {
                dao.insertLocation(candidate)
                inserted = candidate
            } catch (constraint: SQLiteConstraintException) {
                if (dao.findSibling(workspaceId, scope, normalizedName) != null) {
                    throw DuplicateLocationNameException(displayName)
                }
                if (dao.countShortCode(candidate.shortCode) == 0) throw constraint
            }
        }
        val location =
            checkNotNull(inserted) { t("Could not allocate a unique location identity.") }
        queueLocationOperations(location)
        if (makeCurrent) {
            dao.upsertSetting(SettingEntity(currentLocationKey(workspaceId), location.id))
        }
        location.toDomain(
            breadcrumb = displayName,
            depth = 0,
            directCaptureCount = 0,
            nodeKindsByKey = activeNodeKinds.associateBy(NodeKindDefinition::key),
        )
    }

    /**
     * Durably inserts or replaces a draft's exact local evidence without creating
     * ingestion identities, media-upload rows, or outbox work.  A scope may contain
     * only one active draft; amending that draft must use its original capture ID.
     */
    suspend fun persistCaptureDraft(draft: CaptureDraft): CaptureRecord = database.withTransaction {
        val workspaceId = activeWorkspaceId()
        val destination = captureDestinationInWorkspace(workspaceId, draft.locationId)
            ?: throw MissingParentLocationException()
        require(draft.id.isNotBlank() && draft.id == draft.id.trim()) {
            t("A capture draft needs a stable identifier.")
        }
        val existing = dao.getCapture(draft.id)
        if (existing != null) {
            check(existing.persistenceState == CapturePersistenceState.Draft.name) {
                t("This capture has already been finalized and cannot be amended.")
            }
            require(existing.workspaceId == destination.workspaceId) {
                t("A capture draft cannot move between workspaces.")
            }
        }
        require(existing == null || existing.targetNodeId == draft.targetNodeId) {
            t("A saved capture draft cannot change its target record.")
        }
        var targetTitle: String? = null
        val target = draft.targetNodeId?.let { nodeId ->
            require(canonicalUuid(nodeId) == nodeId) { t("Choose a valid target record.") }
            val authority = dao.getSetting(ACTIVE_AUTHORITY_KEY)?.value
            require(!authority.isNullOrBlank() && draft.targetAuthorityKey == authority) {
                t("The active account changed. Reopen the record before adding evidence.")
            }
            require(existing == null || existing.targetAuthorityKey == authority) {
                t("This evidence draft belongs to another account.")
            }
            requireNotNull(workspaceId) { t("Sign in before adding evidence to a record.") }
            val node = dao.getSyncedNode(workspaceId, nodeId)
                ?: throw IllegalStateException(t("This record is not stored on this phone yet."))
            require(node.isEditableCanonicalNode()) {
                t("Only an active record stored on this phone can receive added evidence.")
            }
            val remote = node.decodeMatchingRemoteDetail()
            require(!remote.isArchivedCanonicalRecord() && !remote.isDeletedCanonicalRecord()) {
                t("Only an active record stored on this phone can receive added evidence.")
            }
            val kindLabel = remote.kind.displayName.takeIf(String::isNotBlank)
                ?: displayKey(remote.kind.key, "Record")
            targetTitle = remote.cachedCatalogueTitle(node.title)
                ?: remote.suggestedCatalogueTitle()
                ?: "Untitled ${kindLabel.lowercase(java.util.Locale.ROOT)}"
            remote
        }
        val timing = draft.processingTiming
        val activeDraft = dao.activeCaptureDraft(destination.workspaceId)
        check(activeDraft == null || activeDraft.id == draft.id) {
            t("Finish or discard the active capture draft before starting another one.")
        }

        val cleaned = draft.cleanedForPersistence()
        val now = System.currentTimeMillis()
        val entity = CaptureEntity(
            id = draft.id,
            workspaceId = destination.workspaceId,
            locationId = draft.locationId,
            mode = draft.mode.name,
            title = if (target != null) {
                existing?.title ?: "Add to $targetTitle".take(200)
            } else {
                captureTitle(draft.mode, cleaned.textNote)
            },
            textNote = cleaned.textNote,
            photoPath = cleaned.photoPaths.firstOrNull(),
            audioPath = cleaned.audioPath,
            quantity = draft.quantity,
            createdAt = existing?.createdAt ?: now,
            updatedAt = now,
            syncState = SyncState.Pending.name,
            persistenceState = CapturePersistenceState.Draft.name,
            processingTiming = timing.name,
            processingIntent = timing.processingIntent,
            targetNodeId = draft.targetNodeId,
            targetNodeTitle = if (existing !=
                null
            ) {
                existing.targetNodeTitle
            } else {
                targetTitle
            },
            targetAuthorityKey = if (target != null) draft.targetAuthorityKey else null,
        )
        dao.upsertCapture(entity)
        dao.deleteCapturePhotos(entity.id)
        dao.upsertCapturePhotos(
            cleaned.photoPaths.mapIndexed { position, path ->
                CapturePhotoEntity(captureId = entity.id, position = position, path = path)
            },
        )

        entity.toDomain(destination.breadcrumb, cleaned.photoPaths)
    }

    /**
     * Atomically converts a durable draft into its one CreateObservation operation and
     * all of its media-upload operations.  A finalized ID is deliberately idempotent:
     * it returns the original record without creating replacement ingestion identities
     * or duplicate durable work.
     */
    suspend fun finalizeCaptureDraft(captureId: String): CaptureRecord = database.withTransaction {
        val capture = dao.getCapture(captureId)
            ?: throw IllegalArgumentException(t("This capture draft no longer exists."))
        val workspaceId = activeWorkspaceId()
        require(capture.workspaceId == workspaceId) {
            t("A capture draft cannot be finalized from another workspace.")
        }
        val destination = captureDestinationInWorkspace(workspaceId, capture.locationId)
            ?: throw MissingParentLocationException()
        val photoPaths = dao.getCapturePhotos(capture.id).map(CapturePhotoEntity::path).ifEmpty {
            listOfNotNull(capture.photoPath)
        }
        if (capture.persistenceState == CapturePersistenceState.Finalized.name) {
            return@withTransaction capture.toDomain(destination.breadcrumb, photoPaths)
        }
        check(capture.persistenceState == CapturePersistenceState.Draft.name) {
            t("This capture has an unknown persistence state and cannot be finalized.")
        }
        if (capture.targetNodeId != null) {
            require(capture.targetAuthorityKey == dao.getSetting(ACTIVE_AUTHORITY_KEY)?.value) {
                t("This evidence draft belongs to another account.")
            }
            val target = dao.getSyncedNode(requireNotNull(workspaceId), capture.targetNodeId)
            require(target != null && target.isEditableCanonicalNode()) {
                t("Only an active record stored on this phone can receive added evidence.")
            }
        }
        validateFinalizableCapture(capture, photoPaths)
        check(
            capture.ingestionBatchId == null &&
                capture.ingestionEntryId == null &&
                capture.clientEntryId == null &&
                capture.observationId == null,
        ) {
            "A draft with ingestion identities cannot be finalized safely."
        }

        if (capture.targetNodeId != null) {
            return@withTransaction finalizeSupplement(capture, destination, photoPaths)
        }

        val now = System.currentTimeMillis()
        val finalized = capture.copy(
            persistenceState = CapturePersistenceState.Finalized.name,
            syncState = SyncState.Pending.name,
            updatedAt = now,
            ingestionBatchId = PandaryIdentity.newUuidV7().toString(),
            ingestionEntryId = PandaryIdentity.newUuidV7().toString(),
            clientEntryId = PandaryIdentity.newUuidV7().toString(),
            observationId = PandaryIdentity.newUuidV7().toString(),
        )
        dao.upsertCapture(finalized)

        val captureOperationId = PandaryIdentity.newUuidV7().toString()
        val plan = captureFinalizationPlan(
            destination = destination,
            // A local place may still owe its own CreateLocation. A canonical container
            // was already created by the server, so it never gains a dependency.
            openLocationDependencyId = if (destination.isSyncedContainer) {
                null
            } else {
                latestLocationDependency(destination.id)
            },
        )
        dao.insertOutbox(
            OutboxEntity(
                id = captureOperationId,
                workspaceId = finalized.workspaceId,
                aggregateType = "capture",
                aggregateId = finalized.id,
                operation = OutboxOperation.CreateObservation.name,
                schemaVersion = LOCAL_OPERATION_SCHEMA_VERSION,
                payloadJson = PrinterJson.format.encodeToString(
                    CaptureOperationPayload(
                        batchId = requireNotNull(finalized.ingestionBatchId),
                        entryId = requireNotNull(finalized.ingestionEntryId),
                        clientEntryId = requireNotNull(finalized.clientEntryId),
                        observationId = requireNotNull(finalized.observationId),
                        processingIntent = finalized.processingIntent,
                        isRequest = finalized.isRequest(),
                    ),
                ),
                dependencyId = plan.locationDependencyId,
                createdAt = now,
                state = SyncState.Pending.name,
            ),
        )
        val media = buildMediaUploads(finalized, photoPaths, finalized.audioPath, now)
        media.forEach { upload ->
            dao.upsertMediaUpload(upload)
            dao.insertOutbox(
                OutboxEntity(
                    id = upload.id,
                    workspaceId = finalized.workspaceId,
                    aggregateType = "media",
                    aggregateId = upload.id,
                    operation = OutboxOperation.UploadMedia.name,
                    schemaVersion = LOCAL_OPERATION_SCHEMA_VERSION,
                    dependencyId = captureOperationId,
                    createdAt = now + upload.position + if (upload.mediaKind == "audio") 100 else 1,
                    state = SyncState.Pending.name,
                ),
            )
        }
        finalized.toDomain(plan.destinationBreadcrumb, photoPaths)
    }

    private suspend fun finalizeSupplement(
        capture: CaptureEntity,
        destination: CaptureDestination,
        photoPaths: List<String>,
    ): CaptureRecord {
        val now = System.currentTimeMillis()
        val targetId = requireNotNull(capture.targetNodeId)
        val authority = requireNotNull(capture.targetAuthorityKey)
        val observationId = PandaryIdentity.newUuidV7().toString()
        val appendId = PandaryIdentity.newUuidV7().toString()
        // The target must still be cached and current. Any record, a place or container
        // included, keeps the processing choice made for the addition.
        requireNotNull(dao.getSyncedNode(requireNotNull(capture.workspaceId), targetId))
            .decodeMatchingRemoteDetail()
        val intent = capture.processingIntent
        val finalized = capture.copy(
            persistenceState = CapturePersistenceState.Finalized.name,
            observationId = observationId,
            updatedAt = now,
        )
        dao.upsertCapture(finalized)
        val media = buildMediaUploads(finalized, photoPaths, capture.audioPath, now)
        var dependency: String? = null
        media.forEachIndexed { index, upload ->
            dao.upsertMediaUpload(upload)
            dao.insertOutbox(
                OutboxEntity(
                    id = upload.id,
                    workspaceId = capture.workspaceId,
                    aggregateType = "media",
                    aggregateId = upload.id,
                    operation = OutboxOperation.UploadMedia.name,
                    dependencyId = dependency,
                    createdAt = now + index,
                    state = SyncState.Pending.name,
                ),
            )
            dependency = upload.id
        }
        dao.insertOutbox(
            OutboxEntity(
                id = appendId,
                workspaceId = capture.workspaceId,
                aggregateType = "capture",
                aggregateId = capture.id,
                operation = OutboxOperation.AppendObservation.name,
                payloadJson = PrinterJson.format.encodeToString(
                    AppendObservationOperationPayload(
                        captureId = capture.id,
                        nodeId = targetId,
                        authorityKey = authority,
                        observationId = observationId,
                        rawUserText = capture.textNote,
                        mediaUploadIds = media.map(MediaUploadEntity::id),
                        capturedAt = java.time.Instant.ofEpochMilli(capture.createdAt).toString(),
                        processingIntent = intent,
                        isRequest = capture.isRequest(),
                    ),
                ),
                dependencyId = dependency,
                createdAt = now + media.size,
                state = SyncState.Pending.name,
            ),
        )
        if (intent != "none") {
            dao.insertOutbox(
                OutboxEntity(
                    id = PandaryIdentity.newUuidV7().toString(),
                    workspaceId = capture.workspaceId,
                    aggregateType = "node_processing",
                    aggregateId = targetId,
                    operation = OutboxOperation.ProcessNode.name,
                    payloadJson = PrinterJson.format.encodeToString(
                        ProcessNodeOperationPayload(
                            nodeId = targetId,
                            observationId = observationId,
                            authorityKey = authority,
                        ),
                    ),
                    dependencyId = appendId,
                    createdAt = now + media.size + 1,
                    state = SyncState.Pending.name,
                ),
            )
        }
        return finalized.toDomain(destination.breadcrumb, photoPaths)
    }

    /**
     * Deletes only an unfinalized draft and returns its former app-private evidence
     * paths after the database transaction commits.  The caller must pass those paths
     * to [CaptureFiles.deleteDiscardedDraftFiles]; startup orphan cleanup remains the
     * crash-recovery path if the process dies before that best-effort file removal.
     */
    suspend fun discardCaptureDraft(captureId: String): List<String> = database.withTransaction {
        val capture = dao.getCapture(captureId) ?: return@withTransaction emptyList()
        require(capture.workspaceId == activeWorkspaceId()) {
            t("A capture draft cannot be discarded from another workspace.")
        }
        check(capture.persistenceState == CapturePersistenceState.Draft.name) {
            t("Only an unfinalized capture draft can be discarded.")
        }
        val photoPaths = dao.getCapturePhotos(capture.id).map(CapturePhotoEntity::path).ifEmpty {
            listOfNotNull(capture.photoPath)
        }
        val paths =
            photoPaths + listOfNotNull(capture.audioPath?.trim()?.takeIf(String::isNotEmpty))
        dao.deleteCapture(capture.id)
        paths
    }

    /** Compatibility path for callers that still save a completed capture in one action. */
    suspend fun saveCapture(draft: CaptureDraft): CaptureRecord {
        persistCaptureDraft(draft)
        return finalizeCaptureDraft(draft.id)
    }

    suspend fun renameLocation(locationId: String, requestedName: String): LocationNode =
        database.withTransaction {
            val workspaceId = activeWorkspaceId()
            val location = visibleLocationInWorkspace(workspaceId, locationId)
                ?: throw MissingParentLocationException()
            val name = LocationNames.displayName(requestedName)
            require(name.isNotBlank()) { t("Give this location a name.") }
            require(name.length <= MAX_LOCATION_NAME_LENGTH) {
                t(
                    "Location names must be {max} characters or fewer.",
                    "max" to MAX_LOCATION_NAME_LENGTH,
                )
            }
            val normalized = LocationNames.normalizedName(name)
            val sibling = siblingInUse(location.workspaceId, location.parentScope, normalized)
            if (sibling != null && sibling.id != location.id) {
                throw DuplicateLocationNameException(name)
            }
            val now = System.currentTimeMillis()
            val expectedVersion = nextExpectedVersion(location)
            val changed = location.copy(
                name = name,
                normalizedName = normalized,
                updatedAt = now,
                syncState = SyncState.Pending.name,
            )
            dao.upsertLocation(changed)
            val dependency = latestLocationDependency(location.id)
            dao.insertOutbox(
                OutboxEntity(
                    id = PandaryIdentity.newUuidV7().toString(),
                    workspaceId = location.workspaceId,
                    aggregateType = "node",
                    aggregateId = location.id,
                    operation = OutboxOperation.EditNode.name,
                    payloadJson = PrinterJson.format.encodeToString(
                        NodeEditOperationPayload(
                            expectedVersion = expectedVersion,
                            provisionalName = name,
                        ),
                    ),
                    dependencyId = dependency,
                    createdAt = now,
                    state = SyncState.Pending.name,
                ),
            )
            changed.toDomain(name, 0, 0)
        }

    suspend fun moveLocation(locationId: String, newParentId: String?): LocationNode =
        database.withTransaction {
            val workspaceId = activeWorkspaceId()
            val location = visibleLocationInWorkspace(workspaceId, locationId)
                ?: throw MissingParentLocationException()
            val parent = newParentId?.let { visibleLocationInWorkspace(workspaceId, it) }
            if (newParentId != null && parent == null) throw MissingParentLocationException()
            require(parent == null || parent.workspaceId == location.workspaceId) {
                t("A location cannot move between workspaces.")
            }
            var ancestor = parent
            while (ancestor != null) {
                require(ancestor.id != location.id) { t("A location cannot contain itself.") }
                ancestor = ancestor.parentId?.let {
                    visibleLocationInWorkspace(workspaceId, it)
                }
            }
            val now = System.currentTimeMillis()
            val expectedVersion = nextExpectedVersion(location)
            val changed = location.copy(
                parentId = newParentId,
                parentScope = LocationNames.parentScope(newParentId),
                updatedAt = now,
                syncState = SyncState.Pending.name,
            )
            val duplicate = siblingInUse(
                changed.workspaceId,
                changed.parentScope,
                changed.normalizedName,
            )
            if (duplicate != null && duplicate.id != location.id) {
                throw DuplicateLocationNameException(location.name)
            }
            dao.upsertLocation(changed)
            val ownCreate = latestLocationDependency(location.id)
            val parentCreate = newParentId?.let { latestLocationDependency(it) }
            dao.insertOutbox(
                OutboxEntity(
                    id = PandaryIdentity.newUuidV7().toString(),
                    workspaceId = location.workspaceId,
                    aggregateType = "node",
                    aggregateId = location.id,
                    operation = OutboxOperation.MoveNode.name,
                    payloadJson = PrinterJson.format.encodeToString(
                        NodeMoveOperationPayload(
                            expectedVersion = expectedVersion,
                            newParentId = newParentId,
                            reason = "Android offline move",
                        ),
                    ),
                    dependencyId = ownCreate ?: parentCreate,
                    createdAt = now,
                    state = SyncState.Pending.name,
                ),
            )
            changed.toDomain(location.name, 0, 0)
        }

    /**
     * Records a canonical edit in the same Room transaction as its durable outbox row.
     *
     * The API treats `properties` as replacement data, so this name/description edit
     * deliberately omits them. The complete authoritative cached detail remains local
     * for an honest offline projection, without becoming mutation input.
     * The stored server version deliberately remains unchanged until the idempotent
     * operation is acknowledged. A second open node mutation is refused instead of
     * creating a speculative version chain or overwriting its intent.
     */
    suspend fun editCanonicalNode(
        nodeId: String,
        requestedName: String,
        requestedDescription: String?,
        descriptionEdited: Boolean,
    ) {
        database.withTransaction {
            val workspaceId = dao.getSetting(ACTIVE_WORKSPACE_KEY)?.value
                ?.trim()
                ?.takeIf(String::isNotEmpty)
                ?: throw IllegalStateException(t("Sign in before editing a catalogue record."))
            val node = dao.getSyncedNode(workspaceId, nodeId)
                ?: throw IllegalStateException(t("This record is not stored on this phone yet."))
            require(node.workspaceId == workspaceId) {
                t("This record belongs to a different workspace. Refresh before editing.")
            }
            require(node.isEditableCanonicalNode()) {
                t(
                    "This record is no longer available for editing on this phone. Refresh and try again.",
                )
            }
            require(node.version >= 1) {
                t("This record is missing a server version. Refresh before editing.")
            }
            require(dao.latestOpenNodeOperation(node.id) == null) {
                t(
                    "This record already has a local change waiting to sync. Review it in Queue before editing again.",
                )
            }

            val name = canonicalNodeName(requestedName)
            val remote = runCatching {
                PrinterJson.format.decodeFromString<RemoteNodeDetail>(node.detailJson)
            }.getOrElse {
                throw IllegalStateException(
                    t("This cached record is incomplete. Refresh before editing."),
                )
            }
            require(remote.id == node.id && remote.version == node.version) {
                t("This cached record changed while loading. Refresh before editing.")
            }
            require(remote.archivedAt == null && remote.recordState.isEditableRecordState()) {
                t(
                    "This record is no longer available for editing on this phone. Refresh and try again.",
                )
            }
            val optimisticDescription = if (descriptionEdited) {
                canonicalNodeDescription(requestedDescription)
            } else {
                // The API permits 100k characters while this phone deliberately caps
                // editable text at 10k. Preserve the cached authoritative value byte
                // for byte when the user only changes the name.
                remote.description
            }
            require(name != remote.provisionalName || optimisticDescription != remote.description) {
                t("Change the name or description before saving.")
            }

            val now = System.currentTimeMillis()
            val operationId = PandaryIdentity.newUuidV7().toString()
            val payload = NodeEditOperationPayload(
                expectedVersion = node.version,
                provisionalName = name,
                // The durable operation contains only the field the user chose to
                // change. The cached detail below remains complete for offline use.
                description = optimisticDescription.takeIf { descriptionEdited },
                descriptionEdited = descriptionEdited,
            )
            val optimisticRemote = remote.copy(
                provisionalName = name,
                description = optimisticDescription,
            )
            dao.upsertSyncedNode(
                node.copy(
                    title = name,
                    detailJson = PrinterJson.format.encodeToString(optimisticRemote),
                ),
            )
            dao.insertOutbox(
                OutboxEntity(
                    id = operationId,
                    workspaceId = workspaceId,
                    aggregateType = "node",
                    aggregateId = node.id,
                    operation = OutboxOperation.EditNode.name,
                    schemaVersion = LOCAL_OPERATION_SCHEMA_VERSION,
                    payloadJson = PrinterJson.format.encodeToString(payload),
                    createdAt = now,
                    state = SyncState.Pending.name,
                ),
            )
        }
    }

    /**
     * Queues one typed attribute change against the exact cached canonical version.
     * Attribute endpoints are intentionally not folded into `EditNode`: that PATCH
     * route has replacement semantics and would risk dropping values the phone does
     * not understand. The complete remote detail stays byte-for-byte cached until a
     * successful server response replaces it.
     */
    suspend fun setCanonicalNodeAttribute(
        nodeId: String,
        stableKey: String,
        requestedValue: JsonElement,
        unit: String? = null,
    ) {
        queueCanonicalNodeAttribute(nodeId, stableKey, requestedValue, unit, clear = false)
    }

    /** Queues an explicit server-side clear; JSON null is never repurposed as clear. */
    suspend fun clearCanonicalNodeAttribute(nodeId: String, stableKey: String) {
        queueCanonicalNodeAttribute(nodeId, stableKey, value = null, unit = null, clear = true)
    }

    private suspend fun queueCanonicalNodeAttribute(
        nodeId: String,
        stableKey: String,
        value: JsonElement?,
        unit: String?,
        clear: Boolean,
    ) {
        database.withTransaction {
            val node = requireNodeForPropertyChange(nodeId)
            val workspaceId = node.workspaceId
            val remote = node.decodeMatchingRemoteDetailForAttribute()
            val definition = dao.getAttributeDefinition(workspaceId, stableKey)
                ?.toDomainOrNull()
                ?: throw IllegalStateException(
                    t("This property definition is not stored on this phone. Sync first."),
                )
            require(definition.stableKey == stableKey && definition.appliesTo(remote.kind.key)) {
                t("This property does not apply to this record. Refresh and try again.")
            }
            require(definition.mutationPinSupported) {
                t("Update this Pandary server before changing properties from the phone.")
            }
            require(unit == null || definition.units.isEmpty() || unit in definition.units) {
                t("This unit is no longer offered. Choose another one.")
            }
            val canonicalValue = if (clear) {
                null
            } else {
                validateMobileAttributeValue(definition, requireNotNull(value)).getOrElse { error ->
                    throw IllegalArgumentException(
                        error.message ?: t("This property value is invalid."),
                    )
                }
            }
            val now = System.currentTimeMillis()
            dao.insertOutbox(
                OutboxEntity(
                    id = PandaryIdentity.newUuidV7().toString(),
                    workspaceId = workspaceId,
                    aggregateType = "node",
                    aggregateId = node.id,
                    operation = if (clear) {
                        OutboxOperation.ClearNodeAttribute.name
                    } else {
                        OutboxOperation.SetNodeAttribute.name
                    },
                    schemaVersion = LOCAL_OPERATION_SCHEMA_VERSION,
                    payloadJson = PrinterJson.format.encodeToString(
                        NodeAttributeOperationPayload(
                            expectedVersion = node.version,
                            stableKey = definition.stableKey,
                            definitionId = definition.id,
                            definitionRevision = definition.revision,
                            value = canonicalValue,
                            unit = unit,
                        ),
                    ),
                    createdAt = now,
                    state = SyncState.Pending.name,
                ),
            )
        }
    }

    /** Records who has the thing now; [loan] replaces an earlier one whole, null takes it back. */
    suspend fun setCanonicalNodeLoan(nodeId: String, loan: Loan?) {
        val lentTo = loan?.lentTo?.trim()
        require(loan == null || !lentTo.isNullOrEmpty()) { t("Say who has it.") }
        require((lentTo?.length ?: 0) <= MAX_BORROWER_LENGTH) { t("This name is too long.") }
        require(loan?.lentOn == null || loan.dueBack == null || loan.dueBack >= loan.lentOn) {
            t("The return date is before the day it was lent.")
        }
        database.withTransaction {
            val node = requireNodeForPropertyChange(nodeId)
            val remote = node.decodeMatchingRemoteDetailForAttribute()
            val definition = dao.getAttributeDefinition(node.workspaceId, LENT_TO_KEY)
                ?.toDomainOrNull()
            require(loan == null || definition?.appliesTo(remote.kind.key) == true) {
                t(
                    "This kind of record cannot be lent. Sync first, or allow it on the “Lent to” property.",
                )
            }
            val now = System.currentTimeMillis()
            dao.insertOutbox(
                OutboxEntity(
                    id = PandaryIdentity.newUuidV7().toString(),
                    workspaceId = node.workspaceId,
                    aggregateType = "node",
                    aggregateId = node.id,
                    operation = OutboxOperation.SetNodeLoan.name,
                    schemaVersion = LOCAL_OPERATION_SCHEMA_VERSION,
                    payloadJson = PrinterJson.format.encodeToString(
                        NodeLoanOperationPayload(
                            expectedVersion = node.version,
                            lentTo = lentTo,
                            lentOn = loan?.lentOn?.toString(),
                            dueBack = loan?.dueBack?.toString(),
                        ),
                    ),
                    createdAt = now,
                    state = SyncState.Pending.name,
                ),
            )
        }
    }

    /**
     * Saves the numbers a person entered over those of [version]; the ones left out stay, and
     * null clears one.
     */
    suspend fun setCanonicalNodeStock(nodeId: String, version: Int?, numbers: Map<String, Int?>) {
        require(numbers.isNotEmpty() && (STOCK_KEYS + QUANTITY_KEY).containsAll(numbers.keys)) {
            t("There is nothing to save.")
        }
        database.withTransaction {
            val node = requireNodeForPropertyChange(nodeId)
            require(node.version == version) {
                t(
                    "This record changed in the meantime, so nothing was saved. Look again and repeat it.",
                )
            }
            numbers.forEach { (key, number) ->
                if (number == null) return@forEach
                val definition = requireStockProperty(node, key)
                validateMobileAttributeValue(definition, JsonPrimitive(number)).getOrThrow()
            }
            insertStockOperation(
                node,
                OutboxOperation.SetNodeStock,
                PrinterJson.format.encodeToString(
                    NodeStockOperationPayload(expectedVersion = node.version, numbers = numbers),
                ),
            )
        }
    }

    /**
     * Counts units added, or used when [by] is negative. It pins no version and says how many,
     * so counts can queue up here and add up with what others did meanwhile.
     */
    suspend fun changeCanonicalNodeQuantity(nodeId: String, by: Int) {
        require(by != 0 && by in -MAX_QUANTITY..MAX_QUANTITY) { t("Say how many.") }
        database.withTransaction {
            val node = requireNodeForPropertyChange(
                nodeId,
                goesOnAfter = OutboxOperation.ChangeNodeQuantity,
            )
            requireStockProperty(node, QUANTITY_KEY)
            insertStockOperation(
                node,
                OutboxOperation.ChangeNodeQuantity,
                PrinterJson.format.encodeToString(NodeQuantityOperationPayload(by)),
            )
        }
    }

    private suspend fun requireStockProperty(
        node: SyncedNodeEntity,
        key: String,
    ): AttributeDefinition {
        val kindKey = node.decodeMatchingRemoteDetailForAttribute().kind.key
        val definition = dao.getAttributeDefinition(node.workspaceId, key)?.toDomainOrNull()
        require(definition?.valueType == "number" && definition.appliesTo(kindKey)) {
            t(
                "This kind of record is not kept in stock. Sync first, or allow it on the property.",
            )
        }
        return definition
    }

    private suspend fun insertStockOperation(
        node: SyncedNodeEntity,
        operation: OutboxOperation,
        payloadJson: String,
    ) {
        val now = System.currentTimeMillis()
        dao.insertOutbox(
            OutboxEntity(
                id = PandaryIdentity.newUuidV7().toString(),
                workspaceId = node.workspaceId,
                aggregateType = "node",
                aggregateId = node.id,
                operation = operation.name,
                schemaVersion = LOCAL_OPERATION_SCHEMA_VERSION,
                payloadJson = payloadJson,
                createdAt = now,
                state = SyncState.Pending.name,
            ),
        )
    }

    private suspend fun requireNodeForPropertyChange(
        nodeId: String,
        /** The one waiting change that does not stand in the way. */
        goesOnAfter: OutboxOperation? = null,
    ): SyncedNodeEntity {
        val workspaceId = dao.getSetting(ACTIVE_WORKSPACE_KEY)?.value
            ?.trim()
            ?.takeIf(String::isNotEmpty)
            ?: throw IllegalStateException(t("Sign in before changing a property."))
        val node = dao.getSyncedNode(workspaceId, nodeId)
            ?: throw IllegalStateException(t("This record is not stored on this phone yet."))
        require(node.workspaceId == workspaceId && node.isEditableCanonicalNode()) {
            t(
                "Only an active record stored on this phone can change properties. Refresh and try again.",
            )
        }
        require(node.version >= 1) {
            t("This record is missing a server version. Refresh before changing properties.")
        }
        val waiting = dao.latestOpenNodeOperation(node.id)
        require(waiting == null || waiting.operation == goesOnAfter?.name) {
            t("This record already has a local change waiting to sync. Review it in Queue first.")
        }
        return node
    }

    /**
     * Moves one cached canonical item into an active cached structural record.
     *
     * The exact server version and destination UUID are durable outbox input. The
     * local parent is updated in the same Room transaction so an offline move is
     * immediately visible, while the authoritative server version remains pinned
     * until acknowledgement. Structural records deliberately stay on the existing
     * Places workflow; this first Phase 6 slice cannot create containment cycles.
     *
     * With [asPart] the item is fitted in the destination, which is then any thing
     * rather than a place. Every other move takes it out of what it was fitted in.
     */
    suspend fun moveCanonicalItem(nodeId: String, newParentId: String?, asPart: Boolean = false) {
        database.withTransaction {
            val workspaceId = dao.getSetting(ACTIVE_WORKSPACE_KEY)?.value
                ?.trim()
                ?.takeIf(String::isNotEmpty)
                ?: throw IllegalStateException(t("Sign in before moving a catalogue record."))
            val node = dao.getSyncedNode(workspaceId, nodeId)
                ?: throw IllegalStateException(t("This record is not stored on this phone yet."))
            require(node.workspaceId == workspaceId && node.isEditableCanonicalNode()) {
                t("Only an active record stored on this phone can be moved. Refresh and try again.")
            }
            require(node.version >= 1) {
                t("This record is missing a server version. Refresh before moving it.")
            }
            require(dao.latestOpenNodeOperation(node.id) == null) {
                t(
                    "This record already has a local change waiting to sync. Review it in Queue first.",
                )
            }
            val remote = node.decodeMatchingRemoteDetailForMove()
            require(!remote.kind.isStructuralCanonicalKind()) {
                t("Move places from the Places screen. This action moves catalogue items only.")
            }
            require(remote.parentId == node.parentId) {
                t("This cached location is inconsistent. Refresh before moving the record.")
            }
            require(newParentId != node.parentId || asPart != remote.isPart) {
                t("Choose a different destination.")
            }
            require(!asPart || newParentId != null) { t("Choose the thing it is fitted in.") }

            if (newParentId != null) {
                require(newParentId != node.id) { t("A record cannot contain itself.") }
                val destination = dao.getSyncedNode(workspaceId, newParentId)
                    ?: throw IllegalStateException(
                        t(
                            "That destination is not stored on this phone. Refresh Places and try again.",
                        ),
                    )
                require(
                    destination.workspaceId == workspaceId && destination.isEditableCanonicalNode(),
                ) {
                    t("Choose an active destination in this workspace.")
                }
                val remoteDestination = destination.decodeMatchingRemoteDetailForMove()
                if (asPart) {
                    require(!remoteDestination.kind.isStructuralCanonicalKind()) {
                        t("A place has no parts. Choose the thing it is fitted in.")
                    }
                } else {
                    require(remoteDestination.isContainerRecord()) {
                        t("Catalogue items can move only into a place or container.")
                    }
                }
                require(!isCachedDescendantOf(workspaceId, newParentId, node.id)) {
                    t("A record cannot be moved inside its own contents.")
                }
            }

            val now = System.currentTimeMillis()
            val optimisticRemote = remote.copy(
                parentId = newParentId,
                isPart = asPart,
                // Out of one thing and into another, it still belongs where it was kept.
                keptBeforeId = when {
                    !asPart -> null
                    remote.isPart -> remote.keptBeforeId
                    else -> node.parentId
                },
                // Force the projection to rebuild a truthful path from cached parents.
                // The server supplies its canonical breadcrumb on acknowledgement.
                breadcrumb = emptyList(),
            )
            dao.upsertSyncedNode(
                node.copy(
                    parentId = newParentId,
                    detailJson = PrinterJson.format.encodeToString(optimisticRemote),
                ),
            )
            dao.insertOutbox(
                OutboxEntity(
                    id = PandaryIdentity.newUuidV7().toString(),
                    workspaceId = workspaceId,
                    aggregateType = "node",
                    aggregateId = node.id,
                    operation = OutboxOperation.MoveNode.name,
                    schemaVersion = LOCAL_OPERATION_SCHEMA_VERSION,
                    payloadJson = PrinterJson.format.encodeToString(
                        NodeMoveOperationPayload(
                            expectedVersion = node.version,
                            newParentId = newParentId,
                            asPart = asPart,
                            reason = "Android catalogue move",
                        ),
                    ),
                    createdAt = now,
                    state = SyncState.Pending.name,
                ),
            )
        }
    }

    /**
     * Splits one exact cached quantity into two durable, client-identified results.
     *
     * Unlike a containment move, this intentionally does not invent optimistic
     * result records: the server atomically archives the source and creates both
     * descendants. Queue holds the full partition and stable result UUIDs until an
     * idempotent acknowledgement lets the drainer cache all three canonical rows.
     */
    suspend fun splitCanonicalQuantity(
        nodeId: String,
        firstQuantity: Int,
        firstName: String,
        secondName: String,
    ) {
        database.withTransaction {
            val workspaceId = dao.getSetting(ACTIVE_WORKSPACE_KEY)?.value
                ?.trim()
                ?.takeIf(String::isNotEmpty)
                ?: throw IllegalStateException(
                    t("Sign in before splitting a catalogue quantity."),
                )
            val node = dao.getSyncedNode(workspaceId, nodeId)
                ?: throw IllegalStateException(t("This record is not stored on this phone yet."))
            require(node.workspaceId == workspaceId && node.isEditableCanonicalNode()) {
                t("Only an active record stored on this phone can be split. Refresh and try again.")
            }
            require(node.version >= 1) {
                t("This record is missing a server version. Refresh before splitting it.")
            }
            require(dao.latestOpenNodeOperation(node.id) == null) {
                t(
                    "This record already has a local change waiting to sync. Review it in Queue first.",
                )
            }
            val remote = node.decodeMatchingRemoteDetailForSplit()
            require(!remote.kind.isStructuralCanonicalKind() && remote.directChildCount == 0) {
                t("Only a leaf catalogue item can be split on this phone.")
            }
            val sourceQuantity = remote.canonicalQuantity()
                ?: throw IllegalStateException(
                    t(
                        "This record has no accepted whole-number quantity to split. Refresh and try again.",
                    ),
                )
            require(sourceQuantity >= 2) {
                t("A quantity needs at least two units before it can be split.")
            }
            require(firstQuantity in 1 until sourceQuantity) {
                t(
                    "The first result must contain between 1 and {maximum} units.",
                    "maximum" to (sourceQuantity - 1),
                )
            }
            val parts = listOf(
                NodeSplitOperationPart(
                    id = PandaryIdentity.newUuidV7().toString(),
                    name = canonicalNodeName(firstName),
                    quantity = firstQuantity,
                ),
                NodeSplitOperationPart(
                    id = PandaryIdentity.newUuidV7().toString(),
                    name = canonicalNodeName(secondName),
                    quantity = sourceQuantity - firstQuantity,
                ),
            )
            require(parts.map(NodeSplitOperationPart::name).distinct().size == parts.size) {
                t("Give the two resulting records different names.")
            }
            val now = System.currentTimeMillis()
            dao.insertOutbox(
                OutboxEntity(
                    id = PandaryIdentity.newUuidV7().toString(),
                    workspaceId = workspaceId,
                    aggregateType = "node",
                    aggregateId = node.id,
                    operation = OutboxOperation.SplitNode.name,
                    schemaVersion = LOCAL_OPERATION_SCHEMA_VERSION,
                    payloadJson = PrinterJson.format.encodeToString(
                        NodeSplitOperationPayload(
                            expectedVersion = node.version,
                            sourceQuantity = sourceQuantity,
                            parts = parts,
                            note = "Quantity split from Android",
                        ),
                    ),
                    createdAt = now,
                    state = SyncState.Pending.name,
                ),
            )
        }
    }

    /**
     * Queues the richer manual split editor exactly as its cached source was shown.
     *
     * There are deliberately no optimistic source/result rows. All source, image and
     * open-operation checks happen again inside this one Room transaction, so a saved
     * editor cannot enqueue work against a switched workspace or replaced cache detail.
     */
    suspend fun queueManualSplit(draft: SplitDraft) {
        require(draft.proposalId == null) {
            t("This Review proposal must use the proposal split flow.")
        }
        queueSplit(draft)
    }

    /**
     * Queues a manual or current Review proposal split. The durable outbox remains
     * one `SplitNode` shape; the proposal ID and immutable item positions make the
     * server decide the proposal atomically with the lineage operation.
     */
    suspend fun queueSplit(draft: SplitDraft) {
        val validated = draft.requireValidSplit()
        // Hash/stat checks are intentionally outside Room's transaction. The short
        // transaction below only re-reads the exact upload row and matches this
        // immutable manifest, avoiding image I/O while the database is locked.
        val cropManifests = validated.parts
            .mapNotNull { part -> part.cropSource }
            .distinctBy(SplitCropLocalSource::localUploadId)
            .associateWith { source ->
                val filesDir = requireNotNull(appFilesDir) {
                    t("This original is not available for a safe crop on this phone.")
                }
                verifySplitCropLocalSource(source, filesDir)
                    ?: throw IllegalArgumentException(
                        t("This original is not available for a safe crop on this phone."),
                    )
            }
        database.withTransaction {
            val workspaceId = dao.getSetting(ACTIVE_WORKSPACE_KEY)?.value
                ?.trim()
                ?.takeIf(String::isNotEmpty)
                ?: throw IllegalStateException(
                    t("Sign in before splitting a catalogue record."),
                )
            require(validated.source.workspaceId == workspaceId) {
                t(
                    "The active workspace changed while this split was open. Reopen the record and try again.",
                )
            }
            val node = dao.getSyncedNode(workspaceId, validated.source.nodeId)
                ?: throw IllegalStateException(t("This record is not stored on this phone yet."))
            require(node.workspaceId == workspaceId && node.isEditableCanonicalNode()) {
                t("Only an active record stored on this phone can be split. Refresh and try again.")
            }
            require(node.version >= 1 && node.version == validated.source.expectedVersion) {
                t("This record changed while the split was open. Refresh and try again.")
            }
            require(dao.latestOpenNodeOperation(node.id) == null) {
                t(
                    "This record already has a local change waiting to sync. Review it in Queue first.",
                )
            }
            val remote = node.decodeMatchingRemoteDetailForSplit()
            require(remote.archivedAt == null && remote.recordState.isEditableRecordState()) {
                t("This record is no longer available for splitting. Refresh and try again.")
            }
            require(remote.kind.key == validated.source.kindKey) {
                t("This record's type changed while the split was open. Refresh and try again.")
            }
            require(!remote.kind.isStructuralCanonicalKind() && remote.directChildCount == 0) {
                t("Only a leaf catalogue item can be split on this phone.")
            }
            if (validated.mode ==
                io.github.lukaszliniewicz.pandary.domain.ManualSplitMode.DivideQuantity
            ) {
                val sourceQuantity = remote.canonicalQuantity()
                require(
                    sourceQuantity == validated.source.canonicalQuantity && sourceQuantity != null,
                ) {
                    t(
                        "The accepted quantity changed while the split was open. Refresh and try again.",
                    )
                }
            }
            val remoteImageIds = remote.availableImageMediaIds()
            validated.parts.forEach { part ->
                require(part.allowedEvidenceMediaIds.all { mediaId -> mediaId in remoteImageIds }) {
                    t(
                        "A proposed image is no longer attached to this record. Refresh and try again.",
                    )
                }
                part.representativeMediaId?.let { mediaId ->
                    require(mediaId in remoteImageIds) {
                        t(
                            "A selected image is no longer attached to this record. Refresh and try again.",
                        )
                    }
                    require(mediaId in part.allowedEvidenceMediaIds) {
                        t(
                            "A selected image is not assigned to this split result. Refresh and try again.",
                        )
                    }
                }
                part.crop?.let { crop ->
                    require(
                        part.representativeMediaId == null && crop.sourceMediaId in remoteImageIds,
                    ) {
                        t(
                            "A crop source is no longer attached to this record. Refresh and try again.",
                        )
                    }
                    require(crop.sourceMediaId in part.allowedEvidenceMediaIds) {
                        t(
                            "A crop source is not assigned to this split result. Refresh and try again.",
                        )
                    }
                    val source = requireNotNull(part.cropSource) {
                        t("This original is not available for a safe crop on this phone.")
                    }
                    require(source.mediaId == crop.sourceMediaId) {
                        t("This original is not available for a safe crop on this phone.")
                    }
                    val manifest = requireNotNull(cropManifests[source]) {
                        t("This original is not available for a safe crop on this phone.")
                    }
                    requireMatchingCropUpload(workspaceId, source, manifest)
                }
            }

            val operationId = PandaryIdentity.newUuidV7().toString()
            val now = System.currentTimeMillis()
            dao.insertOutbox(
                OutboxEntity(
                    id = operationId,
                    workspaceId = workspaceId,
                    aggregateType = "node",
                    aggregateId = node.id,
                    operation = OutboxOperation.SplitNode.name,
                    schemaVersion = LOCAL_OPERATION_SCHEMA_VERSION,
                    payloadJson = PrinterJson.format.encodeToString(
                        NodeSplitOperationPayload(
                            expectedVersion = node.version,
                            proposalId = validated.proposalId,
                            inheritSourceFacts = validated.inheritSourceFacts,
                            parts = validated.parts.map { part ->
                                NodeSplitOperationPart(
                                    id = part.id,
                                    quantity = part.quantity,
                                    proposalPosition = part.proposalPosition,
                                    kindKey = part.kindKey,
                                    provisionalName = part.name,
                                    description = part.description,
                                    representativeMediaId = part.representativeMediaId,
                                    crop = part.crop,
                                )
                            },
                            note = validated.note,
                        ),
                    ),
                    createdAt = now,
                    state = SyncState.Pending.name,
                ),
            )
        }
    }

    private suspend fun requireMatchingCropUpload(
        workspaceId: String,
        source: SplitCropLocalSource,
        manifest: SplitCropFileManifest,
    ) {
        val upload = dao.getMediaUploadInWorkspace(workspaceId, source.localUploadId)
            ?: throw IllegalStateException(
                t("This original is no longer stored on this phone. Refresh and try again."),
            )
        require(
            upload.workspaceId == workspaceId && upload.id == source.localUploadId &&
                upload.mediaKind == "photo" && upload.mimeType.startsWith("image/") &&
                upload.state == SyncState.Synced.name && upload.serverMediaId == source.mediaId &&
                upload.path == source.path && upload.sha256 == source.sha256 &&
                upload.byteSize == source.byteSize &&
                manifest.localUploadId == source.localUploadId &&
                manifest.mediaId == source.mediaId && manifest.path == source.path &&
                manifest.sha256 == source.sha256 && manifest.byteSize == source.byteSize,
        ) {
            t("This original changed while the split was open. Refresh and try again.")
        }
    }

    /**
     * Remembers that the next photo this phone adds to [nodeId] should become its cover. The sync
     * drainer applies it once that photo has reached the server, so it works offline too.
     */
    suspend fun requestPlaceCover(nodeId: String) {
        val workspaceId = dao.getSetting(ACTIVE_WORKSPACE_KEY)?.value?.trim()
            ?.takeIf(String::isNotEmpty) ?: return
        dao.upsertSetting(
            SettingEntity(
                placeCoverIntentKey(workspaceId, nodeId),
                System.currentTimeMillis().toString(),
            ),
        )
    }

    /** Forgets a cover request whose camera session ended without saving a photo. */
    suspend fun cancelPlaceCover(nodeId: String) {
        val workspaceId = dao.getSetting(ACTIVE_WORKSPACE_KEY)?.value?.trim()
            ?.takeIf(String::isNotEmpty) ?: return
        dao.deleteSetting(placeCoverIntentKey(workspaceId, nodeId))
    }

    /**
     * Queues one exact cover-selection intent without claiming the server changed.
     *
     * Candidate IDs come only from the cached canonical node detail returned by the
     * server. A null candidate means "return to automatic" and is available only when
     * that same detail explicitly says the current selection is manual.
     */
    suspend fun setCanonicalRepresentativeMedia(nodeId: String, mediaAssetId: String?) {
        database.withTransaction {
            val workspaceId = dao.getSetting(ACTIVE_WORKSPACE_KEY)?.value
                ?.trim()
                ?.takeIf(String::isNotEmpty)
                ?: throw IllegalStateException(t("Sign in before changing a cover photo."))
            val node = dao.getSyncedNode(workspaceId, nodeId)
                ?: throw IllegalStateException(t("This record is not stored on this phone yet."))
            require(node.workspaceId == workspaceId && node.isEditableCanonicalNode()) {
                t(
                    "Only an active record stored on this phone can change its cover. Refresh and try again.",
                )
            }
            require(node.version >= 1) {
                t("This record is missing a server version. Refresh before changing its cover.")
            }
            require(dao.latestOpenNodeOperation(node.id) == null) {
                t(
                    "This record already has a local change waiting to sync. Review it in Queue first.",
                )
            }
            val remote = node.decodeMatchingRemoteDetailForRepresentativeMedia()
            if (mediaAssetId == null) {
                require(remote.representativeMediaSource == "manual") {
                    t("This record already uses automatic cover selection.")
                }
            } else {
                require(canonicalUuid(mediaAssetId) == mediaAssetId) {
                    t("The selected image has an invalid server identity. Refresh and try again.")
                }
                require(mediaAssetId in remote.availableImageMediaIds()) {
                    t("That image is no longer attached to this record. Refresh and try again.")
                }
                require(
                    remote.representativeMediaId != mediaAssetId ||
                        remote.representativeMediaSource != "manual",
                ) { t("That image is already the manually selected cover.") }
            }
            val operationId = PandaryIdentity.newUuidV7().toString()
            dao.insertOutbox(
                OutboxEntity(
                    id = operationId,
                    workspaceId = workspaceId,
                    aggregateType = "node",
                    aggregateId = node.id,
                    operation = OutboxOperation.SetRepresentativeMedia.name,
                    schemaVersion = LOCAL_OPERATION_SCHEMA_VERSION,
                    payloadJson = PrinterJson.format.encodeToString(
                        NodeRepresentativeMediaOperationPayload(
                            expectedVersion = node.version,
                            mediaAssetId = mediaAssetId,
                        ),
                    ),
                    createdAt = System.currentTimeMillis(),
                    state = SyncState.Pending.name,
                ),
            )
        }
    }

    /**
     * Queues an archive or restore against the exact cached canonical version.
     *
     * The canonical cache deliberately remains untouched until the server answers.
     * A lifecycle request is therefore visible as durable local intent in Queue,
     * rather than pretending that this phone already changed the server record.
     */
    suspend fun setCanonicalNodeArchived(
        nodeId: String,
        archived: Boolean,
        reason: LeftAs? = null,
    ) {
        database.withTransaction {
            val workspaceId = dao.getSetting(ACTIVE_WORKSPACE_KEY)?.value
                ?.trim()
                ?.takeIf(String::isNotEmpty)
                ?: throw IllegalStateException(t("Sign in before changing a catalogue record."))
            val node = dao.getSyncedNode(workspaceId, nodeId)
                ?: throw IllegalStateException(t("This record is not stored on this phone yet."))
            require(node.workspaceId == workspaceId) {
                t("This record belongs to a different workspace. Refresh before trying again.")
            }
            require(!node.isDeletedCanonicalNode()) {
                t(
                    "This record was deleted on the server and cannot be changed from this phone.",
                )
            }
            require(node.version >= 1) {
                t("This record is missing a server version. Refresh before trying again.")
            }
            require(dao.latestOpenNodeOperation(node.id) == null) {
                t(
                    "This record already has a local change waiting to sync. Review it in Queue first.",
                )
            }
            val remote = runCatching {
                PrinterJson.format.decodeFromString<RemoteNodeDetail>(node.detailJson)
            }.getOrElse {
                throw IllegalStateException(
                    t("This cached record is incomplete. Refresh before trying again."),
                )
            }
            require(remote.id == node.id && remote.version == node.version) {
                t("This cached record changed while loading. Refresh before trying again.")
            }
            require(!remote.isDeletedCanonicalRecord()) {
                t(
                    "This record was deleted on the server and cannot be changed from this phone.",
                )
            }
            val currentlyArchived = node.isArchivedCanonicalNode()
            require(remote.isArchivedCanonicalRecord() == currentlyArchived) {
                t("This cached record is inconsistent. Refresh before trying again.")
            }
            if (archived) {
                require(!currentlyArchived) { t("This record is already archived.") }
            } else {
                require(currentlyArchived) { t("This record is already active.") }
            }

            val now = System.currentTimeMillis()
            dao.insertOutbox(
                OutboxEntity(
                    id = PandaryIdentity.newUuidV7().toString(),
                    workspaceId = workspaceId,
                    aggregateType = "node",
                    aggregateId = node.id,
                    operation = if (archived) {
                        OutboxOperation.ArchiveNode.name
                    } else {
                        OutboxOperation.RestoreNode.name
                    },
                    schemaVersion = LOCAL_OPERATION_SCHEMA_VERSION,
                    payloadJson = PrinterJson.format.encodeToString(
                        NodeLifecycleOperationPayload(
                            expectedVersion = node.version,
                            reason = reason?.wireValue?.takeIf { archived },
                        ),
                    ),
                    createdAt = now,
                    state = SyncState.Pending.name,
                ),
            )
        }
    }

    /**
     * Queues one explicit request to process evidence already linked to a cached,
     * active node. Ready records require an exact server-eligible evidence source.
     * It never turns an unsent local capture into a process request or guesses a
     * source observation from generic JSON.
     */
    suspend fun requestCanonicalNodeProcessing(
        nodeId: String,
        observationId: String,
        contextNote: String?,
    ) {
        database.withTransaction {
            val workspaceId = activeWorkspaceIdForProcessing()
            val node = dao.getSyncedNode(workspaceId, nodeId)
                ?: throw IllegalStateException(t("This record is not stored on this phone yet."))
            require(node.workspaceId == workspaceId && node.isProcessableCanonicalNode()) {
                t(
                    "This record has no eligible evidence stored on this phone. Refresh and try again.",
                )
            }
            require(node.version >= 1) {
                t("This record is missing a server version. Refresh before processing.")
            }
            require(dao.latestOpenNodeOperation(node.id) == null) {
                t("This record has a local change waiting to sync. Review it in Queue first.")
            }
            require(dao.latestOpenOperation(node.id, OutboxOperation.ProcessNode.name) == null) {
                t("A processing request for this record is already waiting to reach Pandary.")
            }
            require(dao.latestActiveProcessingRun(workspaceId, node.id) == null) {
                t("Pandary is already processing this record. Refresh its status instead.")
            }
            val remote = node.decodeMatchingRemoteDetail()
            require(remote.isProcessableCanonicalRecord()) {
                t(
                    "This record has no eligible evidence stored on this phone. Refresh and try again.",
                )
            }
            val sourceId = canonicalUuid(observationId)
                ?: throw IllegalArgumentException(t("Choose a valid cached evidence source."))
            require(sourceId in remote.processableObservationIds()) {
                t(
                    "This record has no eligible evidence stored on this phone. Refresh and try again.",
                )
            }
            val authorityKey = if (remote.recordState.trim().lowercase() != "captured") {
                requireNotNull(
                    dao.getSetting(ACTIVE_AUTHORITY_KEY)?.value?.takeIf(String::isNotBlank),
                ) {
                    t(
                        "This record has no eligible evidence stored on this phone. Refresh and try again.",
                    )
                }
            } else {
                null
            }
            val cleanContext = canonicalProcessContextNote(contextNote)
            val now = System.currentTimeMillis()
            dao.insertOutbox(
                OutboxEntity(
                    id = PandaryIdentity.newUuidV7().toString(),
                    workspaceId = workspaceId,
                    aggregateType = "node_processing",
                    aggregateId = node.id,
                    operation = OutboxOperation.ProcessNode.name,
                    schemaVersion = LOCAL_OPERATION_SCHEMA_VERSION,
                    payloadJson = PrinterJson.format.encodeToString(
                        ProcessNodeOperationPayload(
                            nodeId = node.id,
                            observationId = sourceId,
                            contextNote = cleanContext,
                            authorityKey = authorityKey,
                        ),
                    ),
                    createdAt = now,
                    state = SyncState.Pending.name,
                ),
            )
        }
    }

    /**
     * Retry is intentionally unavailable until an exact run GET has advertised the
     * idempotent-retry contract.  An older server ignoring an unknown header must not
     * receive a replayable Android retry request.
     */
    suspend fun retryProcessingRun(runId: String) {
        database.withTransaction {
            val workspaceId = activeWorkspaceIdForProcessing()
            val run = dao.getProcessingRun(workspaceId, runId)
                ?: throw IllegalStateException(
                    t("Refresh this processing run before retrying it."),
                )
            require(run.state in RETRY_ELIGIBLE_PROCESSING_RUN_STATES) {
                t("This processing run cannot be retried in its current server state.")
            }
            require(run.retryIdempotencySupported) {
                t(
                    "This server needs an update before phone-safe processing retry is available. Refresh status after upgrading Pandary.",
                )
            }
            require(
                dao.latestOpenOperation(run.id, OutboxOperation.RetryProcessingRun.name) == null,
            ) {
                t("A retry for this processing run is already waiting in Queue.")
            }
            val now = System.currentTimeMillis()
            dao.insertOutbox(
                OutboxEntity(
                    id = PandaryIdentity.newUuidV7().toString(),
                    workspaceId = workspaceId,
                    aggregateType = "processing_run",
                    aggregateId = run.id,
                    operation = OutboxOperation.RetryProcessingRun.name,
                    schemaVersion = LOCAL_OPERATION_SCHEMA_VERSION,
                    payloadJson = PrinterJson.format.encodeToString(
                        RetryProcessingRunOperationPayload(runId = run.id),
                    ),
                    createdAt = now,
                    state = SyncState.Pending.name,
                ),
            )
        }
    }

    /**
     * Queues generation of a correction candidate for a ready cached record. The
     * canonical record remains untouched until a reviewer accepts the candidate in
     * the web Review screen.
     */
    suspend fun requestCanonicalNodeReclassification(
        nodeId: String,
        observationId: String,
        correctionNote: String?,
    ) {
        database.withTransaction {
            val workspaceId = activeWorkspaceIdForProcessing()
            val node = dao.getSyncedNode(workspaceId, nodeId)
                ?: throw IllegalStateException(t("This record is not stored on this phone yet."))
            require(
                node.workspaceId == workspaceId && node.archivedAt == null &&
                    !node.isDeletedCanonicalNode(),
            ) {
                t("Only an active record stored on this phone can be corrected.")
            }
            require(node.version >= 1) {
                t("This record is missing a server version. Refresh before correcting it.")
            }
            require(dao.latestOpenNodeOperation(node.id) == null) {
                t("This record has a local change waiting to sync. Review it in Queue first.")
            }
            require(
                dao.latestOpenOperation(node.id, OutboxOperation.RequestReclassification.name) ==
                    null,
            ) {
                t("A correction request for this record is already waiting to reach Pandary.")
            }
            val latest = dao.latestNodeReclassification(workspaceId, node.id)
            require(latest?.state !in setOf("generating", "proposed")) {
                if (latest?.state == "proposed") {
                    t("A correction candidate is already waiting in the web Review screen.")
                } else {
                    t("Pandary is already preparing a correction. Refresh its status instead.")
                }
            }
            val remote = node.decodeMatchingRemoteDetail()
            require(remote.recordState.trim().lowercase() == "ready" && remote.archivedAt == null) {
                t("Only an active ready record can be corrected. Refresh and try again.")
            }
            val sourceId = canonicalUuid(observationId)
                ?: throw IllegalArgumentException(t("Choose a valid captured photo source."))
            require(sourceId in remote.reclassifiableObservationIds()) {
                t("That captured photo is unavailable on this phone. Refresh and choose again.")
            }
            val cleanNote = canonicalProcessContextNote(correctionNote)
            val now = System.currentTimeMillis()
            dao.insertOutbox(
                OutboxEntity(
                    id = PandaryIdentity.newUuidV7().toString(),
                    workspaceId = workspaceId,
                    aggregateType = "node_reclassification",
                    aggregateId = node.id,
                    operation = OutboxOperation.RequestReclassification.name,
                    schemaVersion = LOCAL_OPERATION_SCHEMA_VERSION,
                    payloadJson = PrinterJson.format.encodeToString(
                        RequestNodeReclassificationOperationPayload(
                            nodeId = node.id,
                            observationId = sourceId,
                            correctionNote = cleanNote,
                        ),
                    ),
                    createdAt = now,
                    state = SyncState.Pending.name,
                ),
            )
        }
    }

    suspend fun resolveConflict(operationId: String, keepLocal: Boolean) {
        database.withTransaction {
            val conflicted = requireNotNull(dao.getOutbox(operationId)) {
                t("The conflicted operation no longer exists.")
            }
            require(conflicted.state == SyncState.Conflict.name) {
                t("This operation is not waiting for conflict resolution.")
            }
            val now = System.currentTimeMillis()
            dao.insertOutbox(
                OutboxEntity(
                    id = PandaryIdentity.newUuidV7().toString(),
                    workspaceId = conflicted.workspaceId,
                    aggregateType = "conflict_resolution",
                    aggregateId = conflicted.aggregateId,
                    operation = OutboxOperation.ResolveConflict.name,
                    payloadJson = PrinterJson.format.encodeToString(
                        ConflictResolutionOperationPayload(
                            conflictedOperationId = conflicted.id,
                            resolution = if (keepLocal) "keep_local" else "keep_server",
                        ),
                    ),
                    createdAt = now,
                    state = SyncState.Pending.name,
                ),
            )
        }
    }

    suspend fun retryOperation(operationId: String) {
        val operation = requireNotNull(dao.getOutbox(operationId)) {
            t("The queued operation no longer exists.")
        }
        require(operation.state in setOf(SyncState.Failed.name, SyncState.Retrying.name)) {
            t("This operation cannot be retried in its current state.")
        }
        val workspaceId = requireNotNull(operation.workspaceId) {
            t("This operation is not attributed to a workspace yet.")
        }
        dao.requeueFailedOperation(
            id = operation.id,
            workspaceId = workspaceId,
            now = System.currentTimeMillis(),
        )
    }

    private suspend fun queueLocationOperations(location: LocationEntity) {
        val locationOperationId = PandaryIdentity.newUuidV7().toString()
        val parentDependency = location.parentId?.let { latestLocationDependency(it) }
        dao.insertOutbox(
            OutboxEntity(
                id = locationOperationId,
                workspaceId = location.workspaceId,
                aggregateType = "node",
                aggregateId = location.id,
                operation = OutboxOperation.CreateLocation.name,
                schemaVersion = LOCAL_OPERATION_SCHEMA_VERSION,
                payloadJson = PrinterJson.format.encodeToString(
                    LocationOperationPayload(
                        parentId = location.parentId,
                        name = location.name,
                        kind = location.kind,
                        markerStrategy = location.markerStrategy,
                        shortCode = location.shortCode,
                        createdAt = location.createdAt,
                        canonicalKindKey = canonicalLocationKindKey(location.kind),
                    ),
                ),
                dependencyId = parentDependency,
                createdAt = location.createdAt,
                state = SyncState.Pending.name,
            ),
        )
        if (location.markerStrategy == MarkerStrategy.PrintLabel.name) {
            dao.insertOutbox(
                OutboxEntity(
                    id = PandaryIdentity.newUuidV7().toString(),
                    workspaceId = location.workspaceId,
                    aggregateType = "label",
                    aggregateId = location.id,
                    operation = OutboxOperation.BindLabel.name,
                    schemaVersion = LOCAL_OPERATION_SCHEMA_VERSION,
                    dependencyId = locationOperationId,
                    createdAt = location.createdAt + 1,
                    state = SyncState.Pending.name,
                ),
            )
        }
    }

    private fun buildLocationEntity(
        request: NewLocationRequest,
        workspaceId: String?,
    ): LocationEntity {
        val id = PandaryIdentity.newUuidV7()
        val displayName = LocationNames.displayName(request.name)
        val storedKind = request.canonicalKindKey?.takeUnless {
            it == canonicalLocationKindKey(request.kind.name)
        } ?: request.kind.name
        return LocationEntity(
            id = id.toString(),
            workspaceId = workspaceId,
            parentId = request.parentId,
            parentScope = LocationNames.parentScope(request.parentId),
            name = displayName,
            normalizedName = LocationNames.normalizedName(displayName),
            kind = storedKind,
            markerStrategy = request.markerStrategy.name,
            shortCode = PandaryIdentity.shortCode(id),
            createdAt = System.currentTimeMillis(),
        )
    }

    private suspend fun latestLocationDependency(locationId: String): String? =
        dao.latestOpenNodeOperation(locationId)?.id

    private suspend fun activeWorkspaceIdForProcessing(): String = dao.getSetting(
        ACTIVE_WORKSPACE_KEY,
    )?.value?.trim()?.takeIf(String::isNotEmpty)
        ?: throw IllegalStateException(t("Sign in before processing a catalogue record."))

    private suspend fun activeWorkspaceId(): String? = dao.getSetting(ACTIVE_WORKSPACE_KEY)
        ?.value
        ?.trim()
        ?.takeIf(String::isNotEmpty)

    private suspend fun activeAuthorityKey(workspaceId: String?): String? = workspaceId?.let {
        dao.getSetting(ACTIVE_AUTHORITY_KEY)?.value
            ?.trim()
            ?.takeIf(String::isNotEmpty)
            ?: it
    }

    private suspend fun recoverySourceMedia(
        capture: CaptureEntity,
    ): List<CaptureRecoverySourceMedia> = dao.getMediaUploads(capture.id).map { media ->
        CaptureRecoverySourceMedia(
            sourceMediaId = media.id,
            workspaceId = media.workspaceId,
            mediaKind = media.mediaKind,
            position = media.position,
            path = media.path,
            mimeType = media.mimeType,
            storedSha256 = media.sha256,
            storedByteSize = media.byteSize,
        )
    }

    private suspend fun nextExpectedVersion(location: LocationEntity): Int {
        // These take one step per property they change, so the version after them is not known.
        val unpredictable = listOf(
            OutboxOperation.SetNodeLoan,
            OutboxOperation.SetNodeStock,
            OutboxOperation.ChangeNodeQuantity,
        )
        require(unpredictable.all { dao.latestOpenOperation(location.id, it.name) == null }) {
            t(
                "A loan or a count of this place is waiting to sync. Change the place after that.",
            )
        }
        return (location.serverVersion ?: 1) + dao.countOpenVersionMutations(location.id)
    }

    private fun buildMediaUploads(
        capture: CaptureEntity,
        photoPaths: List<String>,
        audioPath: String?,
        now: Long,
    ): List<MediaUploadEntity> = buildList {
        photoPaths.forEachIndexed { position, path ->
            add(
                MediaUploadEntity(
                    id = PandaryIdentity.newUuidV7().toString(),
                    workspaceId = capture.workspaceId,
                    captureId = capture.id,
                    mediaKind = "photo",
                    position = position,
                    path = path,
                    mimeType = mimeType(path, "image/jpeg"),
                    createdAt = now,
                    updatedAt = now,
                ),
            )
        }
        audioPath?.trim()?.takeIf(String::isNotEmpty)?.let { path ->
            add(
                MediaUploadEntity(
                    id = PandaryIdentity.newUuidV7().toString(),
                    workspaceId = capture.workspaceId,
                    captureId = capture.id,
                    mediaKind = "audio",
                    position = 0,
                    path = path,
                    mimeType = mimeType(path, "audio/mp4"),
                    createdAt = now,
                    updatedAt = now,
                ),
            )
        }
    }
}

private fun recoveryStructuralFailure(
    capture: CaptureEntity,
    sourceLocation: LocationEntity,
    media: List<CaptureRecoverySourceMedia>,
): CaptureRecoveryPreflightFailure? {
    val sourceWorkspaceId = capture.workspaceId
        ?: return CaptureRecoveryPreflightFailure(CaptureRecoveryPreflightFailureCode.OrphanCapture)
    if (sourceLocation.workspaceId != sourceWorkspaceId ||
        media.any { it.workspaceId != sourceWorkspaceId }
    ) {
        return CaptureRecoveryPreflightFailure(CaptureRecoveryPreflightFailureCode.OrphanCapture)
    }
    val mode = enumValues<CaptureMode>().firstOrNull { it.name == capture.mode }
        ?: return CaptureRecoveryPreflightFailure(
            CaptureRecoveryPreflightFailureCode.UnsupportedCaptureMode,
        )
    if (capture.persistenceState != CapturePersistenceState.Finalized.name) {
        return CaptureRecoveryPreflightFailure(
            CaptureRecoveryPreflightFailureCode.IncompleteCapture,
        )
    }
    if (mode.needsText && capture.textNote.isNullOrBlank()) {
        return CaptureRecoveryPreflightFailure(
            CaptureRecoveryPreflightFailureCode.IncompleteCapture,
        )
    }
    val photos = media.filter { it.mediaKind == "photo" }
    val audio = media.filter { it.mediaKind == "audio" }
    if (media.any { it.mediaKind !in setOf("photo", "audio") }) {
        val unexpected = media.first { it.mediaKind !in setOf("photo", "audio") }
        return CaptureRecoveryPreflightFailure(
            CaptureRecoveryPreflightFailureCode.UnexpectedMedia,
            unexpected.mediaKind,
            unexpected.position,
        )
    }
    if (mode.needsPhoto && photos.isEmpty()) {
        return CaptureRecoveryPreflightFailure(
            CaptureRecoveryPreflightFailureCode.MissingRequiredMedia,
            "photo",
        )
    }
    if (mode.needsPhoto && capture.photoPath.isNullOrBlank()) {
        return CaptureRecoveryPreflightFailure(
            CaptureRecoveryPreflightFailureCode.IncompleteCapture,
            "photo",
        )
    }
    if (mode.needsPhoto && photos.firstOrNull()?.path != capture.photoPath) {
        return CaptureRecoveryPreflightFailure(
            CaptureRecoveryPreflightFailureCode.IncompleteCapture,
            "photo",
        )
    }
    if (!mode.needsPhoto && photos.isNotEmpty()) {
        return CaptureRecoveryPreflightFailure(
            CaptureRecoveryPreflightFailureCode.UnexpectedMedia,
            "photo",
        )
    }
    if (mode.needsAudio && audio.isEmpty()) {
        return CaptureRecoveryPreflightFailure(
            CaptureRecoveryPreflightFailureCode.MissingRequiredMedia,
            "audio",
        )
    }
    if (mode.needsAudio && capture.audioPath.isNullOrBlank()) {
        return CaptureRecoveryPreflightFailure(
            CaptureRecoveryPreflightFailureCode.IncompleteCapture,
            "audio",
        )
    }
    if (mode.needsAudio && audio.firstOrNull()?.path != capture.audioPath) {
        return CaptureRecoveryPreflightFailure(
            CaptureRecoveryPreflightFailureCode.IncompleteCapture,
            "audio",
        )
    }
    if (!mode.needsAudio && audio.isNotEmpty()) {
        return CaptureRecoveryPreflightFailure(
            CaptureRecoveryPreflightFailureCode.UnexpectedMedia,
            "audio",
        )
    }
    if (photos.map { it.position }.sorted() != photos.indices.toList()) {
        return CaptureRecoveryPreflightFailure(
            CaptureRecoveryPreflightFailureCode.UnexpectedMedia,
            "photo",
        )
    }
    if (audio.any { it.position != 0 } || audio.size > 1) {
        return CaptureRecoveryPreflightFailure(
            CaptureRecoveryPreflightFailureCode.UnexpectedMedia,
            "audio",
        )
    }
    return null
}

internal fun recoveryManifestSha256(
    capture: CaptureEntity,
    sourceLocationId: String,
    media: List<CaptureRecoverySourceMedia>,
): String {
    val canonical = buildString {
        appendRecoveryField(capture.workspaceId)
        appendRecoveryField(capture.id)
        appendRecoveryField(sourceLocationId)
        appendRecoveryField(capture.mode)
        appendRecoveryField(capture.title)
        appendRecoveryField(capture.textNote)
        appendRecoveryField(capture.quantity?.toString())
        appendRecoveryField(capture.createdAt.toString())
        media.sortedWith(
            compareBy<CaptureRecoverySourceMedia> {
                it.mediaKind
            }.thenBy { it.position },
        )
            .forEach { source ->
                appendRecoveryField(source.sourceMediaId)
                appendRecoveryField(source.mediaKind)
                appendRecoveryField(source.position.toString())
                appendRecoveryField(source.mimeType)
                appendRecoveryField(source.storedSha256?.trim()?.lowercase())
                appendRecoveryField(source.storedByteSize?.toString())
            }
    }.toByteArray(StandardCharsets.UTF_8)
    return MessageDigest.getInstance("SHA-256").digest(canonical).joinToString("") { byte ->
        "%02x".format(byte)
    }
}

private fun StringBuilder.appendRecoveryField(value: String?) {
    val normalized = value ?: ""
    append(normalized.length)
    append(':')
    append(normalized)
    append('|')
}

private fun CaptureRecoveryPlanEntity.toDomain(
    media: List<CaptureRecoveryMediaEntity>,
    wasExisting: Boolean,
): CaptureRecoveryPlan = CaptureRecoveryPlan(
    id = id,
    targetWorkspaceId = targetWorkspaceId,
    targetLocationId = targetLocationId,
    sourceWorkspaceId = sourceWorkspaceId,
    sourceCaptureId = sourceCaptureId,
    sourceLocationId = sourceLocationId,
    sourceMode = enumValueOf(sourceMode),
    sourceTitle = sourceTitle,
    sourceTextNote = sourceTextNote,
    sourceQuantity = sourceQuantity,
    sourceCreatedAt = sourceCreatedAt,
    sourceManifestSha256 = sourceManifestSha256,
    targetBatchId = targetBatchId,
    targetClientOperationId = targetClientOperationId,
    targetEntryId = targetEntryId,
    targetClientEntryId = targetClientEntryId,
    targetNodeId = targetNodeId,
    targetObservationId = targetObservationId,
    processingIntent = processingIntent,
    state = enumValueOrDefault(state, CaptureRecoveryPlanState.Planned),
    media = media.sortedWith(
        compareBy<CaptureRecoveryMediaEntity> {
            it.mediaKind
        }.thenBy { it.position },
    )
        .map { item ->
            io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryMediaManifest(
                id = item.id,
                sourceMediaId = item.sourceMediaId,
                clientUploadId = item.clientUploadId,
                mediaKind = item.mediaKind,
                position = item.position,
                mimeType = item.mimeType,
                sha256 = item.sha256,
                byteSize = item.byteSize,
            )
        },
    createdAt = createdAt,
    updatedAt = updatedAt,
    wasExisting = wasExisting,
)

private data class CleanedCaptureDraft(
    val textNote: String?,
    val photoPaths: List<String>,
    val audioPath: String?,
)

private fun CaptureDraft.cleanedForPersistence(): CleanedCaptureDraft {
    require(quantity == null || quantity in 1..1_000_000) {
        t("Quantity must be between 1 and 1,000,000.")
    }
    val photoPaths = photoPaths.map(String::trim)
    require(photoPaths.none(String::isEmpty)) { t("Photo paths cannot be blank.") }
    require(photoPaths.size == photoPaths.distinct().size) {
        t("Each captured photo must have a distinct path.")
    }
    if (targetNodeId != null) {
        require(photoPaths.size <= 32) { t("Added evidence supports up to 32 photos.") }
        require(textNote == null || textNote.length <= 100_000) {
            t("Added evidence text must be 100,000 characters or fewer.")
        }
    }
    return CleanedCaptureDraft(
        textNote = if (targetNodeId != null) {
            textNote?.takeIf(String::isNotBlank)
        } else {
            textNote?.trim()?.takeIf(String::isNotEmpty)
        },
        photoPaths = photoPaths,
        audioPath = audioPath?.trim()?.takeIf(String::isNotEmpty),
    )
}

private fun validateFinalizableCapture(capture: CaptureEntity, photoPaths: List<String>) {
    val mode = enumValues<CaptureMode>().firstOrNull { it.name == capture.mode }
        ?: throw IllegalStateException(
            t("This capture has an unknown mode and cannot be finalized."),
        )
    require(!mode.needsPhoto || photoPaths.isNotEmpty()) {
        t("This capture mode requires a photo.")
    }
    require(!mode.needsAudio || !capture.audioPath.isNullOrBlank()) {
        t("This capture mode requires an audio note.")
    }
    require(!mode.needsText || !capture.textNote.isNullOrBlank()) {
        t("This capture mode requires a written note.")
    }
    require(capture.quantity == null || capture.quantity in 1..1_000_000) {
        t("Quantity must be between 1 and 1,000,000.")
    }
    val timing = checkNotNull(
        enumValues<CaptureProcessingTiming>().firstOrNull {
            it.name == capture.processingTiming
        },
    ) {
        t("This capture has an unknown processing timing and cannot be finalized.")
    }
    check(capture.processingIntent == timing.processingIntent) {
        t("This capture's processing intent does not match its saved timing.")
    }
    require(
        !capture.isRequest() || capture.audioPath != null || !capture.textNote.isNullOrBlank(),
    ) {
        t("Say or write what you want done.")
    }
}

private fun CaptureEntity.isRequest(): Boolean =
    processingTiming == CaptureProcessingTiming.Request.name

private fun mapSnapshot(
    workspaceId: String?,
    locationEntities: List<LocationEntity>,
    captureEntities: List<CaptureEntity>,
    photoEntities: List<CapturePhotoEntity>,
    outboxEntities: List<OutboxEntity>,
    currentLocationId: String?,
    recentSyncActivity: List<SyncActivityRecord>,
    syncedNodeEntities: List<io.github.lukaszliniewicz.pandary.data.local.SyncedNodeEntity>,
    mediaUploads: List<MediaUploadEntity>,
    collectionEntities: List<io.github.lukaszliniewicz.pandary.data.local.CollectionEntity>,
    collectionMemberships:
    List<io.github.lukaszliniewicz.pandary.data.local.NodeCollectionMembershipEntity>,
    collectionIntents:
    List<io.github.lukaszliniewicz.pandary.data.local.NodeCollectionIntentEntity>,
    processingRunEntities: List<ProcessingRunEntity>,
    reclassificationEntities: List<NodeReclassificationEntity>,
    attributeDefinitionEntities: List<AttributeDefinitionEntity>,
    nodeKinds: List<NodeKindDefinition>,
    authorityKey: String?,
    documentCache: DocumentProjectionCache? = null,
): PandarySnapshot {
    // Keep raw local capture/location rows durable for media and outbox recovery,
    // but do not project a row whose stable node identity is unavailable in this
    // workspace. This covers both authoritative deletion receipts and legacy 404
    // markers without leaking the row through capture, places, or destinations.
    val locallySuppressedNodeIds = syncedNodeEntities
        .asSequence()
        .filter(SyncedNodeEntity::suppressesLocalProjection)
        .map(SyncedNodeEntity::id)
        .toSet()
    val visibleLocationEntities = locationEntities.filterNot { it.id in locallySuppressedNodeIds }
    val nodeKindsByKey = nodeKinds.associateBy(NodeKindDefinition::key)
    val visibleCaptureEntities = captureEntities.filterNot { it.id in locallySuppressedNodeIds }
    val byId = visibleLocationEntities.associateBy(LocationEntity::id)
    val paths = visibleLocationEntities.associate { entity ->
        entity.id to resolvePath(entity, byId)
    }
    val finalizedCaptureEntities = visibleCaptureEntities.filter {
        it.persistenceState == CapturePersistenceState.Finalized.name
    }
    val activeDraftEntities = visibleCaptureEntities.filter {
        it.persistenceState == CapturePersistenceState.Draft.name && it.workspaceId == workspaceId
    }
    check(activeDraftEntities.size <= 1) {
        "Multiple capture drafts exist in the same workspace/local scope."
    }
    check(
        visibleCaptureEntities.all {
            it.persistenceState in setOf(
                CapturePersistenceState.Draft.name,
                CapturePersistenceState.Finalized.name,
            )
        },
    ) {
        "A capture has an unknown persistence state."
    }
    val directCounts = finalizedCaptureEntities.filter { it.targetNodeId == null }
        .groupingBy(CaptureEntity::locationId).eachCount()
    val unsortedLocations = visibleLocationEntities.associate { entity ->
        val path = paths.getValue(entity.id)
        entity.id to entity.toDomain(
            breadcrumb = path.joinToString(" › ") { it.name },
            depth = (path.size - 1).coerceAtLeast(0),
            directCaptureCount = directCounts[entity.id] ?: 0,
            nodeKindsByKey = nodeKindsByKey,
        )
    }
    // An archived place keeps its row, for paths and unsent work, but is offered nowhere.
    val orderedLocations = flattenLocations(
        unsortedLocations.filterKeys { id -> byId.getValue(id).archivedAt == null },
    )
    val syncedNodes = projectSyncedCatalogueNodes(
        syncedNodeEntities,
        mediaUploads,
        collectionMemberships,
        collectionIntents,
        collectionEntities,
        documentCache = documentCache,
        cacheScope = "${authorityKey.orEmpty()}|${workspaceId.orEmpty()}",
    )
    val captureDestinations = mergeCaptureDestinations(orderedLocations, syncedNodes)
    val containerBreadcrumbs = captureDestinations
        .asSequence()
        .filter(LocationNode::isSyncedContainer)
        .associate { place -> place.id to place.breadcrumb }
    fun captureDestinationBreadcrumb(locationId: String): String {
        val localPath = paths[locationId]?.joinToString(" › ") { it.name }
        return localPath?.takeIf(String::isNotEmpty)
            ?: containerBreadcrumbs[locationId]
            ?: t("Unknown location")
    }

    val photosByCapture = photoEntities
        .groupBy(CapturePhotoEntity::captureId)
        .mapValues { (_, values) ->
            values.sortedBy(CapturePhotoEntity::position).map(CapturePhotoEntity::path)
        }
    val mediaByCapture = mediaUploads.groupBy(MediaUploadEntity::captureId)
    val captures = finalizedCaptureEntities.map { entity ->
        val photoPaths = photosByCapture[entity.id].orEmpty().ifEmpty {
            listOfNotNull(entity.photoPath)
        }
        entity.toDomain(
            captureDestinationBreadcrumb(entity.locationId),
            photoPaths,
            photoPreviewSources = projectCapturePhotoPreviewSources(
                captureId = entity.id,
                workspaceId = entity.workspaceId,
                photoPaths = photoPaths,
                mediaUploads = mediaByCapture[entity.id].orEmpty(),
            ),
        )
    }
    val activeCaptureDraft = activeDraftEntities.singleOrNull()?.let { entity ->
        val photoPaths = photosByCapture[entity.id].orEmpty().ifEmpty {
            listOfNotNull(entity.photoPath)
        }
        entity.toDomain(
            captureDestinationBreadcrumb(entity.locationId),
            photoPaths,
        )
    }
    val capturesById = captures.associateBy(CaptureRecord::id)
    val locationsById = orderedLocations.associateBy(LocationNode::id)
    val syncedNodesById = syncedNodes.associateBy { it.id }
    val outboxStatesById = outboxEntities.associate { entity -> entity.id to entity.state }
    val mediaUploadsById = mediaUploads.associateBy(MediaUploadEntity::id)
    val outbox = outboxEntities.map { entity ->
        entity.toDomain(
            capturesById,
            locationsById,
            syncedNodesById,
            outboxStatesById,
            mediaUploadsById,
        )
    }
    val captureDestinationIds = captureDestinations.mapTo(mutableSetOf(), LocationNode::id)
    return PandarySnapshot(
        workspaceId = workspaceId,
        locations = orderedLocations,
        captures = captures,
        syncedNodes = syncedNodes,
        collections = collectionEntities.map { collection ->
            CatalogueCollection(
                id = collection.id,
                displayName = collection.displayName,
                revision = collection.version,
                archivedAt = collection.archivedAt?.toString(),
            )
        },
        attributeDefinitions = attributeDefinitionEntities.mapNotNull(
            AttributeDefinitionEntity::toDomainOrNull,
        ),
        processingRuns = processingRunEntities.map(ProcessingRunEntity::toDomain),
        reclassifications = reclassificationEntities.map(NodeReclassificationEntity::toDomain),
        outbox = outbox,
        recentSyncActivity = recentSyncActivity,
        currentLocationId = when {
            currentLocationId in captureDestinationIds -> currentLocationId

            // Somebody archived it. Where the next photos go is for the person to say.
            byId[currentLocationId]?.archivedAt != null ||
                syncedNodeEntities.any { it.id == currentLocationId && it.archivedAt != null }
            -> null

            else -> orderedLocations.firstOrNull()?.id
        },
        captureDestinations = captureDestinations,
        places = placeTree(orderedLocations, syncedNodes, nodeKindsByKey),
        activeCaptureDraft = activeCaptureDraft,
        nodeKinds = nodeKinds,
        authorityKey = authorityKey,
    )
}

private fun mapUnscopedOutbox(state: UnscopedQueueState): List<OutboxRecord> {
    val capturesById = state.captures.associate { entity ->
        entity.id to entity.toDomain(
            locationBreadcrumb = t("Waiting locally"),
            photoPaths = emptyList(),
        )
    }
    val locationsById = state.locations.associate { entity ->
        entity.id to entity.toDomain(
            breadcrumb = entity.name,
            depth = 0,
            directCaptureCount = 0,
        )
    }
    val outboxStatesById = state.outbox.associate { entity -> entity.id to entity.state }
    return state.outbox.map { entity ->
        entity.toDomain(
            capturesById = capturesById,
            locationsById = locationsById,
            syncedNodesById = emptyMap(),
            outboxStatesById = outboxStatesById,
        )
    }
}

private fun SyncedNodeEntity?.suppressesLocalProjection(): Boolean = this != null && (
    deletedAt != null || recordState.trim().lowercase() in setOf("deleted", "missing")
    )

private fun resolvePath(
    start: LocationEntity,
    byId: Map<String, LocationEntity>,
): List<LocationEntity> {
    val reversed = mutableListOf<LocationEntity>()
    val visited = mutableSetOf<String>()
    var cursor: LocationEntity? = start
    while (cursor != null && visited.add(cursor.id)) {
        reversed += cursor
        cursor = cursor.parentId?.let(byId::get)
    }
    return reversed.asReversed()
}

private fun flattenLocations(byId: Map<String, LocationNode>): List<LocationNode> {
    val children = byId.values.groupBy(LocationNode::parentId)
    val result = mutableListOf<LocationNode>()
    val visited = mutableSetOf<String>()

    fun append(parentId: String?) {
        children[parentId]
            .orEmpty()
            .sortedWith(compareBy<LocationNode> { it.name.lowercase() }.thenBy { it.createdAt })
            .forEach { node ->
                if (visited.add(node.id)) {
                    result += node
                    append(node.id)
                }
            }
    }

    append(null)
    byId.values.filterNot { it.id in visited }.forEach { result += it }
    return result
}

private fun LocationEntity.toDomain(
    breadcrumb: String,
    depth: Int,
    directCaptureCount: Int,
    nodeKindsByKey: Map<String, NodeKindDefinition> = emptyMap(),
): LocationNode {
    val legacyKind = enumValueOrDefault(kind, LocationKind.OtherSpace)
    val canonicalKindKey = canonicalLocationKindKey(kind)
    val definition = nodeKindsByKey[canonicalKindKey]
    return LocationNode(
        id = id,
        parentId = parentId,
        name = name,
        kind = legacyKind,
        markerStrategy = enumValueOrDefault(markerStrategy, MarkerStrategy.MarkLater),
        shortCode = shortCode,
        createdAt = createdAt,
        breadcrumb = breadcrumb,
        depth = depth,
        directCaptureCount = directCaptureCount,
        canonicalKindKey = canonicalKindKey,
        kindLabel = definition?.displayName ?: legacyKind.label,
        isStorage = definition?.let { it.isContainer && it.usuallyPortable } == true ||
            legacyKind.isStorage,
        kindIcon = definition?.icon,
    )
}

private fun CaptureEntity.toDomain(
    locationBreadcrumb: String,
    photoPaths: List<String>,
    photoPreviewSources: List<CapturePhotoPreviewSource> = emptyList(),
): CaptureRecord = CaptureRecord(
    id = id,
    locationId = locationId,
    locationBreadcrumb = locationBreadcrumb,
    mode = enumValueOrDefault(mode, CaptureMode.Snap),
    title = title,
    textNote = textNote,
    photoPaths = photoPaths,
    audioPath = audioPath,
    quantity = quantity,
    createdAt = createdAt,
    syncState = enumValueOrDefault(syncState, SyncState.Pending),
    persistenceState = enumValueOrDefault(
        persistenceState,
        CapturePersistenceState.Finalized,
    ),
    processingTiming = enumValueOrDefault(processingTiming, CaptureProcessingTiming.Now),
    photoPreviewSources = photoPreviewSources,
    targetNodeId = targetNodeId,
    targetNodeTitle = targetNodeTitle,
    targetAuthorityKey = targetAuthorityKey,
)

private fun OutboxEntity.toDomain(
    capturesById: Map<String, CaptureRecord>,
    locationsById: Map<String, LocationNode>,
    syncedNodesById: Map<String, io.github.lukaszliniewicz.pandary.domain.SyncedCatalogueNode>,
    outboxStatesById: Map<String, String> = emptyMap(),
    mediaUploadsById: Map<String, MediaUploadEntity> = emptyMap(),
): OutboxRecord {
    val parsedOperation = enumValueOrDefault(operation, OutboxOperation.UpsertCapture)
    val media = mediaUploadsById[aggregateId]
    val capture = capturesById[aggregateId] ?: media?.captureId?.let(capturesById::get)
    val location = locationsById[aggregateId]
    val recordTitle = t("Catalogue record")
    val (title, detail) = when (parsedOperation) {
        OutboxOperation.CreateObservation,
        OutboxOperation.AppendObservation,
        OutboxOperation.UpsertCapture,
        -> (capture?.title ?: tc("saved", "Capture")) to
            (capture?.locationBreadcrumb ?: t("Waiting locally"))

        OutboxOperation.CreateLocation,
        OutboxOperation.UpsertLocation,
        -> (location?.name ?: t("Location")) to
            "${location?.kind?.label ?: t("Location")} · ${location?.shortCode ?: aggregateId}"

        OutboxOperation.EditNode ->
            (syncedNodesById[aggregateId]?.displayTitle ?: location?.name ?: recordTitle) to
                t("Record details saved on this phone")

        OutboxOperation.SetNodeAttribute ->
            (syncedNodesById[aggregateId]?.displayTitle ?: recordTitle) to
                t("Property change saved on this phone")

        OutboxOperation.ClearNodeAttribute ->
            (syncedNodesById[aggregateId]?.displayTitle ?: recordTitle) to
                t("Property clear saved on this phone")

        OutboxOperation.SetNodeLoan ->
            (syncedNodesById[aggregateId]?.displayTitle ?: recordTitle) to
                t("Loan saved on this phone")

        OutboxOperation.SetNodeStock ->
            (syncedNodesById[aggregateId]?.displayTitle ?: recordTitle) to
                t("Stock saved on this phone")

        OutboxOperation.ChangeNodeQuantity ->
            (syncedNodesById[aggregateId]?.displayTitle ?: recordTitle) to
                (waitingQuantityChange()?.let(::countDetail) ?: t("Count saved on this phone"))

        OutboxOperation.MoveNode ->
            (syncedNodesById[aggregateId]?.displayTitle ?: location?.name ?: recordTitle) to
                t("Containment move saved on this phone")

        OutboxOperation.ReplaceNodeCollections ->
            (syncedNodesById[aggregateId]?.displayTitle ?: recordTitle) to
                t("Collection choices saved on this phone")

        OutboxOperation.SplitNode ->
            (syncedNodesById[aggregateId]?.displayTitle ?: recordTitle) to
                t("Quantity partition saved on this phone")

        OutboxOperation.SetRepresentativeMedia ->
            (syncedNodesById[aggregateId]?.displayTitle ?: recordTitle) to
                t("Cover selection saved on this phone")

        OutboxOperation.ArchiveNode ->
            (syncedNodesById[aggregateId]?.displayTitle ?: recordTitle) to
                t("Archive requested on this phone")

        OutboxOperation.RestoreNode ->
            (syncedNodesById[aggregateId]?.displayTitle ?: recordTitle) to
                t("Restore requested on this phone")

        OutboxOperation.ProcessNode ->
            (syncedNodesById[aggregateId]?.displayTitle ?: recordTitle) to
                t("Processing request saved on this phone")

        OutboxOperation.RetryProcessingRun ->
            t("Processing retry") to
                t("Retry request saved on this phone")

        OutboxOperation.RequestReclassification ->
            (syncedNodesById[aggregateId]?.displayTitle ?: recordTitle) to
                t("Correction request saved on this phone")

        OutboxOperation.BindLabel,
        OutboxOperation.PrintLabel,
        -> (
            location?.shortCode?.let { code ->
                t("Bind {code}", "code" to code)
            } ?: t("Bind label")
            ) to (location?.breadcrumb ?: t("Printer job"))

        OutboxOperation.UploadMedia -> (capture?.title ?: t("Photos")) to
            (capture?.locationBreadcrumb ?: t("Waiting locally"))

        OutboxOperation.ResolveConflict ->
            t("Resolve conflict") to
                (lastError ?: t("Awaiting a decision"))
    }
    return OutboxRecord(
        id = id,
        aggregateId = aggregateId,
        operation = parsedOperation,
        title = title,
        detail = detail,
        createdAt = createdAt,
        state = enumValueOrDefault(state, SyncState.Pending),
        attemptCount = attemptCount,
        errorCode = errorCode,
        lastError = lastError,
        availableAt = availableAt,
        waitingForFailedStep = outboxWaitsForFailedStep(
            state = state,
            dependencyId = dependencyId,
            dependencyState = dependencyId?.let(outboxStatesById::get),
        ),
        photoPath = when {
            media != null -> media.path.takeIf { media.mediaKind == "photo" }
            else -> capture?.photoPath
        },
        attributeChanges = waitingAttributeChanges(),
        quantityChange = waitingQuantityChange(),
    )
}

private fun countDetail(by: Int): String = if (by < 0) {
    t("{count} used, saved on this phone", "count" to -by)
} else {
    t("{count} added, saved on this phone", "count" to by)
}

private fun OutboxEntity.isWaiting(): Boolean = state == SyncState.Pending.name ||
    state == SyncState.Syncing.name || state == SyncState.Retrying.name

private fun OutboxEntity.waitingQuantityChange(): Int? {
    if (!isWaiting() || operation != OutboxOperation.ChangeNodeQuantity.name) return null
    return try {
        PrinterJson.format.decodeFromString<NodeQuantityOperationPayload>(payloadJson).by
    } catch (_: SerializationException) {
        null
    }
}

private fun OutboxEntity.waitingAttributeChanges(): List<AttributeChange> {
    if (!isWaiting()) return emptyList()
    return try {
        when (operation) {
            OutboxOperation.SetNodeAttribute.name, OutboxOperation.ClearNodeAttribute.name ->
                PrinterJson.format.decodeFromString<NodeAttributeOperationPayload>(payloadJson)
                    .let { listOf(AttributeChange(it.stableKey, it.value, it.unit)) }

            OutboxOperation.SetNodeLoan.name ->
                loanChanges(
                    PrinterJson.format.decodeFromString<NodeLoanOperationPayload>(payloadJson)
                        .toLoan(),
                )

            OutboxOperation.SetNodeStock.name ->
                PrinterJson.format.decodeFromString<NodeStockOperationPayload>(payloadJson)
                    .numbers.map { (key, number) ->
                        AttributeChange(key, number?.let(::JsonPrimitive))
                    }

            else -> emptyList()
        }
    } catch (_: SerializationException) {
        emptyList()
    }
}

private fun NodeLoanOperationPayload.toLoan(): Loan? = lentTo?.let {
    Loan(it, lentOn?.let(LocalDate::parse), dueBack?.let(LocalDate::parse))
}

private inline fun <reified T : Enum<T>> enumValueOrDefault(value: String, default: T): T =
    enumValues<T>().firstOrNull { it.name == value } ?: default

private fun captureTitle(mode: CaptureMode, note: String?): String = note
    ?.lineSequence()
    ?.firstOrNull()
    ?.take(72)
    ?: when (mode) {
        CaptureMode.Snap -> "Unclassified photo"
        CaptureMode.SnapAndSpeak -> "Photo with spoken note"
        CaptureMode.SnapAndWrite -> "Photo with written note"
        CaptureMode.Speak -> "Spoken note"
        CaptureMode.Write -> "Written note"
    }

internal fun captureProcessingIntent(draft: CaptureDraft): String =
    draft.processingTiming.processingIntent

internal fun canonicalNodeName(requestedName: String): String = requestedName.trim().also { name ->
    require(name.isNotEmpty()) { t("Give this record a name.") }
    require(name.length <= MAX_CANONICAL_NODE_NAME_LENGTH) {
        t(
            "Record names must be {max} characters or fewer.",
            "max" to MAX_CANONICAL_NODE_NAME_LENGTH,
        )
    }
}

internal fun canonicalNodeDescription(requestedDescription: String?): String? = requestedDescription
    ?.trim()
    ?.takeIf(String::isNotEmpty)
    ?.also { description ->
        require(description.length <= MAX_CANONICAL_NODE_DESCRIPTION_LENGTH) {
            t(
                "Record descriptions must be {max} characters or fewer.",
                "max" to MAX_CANONICAL_NODE_DESCRIPTION_LENGTH,
            )
        }
    }

private fun SyncedNodeEntity.isEditableCanonicalNode(): Boolean =
    archivedAt == null && !isDeletedCanonicalNode() && recordState.isEditableRecordState()

private fun SyncedNodeEntity.isArchivedCanonicalNode(): Boolean = !isDeletedCanonicalNode() &&
    (archivedAt != null || recordState.trim().lowercase() == "archived")

private fun SyncedNodeEntity.isDeletedCanonicalNode(): Boolean =
    deletedAt != null || recordState.trim().lowercase() in setOf("deleted", "missing")

private fun RemoteNodeDetail.isArchivedCanonicalRecord(): Boolean =
    archivedAt != null || recordState.trim().lowercase() == "archived"

private fun RemoteNodeDetail.isDeletedCanonicalRecord(): Boolean =
    recordState.trim().lowercase() == "deleted"

private fun String.isEditableRecordState(): Boolean =
    trim().lowercase() !in setOf("archived", "deleted", "missing")

private fun SyncedNodeEntity.isProcessableCanonicalNode(): Boolean =
    archivedAt == null && !isDeletedCanonicalNode() &&
        recordState.trim().lowercase() in setOf("captured", "ready", "needs_review")

private fun RemoteNodeDetail.isProcessableCanonicalRecord(): Boolean = archivedAt == null &&
    recordState.trim().lowercase() in setOf("captured", "ready", "needs_review")

private fun SyncedNodeEntity.decodeMatchingRemoteDetail(): RemoteNodeDetail = runCatching {
    PrinterJson.format.decodeFromString<RemoteNodeDetail>(detailJson)
}.getOrElse {
    throw IllegalStateException(t("This cached record is incomplete. Refresh before processing."))
}.also { remote ->
    require(remote.id == id && remote.version == version) {
        t("This cached record changed while loading. Refresh before processing.")
    }
}

private fun SyncedNodeEntity.decodeMatchingRemoteDetailForMove(): RemoteNodeDetail = runCatching {
    PrinterJson.format.decodeFromString<RemoteNodeDetail>(detailJson)
}.getOrElse {
    throw IllegalStateException(t("This cached record is incomplete. Refresh before moving it."))
}.also { remote ->
    require(remote.id == id && remote.version == version) {
        t("This cached record changed while loading. Refresh before moving it.")
    }
}

private fun SyncedNodeEntity.decodeMatchingRemoteDetailForSplit(): RemoteNodeDetail = runCatching {
    PrinterJson.format.decodeFromString<RemoteNodeDetail>(detailJson)
}.getOrElse {
    throw IllegalStateException(t("This cached record is incomplete. Refresh before splitting it."))
}.also { remote ->
    require(remote.id == id && remote.version == version) {
        t("This cached record changed while loading. Refresh before splitting it.")
    }
}

private fun SyncedNodeEntity.decodeMatchingRemoteDetailForRepresentativeMedia(): RemoteNodeDetail =
    runCatching {
        PrinterJson.format.decodeFromString<RemoteNodeDetail>(detailJson)
    }.getOrElse {
        throw IllegalStateException(
            t("This cached record is incomplete. Refresh before changing its cover."),
        )
    }.also { remote ->
        require(remote.id == id && remote.version == version) {
            t("This cached record changed while loading. Refresh before changing its cover.")
        }
        require(remote.archivedAt == null && remote.recordState.isEditableRecordState()) {
            t("This record is no longer available for cover selection. Refresh and try again.")
        }
    }

private fun SyncedNodeEntity.decodeMatchingRemoteDetailForAttribute(): RemoteNodeDetail =
    runCatching {
        PrinterJson.format.decodeFromString<RemoteNodeDetail>(detailJson)
    }.getOrElse {
        throw IllegalStateException(
            t("This cached record is incomplete. Refresh before changing a property."),
        )
    }.also { remote ->
        require(remote.id == id && remote.version == version) {
            t("This cached record changed while loading. Refresh before changing a property.")
        }
        require(remote.archivedAt == null && remote.recordState.isEditableRecordState()) {
            t("This record is no longer available for property changes. Refresh and try again.")
        }
    }

internal fun RemoteNodeDetail.availableImageMediaIds(): Set<String> = observations
    .asSequence()
    .flatMap { observation ->
        (observation["media"] as? JsonArray).orEmpty().asSequence()
    }
    .mapNotNull { element -> element as? JsonObject }
    .filter { media ->
        media["mime_type"]?.jsonPrimitive?.contentOrNull?.startsWith("image/") == true
    }
    .mapNotNull { media -> media["id"]?.jsonPrimitive?.contentOrNull?.let(::canonicalUuid) }
    .toSet()

internal fun RemoteNodeDetail.hasAutomaticOriginalCover(): Boolean = when {
    representativeMediaId == null ->
        representativeMediaSource == null ||
            representativeMediaSource == "automatic"

    representativeMediaSource == "automatic" ->
        representativeMediaId in availableImageMediaIds()

    else -> false
}

internal fun RemoteNodeDetail.canonicalQuantity(): Int? = attributes
    .asSequence()
    .filterNot { value ->
        value["review_state"]?.jsonPrimitive?.contentOrNull in setOf("rejected", "superseded")
    }
    .firstOrNull { value -> value["key"]?.jsonPrimitive?.contentOrNull == "quantity" }
    ?.get("value")
    ?.jsonPrimitive
    ?.intOrNull

private fun RemoteNodeKind.isStructuralCanonicalKind(): Boolean = isStructural
    ?: (key.trim().lowercase() in LEGACY_STRUCTURAL_NODE_KIND_KEYS)

private val LEGACY_STRUCTURAL_NODE_KIND_KEYS = setOf(
    "place",
    "house",
    "room",
    "garage",
    "cottage",
    "shed",
    "space",
    "storage",
    "box",
    "shelf",
    "cabinet",
    "drawer",
)

private fun RemoteNodeDetail.reclassifiableObservationIds(): List<String> = observations
    .asSequence()
    .filter { observation ->
        (observation["media"] as? JsonArray).orEmpty().any { media ->
            runCatching {
                media.jsonObject["mime_type"]?.jsonPrimitive?.contentOrNull
                    ?.startsWith("image/") == true
            }.getOrDefault(false)
        }
    }
    .mapNotNull { observation -> observation["id"]?.jsonPrimitive?.contentOrNull }
    .mapNotNull(::canonicalUuid)
    .distinct()
    .toList()

internal fun canonicalProcessContextNote(requestedNote: String?): String? = requestedNote
    ?.let { Normalizer.normalize(it, Normalizer.Form.NFC).trim() }
    ?.takeIf(String::isNotEmpty)
    ?.also { note ->
        require(note.length <= MAX_PROCESS_CONTEXT_NOTE_LENGTH) {
            t(
                "Processing context must be {max} characters or fewer.",
                "max" to MAX_PROCESS_CONTEXT_NOTE_LENGTH,
            )
        }
    }

private fun canonicalUuid(value: String): String? = runCatching {
    UUID.fromString(value).toString()
}.getOrNull()

private fun ProcessingRunEntity.toDomain(): ProcessingRunRecord = ProcessingRunRecord(
    id = id,
    nodeId = nodeId,
    observationId = observationId,
    profileRevisionId = profileRevisionId,
    state = state,
    failureCode = failureCode,
    failureDetail = failureDetail,
    retryIdempotencySupported = retryIdempotencySupported,
    sourceOperationId = sourceOperationId,
    requestedAt = requestedAt,
    startedAt = startedAt,
    completedAt = completedAt,
    updatedAt = updatedAt,
)

private fun NodeReclassificationEntity.toDomain(): NodeReclassificationRecord =
    NodeReclassificationRecord(
        id = id,
        nodeId = nodeId,
        sourceObservationId = sourceObservationId,
        processingRunId = processingRunId,
        state = state,
        correctionNote = correctionNote,
        failureCode = failureCode,
        failureDetail = failureDetail,
        version = version,
        sourceOperationId = sourceOperationId,
        createdAt = createdAt,
        updatedAt = updatedAt,
    )

private data class SnapshotCore(
    val locations: List<LocationEntity>,
    val captures: List<CaptureEntity>,
    val photos: List<CapturePhotoEntity>,
    val outbox: List<OutboxEntity>,
    val currentLocationId: String?,
)

private data class UnscopedQueueState(
    val locations: List<LocationEntity>,
    val captures: List<CaptureEntity>,
    val outbox: List<OutboxEntity>,
)

private fun mimeType(path: String, fallback: String): String = when (
    path.substringAfterLast('.', missingDelimiterValue = "").lowercase()
) {
    "jpg", "jpeg" -> "image/jpeg"
    "png" -> "image/png"
    "webp" -> "image/webp"
    "heic" -> "image/heic"
    "heif" -> "image/heif"
    "m4a", "mp4" -> "audio/mp4"
    "mp3" -> "audio/mpeg"
    "wav" -> "audio/wav"
    "ogg" -> "audio/ogg"
    "flac" -> "audio/flac"
    else -> fallback
}

internal fun placeCoverIntentKey(workspaceId: String, nodeId: String): String =
    "place_cover_intent:$workspaceId:$nodeId"

/** A cover request that has not been used within a week no longer reflects what the user meant. */
internal const val PLACE_COVER_INTENT_TTL_MS = 7L * 24 * 60 * 60 * 1000

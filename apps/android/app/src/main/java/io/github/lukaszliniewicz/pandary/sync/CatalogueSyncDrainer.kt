package io.github.lukaszliniewicz.pandary.sync

import androidx.room.withTransaction
import io.github.lukaszliniewicz.pandary.data.ACTIVE_AUTHORITY_KEY
import io.github.lukaszliniewicz.pandary.data.ACTIVE_SESSION_GENERATION
import io.github.lukaszliniewicz.pandary.data.ACTIVE_WORKSPACE_KEY
import io.github.lukaszliniewicz.pandary.data.NodeKindCache
import io.github.lukaszliniewicz.pandary.data.PLACE_COVER_INTENT_TTL_MS
import io.github.lukaszliniewicz.pandary.data.PandaryRepository
import io.github.lukaszliniewicz.pandary.data.availableImageMediaIds
import io.github.lukaszliniewicz.pandary.data.canonicalQuantity
import io.github.lukaszliniewicz.pandary.data.collectionAuthorityKey
import io.github.lukaszliniewicz.pandary.data.hasAutomaticOriginalCover
import io.github.lukaszliniewicz.pandary.data.local.CaptureEntity
import io.github.lukaszliniewicz.pandary.data.local.CollectionEntity
import io.github.lukaszliniewicz.pandary.data.local.LocationEntity
import io.github.lukaszliniewicz.pandary.data.local.MediaUploadEntity
import io.github.lukaszliniewicz.pandary.data.local.NodeCollectionIntentEntity
import io.github.lukaszliniewicz.pandary.data.local.NodeCollectionMembershipEntity
import io.github.lukaszliniewicz.pandary.data.local.NodeReclassificationEntity
import io.github.lukaszliniewicz.pandary.data.local.OutboxEntity
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import io.github.lukaszliniewicz.pandary.data.local.ProcessingRunEntity
import io.github.lukaszliniewicz.pandary.data.local.SettingEntity
import io.github.lukaszliniewicz.pandary.data.local.SyncChangeEntity
import io.github.lukaszliniewicz.pandary.data.local.SyncedNodeEntity
import io.github.lukaszliniewicz.pandary.data.placeCoverIntentKey
import io.github.lukaszliniewicz.pandary.data.toEntity
import io.github.lukaszliniewicz.pandary.domain.ACTIVE_PROCESSING_RUN_STATES
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.DUE_BACK_KEY
import io.github.lukaszliniewicz.pandary.domain.LENT_ON_KEY
import io.github.lukaszliniewicz.pandary.domain.LENT_TO_KEY
import io.github.lukaszliniewicz.pandary.domain.LocationKind
import io.github.lukaszliniewicz.pandary.domain.LocationNames
import io.github.lukaszliniewicz.pandary.domain.NodeKindDefinition
import io.github.lukaszliniewicz.pandary.domain.OutboxOperation
import io.github.lukaszliniewicz.pandary.domain.PandaryIdentity
import io.github.lukaszliniewicz.pandary.domain.RETRY_ELIGIBLE_PROCESSING_RUN_STATES
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.domain.attributeValuesEquivalent
import io.github.lukaszliniewicz.pandary.domain.canonicalLocationKindKey
import io.github.lukaszliniewicz.pandary.domain.captureDestinationFailure
import io.github.lukaszliniewicz.pandary.domain.isValidNodeKindKey
import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import io.github.lukaszliniewicz.pandary.text.t
import java.io.File
import java.io.FileInputStream
import java.io.IOException
import java.math.BigDecimal
import java.security.MessageDigest
import java.time.Instant
import java.util.UUID
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.min
import kotlin.random.Random
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext
import kotlinx.serialization.SerializationException
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put

data class CatalogueSyncDrainResult(
    val pushed: Int = 0,
    val pulled: Int = 0,
    val pending: Int = 0,
    val retryAfterMillis: Long? = null,
    val error: String? = null,
)

/**
 * Cursor namespaces are intentionally authority-bound. A workspace can be
 * visited by more than one account/device, so a workspace-only cursor could
 * silently skip membership events seen by another authority.
 */
internal fun catalogueSyncCursorKey(workspaceId: String, authorityKey: String): String {
    require(workspaceId.isNotBlank()) { "A sync cursor requires a workspace identity" }
    require(authorityKey.isNotBlank()) { "A sync cursor requires an authority identity" }
    val namespace = "${workspaceId.trim()}|${authorityKey.trim()}"
    val digest = MessageDigest.getInstance("SHA-256")
        .digest(namespace.encodeToByteArray())
        .joinToString("") { byte -> "%02x".format(byte) }
    return "sync_cursor:v2:${digest.take(32)}"
}

internal const val MAX_CONCURRENT_PULL_NODE_GETS = 4

/**
 * Fetches distinct changed nodes with bounded concurrency. After the first captured
 * failure no further fetches start; in-flight requests may finish and nodes that never
 * started are absent from the returned map. A failure only aborts the page when the
 * pull logic actually needs that node, and cancellation propagates before any page
 * transaction can start.
 */
internal suspend fun prefetchPullNodeDetails(
    nodeIds: List<String>,
    maxConcurrency: Int = MAX_CONCURRENT_PULL_NODE_GETS,
    fetch: suspend (String) -> RemoteNodeDetail?,
): Map<String, Result<RemoteNodeDetail?>> {
    if (nodeIds.isEmpty()) return emptyMap()
    require(maxConcurrency >= 1) { "Node prefetch concurrency must be positive" }
    val permits = Semaphore(maxConcurrency)
    val failureSeen = AtomicBoolean(false)
    return coroutineScope {
        nodeIds.map { nodeId ->
            async<Pair<String, Result<RemoteNodeDetail?>>?> {
                permits.withPermit {
                    if (failureSeen.get()) return@withPermit null
                    val result: Result<RemoteNodeDetail?> = runCatching { fetch(nodeId) }
                    val failure = result.exceptionOrNull()
                    // Set before the permit is released: cancellation reaches the waiting
                    // fetches one by one, and the next could otherwise still start.
                    if (failure != null) failureSeen.set(true)
                    if (failure is CancellationException) throw failure
                    nodeId to result
                }
            }
        }.mapNotNull { it.await() }.toMap()
    }
}

/** Durable split rows are a closed schema: unknown fields must never change a retry body. */
private val strictSplitOperationJson = Json(PrinterJson.format) {
    ignoreUnknownKeys = false
}

class CatalogueSyncDrainer(
    private val database: PandaryDatabase,
    private val repository: PandaryRepository,
    private val sessionStore: SecureSessionStore,
    private val sessionManager: MobileSessionManager,
    private val attributeDefinitionCacheCoordinator: AttributeDefinitionCacheCoordinator =
        AttributeDefinitionCacheCoordinator(database),
    private val apiFactory: (StoredServerSession) -> CatalogueSyncApi = { session ->
        PandaryPrinterApi(
            session.serverUrl,
            session.accessToken,
            client = clientForStoredServerSession(session),
            serverInstanceId = session.serverInstanceId,
        )
    },
    private val now: () -> Long = System::currentTimeMillis,
) {
    private val dao = database.pandaryDao()
    private val printingDao = database.printingDao()
    private val mutex = Mutex()

    suspend fun drainAvailable(
        maxOperations: Int = DEFAULT_MAX_OPERATIONS,
        maxPullPages: Int = DEFAULT_MAX_PULL_PAGES,
    ): CatalogueSyncDrainResult = mutex.withLock {
        var session = try {
            sessionManager.activeSession()
        } catch (error: Throwable) {
            error.rethrowIfCancellation()
            return@withLock CatalogueSyncDrainResult(error = error.syncMessage())
        } ?: return@withLock CatalogueSyncDrainResult(error = t("Sign in to sync this phone"))

        session = ensureSessionIdentity(session) ?: return@withLock CatalogueSyncDrainResult(
            error = t("The server session no longer identifies a workspace"),
        )
        val authorityKey = session.collectionAuthorityKey()
        repository.activateWorkspace(session.workspaceId, authorityKey)
        val sessionGeneration = activeSessionGeneration()
        dao.recoverInterruptedSyncingOperations(session.workspaceId, authorityKey, now())

        var api = apiFactory(session)
        var pushed = 0
        var pulled = 0
        var sawEverything = false

        /** Pulls what changed. Returns a result only if the round has to end here. */
        suspend fun pull(): CatalogueSyncDrainResult? {
            var failure: Throwable? = null
            suspend fun attempt() {
                val pull = pullWithCursorRecovery(
                    api,
                    session,
                    maxPullPages,
                    authorityKey,
                    sessionGeneration,
                )
                pulled += pull.changes
                sawEverything = pull.sawEverything
            }
            try {
                attempt()
            } catch (error: Throwable) {
                error.rethrowIfCancellation()
                failure = error
                if (error is PandaryApiException && error.statusCode == 401) {
                    val refreshAttempt = runCatching { refreshSessionOrAbort(session) }
                    refreshAttempt.exceptionOrNull()?.rethrowIfCancellation()
                    failure = refreshAttempt.exceptionOrNull() ?: error
                    refreshAttempt.getOrNull()?.let { refreshed ->
                        session = refreshed
                        api = apiFactory(session)
                        failure = runCatching { attempt() }.exceptionOrNull()
                            ?.also { it.rethrowIfCancellation() }
                    }
                }
            }
            return failure?.let { error ->
                val retryAfter = if (error is CollectionSessionChangedException) {
                    0L
                } else {
                    pullRetryDelay(error, session.workspaceId)
                }
                CatalogueSyncDrainResult(
                    pushed = pushed,
                    retryAfterMillis = retryAfter,
                    error = error.syncMessage(),
                )
            }
        }

        // The first contact: look at the household before sending it this phone's own place.
        if (maxPullPages > 0 && repository.hasUnsettledFirstPlace(session.workspaceId)) {
            pull()?.let { return@withLock it }
            if (!repository.settleFirstPlace(session.workspaceId, sawEverything)) {
                return@withLock CatalogueSyncDrainResult(pulled = pulled)
            }
        }

        var uploadedBytes = 0L
        val operations = dao.eligibleOperations(
            session.workspaceId,
            authorityKey,
            now(),
            maxOperations,
        )
        for (operation in operations) {
            val supplementAuthority = supplementAuthority(operation)
            if (supplementAuthority != null && (
                    supplementAuthority != authorityKey ||
                        !isCurrentCollectionSession(session, authorityKey, sessionGeneration)
                    )
            ) {
                continue
            }

            if (
                operation.parsedOperation() == OutboxOperation.ReplaceNodeCollections &&
                !isCurrentCollectionSession(session, authorityKey, sessionGeneration)
            ) {
                continue
            }
            val alreadyReconciled = try {
                reconcileQueuedNodeMutationBeforeDelivery(api, session.workspaceId, operation)
            } catch (error: Throwable) {
                error.rethrowIfCancellation()
                return@withLock CatalogueSyncDrainResult(
                    pushed = pushed,
                    pending = operations.size - pushed,
                    error = error.syncMessage(),
                )
            }
            if (alreadyReconciled) {
                continue
            }
            val operationBytes = if (operation.parsedOperation() == OutboxOperation.UploadMedia) {
                dao.getMediaUploadInWorkspace(operation.workspaceId, operation.aggregateId)
                    ?.let { File(it.path).length() } ?: 0L
            } else {
                0L
            }
            if (pushed > 0 && uploadedBytes + operationBytes > MAX_MEDIA_BYTES_PER_DRAIN) break
            if (
                dao.markOperationSyncing(
                    operation.id,
                    session.workspaceId,
                    authorityKey,
                    now(),
                ) == 0
            ) {
                continue
            }
            try {
                if (executeOperation(api, session, operation, sessionGeneration)) {
                    dao.acknowledgeOperation(operation.id, now())
                    pushed += 1
                    uploadedBytes += operationBytes
                }
            } catch (error: PandaryApiException) {
                if (error.statusCode == 401) {
                    val refreshAttempt = runCatching {
                        refreshSessionOrAbort(session)
                    }
                    refreshAttempt.exceptionOrNull()?.rethrowIfCancellation()
                    refreshAttempt.exceptionOrNull()
                        ?.takeIf { it is CollectionSessionChangedException }
                        ?.let { boundary ->
                            return@withLock CatalogueSyncDrainResult(
                                pushed = pushed,
                                pending = operations.size - pushed,
                                retryAfterMillis = 0L,
                                error = boundary.syncMessage(),
                            )
                        }
                    val refreshed = refreshAttempt.getOrNull()
                    if (refreshed != null) {
                        session = refreshed
                        api = apiFactory(session)
                        try {
                            if (executeOperation(api, session, operation, sessionGeneration)) {
                                dao.acknowledgeOperation(operation.id, now())
                                pushed += 1
                                uploadedBytes += operationBytes
                            }
                            continue
                        } catch (retried: Throwable) {
                            retried.rethrowIfCancellation()
                            if (retried is CollectionSessionChangedException) {
                                return@withLock CatalogueSyncDrainResult(
                                    pushed = pushed,
                                    pending = operations.size - pushed,
                                    retryAfterMillis = 0L,
                                    error = retried.syncMessage(),
                                )
                            }
                            if (isCollectionOperationStale(
                                    operation,
                                    session,
                                    authorityKey,
                                    sessionGeneration,
                                )
                            ) {
                                continue
                            }
                            val deferred = defer(operation, retried)
                            if (shouldContinueAfterFailure(
                                    retried,
                                    operation.attemptCount + 1,
                                )
                            ) {
                                continue
                            }
                            return@withLock CatalogueSyncDrainResult(
                                pushed = pushed,
                                pending = operations.size - pushed,
                                retryAfterMillis = deferred,
                                error = retried.syncMessage(),
                            )
                        }
                    }
                }
                if (isCollectionOperationStale(
                        operation,
                        session,
                        authorityKey,
                        sessionGeneration,
                    )
                ) {
                    continue
                }
                val deferred = defer(operation, error)
                if (shouldContinueAfterFailure(error, operation.attemptCount + 1)) continue
                return@withLock CatalogueSyncDrainResult(
                    pushed = pushed,
                    pending = operations.size - pushed,
                    retryAfterMillis = deferred,
                    error = error.syncMessage(),
                )
            } catch (error: Throwable) {
                error.rethrowIfCancellation()
                if (isCollectionOperationStale(
                        operation,
                        session,
                        authorityKey,
                        sessionGeneration,
                    )
                ) {
                    continue
                }
                val deferred = defer(operation, error)
                if (shouldContinueAfterFailure(error, operation.attemptCount + 1)) continue
                return@withLock CatalogueSyncDrainResult(
                    pushed = pushed,
                    pending = operations.size - pushed,
                    retryAfterMillis = deferred,
                    error = error.syncMessage(),
                )
            }
        }

        pull()?.let { return@withLock it }
        repository.reconcileActiveWorkspace()
        val collectionFailure = runCatching {
            refreshCollections(api, session)
        }.exceptionOrNull().also { it?.rethrowIfCancellation() }
        if (collectionFailure != null && collectionFailure !is UnsupportedOperationException) {
            val retryAfter = pullRetryDelay(collectionFailure, session.workspaceId)
            return@withLock CatalogueSyncDrainResult(
                pushed = pushed,
                pulled = pulled,
                retryAfterMillis = retryAfter,
                error = collectionFailure.syncMessage(),
            )
        }
        val nodeKindFailure = runCatching {
            refreshNodeKinds(api, session, sessionGeneration)
        }.exceptionOrNull().also { it?.rethrowIfCancellation() }
        if (nodeKindFailure != null && nodeKindFailure !is UnsupportedOperationException) {
            val retryAfter = pullRetryDelay(nodeKindFailure, session.workspaceId)
            return@withLock CatalogueSyncDrainResult(
                pushed = pushed,
                pulled = pulled,
                retryAfterMillis = retryAfter,
                error = nodeKindFailure.syncMessage(),
            )
        }
        val definitionFailure = runCatching {
            refreshAttributeDefinitions(api, session.workspaceId)
        }.exceptionOrNull().also { it?.rethrowIfCancellation() }
        if (definitionFailure != null && definitionFailure !is UnsupportedOperationException) {
            val retryAfter = pullRetryDelay(definitionFailure, session.workspaceId)
            return@withLock CatalogueSyncDrainResult(
                pushed = pushed,
                pulled = pulled,
                retryAfterMillis = retryAfter,
                error = definitionFailure.syncMessage(),
            )
        }
        dao.deleteSetting(pullFailureAttemptsKey(session.workspaceId))
        CatalogueSyncDrainResult(pushed = pushed, pulled = pulled)
    }

    /**
     * The wait before retrying a failed pull or metadata refresh, or null when it is not
     * worth retrying. Consecutive failures back off exponentially (to about 11 minutes)
     * rather than polling an unavailable server every few seconds; a complete drain
     * resets the count.
     */
    private suspend fun pullRetryDelay(error: Throwable, workspaceId: String): Long? {
        if (!error.isRetryablePullFailure()) return null
        val key = pullFailureAttemptsKey(workspaceId)
        val attempt = (dao.getSetting(key)?.value?.toIntOrNull() ?: 0) + 1
        dao.upsertSetting(SettingEntity(key, attempt.toString()))
        return retryDelayMillis(
            attempt = attempt,
            retryAfterMillis = (error as? PandaryApiException)?.retryAfterMillis,
            jitterSeed = workspaceId.hashCode(),
        )
    }

    private suspend fun pullWithCursorRecovery(
        api: CatalogueSyncApi,
        session: StoredServerSession,
        maxPages: Int,
        authorityKey: String,
        sessionGeneration: Long,
    ): Pull = try {
        pullChanges(api, session, maxPages, authorityKey, sessionGeneration)
    } catch (error: PandaryApiException) {
        if (error.errorCode != "invalid_sync_cursor") throw error
        if (!isCurrentCollectionAuthority(authorityKey, sessionGeneration)) {
            throw CollectionSessionChangedException()
        }
        dao.upsertSetting(
            SettingEntity(cursorKey(session.workspaceId, authorityKey), ""),
        )
        pullChanges(api, session, maxPages, authorityKey, sessionGeneration)
    }

    private suspend fun ensureSessionIdentity(session: StoredServerSession): StoredServerSession? {
        if (session.workspaceId.isNotBlank()) return session
        val identityResult = runCatching { apiFactory(session).me() }
        identityResult.exceptionOrNull()?.rethrowIfCancellation()
        val me = identityResult.getOrNull() ?: return null
        return session.copy(
            accountId = me.account.id,
            workspaceId = me.workspace.id,
            deviceId = me.deviceId.orEmpty(),
            accountEmail = me.account.email,
            workspaceName = me.workspace.name,
            role = me.role,
        ).also(sessionStore::save)
    }

    /**
     * A refresh may rotate the server instance/device or move the account to a
     * different workspace. Such a response is a new authority boundary, never a
     * retry opportunity for the operation that received 401.
     */
    private suspend fun refreshSessionOrAbort(
        captured: StoredServerSession,
    ): StoredServerSession? {
        val refreshed = sessionManager.refreshAfterUnauthorized(captured.accessToken)
            ?: return null
        when (collectionRefreshAction(captured, refreshed)) {
            CollectionRefreshAction.AbortAndRestartWithRefreshedAuthority -> {
                repository.activateWorkspace(
                    refreshed.workspaceId,
                    refreshed.collectionAuthorityKey(),
                )
                throw CollectionSessionChangedException(
                    t(
                        "The Pandary session authority changed while synchronizing; retrying with the new session",
                    ),
                )
            }

            CollectionRefreshAction.RetryCapturedAuthority -> Unit
        }
        return refreshed
    }

    /** Returns false when a superseded authority-bound operation was discarded locally. */
    private suspend fun executeOperation(
        api: CatalogueSyncApi,
        session: StoredServerSession,
        operation: OutboxEntity,
        sessionGeneration: Long,
    ): Boolean {
        // An account switch, not a fault in the work: it must stay deliverable.
        if (operation.workspaceId != session.workspaceId) {
            throw CollectionSessionChangedException(t("Queued work belongs to another workspace"))
        }
        requireSupplementSession(operation, session, sessionGeneration)
        when (operation.parsedOperation()) {
            OutboxOperation.AppendObservation -> pushAppendObservation(
                api,
                session,
                operation,
                sessionGeneration,
            )

            OutboxOperation.CreateLocation,
            OutboxOperation.UpsertLocation,
            -> pushLocation(api, operation)

            OutboxOperation.CreateObservation,
            OutboxOperation.UpsertCapture,
            -> pushCapture(api, operation)

            OutboxOperation.UploadMedia -> pushMedia(api, session, operation, sessionGeneration)

            OutboxOperation.EditNode -> pushEdit(api, operation)

            OutboxOperation.SetNodeAttribute,
            OutboxOperation.ClearNodeAttribute,
            -> pushAttribute(api, operation)

            OutboxOperation.SetNodeLoan -> pushLoan(api, operation)

            OutboxOperation.SetNodeStock -> pushStock(api, operation)

            OutboxOperation.ChangeNodeQuantity -> pushQuantity(api, operation)

            OutboxOperation.MoveNode -> pushMove(api, operation)

            OutboxOperation.ReplaceNodeCollections -> {
                return pushNodeCollections(api, session, operation, sessionGeneration)
            }

            OutboxOperation.SplitNode -> pushSplit(api, operation)

            OutboxOperation.SetRepresentativeMedia -> pushRepresentativeMedia(api, operation)

            OutboxOperation.ArchiveNode,
            OutboxOperation.RestoreNode,
            -> pushLifecycle(api, operation)

            OutboxOperation.ProcessNode -> pushProcess(api, session, operation, sessionGeneration)

            OutboxOperation.RetryProcessingRun -> pushProcessingRetry(api, operation)

            OutboxOperation.RequestReclassification -> pushReclassification(api, operation)

            OutboxOperation.BindLabel,
            OutboxOperation.PrintLabel,
            -> pushLabel(api, operation)

            OutboxOperation.ResolveConflict -> resolveConflict(
                api,
                session,
                operation,
                sessionGeneration,
            )
        }
        return true
    }

    /**
     * A deletion or missing event wins over unsent local intent. Ambiguous requests
     * are given one exact GET so a 404 can be reconciled deterministically, but a
     * live response cannot prove that the old request belongs to the new lifecycle.
     * It is therefore never enough to replay a pre-marker operation: change-feed
     * processing remains the only route that makes a restored record visible.
     */
    private suspend fun reconcileQueuedNodeMutationBeforeDelivery(
        api: CatalogueSyncApi,
        workspaceId: String,
        operation: OutboxEntity,
    ): Boolean {
        if (operation.parsedOperation() == OutboxOperation.ReplaceNodeCollections) {
            val authorityKey = dao.getSetting(ACTIVE_AUTHORITY_KEY)?.value
                ?.trim()
                ?.takeIf(String::isNotEmpty)
            val intent = dao.getNodeCollectionIntentByOutboxId(operation.id)
            if (authorityKey == null || intent?.authorityKey != authorityKey) return false
        }
        val target = operation.queuedNodeTarget(workspaceId) ?: return false
        val marker = dao.getSyncedNode(workspaceId, target.nodeId) ?: return false
        val activeCycle = marker.activeTombstoneCycle()
        val missing = marker.isMissingNodeMarker()
        if (activeCycle == null && !missing) return false

        val reason = if (activeCycle != null) TOMBSTONED_NODE_REASON else MISSING_NODE_REASON
        val message = if (activeCycle != null) TOMBSTONED_NODE_MESSAGE else MISSING_NODE_MESSAGE
        val supplementCaptureId = target.supplementCaptureId
        if (supplementCaptureId != null) {
            // Added evidence uploads its media before the append runs, so the record's
            // lifecycle has to gate the whole supplement chain and not just the append.
            // The authoritative marker above is the only evidence this gate needs; an
            // extra detail read here had no effect on the outcome and could abort the
            // whole drain on a transient error.
            dao.supersedeUnsentSupplementEvidence(
                workspaceId = workspaceId,
                captureId = supplementCaptureId,
                now = now(),
                reason = reason,
                message = message,
            )
            return true
        }
        if (operation.attemptCount == 0) {
            dao.supersedeUnattemptedNodeMutationsAndClearCollectionIntent(
                workspaceId = workspaceId,
                nodeId = target.nodeId,
                now = now(),
                reason = reason,
                message = message,
            )
            return true
        }

        val remote = try {
            api.node(target.nodeId)
        } catch (error: PandaryApiException) {
            if (error.statusCode == 404) null else throw error
        }
        if (remote == null) {
            dao.supersedeNodeMutation(
                id = operation.id,
                workspaceId = workspaceId,
                now = now(),
                reason = reason,
                message = message,
            )
            dao.clearSupersededNodeCollectionIntent(workspaceId, target.nodeId)
            return true
        }
        // A live detail can only be current truth after an unseen lifecycle change.
        // The prior mutation must never cross it. Keep an authoritative receipt or
        // legacy missing marker hidden; the cursor pull below owns any hydration.
        dao.supersedeNodeMutation(
            id = operation.id,
            workspaceId = workspaceId,
            now = now(),
            reason = reason,
            message = message,
        )
        dao.clearSupersededNodeCollectionIntent(workspaceId, target.nodeId)
        return true
    }

    private data class ActiveTombstoneCycle(
        val tombstoneId: String,
        val nodeId: String,
        val deletedAt: Long,
        val deletionVersion: Int,
        val purgeAfter: Long,
    ) {
        fun matches(receipt: RemoteNodeTombstone): Boolean =
            tombstoneId == receipt.tombstoneId && nodeId == receipt.nodeId &&
                deletedAt == receipt.deletedAt && deletionVersion == receipt.deletionVersion &&
                purgeAfter == receipt.purgeAfter
    }

    /**
     * Sync cursors may be reset and replay historical deletion cycles. Version is
     * authoritative ordering; deletion time is a consistency guard against a server
     * presenting a contradictory history for the same node.
     */
    private enum class IncomingTombstoneCycleOrder {
        Exact,
        Older,
        Newer,
        Contradictory,
    }

    private fun ActiveTombstoneCycle.compareIncoming(
        receipt: RemoteNodeTombstone,
    ): IncomingTombstoneCycleOrder {
        if (matches(receipt)) return IncomingTombstoneCycleOrder.Exact
        return when {
            receipt.deletionVersion < deletionVersion && receipt.deletedAt <= deletedAt ->
                IncomingTombstoneCycleOrder.Older

            // Remote timestamps are normalized to milliseconds in Android storage. Two
            // separately-versioned deletion cycles may therefore legitimately share an
            // observed deletion instant; the authoritative version still orders them.
            receipt.deletionVersion > deletionVersion && receipt.deletedAt >= deletedAt ->
                IncomingTombstoneCycleOrder.Newer

            else -> IncomingTombstoneCycleOrder.Contradictory
        }
    }

    private sealed interface PullChangeAction {
        data object RecordOnly : PullChangeAction
        data class Collections(val rows: List<RemoteCollection>) : PullChangeAction
        data class Live(val node: RemoteNodeDetail) : PullChangeAction
        data class Missing(val nodeId: String) : PullChangeAction
        data class AuthoritativeDeletion(val cycle: ActiveTombstoneCycle) : PullChangeAction
        data class AuthoritativeRestoration(
            val node: RemoteNodeDetail,
            val receipt: RemoteNodeTombstone,
        ) : PullChangeAction
    }

    /** Replaces only this workspace's cache after the complete active response decoded. */
    private suspend fun refreshAttributeDefinitions(
        api: CatalogueSyncApi,
        workspaceId: String,
    ): List<RemoteAttributeDefinition> = attributeDefinitionCacheCoordinator.refresh(workspaceId) {
        api.attributeDefinitions().also { definitions ->
            require(
                definitions.all { definition ->
                    definition.id.isNotBlank() && definition.key.isNotBlank() &&
                        definition.revision >= 1 &&
                        definition.displayName.isNotBlank() && definition.valueType.isNotBlank() &&
                        definition.applicableKindKeys.isNotEmpty() &&
                        definition.applicableKindKeys.all { key -> key.isNotBlank() }
                },
            ) { "Pandary returned an invalid property definition." }
            require(
                definitions.map(RemoteAttributeDefinition::key).distinct().size == definitions.size,
            ) {
                "Pandary returned duplicate active property definitions."
            }
        }
    }

    private suspend fun refreshNodeKinds(
        api: CatalogueSyncApi,
        session: StoredServerSession,
        sessionGeneration: Long,
    ) {
        val remoteKinds = api.nodeKinds()
        val definitions = NodeKindCache.validate(
            remoteKinds.map { kind ->
                NodeKindDefinition(
                    id = kind.id,
                    key = kind.key,
                    displayName = kind.displayName,
                    icon = kind.icon,
                    suggestsChildren = kind.suggestsChildren,
                    labelByDefault = kind.labelByDefault,
                    usuallyPortable = kind.usuallyPortable,
                    isStructural = kind.isStructural,
                    version = kind.version,
                )
            },
        )
        val activeKinds = definitions.filterIndexed { index, _ ->
            remoteKinds[index].archivedAt == null
        }
        repository.cacheNodeKinds(
            workspaceId = session.workspaceId,
            authorityKey = session.collectionAuthorityKey(),
            sessionGeneration = sessionGeneration,
            kinds = activeKinds,
        )
    }

    private suspend fun refreshCollections(api: CatalogueSyncApi, session: StoredServerSession) {
        val authorityKey = session.collectionAuthorityKey()
        val rows = api.collections(includeArchived = true).map { collection ->
            CollectionEntity(
                authorityKey = authorityKey,
                workspaceId = session.workspaceId,
                id = collection.id,
                displayName = collection.displayName,
                version = collection.revision,
                archivedAt = collection.archivedAt?.let(::instantMillis),
                updatedAt = collection.updatedAt?.let(::instantMillis) ?: now(),
            )
        }
        dao.replaceCollections(authorityKey, session.workspaceId, rows)
    }

    /**
     * Refreshes exactly one processing run for this cached node. A run that arrived
     * automatically on Pandary may be hydrated only after the cached canonical
     * node detail binds this exact run ID and observation; arbitrary run IDs are
     * never used as a cross-record discovery mechanism.
     */
    suspend fun refreshProcessingRun(nodeId: String, runId: String) = mutex.withLock {
        val session = sessionManager.activeSession()
            ?: throw IllegalStateException(t("Sign in to refresh processing status."))
        val identified = ensureSessionIdentity(session)
            ?: throw IllegalStateException(
                t("The server session no longer identifies a workspace."),
            )
        repository.activateWorkspace(identified.workspaceId, identified.collectionAuthorityKey())
        val existing = dao.getProcessingRun(identified.workspaceId, runId)
        val expectedObservationId = when {
            existing != null -> {
                require(existing.nodeId == nodeId) {
                    t("This processing run belongs to a different cached record.")
                }
                existing.observationId
            }

            else -> processingRunObservationFromCachedSummary(identified.workspaceId, nodeId, runId)
        }
        val remote = apiFactory(identified).processingRun(runId)
        persistProcessingRunDetails(
            workspaceId = identified.workspaceId,
            expectedNodeId = nodeId,
            expectedRunId = runId,
            expectedObservationId = expectedObservationId,
            run = remote,
        )
    }

    /** Refreshes exactly one known correction envelope for the active workspace. */
    suspend fun refreshNodeReclassification(reclassificationId: String) = mutex.withLock {
        val session = sessionManager.activeSession()
            ?: throw IllegalStateException(t("Sign in to refresh correction status."))
        val identified = ensureSessionIdentity(session)
            ?: throw IllegalStateException(
                t("The server session no longer identifies a workspace."),
            )
        repository.activateWorkspace(identified.workspaceId, identified.collectionAuthorityKey())
        require(dao.getNodeReclassification(identified.workspaceId, reclassificationId) != null) {
            t("This correction request is not stored on this phone.")
        }
        val remote = apiFactory(identified).nodeReclassification(reclassificationId)
        persistNodeReclassification(identified.workspaceId, remote, sourceOperationId = null)
    }

    /**
     * Refreshes one cached canonical detail explicitly; it neither creates nor retries
     * server work. The whole response is persisted so narrow projections stay honest.
     */
    suspend fun refreshCachedNodeDetail(nodeId: String) = mutex.withLock {
        refreshCachedNodeDetailLocked(
            nodeId,
            signInMessage = t("Sign in to refresh crop preparation status."),
        )
    }

    /**
     * Accepts or rejects model proposals on one cached record. This is deliberately
     * online-only: a review decision is not a versioned record edit, it carries no
     * base version to conflict on, and its meaning depends on what the reviewer is
     * looking at right now. The batch is atomic and idempotent by [operationId], and
     * the exact record is re-fetched afterwards so the phone shows what Pandary holds.
     */
    suspend fun decideNodeSuggestions(
        nodeId: String,
        decisions: List<ReviewDecisionRequest>,
        operationId: String,
    ) = mutex.withLock {
        require(decisions.isNotEmpty()) { t("Choose at least one suggestion.") }
        require(decisions.size <= 100) { t("Too many suggestions to decide at once.") }
        require(decisions.map { it.proposalId }.distinct().size == decisions.size) {
            t("A suggestion was listed twice.")
        }
        val session = sessionManager.activeSession()
            ?: throw IllegalStateException(t("Sign in to confirm suggestions."))
        val identified = ensureSessionIdentity(session)
            ?: throw IllegalStateException(
                t("The server session no longer identifies a workspace."),
            )
        repository.activateWorkspace(identified.workspaceId, identified.collectionAuthorityKey())
        require(dao.getSyncedNode(identified.workspaceId, nodeId) != null) {
            t("This record is not stored on this phone.")
        }
        // A decision bumps the server version, which would turn a waiting local edit
        // into a conflict. Make the person finish that first.
        require(dao.latestOpenNodeOperation(nodeId) == null) {
            t("This record has a change waiting to sync. Open Queue first.")
        }
        val api = apiFactory(identified)
        api.decideReviewProposals(ReviewDecisionBatchRequest(operationId, decisions))
        try {
            refreshCachedNodeDetailLocked(nodeId, t("Sign in to refresh this record."))
        } catch (error: CancellationException) {
            throw error
        } catch (_: Exception) {
            throw IOException(t("Saved on Pandary. Refresh this record to see the result."))
        }
    }

    /**
     * Takes one out of a counted lot and fits it. The server makes the new record, so this
     * needs a connection; the next sync brings that record to the phone.
     */
    suspend fun fitOneOfLot(lotId: String, wholeId: String, operationId: String) = mutex.withLock {
        val session = sessionManager.activeSession()
            ?: throw IllegalStateException(t("Sign in to take one of them."))
        val identified = ensureSessionIdentity(session)
            ?: throw IllegalStateException(
                t("The server session no longer identifies a workspace."),
            )
        repository.activateWorkspace(identified.workspaceId, identified.collectionAuthorityKey())
        val lot = requireNotNull(dao.getSyncedNode(identified.workspaceId, lotId)) {
            t("This record is not stored on this phone.")
        }
        // Both records change on the server, which would turn a waiting change into a conflict.
        require(listOf(lotId, wholeId).all { dao.latestOpenNodeOperation(it) == null }) {
            t("One of the two has a change waiting to sync. Open Queue first.")
        }
        apiFactory(identified).runCommands(
            CatalogueCommandRequest(
                operationId = operationId,
                commands = listOf(
                    CatalogueCommand(
                        op = "take",
                        node = lotId,
                        expectedVersion = lot.version,
                        count = 1,
                        to = wholeId,
                        asPart = true,
                    ),
                ),
            ),
        )
    }

    private suspend fun refreshCachedNodeDetailLocked(nodeId: String, signInMessage: String) {
        val session = sessionManager.activeSession()
            ?: throw IllegalStateException(signInMessage)
        val identified = ensureSessionIdentity(session)
            ?: throw IllegalStateException(
                t("The server session no longer identifies a workspace."),
            )
        val authorityKey = identified.collectionAuthorityKey()
        repository.activateWorkspace(identified.workspaceId, authorityKey)
        val sessionGeneration = activeSessionGeneration()
        require(dao.getSyncedNode(identified.workspaceId, nodeId) != null) {
            t("This record is not stored on this phone.")
        }
        val remote = apiFactory(identified).node(nodeId)
        require(remote.id == nodeId) { "Pandary returned a different record." }
        database.withTransaction {
            val activeWorkspace = dao.getSetting(ACTIVE_WORKSPACE_KEY)?.value
                ?.trim()
                ?.takeIf(String::isNotEmpty)
            val activeAuthority = dao.getSetting(ACTIVE_AUTHORITY_KEY)?.value
                ?.trim()
                ?.takeIf(String::isNotEmpty)
                ?: activeWorkspace
            check(
                activeWorkspace == identified.workspaceId && activeAuthority == authorityKey &&
                    activeSessionGeneration() == sessionGeneration,
            ) { t("The active Pandary session changed while a record was loading") }
            persistRemoteNode(
                identified.workspaceId,
                remote,
                collectionAuthorityKey = authorityKey,
            )
        }
    }

    private suspend fun pushLocation(api: CatalogueSyncApi, operation: OutboxEntity) {
        val location = dao.getLocationInWorkspace(operation.workspaceId, operation.aggregateId)
            ?: throw PermanentLocalSyncException(
                "local_location_missing",
                t("Location was removed locally"),
            )
        val payload = runCatching {
            PrinterJson.format.decodeFromString<LocationOperationPayload>(operation.payloadJson)
        }.getOrElse {
            LocationOperationPayload(
                location.parentId,
                location.name,
                location.kind,
                location.markerStrategy,
                location.shortCode,
                location.createdAt,
            )
        }
        val response = api.createNode(
            NodeCreateRequest(
                id = location.id,
                operationId = operation.operationUuid(location.id),
                parentId = payload.parentId,
                kindKey = payload.canonicalKindKey?.takeIf(::isValidNodeKindKey)
                    ?: canonicalLocationKindKey(payload.kind),
                provisionalName = payload.name,
                properties = buildJsonObject {
                    put(
                        "android_location_kind",
                        LocationKind.entries.firstOrNull { it.name == payload.kind }?.name
                            ?: LocationKind.OtherSpace.name,
                    )
                    put("marker_strategy", payload.markerStrategy)
                    put("short_code", payload.shortCode)
                },
            ),
            idempotencyKey = operation.id,
        )
        persistRemoteNode(operation.workspaceId!!, response)
    }

    private suspend fun supplementAuthority(operation: OutboxEntity): String? = when (
        operation.parsedOperation()
    ) {
        OutboxOperation.AppendObservation -> runCatching {
            PrinterJson.format.decodeFromString<AppendObservationOperationPayload>(
                operation.payloadJson,
            )
        }.getOrNull()?.authorityKey

        OutboxOperation.UploadMedia -> dao.getMediaUploadInWorkspace(
            operation.workspaceId,
            operation.aggregateId,
        )?.let { dao.getCaptureInWorkspace(operation.workspaceId, it.captureId) }
            ?.takeIf { it.targetNodeId != null }?.targetAuthorityKey

        OutboxOperation.ProcessNode -> runCatching {
            PrinterJson.format.decodeFromString<ProcessNodeOperationPayload>(operation.payloadJson)
        }.getOrNull()?.authorityKey

        else -> null
    }

    private suspend fun requireSupplementSession(
        operation: OutboxEntity,
        session: StoredServerSession,
        sessionGeneration: Long,
    ) {
        val authority = supplementAuthority(operation) ?: return
        if (!isCurrentCollectionSession(session, authority, sessionGeneration)) {
            throw CollectionSessionChangedException(
                t("The active account changed while added evidence was syncing."),
            )
        }
    }

    private suspend fun pushAppendObservation(
        api: CatalogueSyncApi,
        session: StoredServerSession,
        operation: OutboxEntity,
        sessionGeneration: Long,
    ) {
        var payload = PrinterJson.format.decodeFromString<AppendObservationOperationPayload>(
            operation.payloadJson,
        )
        val capture = dao.getCaptureInWorkspace(operation.workspaceId, payload.captureId)
            ?: throw PermanentLocalSyncException(
                "local_capture_missing",
                t("Capture was removed locally"),
            )
        if (
            operation.aggregateId != capture.id || capture.targetNodeId != payload.nodeId ||
            capture.targetAuthorityKey != payload.authorityKey ||
            capture.observationId != payload.observationId ||
            capture.textNote != payload.rawUserText ||
            capture.processingIntent != payload.processingIntent ||
            capture.ingestionEntryId != null || capture.ingestionBatchId != null ||
            capture.persistenceState != "Finalized"
        ) {
            throw PermanentLocalSyncException(
                "append_evidence_changed",
                t(
                    "The saved evidence no longer matches its record. Its files remain on this phone.",
                ),
            )
        }
        val media = dao.getMediaUploadsInWorkspace(operation.workspaceId, capture.id)
            .associateBy(MediaUploadEntity::id)
        if (
            media.keys != payload.mediaUploadIds.toSet() ||
            payload.mediaUploadIds.distinct().size != payload.mediaUploadIds.size
        ) {
            throw PermanentLocalSyncException(
                "append_media_changed",
                t("The saved attachments changed. Their local files remain on this phone."),
            )
        }
        val mediaIds = payload.mediaUploadIds.map { uploadId ->
            val upload = requireNotNull(media[uploadId])
            require(
                upload.state == SyncState.Synced.name && upload.sha256 != null &&
                    upload.byteSize != null,
            ) {
                t("Added evidence has not finished uploading.")
            }
            upload.serverMediaId ?: throw PermanentLocalSyncException(
                "append_media_identity_missing",
                t(
                    "The uploaded attachment identity is missing. Its local file remains on this phone.",
                ),
            )
        }
        val request = NodeObservationAppendRequest(
            observationId = payload.observationId,
            clientOperationId = operation.id,
            rawUserText = payload.rawUserText,
            mediaAssetIds = mediaIds,
            capturedAt = payload.capturedAt,
            isRequest = payload.isRequest,
        )
        try {
            request.requireValidAppendEvidence()
        } catch (error: IllegalArgumentException) {
            throw AppendEvidenceMismatchException(
                "append_evidence_invalid",
                t(
                    "The saved addition is not valid and cannot be sent. Its files remain on your phone.",
                ),
                error,
            )
        } catch (error: java.time.DateTimeException) {
            throw AppendEvidenceMismatchException(
                "append_evidence_invalid",
                t(
                    "The saved addition is not valid and cannot be sent. Its files remain on your phone.",
                ),
                error,
            )
        }
        if (payload.request == null) {
            payload = payload.copy(request = request)
            check(
                dao.freezeSyncingOperationPayload(
                    operation.id,
                    PrinterJson.format.encodeToString(payload),
                ) ==
                    1,
            )
        } else {
            if (payload.request != request) {
                throw PermanentLocalSyncException(
                    "append_request_changed",
                    t("The saved addition changed while syncing. Its files remain on this phone."),
                )
            }
        }
        requireSupplementSession(operation, session, sessionGeneration)
        val reconciled = if (operation.attemptCount > 0) {
            val detail = api.node(payload.nodeId)
            if (detail.observations.any {
                    it["id"]?.jsonPrimitive?.contentOrNull ==
                        payload.observationId
                }
            ) {
                detail.requireAppendAcknowledgement(payload.nodeId, request)
                detail
            } else {
                null
            }
        } else {
            null
        }
        val response = reconciled ?: try {
            api.appendNodeObservation(payload.nodeId, request)
        } catch (error: PandaryApiException) {
            if (error.statusCode == 404) {
                throw PermanentLocalSyncException(
                    "append_observation_unavailable",
                    t(
                        "This record is unavailable, or the server needs an update. Your added evidence is kept on this phone.",
                    ),
                    error,
                )
            }
            throw error
        } catch (error: UnsupportedOperationException) {
            throw PermanentLocalSyncException(
                "append_observation_unsupported",
                t("Update the server before syncing added evidence."),
                error,
            )
        }
        response.requireAppendAcknowledgement(payload.nodeId, request)
        requireSupplementSession(operation, session, sessionGeneration)
        database.withTransaction {
            requireSupplementSession(operation, session, sessionGeneration)
            persistRemoteNode(
                requireNotNull(operation.workspaceId),
                response,
                collectionAuthorityKey = payload.authorityKey,
            )
            dao.updateCaptureRemoteState(
                capture.id,
                response.version,
                SyncState.Synced.name,
                now(),
                null,
            )
            queueRequestedPlaceCover(
                workspaceId = requireNotNull(operation.workspaceId),
                nodeId = payload.nodeId,
                captureCreatedAt = capture.createdAt,
                mediaIds = mediaIds,
                detail = response,
            )
        }
    }

    /**
     * A photo taken as a place's picture becomes its cover once the server has it. The request is
     * consumed by the first qualifying addition; evidence captured before the request, or a
     * record that already has a local change waiting, leaves the cover to the user.
     */
    private suspend fun queueRequestedPlaceCover(
        workspaceId: String,
        nodeId: String,
        captureCreatedAt: Long,
        mediaIds: List<String>,
        detail: RemoteNodeDetail,
    ) {
        val key = placeCoverIntentKey(workspaceId, nodeId)
        val requestedAt = dao.getSetting(key)?.value?.toLongOrNull() ?: return
        if (now() - requestedAt > PLACE_COVER_INTENT_TTL_MS) {
            dao.deleteSetting(key)
            return
        }
        if (captureCreatedAt < requestedAt) return
        dao.deleteSetting(key)
        val images = detail.availableImageMediaIds()
        val cover = mediaIds.firstOrNull { it in images } ?: return
        if (detail.representativeMediaId == cover && detail.representativeMediaSource == "manual") {
            return
        }
        if (dao.latestOpenNodeOperation(nodeId) != null) return
        dao.insertOutbox(
            OutboxEntity(
                id = PandaryIdentity.newUuidV7().toString(),
                workspaceId = workspaceId,
                aggregateType = "node",
                aggregateId = nodeId,
                operation = OutboxOperation.SetRepresentativeMedia.name,
                schemaVersion = LOCAL_OPERATION_SCHEMA_VERSION,
                payloadJson = PrinterJson.format.encodeToString(
                    NodeRepresentativeMediaOperationPayload(
                        expectedVersion = detail.version,
                        mediaAssetId = cover,
                    ),
                ),
                createdAt = now(),
                state = SyncState.Pending.name,
            ),
        )
    }

    private suspend fun pushCapture(api: CatalogueSyncApi, operation: OutboxEntity) {
        var capture = dao.getCaptureInWorkspace(operation.workspaceId, operation.aggregateId)
            ?: throw PermanentLocalSyncException(
                "local_capture_missing",
                t("Capture was removed locally"),
            )
        if (capture.ingestionBatchId == null || capture.ingestionEntryId == null ||
            capture.clientEntryId == null || capture.observationId == null
        ) {
            capture = upgradeLegacyCapture(capture)
        }
        ensureLegacyMedia(capture, operation.id)
        val mediaCount = dao.getMediaUploadsInWorkspace(operation.workspaceId, capture.id).size
        val saved = runCatching {
            PrinterJson.format.decodeFromString<CaptureOperationPayload>(operation.payloadJson)
        }.getOrNull()
        val payload = CaptureOperationPayload(
            batchId = requireNotNull(capture.ingestionBatchId),
            entryId = requireNotNull(capture.ingestionEntryId),
            clientEntryId = requireNotNull(capture.clientEntryId),
            observationId = requireNotNull(capture.observationId),
            processingIntent = saved?.processingIntent,
            isRequest = saved?.isRequest == true,
        )
        requireCaptureDestinationAcceptable(
            api = api,
            workspaceId = operation.workspaceId,
            capture = capture,
            attemptCount = operation.attemptCount,
        )
        val response = api.createIngestionBatch(
            IngestionBatchRequest(
                id = payload.batchId,
                clientOperationId = operation.operationUuid(capture.id),
                destinationNodeId = capture.locationId,
                processingIntent = payload.processingIntent,
                mode = "single",
                title = capture.title.takeUnless(::isUiCapturePlaceholder),
                entries = listOf(
                    IngestionEntryRequest(
                        id = payload.entryId,
                        clientEntryId = payload.clientEntryId,
                        nodeId = capture.id,
                        observationId = payload.observationId,
                        kind = captureKind(capture),
                        destinationNodeId = capture.locationId,
                        // The on-device display fallback is not user evidence or a
                        // server name. Sending it used to make model output appear
                        // to describe the UI label rather than the image.
                        provisionalName = capture.title.takeUnless(::isUiCapturePlaceholder),
                        note = capture.textNote,
                        capturedAt = Instant.ofEpochMilli(capture.createdAt).toString(),
                        expectedUploadCount = mediaCount,
                        quantity = capture.quantity,
                        isRequest = payload.isRequest,
                    ),
                ),
            ),
            idempotencyKey = operation.id,
        )
        require(response.entries.singleOrNull()?.nodeId == capture.id) {
            t("The server acknowledged a different capture identity")
        }
        persistRemoteNode(operation.workspaceId!!, api.node(capture.id))
    }

    /**
     * A capture filed into a canonical container has no local location row. The server
     * rejects a deleted destination but not an archived one, so one authoritative read
     * stops both before any media bytes are uploaded. Captures with a local place row
     * keep the existing delivery behaviour unchanged.
     *
     * A re-sent operation may already have created its ingestion batch, so it skips this
     * check and relies on the idempotent replay instead of a newer server state.
     */
    private suspend fun requireCaptureDestinationAcceptable(
        api: CatalogueSyncApi,
        workspaceId: String?,
        capture: CaptureEntity,
        attemptCount: Int,
    ) {
        if (!shouldCheckCaptureDestination(attemptCount)) return
        if (dao.getLocationInWorkspace(workspaceId, capture.locationId) != null) return
        val destination = try {
            api.node(capture.locationId)
        } catch (error: PandaryApiException) {
            if (error.statusCode == 404) null else throw error
        }
        val failure = captureDestinationFailure(
            destinationExists = destination != null,
            destinationDeleted = destination?.isDeletedCanonicalRecord() == true,
            destinationArchived = destination?.isArchivedCanonicalRecord() == true,
        ) ?: return
        throw PermanentLocalSyncException(failure.code, failure.message)
    }

    private suspend fun pushMedia(
        api: CatalogueSyncApi,
        session: StoredServerSession,
        operation: OutboxEntity,
        sessionGeneration: Long,
    ) {
        var media = dao.getMediaUploadInWorkspace(operation.workspaceId, operation.aggregateId)
            ?: throw PermanentLocalSyncException(
                "local_media_missing",
                t("Media manifest was removed locally"),
            )
        val capture = dao.getCaptureInWorkspace(operation.workspaceId, media.captureId)
            ?: throw PermanentLocalSyncException(
                "local_capture_missing",
                t("Capture was removed locally"),
            )
        val entryId = capture.ingestionEntryId
        if (entryId == null && capture.targetNodeId == null) {
            throw PermanentLocalSyncException(
                "capture_manifest_missing",
                t("Capture metadata is incomplete"),
            )
        }
        val file = File(media.path)
        if (!file.isFile) {
            throw PermanentLocalSyncException(
                "local_file_missing",
                t(
                    "Original evidence is missing from this phone: {file}",
                    "file" to file.name,
                ),
            )
        }
        if (media.sha256 == null || media.byteSize == null) {
            val manifest = hashFile(file)
            media = media.copy(
                sha256 = manifest.first,
                byteSize = manifest.second,
                updatedAt = now(),
            )
            dao.upsertMediaUpload(media)
        }
        if (capture.targetNodeId != null) {
            require(capture.targetAuthorityKey != null && capture.persistenceState == "Finalized")
            require(
                hashFile(file) == (requireNotNull(media.sha256) to requireNotNull(media.byteSize)),
            ) {
                t("This attachment changed after its upload started. Its local file has been kept.")
            }
        }
        requireSupplementSession(operation, session, sessionGeneration)
        var remote = api.createUploadSession(
            UploadSessionRequest(
                clientUploadId = media.id,
                ingestionEntryId = entryId,
                expectedSha256 = requireNotNull(media.sha256),
                expectedSize = requireNotNull(media.byteSize),
                mimeType = media.mimeType,
            ),
        )
        if (capture.targetNodeId !=
            null
        ) {
            require(
                remote.clientUploadId == media.id && remote.ingestionEntryId == entryId &&
                    remote.expectedSha256 == media.sha256 && remote.expectedSize == media.byteSize,
            ) { t("The server acknowledged a different upload manifest") }
        }
        if (remote.status != "committed") {
            requireSupplementSession(operation, session, sessionGeneration)
            remote = api.uploadMedia(
                remote.uploadUrl ?: "/api/v1/media/uploads/${remote.id}",
                file,
            )
        }
        val asset = remote.media
            ?: throw IOException(t("The server committed media without returning its identity"))
        require(asset.sha256 == media.sha256 && asset.byteSize == media.byteSize) {
            t("The server acknowledged different evidence bytes")
        }
        requireSupplementSession(operation, session, sessionGeneration)
        dao.upsertMediaUpload(
            media.copy(
                serverUploadId = remote.id,
                serverMediaId = asset.id,
                state = SyncState.Synced.name,
                updatedAt = now(),
            ),
        )
    }

    private suspend fun pushEdit(api: CatalogueSyncApi, operation: OutboxEntity) {
        val payload = PrinterJson.format.decodeFromString<NodeEditOperationPayload>(
            operation.payloadJson,
        )
        val response = api.updateNode(
            operation.aggregateId,
            payload.toNodeUpdateRequest(
                operationId = operation.operationUuid(operation.aggregateId),
            ),
        )
        persistRemoteNode(operation.workspaceId!!, response)
    }

    /**
     * Attribute endpoints do not have an idempotency key. Once any previous request
     * may have reached the server, reconcile against the canonical detail before
     * sending again. This trades an ambiguous transport retry for a visible conflict
     * instead of silently creating an extra accepted revision.
     */
    private suspend fun pushAttribute(api: CatalogueSyncApi, operation: OutboxEntity) {
        val payload = PrinterJson.format.decodeFromString<NodeAttributeOperationPayload>(
            operation.payloadJson,
        )
        require(
            payload.expectedVersion >= 1 && payload.stableKey.isNotBlank() &&
                payload.definitionId.isNotBlank() && payload.definitionRevision >= 1,
        ) {
            t("Queued property change is missing its exact node or property-definition version")
        }
        val isClear = operation.parsedOperation() == OutboxOperation.ClearNodeAttribute
        require(isClear == (payload.value == null)) {
            t("Queued property change has inconsistent clear semantics")
        }
        val workspaceId = requireNotNull(operation.workspaceId)
        if (operation.attemptCount > 0) {
            if (reconcileAttributeMutation(api, workspaceId, operation, payload, isClear)) return
            throw attributeMutationConflict(payload)
        }
        val response = try {
            if (isClear) {
                api.clearNodeAttribute(
                    nodeId = operation.aggregateId,
                    attributeKey = payload.stableKey,
                    request = NodeAttributeClearRequest(
                        expectedVersion = payload.expectedVersion,
                        expectedDefinitionId = payload.definitionId,
                        expectedDefinitionRevision = payload.definitionRevision,
                    ),
                )
            } else {
                api.setNodeAttribute(
                    nodeId = operation.aggregateId,
                    attributeKey = payload.stableKey,
                    request = NodeAttributeValueRequest(
                        expectedVersion = payload.expectedVersion,
                        expectedDefinitionId = payload.definitionId,
                        expectedDefinitionRevision = payload.definitionRevision,
                        value = requireNotNull(payload.value),
                        unit = payload.unit,
                    ),
                )
            }
        } catch (error: PandaryApiException) {
            if (error.statusCode == 409 &&
                reconcileAttributeMutation(api, workspaceId, operation, payload, isClear)
            ) {
                return
            }
            throw error
        }
        persistRemoteNode(workspaceId, response)
    }

    /** Persists the authoritative node even when it proves that local intent lost. */
    private suspend fun reconcileAttributeMutation(
        api: CatalogueSyncApi,
        workspaceId: String,
        operation: OutboxEntity,
        payload: NodeAttributeOperationPayload,
        isClear: Boolean,
    ): Boolean {
        val remote = refetchNode(api, workspaceId, operation.aggregateId)
        return if (isClear) {
            remote.effectiveAttribute(payload.stableKey) == null
        } else {
            remote.hasAttribute(payload)
        }
    }

    private suspend fun refetchNode(
        api: CatalogueSyncApi,
        workspaceId: String,
        nodeId: String,
    ): RemoteNodeDetail {
        val remote = try {
            api.node(nodeId)
        } catch (error: PandaryApiException) {
            if (error.statusCode == 404) persistMissingNode(workspaceId, nodeId, now())
            throw error
        }
        persistRemoteNode(workspaceId, remote)
        return remote
    }

    private suspend fun pushLoan(api: CatalogueSyncApi, operation: OutboxEntity) {
        val payload = PrinterJson.format.decodeFromString<NodeLoanOperationPayload>(
            operation.payloadJson,
        )
        pushCommands(
            api,
            operation,
            commands = listOf(
                CatalogueCommand(
                    op = if (payload.lentTo == null) "return" else "lend",
                    node = operation.aggregateId,
                    expectedVersion = payload.expectedVersion,
                    lentTo = payload.lentTo,
                    lentOn = payload.lentOn,
                    dueBack = payload.dueBack,
                ),
            ),
            errorCode = "loan_conflict",
        ) { remote -> remote.hasLoan(payload) }
    }

    private suspend fun pushStock(api: CatalogueSyncApi, operation: OutboxEntity) {
        val payload = PrinterJson.format.decodeFromString<NodeStockOperationPayload>(
            operation.payloadJson,
        )
        pushCommands(
            api,
            operation,
            commands = payload.numbers.entries.mapIndexed { index, (key, number) ->
                CatalogueCommand(
                    op = if (number == null) "clear_property" else "set_property",
                    node = operation.aggregateId,
                    // The first command checks the version; the ones after it have moved it on.
                    expectedVersion = payload.expectedVersion.takeIf { index == 0 },
                    key = key,
                    value = number,
                )
            },
            errorCode = "stock_conflict",
        ) { remote -> remote.hasStock(payload) }
    }

    private suspend fun pushQuantity(api: CatalogueSyncApi, operation: OutboxEntity) {
        val payload = PrinterJson.format.decodeFromString<NodeQuantityOperationPayload>(
            operation.payloadJson,
        )
        pushCommands(
            api,
            operation,
            commands = listOf(
                CatalogueCommand(
                    op = "change_quantity",
                    node = operation.aggregateId,
                    by = payload.by,
                ),
            ),
            errorCode = "quantity_conflict",
        ) { false }
    }

    /**
     * The command endpoint replays an operation it has seen, so a retry is always safe. What
     * it refuses becomes a conflict, which can be dropped, rather than a failure that would
     * block the record, unless the record is as wanted already.
     */
    private suspend fun pushCommands(
        api: CatalogueSyncApi,
        operation: OutboxEntity,
        commands: List<CatalogueCommand>,
        errorCode: String,
        isAsWanted: (RemoteNodeDetail) -> Boolean,
    ) {
        val workspaceId = requireNotNull(operation.workspaceId)
        val refusal = try {
            api.runCommands(
                CatalogueCommandRequest(
                    operationId = operation.operationUuid(operation.aggregateId),
                    commands = commands,
                ),
            )
            null
        } catch (error: PandaryApiException) {
            if (error.statusCode !in COMMAND_REFUSED_CODES) throw error
            error
        }
        val remote = refetchNode(api, workspaceId, operation.aggregateId)
        if (refusal != null && !isAsWanted(remote)) {
            throw PandaryApiException(
                statusCode = 409,
                errorCode = errorCode,
                expectedVersion = commands.first().expectedVersion,
                currentVersion = remote.version,
                message = refusal.message ?: t("Pandary did not save this change."),
            )
        }
    }

    private fun attributeMutationConflict(
        payload: NodeAttributeOperationPayload,
    ): PandaryApiException = PandaryApiException(
        statusCode = 409,
        errorCode = "attribute_mutation_ambiguous",
        expectedVersion = payload.expectedVersion,
        message = t("This property changed before Pandary confirmed the phone's request."),
    )

    private suspend fun pushMove(api: CatalogueSyncApi, operation: OutboxEntity) {
        val payload = PrinterJson.format.decodeFromString<NodeMoveOperationPayload>(
            operation.payloadJson,
        )
        val response = api.moveNode(
            operation.aggregateId,
            NodeMoveRequest(
                operationId = operation.operationUuid(operation.aggregateId),
                expectedVersion = payload.expectedVersion,
                newParentId = payload.newParentId,
                asPart = payload.asPart,
                reason = payload.reason,
            ),
        )
        persistRemoteNode(operation.workspaceId!!, response)
    }

    /**
     * Collection membership operations are authority-bound through their durable
     * intent. Generic outbox rows deliberately have no account column, so this
     * guard prevents an old account/device operation from crossing a same-workspace
     * session switch.
     */
    private suspend fun pushNodeCollections(
        api: CatalogueSyncApi,
        session: StoredServerSession,
        operation: OutboxEntity,
        sessionGeneration: Long,
    ): Boolean {
        val payload = PrinterJson.format.decodeFromString<NodeCollectionsOperationPayload>(
            operation.payloadJson,
        )
        require(payload.nodeId == operation.aggregateId && payload.expectedMembershipVersion >= 0) {
            t("Queued collection membership has an invalid node or version")
        }
        val workspaceId = requireNotNull(operation.workspaceId)
        val authorityKey = session.collectionAuthorityKey()
        val intent = dao.getNodeCollectionIntentByOutboxId(operation.id)
        val gate = collectionDeliveryGate(
            operationId = operation.id,
            operationWorkspaceId = workspaceId,
            operationNodeId = operation.aggregateId,
            intentOutboxId = intent?.outboxId,
            intentAuthorityKey = intent?.authorityKey,
            intentWorkspaceId = intent?.workspaceId,
            intentNodeId = intent?.nodeId,
            capturedAuthorityKey = authorityKey,
            currentAuthorityKey = dao.getSetting(ACTIVE_AUTHORITY_KEY)?.value,
            capturedSessionGeneration = sessionGeneration,
            currentSessionGeneration = activeSessionGeneration(),
        )
        when (gate) {
            CollectionDeliveryGate.HoldForOtherAuthority -> return false

            CollectionDeliveryGate.DiscardInvalidRow -> {
                discardCollectionOperation(intent, operation, workspaceId)
                return false
            }

            CollectionDeliveryGate.Deliver -> Unit
        }
        // The database gate prevents cross-authority use; this additional check
        // covers an account refresh that changed any session identity field.
        if (!isCurrentCollectionSession(session, authorityKey, sessionGeneration)) {
            return false
        }
        val response = try {
            api.replaceNodeCollections(
                nodeId = operation.aggregateId,
                request = NodeCollectionsReplaceRequest(
                    operationId = operation.operationUuid(operation.aggregateId),
                    expectedMembershipVersion = payload.expectedMembershipVersion,
                    collectionIds = payload.collectionIds,
                ),
                idempotencyKey = operation.id,
            )
        } catch (error: PandaryApiException) {
            if (error.statusCode == 409) {
                // A newer desired set or another session may have replaced O1 while
                // its request was running. Never attribute O1's failure to O2.
                if (!isCurrentCollectionIntent(
                        session,
                        authorityKey,
                        sessionGeneration,
                        operation,
                    )
                ) {
                    return false
                }
                // The accepted cache must move to the server's fresh version before
                // this operation becomes an actionable conflict. Desired intent is
                // deliberately retained for an explicit rebase or discard action.
                val latestDetail = runCatching { api.node(operation.aggregateId) }
                latestDetail.exceptionOrNull()?.rethrowIfCancellation()
                latestDetail.getOrNull()?.let {
                    if (isCurrentCollectionIntent(
                            session,
                            authorityKey,
                            sessionGeneration,
                            operation,
                        )
                    ) {
                        persistRemoteNode(workspaceId, it, collectionAuthorityKey = authorityKey)
                    }
                }
                if (isCurrentCollectionIntent(
                        session,
                        authorityKey,
                        sessionGeneration,
                        operation,
                    )
                ) {
                    dao.updateNodeCollectionIntentState(
                        authorityKey = authorityKey,
                        workspaceId = workspaceId,
                        nodeId = operation.aggregateId,
                        state = SyncState.Conflict.name,
                        lastError = error.message,
                        updatedAt = now(),
                    )
                }
            }
            throw error
        }
        require(response.nodeId == operation.aggregateId) {
            t("Pandary acknowledged a different collection node")
        }
        // A response is not safe to publish if its authenticated identity changed.
        if (!isCurrentCollectionSession(session, authorityKey, sessionGeneration)) {
            return false
        }
        database.withTransaction {
            if (!isCurrentCollectionAuthority(
                    authorityKey,
                    sessionGeneration,
                )
            ) {
                return@withTransaction
            }
            val current = dao.getNodeCollectionIntent(
                authorityKey,
                workspaceId,
                operation.aggregateId,
            )
            // O1 was replaced by O2 while the request was in flight. Keep O2's
            // desired set, apply the returned accepted server set, and rebase O2 to
            // the fresh independent membership version for its next exact PUT.
            val disposition = collectionResponseDisposition(
                completedOperationId = operation.id,
                currentIntentOutboxId = current?.outboxId,
                capturedAuthorityKey = authorityKey,
                currentAuthorityKey = dao.getSetting(ACTIVE_AUTHORITY_KEY)?.value,
                capturedSessionGeneration = sessionGeneration,
                currentSessionGeneration = activeSessionGeneration(),
            )
            if (disposition == CollectionResponseDisposition.PreserveNewerIntent &&
                current != null
            ) {
                dao.replaceAcceptedNodeCollections(
                    authorityKey,
                    workspaceId,
                    operation.aggregateId,
                    response.collectionMembershipVersion,
                    response.toMemberships(authorityKey, workspaceId, operation.aggregateId),
                )
                val desired = PrinterJson.format.decodeFromString<NodeCollectionsOperationPayload>(
                    requireNotNull(dao.getOutbox(current.outboxId)).payloadJson,
                ).copy(expectedMembershipVersion = response.collectionMembershipVersion)
                dao.requeueOutboxWithPayload(
                    current.outboxId,
                    PrinterJson.format.encodeToString(desired),
                    now(),
                )
                dao.upsertNodeCollectionIntent(
                    current.copy(
                        expectedMembershipVersion = response.collectionMembershipVersion,
                        state = SyncState.Pending.name,
                        lastError = null,
                        updatedAt = now(),
                    ),
                )
                return@withTransaction
            }
            if (current?.outboxId != operation.id) return@withTransaction
            dao.replaceAcceptedNodeCollections(
                authorityKey,
                workspaceId,
                operation.aggregateId,
                response.collectionMembershipVersion,
                response.toMemberships(authorityKey, workspaceId, operation.aggregateId),
            )
            dao.clearNodeCollectionIntentIfOutboxMatches(
                authorityKey,
                workspaceId,
                operation.aggregateId,
                operation.id,
            )
        }
        return true
    }

    private suspend fun isCurrentCollectionIntent(
        session: StoredServerSession,
        authorityKey: String,
        sessionGeneration: Long,
        operation: OutboxEntity,
    ): Boolean {
        if (!isCurrentCollectionSession(session, authorityKey, sessionGeneration)) return false
        val intent = dao.getNodeCollectionIntentByOutboxId(operation.id) ?: return false
        return collectionResponseDisposition(
            completedOperationId = operation.id,
            currentIntentOutboxId = intent.outboxId,
            capturedAuthorityKey = authorityKey,
            currentAuthorityKey = dao.getSetting(ACTIVE_AUTHORITY_KEY)?.value,
            capturedSessionGeneration = sessionGeneration,
            currentSessionGeneration = activeSessionGeneration(),
        ) == CollectionResponseDisposition.PublishCompletedOperation &&
            intent.authorityKey == authorityKey && intent.workspaceId == operation.workspaceId &&
            intent.nodeId == operation.aggregateId
    }

    /**
     * Compares identity only, which a token refresh never changes, so it reads the
     * stored session: this runs inside Room write transactions, where a refresh round
     * trip would hold every other write in the app.
     */
    private suspend fun isCurrentCollectionSession(
        expected: StoredServerSession,
        authorityKey: String,
        sessionGeneration: Long,
    ): Boolean = sessionManager.storedSessionSnapshot()?.let { current ->
        current.collectionAuthorityKey() == authorityKey &&
            current.serverUrl == expected.serverUrl &&
            current.serverInstanceId == expected.serverInstanceId &&
            current.workspaceId == expected.workspaceId &&
            current.accountId == expected.accountId &&
            current.deviceId == expected.deviceId &&
            activeSessionGeneration() == sessionGeneration &&
            dao.getSetting(ACTIVE_AUTHORITY_KEY)?.value == authorityKey
    } == true

    private suspend fun isCurrentCollectionAuthority(
        authorityKey: String,
        sessionGeneration: Long,
    ): Boolean = dao.getSetting(ACTIVE_AUTHORITY_KEY)?.value == authorityKey &&
        activeSessionGeneration() == sessionGeneration

    private suspend fun activeSessionGeneration(): Long = dao.getSetting(ACTIVE_SESSION_GENERATION)
        ?.value
        ?.toLongOrNull()
        ?: 0L

    private suspend fun isCollectionOperationStale(
        operation: OutboxEntity,
        session: StoredServerSession,
        authorityKey: String,
        sessionGeneration: Long,
    ): Boolean {
        if (operation.parsedOperation() != OutboxOperation.ReplaceNodeCollections) return false
        if (!isCurrentCollectionSession(session, authorityKey, sessionGeneration)) return true
        val intent = dao.getNodeCollectionIntentByOutboxId(operation.id) ?: return true
        val current = dao.getNodeCollectionIntent(
            authorityKey,
            operation.workspaceId.orEmpty(),
            operation.aggregateId,
        )
        return current?.outboxId != intent.outboxId
    }

    private suspend fun discardCollectionOperation(
        intent: NodeCollectionIntentEntity?,
        operation: OutboxEntity,
        workspaceId: String,
    ) = database.withTransaction {
        dao.supersedeOperation(operation.id, now())
        intent?.takeIf {
            it.outboxId == operation.id && it.workspaceId == workspaceId
        }?.let { current ->
            dao.clearNodeCollectionIntentIfOutboxMatches(
                current.authorityKey,
                workspaceId,
                current.nodeId,
                operation.id,
            )
        }
    }

    private fun NodeCollectionsResponse.toMemberships(
        authorityKey: String,
        workspaceId: String,
        nodeId: String,
    ): List<NodeCollectionMembershipEntity> = collections.map { collection ->
        NodeCollectionMembershipEntity(
            authorityKey = authorityKey,
            workspaceId = workspaceId,
            nodeId = nodeId,
            collectionId = collection.id,
            collectionName = collection.displayName,
            collectionArchivedAt = collection.archivedAt?.let(::instantMillis),
            acceptedAt = now(),
        )
    }

    private suspend fun pushSplit(api: CatalogueSyncApi, operation: OutboxEntity) {
        val payload = decodeSplitOperationPayload(operation.payloadJson)
        val operationId = operation.operationUuid(operation.aggregateId)
        val request = try {
            payload.toNodeSplitRequest(operationId)
        } catch (error: IllegalArgumentException) {
            throw PermanentLocalSyncException(
                "split_payload_invalid",
                error.message ?: t("The saved split request is invalid"),
                cause = error,
            )
        }
        val response = api.splitNode(
            nodeId = operation.aggregateId,
            request = request,
            idempotencyKey = operation.id,
        )
        require(
            response.operationId == operationId && response.eventType == "split" &&
                response.sourceNodeIds == listOf(operation.aggregateId) &&
                response.resultNodeIds == request.parts.map(NodeSplitPartRequest::id),
        ) { t("Pandary acknowledged a different split result set") }

        // The lineage transaction mutates three canonical records atomically. If a
        // follow-up GET is interrupted, retrying this same outbox UUID replays the
        // result and safely resumes cache hydration without splitting twice.
        val workspaceId = requireNotNull(operation.workspaceId)
        persistRemoteNode(workspaceId, api.node(operation.aggregateId))
        response.resultNodeIds.forEach { resultId ->
            persistRemoteNode(workspaceId, api.node(resultId))
        }
    }

    private suspend fun pushRepresentativeMedia(api: CatalogueSyncApi, operation: OutboxEntity) {
        val payload = PrinterJson.format.decodeFromString<NodeRepresentativeMediaOperationPayload>(
            operation.payloadJson,
        )
        payload.mediaAssetId?.let { mediaId ->
            require(canonicalUuid(mediaId) == mediaId) {
                t("The saved cover selection has an invalid image identity")
            }
        }
        val response = api.setRepresentativeMedia(
            nodeId = operation.aggregateId,
            request = NodeRepresentativeMediaRequest(
                operationId = operation.operationUuid(operation.aggregateId),
                expectedVersion = payload.expectedVersion,
                mediaAssetId = payload.mediaAssetId,
            ),
            idempotencyKey = operation.id,
        )
        if (payload.mediaAssetId == null) {
            require(response.hasAutomaticOriginalCover()) {
                t("Pandary did not restore automatic cover selection")
            }
        } else {
            require(
                response.representativeMediaId == payload.mediaAssetId &&
                    response.representativeMediaSource == "manual",
            ) { t("Pandary acknowledged a different cover selection") }
        }
        persistRemoteNode(operation.workspaceId!!, response)
    }

    private suspend fun pushLifecycle(api: CatalogueSyncApi, operation: OutboxEntity) {
        val payload = PrinterJson.format.decodeFromString<NodeLifecycleOperationPayload>(
            operation.payloadJson,
        )
        val operationId = operation.operationUuid(operation.aggregateId)
        val response = when (operation.parsedOperation()) {
            OutboxOperation.ArchiveNode -> api.archiveNode(
                nodeId = operation.aggregateId,
                expectedVersion = payload.expectedVersion,
                operationId = operationId,
                reason = payload.reason,
            )

            OutboxOperation.RestoreNode -> api.restoreNode(
                nodeId = operation.aggregateId,
                expectedVersion = payload.expectedVersion,
                operationId = operationId,
            )

            else -> error("Lifecycle dispatcher received ${operation.operation}")
        }
        persistRemoteNode(operation.workspaceId!!, response)
    }

    private suspend fun pushProcess(
        api: CatalogueSyncApi,
        session: StoredServerSession,
        operation: OutboxEntity,
        sessionGeneration: Long,
    ) {
        val payload = PrinterJson.format.decodeFromString<ProcessNodeOperationPayload>(
            operation.payloadJson,
        )
        require(payload.nodeId == operation.aggregateId) {
            t("Queued processing references a different catalogue record")
        }
        val observationId = canonicalUuid(payload.observationId)
            ?: throw PermanentLocalSyncException(
                "processing_observation_invalid",
                t("The saved processing source is no longer a valid observation identity"),
            )
        val response = try {
            api.processNode(
                nodeId = operation.aggregateId,
                request = NodeProcessRequest(
                    idempotencyKey = operation.operationUuid(operation.aggregateId),
                    observationId = observationId,
                    contextNote = payload.contextNote,
                ),
            )
        } catch (error: PandaryApiException) {
            if (error.statusCode == 409) {
                val refreshed = refreshNodeAfterProcessingConflict(
                    api,
                    operation,
                    session,
                    sessionGeneration,
                )
                val activeRun = refreshed?.processingSummary?.activeRun
                if ((
                        activeRun?.id?.let(::canonicalUuid) != null &&
                            activeRun.state.trim().lowercase() in ACTIVE_PROCESSING_RUN_STATES
                        ) ||
                    refreshed?.processingSummary?.hasUnrepresentedActiveRun == true
                ) {
                    // A duplicate process request cannot be rebased or kept locally:
                    // the just-refreshed node summary is the only authority. Retain a
                    // typed, actionable Queue conflict so the user can explicitly apply
                    // that server status; resolveConflict then supersedes this request.
                    throw PandaryApiException(
                        statusCode = 409,
                        message = t(
                            "Pandary is already processing this record. Your second request was not applied.",
                        ),
                        errorCode = "processing_already_active",
                    )
                }
            }
            throw error
        }
        require(canonicalUuid(response.runId) != null && response.observationId == observationId) {
            t("Pandary acknowledged a different processing source")
        }
        // Persist before the outer drain loop marks this durable request Synced. A
        // crash in between merely replays the same idempotency UUID; it cannot imply
        // that queued/running processing already succeeded.
        val workspaceId = requireNotNull(operation.workspaceId)
        database.withTransaction {
            requireSupplementSession(operation, session, sessionGeneration)
            persistProcessingRunFromProcess(workspaceId, operation, response)
        }
        // The process acknowledgement is not the canonical record state. Refreshing
        // only this node captures the server-owned summary used to suppress duplicate
        // actions; this is intentionally not a catalogue-wide poll.
        val refreshed = api.node(operation.aggregateId)
        database.withTransaction {
            requireSupplementSession(operation, session, sessionGeneration)
            persistRemoteNode(
                workspaceId,
                refreshed,
                collectionAuthorityKey = supplementAuthority(operation),
            )
        }
    }

    private suspend fun pushProcessingRetry(api: CatalogueSyncApi, operation: OutboxEntity) {
        val payload = PrinterJson.format.decodeFromString<RetryProcessingRunOperationPayload>(
            operation.payloadJson,
        )
        require(payload.runId == operation.aggregateId && canonicalUuid(payload.runId) != null) {
            t("Queued retry references an invalid processing run")
        }
        val workspaceId = operation.workspaceId!!
        val localRun = dao.getProcessingRun(workspaceId, payload.runId)
            ?: throw PermanentLocalSyncException(
                "processing_run_missing",
                t("Refresh the processing run before retrying it"),
            )
        // An exact GET is both the capability proof and the ambiguity reconciliation
        // point. Older servers omit the flag and therefore cannot receive a replayable
        // mobile retry even if they silently accept arbitrary HTTP headers.
        val authoritative = api.processingRun(payload.runId)
        persistProcessingRunDetails(workspaceId, localRun.nodeId, payload.runId, authoritative)
        if (!authoritative.retryIdempotencySupported) {
            throw PermanentLocalSyncException(
                "retry_idempotency_unsupported",
                t("This server needs an update before phone-safe processing retry is available."),
            )
        }
        val replayingAmbiguousAttempt = operation.attemptCount > 0
        if (authoritative.state !in RETRY_ELIGIBLE_PROCESSING_RUN_STATES &&
            !replayingAmbiguousAttempt
        ) {
            // A fresh local retry has become stale before delivery. Preserve the exact
            // fetched run and surface a visible conflict instead of turning an
            // authoritative state transition into an unbounded transport retry.
            throw PandaryApiException(
                statusCode = 409,
                message = t("This processing run changed before retry. Refresh its status."),
                errorCode = "processing_run_changed",
            )
        }
        val response = try {
            api.retryProcessingRun(
                runId = payload.runId,
                idempotencyKey = operation.operationUuid(payload.runId),
            )
        } catch (error: PandaryApiException) {
            if (error.statusCode == 409) {
                val latestRun = runCatching { api.processingRun(payload.runId) }
                latestRun.exceptionOrNull()?.rethrowIfCancellation()
                latestRun.getOrNull()
                    ?.let { remote ->
                        persistProcessingRunDetails(
                            workspaceId,
                            localRun.nodeId,
                            payload.runId,
                            remote,
                        )
                    }
            }
            throw error
        }
        require(response.id == payload.runId && response.retryIdempotencySupported) {
            t("Pandary did not confirm phone-safe processing retry")
        }
        persistProcessingRunDetails(workspaceId, localRun.nodeId, payload.runId, response)
        // Keep the local reference even when the server state is terminal: a failed
        // delivery and a server run that failed are intentionally different signals.
    }

    private suspend fun pushReclassification(api: CatalogueSyncApi, operation: OutboxEntity) {
        val payload = PrinterJson.format.decodeFromString<
            RequestNodeReclassificationOperationPayload,
            >(
            operation.payloadJson,
        )
        require(payload.nodeId == operation.aggregateId) {
            t("Queued correction references a different catalogue record")
        }
        val observationId = canonicalUuid(payload.observationId)
            ?: throw PermanentLocalSyncException(
                "reclassification_observation_invalid",
                t("The saved correction source is no longer a valid observation identity"),
            )
        val workspaceId = operation.workspaceId!!
        val response = try {
            api.requestNodeReclassification(
                nodeId = operation.aggregateId,
                request = NodeReclassificationRequest(
                    idempotencyKey = operation.operationUuid(operation.aggregateId),
                    observationId = observationId,
                    correctionNote = payload.correctionNote,
                ),
            )
        } catch (error: PandaryApiException) {
            if (error.statusCode == 409) {
                refreshReclassificationsAfterConflict(api, operation)
            }
            throw error
        }
        require(
            response.nodeId == operation.aggregateId &&
                response.sourceObservationId == observationId,
        ) { t("Pandary acknowledged a different correction source") }
        persistNodeReclassification(workspaceId, response, sourceOperationId = operation.id)
    }

    private suspend fun refreshReclassificationsAfterConflict(
        api: CatalogueSyncApi,
        operation: OutboxEntity,
    ) {
        val workspaceId = operation.workspaceId!!
        api.nodeReclassifications(operation.aggregateId, limit = 10).reclassifications
            .forEach { remote ->
                persistNodeReclassification(workspaceId, remote, sourceOperationId = null)
            }
        refreshNodeAfterProcessingConflict(api, operation)
    }

    private suspend fun persistNodeReclassification(
        workspaceId: String,
        remote: RemoteNodeReclassification,
        sourceOperationId: String?,
    ) {
        val id = canonicalUuid(remote.id)
            ?: throw IOException("Pandary returned an invalid correction identity")
        val nodeId = canonicalUuid(remote.nodeId)
            ?: throw IOException("Pandary returned an invalid corrected-record identity")
        val observationId = canonicalUuid(remote.sourceObservationId)
            ?: throw IOException("Pandary returned an invalid correction source")
        val processingRunId = canonicalUuid(remote.processingRunId)
            ?: throw IOException("Pandary returned an invalid correction processing run")
        val existing = dao.getNodeReclassification(workspaceId, id)
        require(
            existing == null ||
                (
                    existing.nodeId == nodeId &&
                        existing.sourceObservationId == observationId &&
                        existing.processingRunId == processingRunId
                    ),
        ) { "Pandary changed the identity of a cached correction request" }
        dao.upsertNodeReclassification(
            NodeReclassificationEntity(
                id = id,
                workspaceId = workspaceId,
                nodeId = nodeId,
                sourceObservationId = observationId,
                processingRunId = processingRunId,
                state = remote.state.trim().lowercase(),
                correctionNote = remote.correctionNote,
                failureCode = remote.failureCode,
                failureDetail = remote.failureDetail?.take(1_000),
                version = remote.version,
                sourceOperationId = existing?.sourceOperationId ?: sourceOperationId,
                detailJson = PrinterJson.format.encodeToString(remote),
                createdAt = instantMillis(remote.createdAt),
                updatedAt = instantMillis(remote.updatedAt),
            ),
        )
    }

    private suspend fun refreshNodeAfterProcessingConflict(
        api: CatalogueSyncApi,
        operation: OutboxEntity,
        session: StoredServerSession? = null,
        sessionGeneration: Long? = null,
    ): RemoteNodeDetail? {
        val authorityKey = supplementAuthority(operation)
        if (authorityKey != null) {
            requireSupplementSession(
                operation,
                requireNotNull(session),
                requireNotNull(sessionGeneration),
            )
        }
        val remote = try {
            api.node(operation.aggregateId)
        } catch (refreshError: PandaryApiException) {
            if (refreshError.statusCode != 404) throw refreshError
            database.withTransaction {
                if (authorityKey != null) {
                    requireSupplementSession(
                        operation,
                        requireNotNull(session),
                        requireNotNull(sessionGeneration),
                    )
                }
                persistMissingNode(operation.workspaceId!!, operation.aggregateId, now())
            }
            return null
        }
        database.withTransaction {
            if (authorityKey != null) {
                requireSupplementSession(
                    operation,
                    requireNotNull(session),
                    requireNotNull(sessionGeneration),
                )
            }
            persistRemoteNode(
                operation.workspaceId!!,
                remote,
                collectionAuthorityKey = authorityKey,
            )
        }
        return remote
    }

    private suspend fun persistProcessingRunFromProcess(
        workspaceId: String,
        operation: OutboxEntity,
        run: RemoteNodeProcess,
    ) {
        val runId = canonicalUuid(run.runId)
            ?: throw IOException("Pandary returned an invalid processing run identity")
        val observationId = canonicalUuid(run.observationId)
            ?: throw IOException("Pandary returned an invalid processing observation identity")
        val at = now()
        val existing = dao.getProcessingRun(workspaceId, runId)
        dao.upsertProcessingRun(
            ProcessingRunEntity(
                id = runId,
                workspaceId = workspaceId,
                nodeId = operation.aggregateId,
                observationId = observationId,
                profileRevisionId = run.profileRevisionId,
                state = run.state,
                retryIdempotencySupported = false,
                sourceOperationId = existing?.sourceOperationId ?: operation.id,
                requestedAt = existing?.requestedAt ?: at,
                startedAt = existing?.startedAt,
                completedAt = existing?.completedAt,
                updatedAt = at,
            ),
        )
    }

    private suspend fun processingRunObservationFromCachedSummary(
        workspaceId: String,
        nodeId: String,
        runId: String,
    ): String {
        val canonicalRunId = canonicalUuid(runId)
            ?: throw PermanentLocalSyncException(
                "processing_run_invalid",
                "Pandary returned an invalid processing run identity",
            )
        val node = dao.getSyncedNode(workspaceId, nodeId)
            ?: throw PermanentLocalSyncException(
                "processing_run_unlinked",
                t("This record is not cached on this phone"),
            )
        val detail = runCatching {
            PrinterJson.format.decodeFromString<RemoteNodeDetail>(node.detailJson)
        }.getOrNull()?.takeIf { cached ->
            cached.id == nodeId && cached.version == node.version && cached.kind.key == node.kindKey
        } ?: throw PermanentLocalSyncException(
            "processing_run_unlinked",
            t("Refresh this record before viewing Pandary processing status"),
        )
        val summaryRun =
            listOfNotNull(detail.processingSummary?.activeRun, detail.processingSummary?.latestRun)
                .distinctBy(RemoteProcessingSummaryRun::id)
                .singleOrNull { summary -> canonicalUuid(summary.id) == canonicalRunId }
                ?: throw PermanentLocalSyncException(
                    "processing_run_unlinked",
                    t("Pandary did not bind this processing run to the cached record"),
                )
        val observationId = summaryRun.observationId?.let(::canonicalUuid)
            ?: throw PermanentLocalSyncException(
                "processing_run_unlinked",
                t("Pandary did not provide the captured evidence identity for this processing run"),
            )
        return observationId
    }

    private suspend fun persistProcessingRunDetails(
        workspaceId: String,
        expectedNodeId: String,
        expectedRunId: String,
        run: RemoteProcessingRun,
        expectedObservationId: String? = null,
    ) {
        val canonicalExpectedRunId = canonicalUuid(expectedRunId)
            ?: throw IOException("The requested processing run identity is invalid")
        val runId = canonicalUuid(run.id)
            ?: throw IOException("Pandary returned an invalid processing run identity")
        require(runId == canonicalExpectedRunId) {
            "Pandary returned a different processing run than the one requested"
        }
        val existing = dao.getProcessingRun(workspaceId, runId)
        if (existing != null) {
            require(existing.nodeId == expectedNodeId) {
                "Pandary returned a processing run for a different record"
            }
        } else if (expectedObservationId == null) {
            throw PermanentLocalSyncException(
                "processing_run_unlinked",
                t("This processing run is not linked to a cached record on this phone"),
            )
        }
        val boundObservationId = existing?.observationId ?: requireNotNull(expectedObservationId)
        val remoteObservationId = run.observationId?.let(::canonicalUuid)
        require(remoteObservationId == null || remoteObservationId == boundObservationId) {
            "Pandary returned a processing run for different captured evidence"
        }
        val observationId = remoteObservationId ?: boundObservationId
        val requestedAt = instantMillis(run.createdAt)
        dao.upsertProcessingRun(
            ProcessingRunEntity(
                id = runId,
                workspaceId = workspaceId,
                nodeId = expectedNodeId,
                observationId = observationId,
                profileRevisionId = run.profileRevisionId,
                state = run.state,
                failureCode = run.failureCode,
                failureDetail = run.failureDetail?.take(1_000),
                retryIdempotencySupported = run.retryIdempotencySupported,
                sourceOperationId = existing?.sourceOperationId,
                requestedAt = requestedAt,
                startedAt = run.startedAt?.let(::instantMillis),
                completedAt = run.completedAt?.let(::instantMillis),
                updatedAt = instantMillis(run.updatedAt),
            ),
        )
    }

    private suspend fun pushLabel(api: CatalogueSyncApi, operation: OutboxEntity) {
        val workspaceId = requireNotNull(operation.workspaceId) {
            t("A queued label is missing its workspace identity")
        }
        val label = printingDao.getActiveLabel(workspaceId, operation.aggregateId)
            ?: throw RetryableLocalSyncException(
                "local_label_pending",
                t("The local label is still being prepared"),
            )
        val remote = api.createLabel(
            LabelCreateRequest(
                id = label.id,
                token = label.token,
                nodeId = operation.aggregateId,
                templateRevision = label.templateRevision,
            ),
        ).single()
        require(remote.id == label.id && remote.token == label.token) {
            t("The server acknowledged a different label identity")
        }
        printingDao.upsertLabel(label.copy(syncState = SyncState.Synced.name))
    }

    private suspend fun resolveConflict(
        api: CatalogueSyncApi,
        session: StoredServerSession,
        operation: OutboxEntity,
        sessionGeneration: Long,
    ) {
        val payload = PrinterJson.format.decodeFromString<ConflictResolutionOperationPayload>(
            operation.payloadJson,
        )
        val conflicted = dao.getOutbox(payload.conflictedOperationId)
            ?: throw PermanentLocalSyncException(
                "conflict_missing",
                t("Conflicted work was removed"),
            )
        // Already resolved, by a second tap or by this resolution before a crash: acting
        // again would queue a duplicate replacement or resurrect discarded work.
        if (conflicted.state != SyncState.Conflict.name) return
        when (conflicted.parsedOperation()) {
            OutboxOperation.ProcessNode -> {
                // Process conflicts are authoritative readiness/state feedback, not a
                // versioned node mutation that can safely be reissued as Keep mine.
                refreshNodeAfterProcessingConflict(api, conflicted, session, sessionGeneration)
                dao.supersedeOperation(conflicted.id, now())
                return
            }

            OutboxOperation.RetryProcessingRun -> {
                val workspaceId = requireNotNull(operation.workspaceId) {
                    t("A processing conflict is missing its workspace identity")
                }
                val runId = PrinterJson.format.decodeFromString<RetryProcessingRunOperationPayload>(
                    conflicted.payloadJson,
                ).runId
                try {
                    val localRun = dao.getProcessingRun(workspaceId, runId)
                        ?: throw PermanentLocalSyncException(
                            "processing_run_missing",
                            t("The conflicted processing run is no longer stored on this phone"),
                        )
                    persistProcessingRunDetails(
                        workspaceId,
                        localRun.nodeId,
                        runId,
                        api.processingRun(runId),
                    )
                } catch (error: PandaryApiException) {
                    if (error.statusCode != 404) throw error
                }
                dao.supersedeOperation(conflicted.id, now())
                return
            }

            OutboxOperation.RequestReclassification -> {
                refreshReclassificationsAfterConflict(api, conflicted)
                dao.supersedeOperation(conflicted.id, now())
                return
            }

            OutboxOperation.AppendObservation -> {
                resolveAppendObservationConflict(api, operation, conflicted, payload)
                return
            }

            else -> Unit
        }
        val remote = try {
            api.node(conflicted.aggregateId)
        } catch (error: PandaryApiException) {
            if (error.statusCode != 404) throw error
            // A lifecycle conflict must never recreate a server-deleted record.  Keep
            // the local tombstone and resolve the original intent as server-won.
            persistMissingNode(operation.workspaceId!!, conflicted.aggregateId, now())
            dao.supersedeOperation(conflicted.id, now())
            return
        }
        persistRemoteNode(operation.workspaceId!!, remote)
        val conflictedOperation = conflicted.parsedOperation()
        if (conflictedOperation == OutboxOperation.ReplaceNodeCollections) {
            val authorityKey = dao.getSetting(ACTIVE_AUTHORITY_KEY)?.value
                ?.trim()
                ?.takeIf(String::isNotEmpty)
                ?: requireNotNull(operation.workspaceId)
            val workspaceId = requireNotNull(operation.workspaceId)
            val intent = dao.getNodeCollectionIntent(
                authorityKey,
                workspaceId,
                conflicted.aggregateId,
            )
            // A newer selection may already have superseded this conflict while
            // the server detail was loading. Its desired set wins locally.
            if (intent != null && intent.outboxId != conflicted.id) {
                dao.supersedeOperation(conflicted.id, now())
                return
            }
            if (payload.resolution == "keep_server" || intent == null) {
                database.withTransaction {
                    intent?.let {
                        dao.clearNodeCollectionIntent(
                            authorityKey,
                            workspaceId,
                            conflicted.aggregateId,
                        )
                    }
                    dao.supersedeOperation(conflicted.id, now())
                }
                return
            }
            val old = PrinterJson.format.decodeFromString<NodeCollectionsOperationPayload>(
                conflicted.payloadJson,
            )
            val replacementId = PandaryIdentity.newUuidV7().toString()
            val replacement = conflicted.copy(
                id = replacementId,
                payloadJson = PrinterJson.format.encodeToString(
                    old.copy(expectedMembershipVersion = remote.collectionMembershipVersion),
                ),
                state = SyncState.Pending.name,
                attemptCount = 0,
                createdAt = now(),
                availableAt = now(),
                lastAttemptAt = null,
                errorCode = null,
                lastError = null,
                acknowledgedAt = null,
            )
            database.withTransaction {
                dao.insertOutbox(replacement)
                dao.upsertNodeCollectionIntent(
                    intent.copy(
                        expectedMembershipVersion = remote.collectionMembershipVersion,
                        state = SyncState.Pending.name,
                        outboxId = replacementId,
                        lastError = null,
                        updatedAt = now(),
                    ),
                )
                dao.supersedeOperation(conflicted.id, now())
            }
            return
        }
        if (
            payload.resolution == "keep_server" ||
            (
                conflictedOperation in setOf(
                    OutboxOperation.EditNode,
                    OutboxOperation.SetNodeAttribute,
                    OutboxOperation.ClearNodeAttribute,
                    OutboxOperation.SetNodeLoan,
                    OutboxOperation.SetNodeStock,
                    OutboxOperation.ChangeNodeQuantity,
                    OutboxOperation.MoveNode,
                    OutboxOperation.SplitNode,
                    OutboxOperation.SetRepresentativeMedia,
                ) &&
                    !remote.isEditableCanonicalRecord()
                )
        ) {
            dao.supersedeOperation(conflicted.id, now())
            return
        }
        val replacementId = PandaryIdentity.newUuidV7().toString()
        val replacement = when (conflicted.parsedOperation()) {
            OutboxOperation.EditNode -> {
                val old = PrinterJson.format.decodeFromString<NodeEditOperationPayload>(
                    conflicted.payloadJson,
                )
                conflicted.copy(
                    id = replacementId,
                    payloadJson = PrinterJson.format.encodeToString(
                        old.copy(expectedVersion = remote.version),
                    ),
                    state = SyncState.Pending.name,
                    attemptCount = 0,
                    createdAt = now(),
                    availableAt = now(),
                    lastAttemptAt = null,
                    errorCode = null,
                    lastError = null,
                    acknowledgedAt = null,
                )
            }

            OutboxOperation.SetNodeAttribute,
            OutboxOperation.ClearNodeAttribute,
            -> {
                val old = PrinterJson.format.decodeFromString<NodeAttributeOperationPayload>(
                    conflicted.payloadJson,
                )
                val reached = if (conflicted.parsedOperation() ==
                    OutboxOperation.ClearNodeAttribute
                ) {
                    remote.effectiveAttribute(old.stableKey) == null
                } else {
                    remote.hasAttribute(old)
                }
                if (reached) {
                    dao.supersedeOperation(conflicted.id, now())
                    return
                }
                val currentDefinition = refreshAttributeDefinitions(
                    api,
                    requireNotNull(operation.workspaceId),
                ).singleOrNull { definition -> definition.key == old.stableKey }
                if (
                    currentDefinition == null || currentDefinition.id != old.definitionId ||
                    currentDefinition.revision != old.definitionRevision ||
                    remote.kind.key !in currentDefinition.applicableKindKeys
                ) {
                    throw PermanentLocalSyncException(
                        "attribute_definition_changed",
                        t(
                            "This property definition changed. Keep the server value, refresh, and edit it again.",
                        ),
                    )
                }
                conflicted.copy(
                    id = replacementId,
                    payloadJson = PrinterJson.format.encodeToString(
                        old.copy(expectedVersion = remote.version),
                    ),
                    state = SyncState.Pending.name,
                    attemptCount = 0,
                    createdAt = now(),
                    availableAt = now(),
                    lastAttemptAt = null,
                    errorCode = null,
                    lastError = null,
                    acknowledgedAt = null,
                )
            }

            OutboxOperation.SetNodeLoan -> {
                val old = PrinterJson.format.decodeFromString<NodeLoanOperationPayload>(
                    conflicted.payloadJson,
                )
                if (remote.hasLoan(old)) {
                    dao.supersedeOperation(conflicted.id, now())
                    return
                }
                conflicted.copy(
                    id = replacementId,
                    payloadJson = PrinterJson.format.encodeToString(
                        old.copy(expectedVersion = remote.version),
                    ),
                    state = SyncState.Pending.name,
                    attemptCount = 0,
                    createdAt = now(),
                    availableAt = now(),
                    lastAttemptAt = null,
                    errorCode = null,
                    lastError = null,
                    acknowledgedAt = null,
                )
            }

            OutboxOperation.SetNodeStock -> {
                val old = PrinterJson.format.decodeFromString<NodeStockOperationPayload>(
                    conflicted.payloadJson,
                )
                if (remote.hasStock(old)) {
                    dao.supersedeOperation(conflicted.id, now())
                    return
                }
                conflicted.copy(
                    id = replacementId,
                    payloadJson = PrinterJson.format.encodeToString(
                        old.copy(expectedVersion = remote.version),
                    ),
                    state = SyncState.Pending.name,
                    attemptCount = 0,
                    createdAt = now(),
                    availableAt = now(),
                    lastAttemptAt = null,
                    errorCode = null,
                    lastError = null,
                    acknowledgedAt = null,
                )
            }

            OutboxOperation.ChangeNodeQuantity -> {
                conflicted.copy(
                    id = replacementId,
                    state = SyncState.Pending.name,
                    attemptCount = 0,
                    createdAt = now(),
                    availableAt = now(),
                    lastAttemptAt = null,
                    errorCode = null,
                    lastError = null,
                    acknowledgedAt = null,
                )
            }

            OutboxOperation.MoveNode -> {
                val old = PrinterJson.format.decodeFromString<NodeMoveOperationPayload>(
                    conflicted.payloadJson,
                )
                if (remote.parentId == old.newParentId && remote.isPart == old.asPart) {
                    dao.supersedeOperation(conflicted.id, now())
                    return
                }
                conflicted.copy(
                    id = replacementId,
                    payloadJson = PrinterJson.format.encodeToString(
                        old.copy(expectedVersion = remote.version),
                    ),
                    state = SyncState.Pending.name,
                    attemptCount = 0,
                    createdAt = now(),
                    availableAt = now(),
                    lastAttemptAt = null,
                    errorCode = null,
                    lastError = null,
                    acknowledgedAt = null,
                )
            }

            OutboxOperation.SplitNode -> {
                val old = decodeSplitOperationPayload(conflicted.payloadJson)
                if (!old.isCurrentQuantitySplit()) {
                    throw PermanentLocalSyncException(
                        "split_conflict_not_replayable",
                        t(
                            "This general split cannot safely overwrite the server record. Keep the server record and review it again.",
                        ),
                    )
                }
                if (
                    remote.canonicalQuantity() != requireNotNull(old.sourceQuantity) ||
                    remote.directChildCount > 0
                ) {
                    throw PermanentLocalSyncException(
                        "split_source_changed",
                        t(
                            "The server quantity or contents changed. Keep the server record and start a new split.",
                        ),
                    )
                }
                conflicted.copy(
                    id = replacementId,
                    payloadJson = PrinterJson.format.encodeToString(
                        old.copy(expectedVersion = remote.version),
                    ),
                    state = SyncState.Pending.name,
                    attemptCount = 0,
                    createdAt = now(),
                    availableAt = now(),
                    lastAttemptAt = null,
                    errorCode = null,
                    lastError = null,
                    acknowledgedAt = null,
                )
            }

            OutboxOperation.SetRepresentativeMedia -> {
                val old = PrinterJson.format.decodeFromString<
                    NodeRepresentativeMediaOperationPayload,
                    >(
                    conflicted.payloadJson,
                )
                if (old.mediaAssetId == null) {
                    if (remote.hasAutomaticOriginalCover()) {
                        dao.supersedeOperation(conflicted.id, now())
                        return
                    }
                } else {
                    if (old.mediaAssetId !in remote.availableImageMediaIds()) {
                        throw PermanentLocalSyncException(
                            "representative_media_changed",
                            t(
                                "That image is no longer attached. Keep the server cover and choose again.",
                            ),
                        )
                    }
                    if (
                        remote.representativeMediaId == old.mediaAssetId &&
                        remote.representativeMediaSource == "manual"
                    ) {
                        dao.supersedeOperation(conflicted.id, now())
                        return
                    }
                }
                conflicted.copy(
                    id = replacementId,
                    payloadJson = PrinterJson.format.encodeToString(
                        old.copy(expectedVersion = remote.version),
                    ),
                    state = SyncState.Pending.name,
                    attemptCount = 0,
                    createdAt = now(),
                    availableAt = now(),
                    lastAttemptAt = null,
                    errorCode = null,
                    lastError = null,
                    acknowledgedAt = null,
                )
            }

            OutboxOperation.ArchiveNode,
            OutboxOperation.RestoreNode,
            -> {
                val desiredArchived = conflicted.parsedOperation() == OutboxOperation.ArchiveNode
                if (remote.isDeletedCanonicalRecord()) {
                    dao.supersedeOperation(conflicted.id, now())
                    return
                }
                // Lifecycle endpoints are idempotent desired-state transitions. If a
                // concurrent actor already reached the desired state, no replacement
                // mutation is needed; otherwise rebase the same intent on the remote
                // version with a fresh operation UUID.
                val old = PrinterJson.format.decodeFromString<NodeLifecycleOperationPayload>(
                    conflicted.payloadJson,
                )
                // Somebody archived it first without saying why; the reason is still news.
                val addsReason = old.reason != null && remote.leftAs == null
                if (remote.isArchivedCanonicalRecord() == desiredArchived && !addsReason) {
                    dao.supersedeOperation(conflicted.id, now())
                    return
                }
                conflicted.copy(
                    id = replacementId,
                    payloadJson = PrinterJson.format.encodeToString(
                        old.copy(expectedVersion = remote.version),
                    ),
                    state = SyncState.Pending.name,
                    attemptCount = 0,
                    createdAt = now(),
                    availableAt = now(),
                    lastAttemptAt = null,
                    errorCode = null,
                    lastError = null,
                    acknowledgedAt = null,
                )
            }

            else -> throw PermanentLocalSyncException(
                "conflict_not_replayable",
                t("This conflict cannot safely overwrite the server record"),
            )
        }
        database.withTransaction {
            dao.insertOutbox(replacement)
            dao.supersedeOperation(conflicted.id, now())
        }
    }

    /**
     * Added evidence aggregates on the local capture, so the generic node-detail
     * reconciliation must never run for it (it would fetch the capture id and record a
     * fake missing node). "Use server" gives the queued append and its whole dependant
     * chain up; "Keep mine" requeues the append while the record can still receive it.
     * The capture row and app-private files are never touched either way, and a failed
     * append leaves its dependants blocked so a later retry can complete them.
     */
    private suspend fun resolveAppendObservationConflict(
        api: CatalogueSyncApi,
        resolutionOperation: OutboxEntity,
        conflicted: OutboxEntity,
        payload: ConflictResolutionOperationPayload,
    ) {
        val workspaceId = requireNotNull(resolutionOperation.workspaceId) {
            t("An added-evidence conflict is missing its workspace identity")
        }
        val append = runCatching {
            PrinterJson.format.decodeFromString<AppendObservationOperationPayload>(
                conflicted.payloadJson,
            )
        }.getOrNull()
        if (append == null) {
            dao.failOperation(
                conflicted.id,
                workspaceId,
                now(),
                APPEND_UNREADABLE_REASON,
                APPEND_UNREADABLE_MESSAGE,
            )
            return
        }
        val remote = try {
            api.node(append.nodeId)
        } catch (error: PandaryApiException) {
            if (error.statusCode != 404) throw error
            null
        }
        if (remote != null) {
            persistRemoteNode(workspaceId, remote)
        } else {
            persistMissingNode(workspaceId, append.nodeId, now())
        }
        when (
            appendConflictDisposition(
                keepLocal = payload.resolution != "keep_server",
                targetExists = remote != null,
                targetArchived = remote?.isArchivedCanonicalRecord() == true,
                targetDeleted = remote?.isDeletedCanonicalRecord() == true,
            )
        ) {
            AppendConflictDisposition.Discard -> database.withTransaction {
                dao.supersedeOperation(conflicted.id, now())
                supersedeDependentChain(
                    workspaceId = workspaceId,
                    rootId = conflicted.id,
                    now = now(),
                    reason = DISCARDED_APPEND_REASON,
                    message = DISCARDED_APPEND_MESSAGE,
                )
            }

            AppendConflictDisposition.Retry -> {
                // Requeue the same durable append row. Its frozen request keeps the exact
                // client operation identity, so the next push can also reconcile an append
                // the server already accepted before the conflict was reported.
                dao.requeueOutboxWithPayload(conflicted.id, conflicted.payloadJson, now())
            }

            AppendConflictDisposition.TargetMissing -> {
                dao.failOperation(
                    conflicted.id,
                    workspaceId,
                    now(),
                    APPEND_TARGET_MISSING_REASON,
                    APPEND_TARGET_MISSING_MESSAGE,
                )
            }

            AppendConflictDisposition.TargetUnavailable -> {
                dao.failOperation(
                    conflicted.id,
                    workspaceId,
                    now(),
                    APPEND_TARGET_UNAVAILABLE_REASON,
                    APPEND_TARGET_UNAVAILABLE_MESSAGE,
                )
            }
        }
    }

    private suspend fun pullChanges(
        api: CatalogueSyncApi,
        session: StoredServerSession,
        maxPages: Int,
        authorityKey: String,
        sessionGeneration: Long,
    ): Pull {
        var cursor = dao.getSetting(
            cursorKey(session.workspaceId, authorityKey),
        )?.value?.ifBlank { null }
        var pulled = 0
        repeat(maxPages) {
            val page = api.changes(cursor).requireSupportedContract()
            val appliedAt = now()
            val activeCycles = page.changes
                .asSequence()
                .filter { change -> change.entityType == "node" }
                .map(RemoteChange::entityId)
                .distinct()
                .associateWith { nodeId ->
                    dao.getSyncedNode(session.workspaceId, nodeId)?.activeTombstoneCycle()
                }
                .toMutableMap()
            val hydrated = mutableMapOf<String, RemoteNodeDetail?>()
            val prefetched = prefetchPullNodeDetails(
                page.changes
                    .asSequence()
                    .filter { change ->
                        change.entityType == "node" ||
                            change.entityType == "node_collection_membership"
                    }
                    .map(RemoteChange::entityId)
                    .distinct()
                    .toList(),
            ) { nodeId -> fetchPullNode(api, nodeId) }
            val pageCollections = PageCollections()
            val actions = page.changes.map { change ->
                preparePullChange(
                    api = api,
                    change = change,
                    activeCycles = activeCycles,
                    hydrated = hydrated,
                    prefetched = prefetched,
                    pageCollections = pageCollections,
                )
            }
            val published = database.withTransaction {
                if (!isCurrentCollectionAuthority(
                        authorityKey,
                        sessionGeneration,
                    )
                ) {
                    return@withTransaction false
                }
                actions.forEach { action ->
                    applyPullChange(
                        workspaceId = session.workspaceId,
                        action = action,
                        appliedAt = appliedAt,
                        collectionAuthorityKey = authorityKey,
                        sessionGeneration = sessionGeneration,
                    )
                }
                dao.upsertSyncChanges(
                    page.changes.map { change ->
                        SyncChangeEntity(
                            id = change.id,
                            workspaceId = session.workspaceId,
                            entityType = change.entityType,
                            entityId = change.entityId,
                            operation = change.operation,
                            entityVersion = change.entityVersion,
                            changedFieldsJson = change.changedFields.toString(),
                            operationId = change.operationId,
                            createdAt = instantMillis(change.createdAt),
                            appliedAt = appliedAt,
                        )
                    },
                )
                cursor = page.nextCursor
                dao.upsertSetting(
                    SettingEntity(cursorKey(session.workspaceId, authorityKey), cursor.orEmpty()),
                )
                true
            }
            if (!published) throw CollectionSessionChangedException()
            pulled += page.changes.size
            if (!page.hasMore) return Pull(pulled, sawEverything = true)
        }
        return Pull(pulled, sawEverything = false)
    }

    private class Pull(val changes: Int, val sawEverything: Boolean)

    /** One collections read per page: each read already returns every collection. */
    private class PageCollections {
        var fetched = false
    }

    private suspend fun preparePullChange(
        api: CatalogueSyncApi,
        change: RemoteChange,
        activeCycles: MutableMap<String, ActiveTombstoneCycle?>,
        hydrated: MutableMap<String, RemoteNodeDetail?>,
        prefetched: Map<String, Result<RemoteNodeDetail?>>,
        pageCollections: PageCollections,
    ): PullChangeAction {
        if (change.entityType == "collection") {
            if (pageCollections.fetched) return PullChangeAction.RecordOnly
            pageCollections.fetched = true
            val collections = api.collections(includeArchived = true)
            return PullChangeAction.Collections(collections)
        }
        if (change.entityType == "node_collection_membership") {
            return hydrateNode(api, change.entityId, hydrated, prefetched)
                ?.let(PullChangeAction::Live)
                ?: PullChangeAction.RecordOnly
        }
        if (change.entityType != "node") return PullChangeAction.RecordOnly
        val receipt = change.decodeAuthoritativeTombstone()
        return when (change.operation) {
            "deleted" -> if (receipt == null) {
                prepareLegacyNodeChange(api, change.entityId, activeCycles, hydrated, prefetched)
            } else {
                val cycle = receipt.toActiveCycle()
                when (val active = activeCycles[change.entityId]) {
                    null -> {
                        // A replay after a cursor reset can deliver a deletion the record
                        // has since been restored from. Pandary's current record decides;
                        // local versions cannot, since a server restore rewinds them.
                        val current = hydrateNode(api, change.entityId, hydrated, prefetched)
                        val restoredSince = receipt.deletionVersion + 1
                        if (current != null && current.isLiveAtOrAfter(restoredSince)) {
                            PullChangeAction.Live(current)
                        } else {
                            activeCycles[change.entityId] = cycle
                            PullChangeAction.AuthoritativeDeletion(cycle)
                        }
                    }

                    else -> when (active.compareIncoming(receipt)) {
                        IncomingTombstoneCycleOrder.Exact,
                        IncomingTombstoneCycleOrder.Older,
                        -> PullChangeAction.RecordOnly

                        IncomingTombstoneCycleOrder.Newer -> {
                            activeCycles[change.entityId] = cycle
                            PullChangeAction.AuthoritativeDeletion(cycle)
                        }

                        IncomingTombstoneCycleOrder.Contradictory -> throw IllegalStateException(
                            "Deleted event contradicts this phone's active tombstone cycle",
                        )
                    }
                }
            }

            "restored" -> if (receipt == null) {
                prepareLegacyNodeChange(api, change.entityId, activeCycles, hydrated, prefetched)
            } else {
                val restorationVersion = requireNotNull(receipt.restorationVersion)
                val active = activeCycles[change.entityId]
                if (active == null) {
                    // A replayed restoration this phone holds no tombstone for: take the
                    // current record if it is live, otherwise a later receipt settles it.
                    val current = hydrateNode(api, change.entityId, hydrated, prefetched)
                    return if (current != null && current.isLiveAtOrAfter(restorationVersion)) {
                        PullChangeAction.Live(current)
                    } else {
                        PullChangeAction.RecordOnly
                    }
                }
                when (active.compareIncoming(receipt)) {
                    IncomingTombstoneCycleOrder.Older -> return PullChangeAction.RecordOnly

                    IncomingTombstoneCycleOrder.Exact -> Unit

                    IncomingTombstoneCycleOrder.Newer,
                    IncomingTombstoneCycleOrder.Contradictory,
                    -> throw IllegalStateException(
                        "Restored event contradicts this phone's active tombstone cycle",
                    )
                }
                val node = hydrateNode(api, change.entityId, hydrated, prefetched)
                if (node == null || node.isDeletedCanonicalRecord()) {
                    // Deleted again since this restoration: keep the tombstone; the later
                    // deletion receipt replaces its cycle, or the record was purged.
                    return PullChangeAction.RecordOnly
                }
                require(node.id == receipt.nodeId && node.version >= restorationVersion) {
                    "Restored record has not reached the authoritative restoration version"
                }
                activeCycles[change.entityId] = null
                PullChangeAction.AuthoritativeRestoration(node, receipt)
            }

            else -> prepareLegacyNodeChange(
                api,
                change.entityId,
                activeCycles,
                hydrated,
                prefetched,
            )
        }
    }

    private suspend fun prepareLegacyNodeChange(
        api: CatalogueSyncApi,
        nodeId: String,
        activeCycles: Map<String, ActiveTombstoneCycle?>,
        hydrated: MutableMap<String, RemoteNodeDetail?>,
        prefetched: Map<String, Result<RemoteNodeDetail?>>,
    ): PullChangeAction {
        val node = hydrateNode(api, nodeId, hydrated, prefetched)
        if (node == null) {
            return if (activeCycles[nodeId] ==
                null
            ) {
                PullChangeAction.Missing(nodeId)
            } else {
                PullChangeAction.RecordOnly
            }
        }
        require(activeCycles[nodeId] == null) {
            "A live detail cannot replace an active tombstone without its restore receipt"
        }
        return PullChangeAction.Live(node)
    }

    private suspend fun hydrateNode(
        api: CatalogueSyncApi,
        nodeId: String,
        hydrated: MutableMap<String, RemoteNodeDetail?>,
        prefetched: Map<String, Result<RemoteNodeDetail?>>,
    ): RemoteNodeDetail? {
        if (nodeId in hydrated) return hydrated.getValue(nodeId)
        val prefetchedResult = prefetched[nodeId]
        val node = if (prefetchedResult != null) {
            prefetchedResult.getOrThrow()
        } else {
            fetchPullNode(api, nodeId)
        }
        hydrated[nodeId] = node
        return node
    }

    private suspend fun fetchPullNode(api: CatalogueSyncApi, nodeId: String): RemoteNodeDetail? =
        try {
            api.node(nodeId)
        } catch (error: PandaryApiException) {
            if (error.statusCode == 404) null else throw error
        }

    private suspend fun applyPullChange(
        workspaceId: String,
        action: PullChangeAction,
        appliedAt: Long,
        collectionAuthorityKey: String,
        sessionGeneration: Long,
    ) {
        check(isCurrentCollectionAuthority(collectionAuthorityKey, sessionGeneration)) {
            t("The active Pandary session changed while changes were loading")
        }
        when (action) {
            PullChangeAction.RecordOnly -> Unit

            is PullChangeAction.Collections -> {
                dao.replaceCollections(
                    collectionAuthorityKey,
                    workspaceId,
                    action.rows.map { collection ->
                        CollectionEntity(
                            authorityKey = collectionAuthorityKey,
                            workspaceId = workspaceId,
                            id = collection.id,
                            displayName = collection.displayName,
                            version = collection.revision,
                            archivedAt = collection.archivedAt?.let(::instantMillis),
                            updatedAt = collection.updatedAt?.let(::instantMillis) ?: appliedAt,
                        )
                    },
                )
            }

            is PullChangeAction.Live -> persistRemoteNode(
                workspaceId,
                action.node,
                collectionAuthorityKey = collectionAuthorityKey,
            )

            is PullChangeAction.Missing -> persistMissingNode(workspaceId, action.nodeId, appliedAt)

            is PullChangeAction.AuthoritativeDeletion -> {
                persistAuthoritativeTombstone(workspaceId, action.cycle)
            }

            is PullChangeAction.AuthoritativeRestoration -> {
                persistAuthoritativeRestoration(workspaceId, action.node, action.receipt)
            }
        }
    }

    private suspend fun persistRemoteNode(
        workspaceId: String,
        node: RemoteNodeDetail,
        allowAuthoritativeTombstoneClear: Boolean = false,
        collectionAuthorityKey: String? = null,
    ) {
        io.github.lukaszliniewicz.pandary.data.SyncedNodePublisher(database, now).publish(
            workspaceId = workspaceId,
            node = node,
            collectionAuthorityKey = collectionAuthorityKey,
            allowAuthoritativeTombstoneClear = allowAuthoritativeTombstoneClear,
        )
    }

    private suspend fun persistAuthoritativeTombstone(
        workspaceId: String,
        cycle: ActiveTombstoneCycle,
    ) {
        val existing = dao.getSyncedNode(workspaceId, cycle.nodeId)
        dao.upsertSyncedNode(
            existing?.copy(
                parentId = null,
                kindKey = "unknown",
                title = null,
                recordState = "deleted",
                version = cycle.deletionVersion,
                representativeMediaId = null,
                detailJson = "{}",
                archivedAt = null,
                deletedAt = cycle.deletedAt,
                tombstoneId = cycle.tombstoneId,
                tombstoneDeletionVersion = cycle.deletionVersion,
                tombstonePurgeAfter = cycle.purgeAfter,
                updatedAt = cycle.deletedAt,
            ) ?: SyncedNodeEntity(
                id = cycle.nodeId,
                workspaceId = workspaceId,
                parentId = null,
                kindKey = "unknown",
                title = null,
                recordState = "deleted",
                version = cycle.deletionVersion,
                detailJson = "{}",
                deletedAt = cycle.deletedAt,
                tombstoneId = cycle.tombstoneId,
                tombstoneDeletionVersion = cycle.deletionVersion,
                tombstonePurgeAfter = cycle.purgeAfter,
                updatedAt = cycle.deletedAt,
            ),
        )
        dao.supersedeUnattemptedNodeMutationsAndClearCollectionIntent(
            workspaceId = workspaceId,
            nodeId = cycle.nodeId,
            now = now(),
            reason = TOMBSTONED_NODE_REASON,
            message = TOMBSTONED_NODE_MESSAGE,
        )
    }

    private suspend fun persistAuthoritativeRestoration(
        workspaceId: String,
        node: RemoteNodeDetail,
        receipt: RemoteNodeTombstone,
    ) {
        val existing = dao.getSyncedNode(workspaceId, receipt.nodeId)
            ?: throw IllegalStateException("Cannot restore a tombstone this phone does not hold")
        val active = existing.activeTombstoneCycle()
            ?: throw IllegalStateException("Cannot restore a non-authoritative local tombstone")
        require(active.matches(receipt)) {
            "Restored event does not match the persisted active tombstone cycle"
        }
        require(
            node.id == receipt.nodeId && node.version >= requireNotNull(receipt.restorationVersion),
        ) {
            "Restored detail is older than the authoritative restoration event"
        }
        persistRemoteNode(workspaceId, node, allowAuthoritativeTombstoneClear = true)
    }

    private suspend fun persistMissingNode(workspaceId: String, nodeId: String, observedAt: Long) {
        val existing = dao.getSyncedNode(workspaceId, nodeId)
        if (existing?.activeTombstoneCycle() != null) return
        dao.upsertSyncedNode(
            existing?.copy(
                parentId = null,
                kindKey = "unknown",
                title = null,
                recordState = "missing",
                representativeMediaId = null,
                detailJson = "{}",
                archivedAt = null,
                deletedAt = null,
                tombstoneId = null,
                tombstoneDeletionVersion = null,
                tombstonePurgeAfter = null,
                updatedAt = observedAt,
            )
                ?: SyncedNodeEntity(
                    id = nodeId,
                    workspaceId = workspaceId,
                    parentId = null,
                    kindKey = "unknown",
                    title = null,
                    recordState = "missing",
                    version = 0,
                    detailJson = "{}",
                    updatedAt = observedAt,
                ),
        )
    }

    private fun RemoteNodeDetail.isLiveAtOrAfter(version: Int): Boolean =
        !isDeletedCanonicalRecord() && this.version >= version

    private fun SyncedNodeEntity.activeTombstoneCycle(): ActiveTombstoneCycle? {
        val id = tombstoneId ?: return null
        val deletionVersion = tombstoneDeletionVersion ?: return null
        val purgeAfter = tombstonePurgeAfter ?: return null
        val deletedAt = deletedAt ?: return null
        return ActiveTombstoneCycle(id, this.id, deletedAt, deletionVersion, purgeAfter)
            .takeIf {
                recordState.trim().lowercase() == "deleted" && deletionVersion > 0 &&
                    purgeAfter > deletedAt
            }
    }

    private fun SyncedNodeEntity.isMissingNodeMarker(): Boolean = activeTombstoneCycle() == null &&
        recordState.trim().lowercase() in setOf("deleted", "missing")

    private fun RemoteNodeTombstone.toActiveCycle(): ActiveTombstoneCycle = ActiveTombstoneCycle(
        tombstoneId = tombstoneId,
        nodeId = nodeId,
        deletedAt = deletedAt,
        deletionVersion = deletionVersion,
        purgeAfter = purgeAfter,
    )

    /**
     * The record whose lifecycle gates this queued operation. An added-evidence append and
     * its media uploads aggregate on the local capture, so their target is read from the
     * record they belong to; every other node mutation aggregates on the node itself.
     */
    private suspend fun OutboxEntity.queuedNodeTarget(workspaceId: String): QueuedNodeTarget? {
        val operationValue = parsedOperation()
        val append = if (operationValue == OutboxOperation.AppendObservation) {
            runCatching {
                PrinterJson.format.decodeFromString<AppendObservationOperationPayload>(payloadJson)
            }.getOrNull()
        } else {
            null
        }
        val mediaCapture = if (operationValue == OutboxOperation.UploadMedia) {
            dao.getMediaUploadInWorkspace(workspaceId, aggregateId)
                ?.let { upload -> dao.getCaptureInWorkspace(workspaceId, upload.captureId) }
        } else {
            null
        }
        return resolveQueuedNodeTarget(
            operation = operationValue,
            aggregateId = aggregateId,
            appendPayload = append,
            supplementMediaCaptureId = mediaCapture?.id,
            supplementMediaTargetNodeId = mediaCapture?.targetNodeId,
        )
    }

    private suspend fun upgradeLegacyCapture(capture: CaptureEntity): CaptureEntity {
        val upgraded = capture.copy(
            ingestionBatchId = stableUuid("pandary:legacy:batch:${capture.id}"),
            ingestionEntryId = stableUuid("pandary:legacy:entry:${capture.id}"),
            clientEntryId = stableUuid("pandary:legacy:client-entry:${capture.id}"),
            observationId = stableUuid("pandary:legacy:observation:${capture.id}"),
        )
        dao.upsertCapture(upgraded)
        return upgraded
    }

    private suspend fun ensureLegacyMedia(capture: CaptureEntity, dependencyId: String) {
        if (dao.getMediaUploadsInWorkspace(capture.workspaceId, capture.id).isNotEmpty()) return
        val now = now()
        val paths = dao.getCapturePhotos(capture.id).map { "photo" to it.path } +
            listOfNotNull(capture.audioPath?.let { "audio" to it })
        paths.forEachIndexed { index, (kind, path) ->
            val uploadId = stableUuid("pandary:legacy:media:${capture.id}:$kind:$index:$path")
            val media = MediaUploadEntity(
                id = uploadId,
                workspaceId = capture.workspaceId,
                captureId = capture.id,
                mediaKind = kind,
                position = if (kind == "audio") 0 else index,
                path = path,
                mimeType = inferMimeType(path, if (kind == "audio") "audio/mp4" else "image/jpeg"),
                createdAt = now,
                updatedAt = now,
            )
            dao.upsertMediaUpload(media)
            if (dao.getOutbox(uploadId) == null) {
                dao.insertOutbox(
                    OutboxEntity(
                        id = uploadId,
                        workspaceId = capture.workspaceId,
                        aggregateType = "media",
                        aggregateId = uploadId,
                        operation = OutboxOperation.UploadMedia.name,
                        dependencyId = dependencyId,
                        createdAt = now + index + 1,
                        state = SyncState.Pending.name,
                    ),
                )
            }
        }
    }

    private suspend fun defer(operation: OutboxEntity, error: Throwable): Long? {
        val state = when (deferredOutcome(error, attempt = operation.attemptCount + 1)) {
            DeferredSyncOutcome.Conflict -> SyncState.Conflict.name
            DeferredSyncOutcome.Failed -> SyncState.Failed.name
            DeferredSyncOutcome.Retrying -> SyncState.Retrying.name
        }
        val retrying = state == SyncState.Retrying.name
        val availableAt = if (retrying) {
            now() + retryDelayMillis(
                attempt = operation.attemptCount + 1,
                retryAfterMillis = (error as? PandaryApiException)?.retryAfterMillis,
                jitterSeed = operation.id.hashCode(),
            )
        } else {
            now()
        }
        val errorCode = when {
            error is PandaryApiException && error.errorCode != null -> error.errorCode
            error is PandaryApiException && !retrying -> "http_${error.statusCode}"
            error is PermanentLocalSyncException -> error.code
            error is AppendEvidenceMismatchException -> error.code
            error is RetryableLocalSyncException -> error.code
            else -> "network_error"
        }
        dao.deferOperation(
            operation.id,
            state,
            availableAt,
            errorCode,
            error.syncMessage().take(1_000),
        )
        // A failure never settles the work that waits behind this row. Dependants stay
        // Pending and blocked so "Try again" here lets the whole chain continue. Only an
        // explicit user discard supersedes them (see resolveAppendObservationConflict).
        return (availableAt - now()).coerceAtLeast(0).takeIf { retrying }
    }

    /**
     * The dependants of an operation the user has given up, settled with one clear reason.
     * This is the only path that supersedes dependants; an ordinary failure leaves them
     * queued and blocked.
     */
    private suspend fun supersedeDependentChain(
        workspaceId: String,
        rootId: String,
        now: Long,
        reason: String,
        message: String,
    ) {
        val dependants = collectTransitiveDependentIds(rootId) { parentId ->
            dao.operationsDependingOn(workspaceId, parentId).map(OutboxEntity::id)
        }
        dependants.forEach { dependantId ->
            dao.supersedeOperationWithReason(
                id = dependantId,
                workspaceId = workspaceId,
                now = now,
                reason = reason,
                message = message,
            )
        }
    }

    private fun OutboxEntity.parsedOperation(): OutboxOperation =
        OutboxOperation.entries.firstOrNull { it.name == operation }
            ?: OutboxOperation.UpsertCapture

    private fun OutboxEntity.operationUuid(fallbackAggregateId: String): String =
        runCatching { UUID.fromString(id).toString() }.getOrElse {
            stableUuid("pandary:legacy:operation:$operation:$fallbackAggregateId")
        }

    private fun captureKind(capture: CaptureEntity): String {
        val hasPhoto = daoSafeBoolean(capture.photoPath)
        val hasAudio = daoSafeBoolean(capture.audioPath)
        val hasNote = daoSafeBoolean(capture.textNote)
        return when {
            listOf(hasPhoto, hasAudio, hasNote).count { it } > 1 -> "mixed"
            hasPhoto -> "photo"
            hasAudio -> "audio"
            else -> "note"
        }
    }

    private fun pullFailureAttemptsKey(workspaceId: String) = "catalogue_pull_failures:$workspaceId"

    private fun cursorKey(workspaceId: String, authorityKey: String) =
        catalogueSyncCursorKey(workspaceId, authorityKey)

    private fun instantMillis(value: String): Long = Instant.parse(value).toEpochMilli()

    private fun stableUuid(value: String): String =
        UUID.nameUUIDFromBytes(value.encodeToByteArray()).toString()

    private suspend fun hashFile(file: File): Pair<String, Long> = withContext(Dispatchers.IO) {
        val digest = MessageDigest.getInstance("SHA-256")
        FileInputStream(file).use { input ->
            val buffer = ByteArray(DEFAULT_BUFFER_SIZE)
            while (true) {
                val read = input.read(buffer)
                if (read < 0) break
                digest.update(buffer, 0, read)
            }
        }
        digest.digest().joinToString("") { "%02x".format(it) } to file.length()
    }

    private companion object {
        const val DEFAULT_MAX_OPERATIONS = 25
        const val DEFAULT_MAX_PULL_PAGES = 4
        const val MAX_MEDIA_BYTES_PER_DRAIN = 32L * 1024 * 1024
    }
}

private fun isUiCapturePlaceholder(value: String): Boolean =
    value.trim().equals("Unclassified photo", ignoreCase = true)

/**
 * New edits carry `description_edited` explicitly and always omit untouched fields.
 *
 * Before that marker existed, title-only rows encoded `description:null` and
 * `properties:null`. The server normalizes omitted and explicit-null update fields in
 * its idempotency digest, so old and new rows can safely use sparse requests. A legacy
 * row without the marker is therefore treated as an untouched description.
 */
internal fun NodeEditOperationPayload.toNodeUpdateRequest(operationId: String): NodeUpdateRequest =
    NodeUpdateRequest(
        operationId = operationId,
        expectedVersion = expectedVersion,
        provisionalName = provisionalName,
        description = if (descriptionEdited) {
            description?.let(
                ::JsonPrimitive,
            ) ?: JsonNull
        } else {
            null
        },
    )

/**
 * Converts a durable split row to the server wire model after checking every value
 * Android can validate locally. The old quantity producer uses `name` and
 * `source_quantity`; richer fields are additive and never turn absent fields into
 * JSON nulls.
 */
internal fun NodeSplitOperationPayload.toNodeSplitRequest(operationId: String): NodeSplitRequest {
    require(canonicalUuid(operationId) == operationId) { "The split operation identity is invalid" }
    require(expectedVersion >= 1) { "The split expected version is invalid" }
    require(parts.size in 2..50) { "A split requires between two and fifty results" }
    proposalId?.let { proposal ->
        require(canonicalUuid(proposal) == proposal) { "The split proposal identity is invalid" }
    }
    note?.let { value -> require(value.length <= 2_000) { "The split note is too long" } }

    val resultIds = mutableSetOf<String>()
    val proposalPositions = mutableSetOf<Int>()
    val requestParts = parts.map { part ->
        require(canonicalUuid(part.id) == part.id) { "A split result identity is invalid" }
        require(resultIds.add(part.id)) { "A split result identity is repeated" }
        require(part.name == null || part.provisionalName == null) {
            "A split result cannot contain both legacy and canonical names"
        }
        val provisionalName = part.provisionalName ?: part.name
        provisionalName?.let { value ->
            require(value.isNotBlank() && value.length <= 320) { "A split result name is invalid" }
        }
        part.proposalPosition?.let { position ->
            require(position in 0..49) { "A split proposal position is invalid" }
            require(proposalPositions.add(position)) { "A split proposal position is repeated" }
        }
        part.kindKey?.let { kindKey ->
            require(kindKey.isNotBlank() && kindKey.length <= 80) { "A split kind key is invalid" }
        }
        part.description?.let { description ->
            require(description.length <= 100_000) { "A split description is too long" }
        }
        part.quantity?.let { quantity ->
            require(quantity in 1..1_000_000) { "A split quantity is invalid" }
        }
        part.representativeMediaId?.let { mediaId ->
            require(canonicalUuid(mediaId) == mediaId) {
                "A split representative media identity is invalid"
            }
        }
        part.crop?.let { crop ->
            require(part.representativeMediaId == null) {
                "A split result cannot choose a representative and request a crop together"
            }
            crop.requireValid()
        }
        NodeSplitPartRequest(
            id = part.id,
            proposalPosition = part.proposalPosition,
            kindKey = part.kindKey,
            provisionalName = provisionalName,
            description = part.description,
            quantity = part.quantity,
            representativeMediaId = part.representativeMediaId,
            crop = part.crop,
        )
    }
    if (proposalId == null) {
        require(proposalPositions.isEmpty()) {
            "A split proposal position requires a proposal identity"
        }
    } else {
        require(requestParts.all { it.proposalPosition != null }) {
            "A split proposal requires a position for every result"
        }
        require(proposalPositions == (0 until requestParts.size).toSet()) {
            "A split proposal positions must exactly match the result order"
        }
    }
    if (isCurrentQuantitySplit()) {
        val sourceQuantity = requireNotNull(sourceQuantity)
        require(
            sourceQuantity > 0 &&
                requestParts.sumOf { requireNotNull(it.quantity) } == sourceQuantity,
        ) {
            "The saved quantity partition is invalid"
        }
    }
    return NodeSplitRequest(
        operationId = operationId,
        expectedVersion = expectedVersion,
        proposalId = proposalId,
        inheritSourceFacts = effectiveInheritSourceFacts(),
        parts = requestParts,
        note = note,
    )
}

private fun NodeSplitOperationPayload.isCurrentQuantitySplit(): Boolean =
    isLegacyQuantitySplitShape() && effectiveInheritSourceFacts()

private fun NodeSplitOperationPayload.effectiveInheritSourceFacts(): Boolean =
    inheritSourceFacts ?: isLegacyQuantitySplitShape()

private fun NodeSplitOperationPayload.isLegacyQuantitySplitShape(): Boolean =
    sourceQuantity != null && proposalId == null && parts.all { part ->
        part.name != null && part.quantity != null && part.proposalPosition == null &&
            part.kindKey == null && part.provisionalName == null && part.description == null &&
            part.representativeMediaId == null && part.crop == null
    }

private fun NodeSplitCrop.requireValid() {
    require(canonicalUuid(sourceMediaId) == sourceMediaId) {
        "A split crop media identity is invalid"
    }
    require(coordinateSpace == NORMALIZED_ORIENTATION_V1) {
        "A split crop coordinate space is invalid"
    }
    listOf(rect.x, rect.y, rect.width, rect.height).forEach { value ->
        value.canonicalSplitCropDecimal()
    }
    require(rect.x >= BigDecimal.ZERO && rect.y >= BigDecimal.ZERO) {
        "Split crop origins must be within the normalized image"
    }
    require(rect.width > BigDecimal.ZERO && rect.height > BigDecimal.ZERO) {
        "Split crop dimensions must be positive"
    }
    require(rect.width <= BigDecimal.ONE && rect.height <= BigDecimal.ONE) {
        "Split crop dimensions must not exceed the normalized image"
    }
    require(rect.x <= BigDecimal.ONE && rect.y <= BigDecimal.ONE) {
        "Split crop origins must not exceed the normalized image"
    }
    require(rect.x + rect.width <= BigDecimal.ONE && rect.y + rect.height <= BigDecimal.ONE) {
        "Split crop rectangle exceeds the normalized image"
    }
}

private fun RemoteNodeDetail.isEditableCanonicalRecord(): Boolean =
    archivedAt == null && recordState.trim().lowercase() !in setOf("archived", "deleted", "missing")

private fun RemoteNodeDetail.isArchivedCanonicalRecord(): Boolean =
    archivedAt != null || recordState.trim().lowercase() == "archived"

private fun RemoteNodeDetail.isDeletedCanonicalRecord(): Boolean =
    recordState.trim().lowercase() in setOf("deleted", "missing")

/** Current effective metadata value; rejected and superseded history never satisfies intent. */
private fun RemoteNodeDetail.effectiveAttribute(stableKey: String): JsonObject? = attributes
    .asReversed()
    .asSequence()
    .filterNot { value ->
        value["review_state"]?.jsonPrimitive?.contentOrNull in setOf("rejected", "superseded")
    }
    .firstOrNull { value -> value["key"]?.jsonPrimitive?.contentOrNull == stableKey }

/** Whether the server already holds the value, and the unit where the phone chose one. */
private fun RemoteNodeDetail.hasAttribute(payload: NodeAttributeOperationPayload): Boolean {
    val current = effectiveAttribute(payload.stableKey) ?: return false
    return attributeValuesEquivalent(payload.value, current["value"]) &&
        (payload.unit == null || current["unit"]?.jsonPrimitive?.contentOrNull == payload.unit)
}

/** A newer version, a property that is gone or retired, or a value the server does not take. */
private val COMMAND_REFUSED_CODES = setOf(400, 404, 409, 422)

/** Whether the server already says the same about who has the record. */
private fun RemoteNodeDetail.hasLoan(payload: NodeLoanOperationPayload): Boolean = mapOf(
    LENT_TO_KEY to payload.lentTo,
    LENT_ON_KEY to payload.lentOn,
    DUE_BACK_KEY to payload.dueBack,
).all { (key, wanted) ->
    effectiveAttribute(key)?.get("value")?.jsonPrimitive?.contentOrNull == wanted
}

private fun RemoteNodeDetail.hasStock(payload: NodeStockOperationPayload): Boolean =
    payload.numbers.all { (key, wanted) ->
        effectiveAttribute(key)?.get("value")?.jsonPrimitive?.intOrNull == wanted
    }

private class PermanentLocalSyncException(
    val code: String,
    message: String,
    cause: Throwable? = null,
) : IOException(message, cause)
private class RetryableLocalSyncException(val code: String, message: String) : IOException(message)
private class CollectionSessionChangedException(
    message: String = t("The active Pandary session changed while collections were synchronizing"),
) : IOException(message)

private fun decodeSplitOperationPayload(payloadJson: String): NodeSplitOperationPayload = try {
    val payloadObject = strictSplitOperationJson.parseToJsonElement(payloadJson) as? JsonObject
        ?: throw SerializationException("The saved split request must be a JSON object")
    payloadObject["inherit_source_facts"]?.let { value ->
        val primitive = value as? JsonPrimitive
        if (
            value is JsonNull ||
            primitive == null ||
            primitive.isString ||
            primitive.booleanOrNull == null
        ) {
            throw SerializationException("inherit_source_facts must be a JSON boolean when present")
        }
    }
    strictSplitOperationJson.decodeFromString(payloadJson)
} catch (error: SerializationException) {
    throw PermanentLocalSyncException(
        "split_payload_invalid",
        error.message ?: t("The saved split request is invalid"),
        cause = error,
    )
}

internal fun NodeObservationAppendRequest.requireValidAppendEvidence() {
    require(
        canonicalUuid(observationId) == observationId &&
            canonicalUuid(clientOperationId) == clientOperationId,
    ) {
        "The added-evidence identity is invalid."
    }
    require(rawUserText == null || rawUserText.length <= 100_000) {
        "The added-evidence text is too long."
    }
    require(
        mediaAssetIds.size <= 33 && mediaAssetIds.distinct().size == mediaAssetIds.size &&
            mediaAssetIds.all { canonicalUuid(it) == it },
    ) { "The added-evidence media identities are invalid." }
    require(!rawUserText.isNullOrBlank() || mediaAssetIds.isNotEmpty()) {
        "Added evidence is empty."
    }
    capturedAt?.let { java.time.OffsetDateTime.parse(it) }
}

/**
 * Irreconcilable added-evidence state. Retrying cannot change a server response or a
 * frozen local request that no longer agrees with it, so the drainer fails it visibly
 * instead of backing off forever. The local capture rows and files are never touched.
 */
internal class AppendEvidenceMismatchException(
    val code: String,
    message: String,
    cause: Throwable? = null,
) : IllegalArgumentException(message, cause)

private fun requireAcknowledgedEvidence(condition: Boolean, message: String) {
    if (!condition) {
        throw AppendEvidenceMismatchException("append_acknowledgement_mismatch", message)
    }
}

internal fun RemoteNodeDetail.requireAppendAcknowledgement(
    nodeId: String,
    request: NodeObservationAppendRequest,
) {
    requireAcknowledgedEvidence(
        id == nodeId,
        t("The server returned a different record. This addition has been kept on your phone."),
    )
    val observation = observations.singleOrNull {
        it["id"]?.jsonPrimitive?.contentOrNull ==
            request.observationId
    } ?: throw AppendEvidenceMismatchException(
        "append_acknowledgement_mismatch",
        t("The server did not confirm this addition. Its files remain on your phone."),
    )
    requireAcknowledgedEvidence(
        observation.containsKey("raw_user_text") &&
            observation["raw_user_text"]?.jsonPrimitive?.contentOrNull == request.rawUserText,
        t("The server returned a different note. Your saved note has been kept."),
    )
    val media = observation["media"] as? JsonArray
        ?: throw AppendEvidenceMismatchException(
            "append_acknowledgement_mismatch",
            t("The server did not confirm the attachments. Their local files have been kept."),
        )
    val acknowledged = media.mapIndexed { index, raw ->
        val item =
            raw as? JsonObject
                ?: throw AppendEvidenceMismatchException(
                    "append_acknowledgement_mismatch",
                    t(
                        "The server returned incomplete attachment details. The local files have been kept.",
                    ),
                )
        requireAcknowledgedEvidence(
            item["position"]?.jsonPrimitive?.intOrNull == index,
            t(
                "The server returned the attachments in a different order. The local addition has been kept.",
            ),
        )
        item["id"]?.jsonPrimitive?.contentOrNull
    }
    requireAcknowledgedEvidence(
        acknowledged == request.mediaAssetIds,
        t("The server returned different attachments. The local files have been kept."),
    )
    request.capturedAt?.let { timestamp ->
        requireAcknowledgedEvidence(
            observation["captured_at"]?.jsonPrimitive?.contentOrNull?.let(Instant::parse) ==
                Instant.parse(timestamp),
            t("The server returned a different capture time. The local addition has been kept."),
        )
    }
}

/** How a failed delivery is left in the durable queue. */
internal enum class DeferredSyncOutcome {
    Conflict,
    Failed,
    Retrying,
}

/**
 * Only errors that a later retry can plausibly resolve stay retryable. A frozen local
 * request or an acknowledgement that no longer agrees with it is failed visibly. Any
 * other failure that is not the server or network being unavailable, such as a local
 * guard that never clears, fails after [MAX_UNEXPLAINED_RETRIES] attempts, so it
 * cannot sit as Retrying, blocking its dependants, for ever.
 */
internal fun deferredOutcome(error: Throwable, attempt: Int = 1): DeferredSyncOutcome = when {
    error is PandaryApiException && error.isTerminalConflict() -> DeferredSyncOutcome.Conflict

    error is PermanentLocalSyncException -> DeferredSyncOutcome.Failed

    error is AppendEvidenceMismatchException -> DeferredSyncOutcome.Failed

    error is PandaryApiException && error.statusCode in setOf(400, 404, 413, 415, 422) ->
        DeferredSyncOutcome.Failed

    attempt >= MAX_UNEXPLAINED_RETRIES && !error.isServiceUnavailable() ->
        DeferredSyncOutcome.Failed

    else -> DeferredSyncOutcome.Retrying
}

/** Attempts before a failure that is not an outage is shown as failed: about half an hour. */
internal const val MAX_UNEXPLAINED_RETRIES = 10

/** The server or the network is unavailable; this says nothing about the work itself. */
private fun Throwable.isServiceUnavailable(): Boolean = when (this) {
    is PandaryApiException ->
        statusCode == 408 || statusCode == 425 || statusCode == 429 || statusCode >= 500

    is RetryableLocalSyncException -> false

    is IOException -> true

    else -> false
}

/** The record whose lifecycle gates one queued operation. */
internal data class QueuedNodeTarget(
    val nodeId: String,
    /** Set for added-evidence work; that whole chain belongs to one local capture. */
    val supplementCaptureId: String? = null,
)

internal val NODE_MUTATION_OPERATIONS = setOf(
    OutboxOperation.CreateLocation,
    OutboxOperation.UpsertLocation,
    OutboxOperation.CreateObservation,
    OutboxOperation.UpsertCapture,
    OutboxOperation.EditNode,
    OutboxOperation.SetNodeAttribute,
    OutboxOperation.ClearNodeAttribute,
    OutboxOperation.SetNodeLoan,
    OutboxOperation.SetNodeStock,
    OutboxOperation.ChangeNodeQuantity,
    OutboxOperation.MoveNode,
    OutboxOperation.ReplaceNodeCollections,
    OutboxOperation.SplitNode,
    OutboxOperation.SetRepresentativeMedia,
    OutboxOperation.ArchiveNode,
    OutboxOperation.RestoreNode,
    OutboxOperation.ProcessNode,
    OutboxOperation.RequestReclassification,
)

/**
 * Resolves the record an operation targets without consulting Room, so the
 * added-evidence gating rule is directly unit-testable. An append and its media
 * aggregate on the local capture; the record they belong to must gate them instead.
 */
internal fun resolveQueuedNodeTarget(
    operation: OutboxOperation,
    aggregateId: String,
    appendPayload: AppendObservationOperationPayload? = null,
    supplementMediaCaptureId: String? = null,
    supplementMediaTargetNodeId: String? = null,
): QueuedNodeTarget? = when (operation) {
    OutboxOperation.AppendObservation -> appendPayload?.let { payload ->
        QueuedNodeTarget(nodeId = payload.nodeId, supplementCaptureId = aggregateId)
    }

    OutboxOperation.UploadMedia -> if (
        supplementMediaCaptureId != null && supplementMediaTargetNodeId != null
    ) {
        QueuedNodeTarget(
            nodeId = supplementMediaTargetNodeId,
            supplementCaptureId = supplementMediaCaptureId,
        )
    } else {
        null
    }

    in NODE_MUTATION_OPERATIONS -> QueuedNodeTarget(nodeId = aggregateId)

    else -> null
}

/** What a chosen AppendObservation conflict resolution does to the queued evidence. */
internal enum class AppendConflictDisposition {
    /** The user kept the server record; only the queued append is discarded. */
    Discard,

    /** The record can still receive the evidence, so the append is requeued. */
    Retry,

    /** The record is gone from Pandary; the evidence stays on the phone, visibly failed. */
    TargetMissing,

    /** The record is archived or deleted server-side; the evidence stays on the phone. */
    TargetUnavailable,
}

internal fun appendConflictDisposition(
    keepLocal: Boolean,
    targetExists: Boolean,
    targetArchived: Boolean,
    targetDeleted: Boolean,
): AppendConflictDisposition = when {
    !keepLocal -> AppendConflictDisposition.Discard
    !targetExists -> AppendConflictDisposition.TargetMissing
    targetArchived || targetDeleted -> AppendConflictDisposition.TargetUnavailable
    else -> AppendConflictDisposition.Retry
}

/**
 * Dependants of one operation, transitively, in breadth-first order. The caller supplies
 * each level from the durable queue, so the walk itself is directly unit-tested against
 * the real chain shapes (capture → media, place → capture → media, media → append → process).
 */
internal inline fun collectTransitiveDependentIds(
    rootId: String,
    childrenOf: (String) -> List<String>,
): List<String> {
    val visited = mutableSetOf(rootId)
    val ordered = mutableListOf<String>()
    val queue = ArrayDeque(listOf(rootId))
    while (queue.isNotEmpty()) {
        val parentId = queue.removeFirst()
        childrenOf(parentId).forEach { childId ->
            if (visited.add(childId)) {
                ordered += childId
                queue.addLast(childId)
            }
        }
    }
    return ordered
}

/** The drain continues past any failure that is left Failed or Conflict, not Retrying. */
internal fun shouldContinueAfterFailure(error: Throwable, attempt: Int = 1): Boolean =
    deferredOutcome(error, attempt) != DeferredSyncOutcome.Retrying

/**
 * A destination read is only authoritative before the first attempt. A re-send may
 * already have created its ingestion batch, so it relies on the idempotent replay.
 */
internal fun shouldCheckCaptureDestination(attemptCount: Int): Boolean = attemptCount == 0

internal fun retryDelayMillis(attempt: Int, retryAfterMillis: Long?, jitterSeed: Int): Long {
    val exponent = 1L shl (attempt.coerceIn(1, 8) - 1)
    val base = min(15 * 60_000L, 5_000L * exponent)
    val jitter = Random(jitterSeed xor attempt).nextLong(0, (base / 4).coerceAtLeast(1))
    return maxOf(retryAfterMillis ?: 0, base + jitter)
}

private fun PandaryApiException.isTerminalConflict(): Boolean = statusCode == 409

private fun Throwable.rethrowIfCancellation() {
    if (this is CancellationException) throw this
}

private fun canonicalUuid(value: String): String? = runCatching {
    UUID.fromString(value).toString()
}.getOrNull()

private fun Throwable.isRetryablePullFailure(): Boolean = when (this) {
    is PandaryApiException ->
        statusCode == 408 || statusCode == 425 || statusCode == 429 ||
            statusCode >= 500

    is IOException -> true

    else -> false
}

private fun Throwable.syncMessage(): String = message?.takeIf(String::isNotBlank)
    ?: this::class.simpleName
    ?: t("Synchronization failed")

private fun daoSafeBoolean(value: String?): Boolean = !value.isNullOrBlank()

private const val TOMBSTONED_NODE_REASON = "node_tombstoned"
private val TOMBSTONED_NODE_MESSAGE: String
    get() = t("Record deleted on Pandary before delivery")
private const val MISSING_NODE_REASON = "node_missing"
private val MISSING_NODE_MESSAGE: String
    get() = t("Record is unavailable on Pandary before delivery")
private const val DISCARDED_APPEND_REASON = "append_discarded"
private val DISCARDED_APPEND_MESSAGE: String
    get() = t(
        "The added evidence was not kept, so processing was not requested. Its files remain on this phone.",
    )
private const val APPEND_TARGET_MISSING_REASON = "append_target_missing"
private val APPEND_TARGET_MISSING_MESSAGE: String
    get() = t(
        "The record no longer exists on Pandary, so this addition cannot be sent. Its files remain on this phone.",
    )
private const val APPEND_TARGET_UNAVAILABLE_REASON = "append_target_unavailable"
private val APPEND_TARGET_UNAVAILABLE_MESSAGE: String
    get() = t(
        "The record is archived or deleted on Pandary, so this addition cannot be sent. Its files remain on this phone.",
    )
private const val APPEND_UNREADABLE_REASON = "append_unreadable"
private val APPEND_UNREADABLE_MESSAGE: String
    get() = t(
        "The saved addition cannot be read, so it cannot be sent. Its files remain on this phone.",
    )

private fun inferMimeType(path: String, fallback: String): String = when (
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

package io.github.lukaszliniewicz.pandary.data

import androidx.room.withTransaction
import io.github.lukaszliniewicz.pandary.data.local.CollectionEntity
import io.github.lukaszliniewicz.pandary.data.local.NodeCollectionIntentEntity
import io.github.lukaszliniewicz.pandary.data.local.OutboxEntity
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import io.github.lukaszliniewicz.pandary.domain.OutboxOperation
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import io.github.lukaszliniewicz.pandary.sync.CatalogueSyncApi
import io.github.lukaszliniewicz.pandary.sync.MobileSessionManager
import io.github.lukaszliniewicz.pandary.sync.NodeCollectionsOperationPayload
import io.github.lukaszliniewicz.pandary.sync.PandaryPrinterApi
import io.github.lukaszliniewicz.pandary.sync.StoredServerSession
import io.github.lukaszliniewicz.pandary.text.t
import java.time.Instant
import java.util.UUID
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json

/**
 * Offline-safe collection membership coordinator. Accepted memberships stay in
 * accepted-membership rows; edits are written to the separate intent and
 * outbox tables until the server acknowledges them.
 */
class CollectionRepository(
    private val database: PandaryDatabase,
    private val sessionManager: MobileSessionManager,
    private val apiFactory: (StoredServerSession) -> CatalogueSyncApi = { session ->
        PandaryPrinterApi(
            session.serverUrl,
            session.accessToken,
            serverInstanceId = session.serverInstanceId,
        )
    },
    private val now: () -> Long = System::currentTimeMillis,
) {
    private val dao = database.pandaryDao()
    private val operationMutex = Mutex()
    private val nodePublisher = SyncedNodePublisher(database, now)

    @Volatile private var sessionGeneration = 0L

    /** Cancels publication from requests begun by a previous authenticated identity. */
    suspend fun resetForSession() {
        sessionGeneration += 1
        // Do this before any asynchronous refresh can publish. The snapshot falls
        // back to an empty namespace rather than showing another account's cache.
        database.withTransaction {
            val generation = dao.getSetting(ACTIVE_SESSION_GENERATION)?.value
                ?.toLongOrNull()
                ?: 0L
            dao.upsertSetting(
                io.github.lukaszliniewicz.pandary.data.local.SettingEntity(
                    ACTIVE_SESSION_GENERATION,
                    (generation + 1L).toString(),
                ),
            )
            dao.deleteSetting(ACTIVE_AUTHORITY_KEY)
        }
    }

    suspend fun refreshCollections(): List<CollectionEntity> {
        val session = requireSession()
        val generation = sessionGeneration
        val persistedGeneration = activeSessionGeneration()
        val authorityKey = session.collectionAuthorityKey()
        val remote = apiFactory(session).collections(includeArchived = true)
        requireSameSession(session, generation)
        val rows = remote.map { collection ->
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
        database.withTransaction {
            requireSamePublicationGeneration(generation, persistedGeneration)
            dao.replaceCollections(authorityKey, session.workspaceId, rows)
        }
        return rows
    }

    /** Queue an exact desired set without mutating the accepted projection. */
    suspend fun replaceNodeCollections(
        nodeId: String,
        desiredCollectionIds: Set<String>,
    ): NodeCollectionIntentEntity = operationMutex.withLock {
        // This branch only creates local durable intent. Do not make an expired
        // access token (or an unavailable API) prevent the offline edit from
        // reaching Room; delivery will obtain a refreshed session later.
        val session = requireStoredSession()
        val authorityKey = session.collectionAuthorityKey()
        val accepted = dao.getSyncedNode(session.workspaceId, nodeId)
            ?: error(t("Refresh this record from Pandary before editing collections"))
        val ids = desiredCollectionIds.map(::canonicalUuid).distinct().sorted()
        val operationId = UUID.randomUUID().toString()
        val payload = NodeCollectionsOperationPayload(
            nodeId = nodeId,
            expectedMembershipVersion = accepted.collectionMembershipVersion,
            collectionIds = ids,
        )
        val now = now()
        database.withTransaction {
            val existing = dao.getNodeCollectionIntent(authorityKey, session.workspaceId, nodeId)
            existing?.let { old ->
                dao.supersedeOperation(old.outboxId, now)
            }
            dao.insertOutbox(
                OutboxEntity(
                    id = operationId,
                    workspaceId = session.workspaceId,
                    aggregateType = "node_collection_membership",
                    aggregateId = nodeId,
                    operation = OutboxOperation.ReplaceNodeCollections.name,
                    payloadJson = PrinterJson.format.encodeToString(payload),
                    createdAt = now,
                    state = SyncState.Pending.name,
                ),
            )
            dao.upsertNodeCollectionIntent(
                NodeCollectionIntentEntity(
                    authorityKey = authorityKey,
                    workspaceId = session.workspaceId,
                    nodeId = nodeId,
                    desiredCollectionIdsJson = PrinterJson.format.encodeToString(ids),
                    expectedMembershipVersion = accepted.collectionMembershipVersion,
                    state = SyncState.Pending.name,
                    outboxId = operationId,
                    updatedAt = now,
                ),
            )
        }
        return requireNotNull(
            dao.getNodeCollectionIntent(authorityKey, session.workspaceId, nodeId),
        )
    }

    /** Explicitly discard local intent and hydrate the server's accepted set. */
    suspend fun useServer(nodeId: String) = operationMutex.withLock {
        val session = requireSession()
        val localGeneration = sessionGeneration
        val persistedGeneration = activeSessionGeneration()
        val authorityKey = session.collectionAuthorityKey()
        val originalIntent = dao.getNodeCollectionIntent(authorityKey, session.workspaceId, nodeId)
        val node = apiFactory(session).node(nodeId)
        require(node.id == nodeId) { "Pandary returned a different record than the one requested" }
        requireSameSession(session, localGeneration)
        database.withTransaction {
            requireSamePublicationGeneration(localGeneration, persistedGeneration)
            nodePublisher.publish(
                workspaceId = session.workspaceId,
                node = node,
                collectionAuthorityKey = authorityKey,
            )
            val currentIntent = dao.getNodeCollectionIntent(
                authorityKey,
                session.workspaceId,
                nodeId,
            )
            if (currentIntent != null && currentIntent.outboxId == originalIntent?.outboxId) {
                val updatedAt = now()
                dao.supersedeOperation(currentIntent.outboxId, updatedAt)
                dao.clearNodeCollectionIntentIfOutboxMatches(
                    authorityKey,
                    session.workspaceId,
                    nodeId,
                    currentIntent.outboxId,
                )
            }
        }
    }

    /** Explicitly rebase the retained desired set on the fresh accepted version. */
    suspend fun retryMine(nodeId: String) = operationMutex.withLock {
        val session = requireSession()
        val localGeneration = sessionGeneration
        val persistedGeneration = activeSessionGeneration()
        val authorityKey = session.collectionAuthorityKey()
        val intent = dao.getNodeCollectionIntent(authorityKey, session.workspaceId, nodeId)
            ?: error("There is no pending collection intent")
        val node = apiFactory(session).node(nodeId)
        require(node.id == nodeId) { "Pandary returned a different record than the one requested" }
        requireSameSession(session, localGeneration)
        database.withTransaction {
            requireSamePublicationGeneration(localGeneration, persistedGeneration)
            // An intervening edit wins. Never requeue its older desired set after
            // waiting for a server read during a conflict rebase.
            val current = dao.getNodeCollectionIntent(authorityKey, session.workspaceId, nodeId)
                ?: return@withTransaction
            if (current.outboxId != intent.outboxId) return@withTransaction
            val accepted = nodePublisher.publish(
                workspaceId = session.workspaceId,
                node = node,
                collectionAuthorityKey = authorityKey,
            )
            val ids = decodeIds(current.desiredCollectionIdsJson)
            val payload =
                NodeCollectionsOperationPayload(nodeId, accepted.collectionMembershipVersion, ids)
            val updatedAt = now()
            dao.requeueOutboxWithPayload(
                current.outboxId,
                PrinterJson.format.encodeToString(payload),
                updatedAt,
            )
            dao.upsertNodeCollectionIntent(
                current.copy(
                    expectedMembershipVersion = accepted.collectionMembershipVersion,
                    state = SyncState.Pending.name,
                    lastError = null,
                    updatedAt = updatedAt,
                ),
            )
        }
    }

    private suspend fun activeSessionGeneration(): Long =
        dao.getSetting(ACTIVE_SESSION_GENERATION)?.value?.toLongOrNull() ?: 0L

    private suspend fun requireSamePublicationGeneration(
        localGeneration: Long,
        persistedGeneration: Long,
    ) {
        check(
            localGeneration == sessionGeneration &&
                activeSessionGeneration() == persistedGeneration,
        ) {
            "The active Pandary session changed while collections were loading"
        }
    }

    private suspend fun requireSession(): StoredServerSession =
        sessionManager.activeSession() ?: error(t("Sign in to manage collections"))

    private fun requireStoredSession(): StoredServerSession =
        sessionManager.storedSessionSnapshot() ?: error(t("Sign in to manage collections"))

    private suspend fun requireSameSession(expected: StoredServerSession, generation: Long) {
        val current = sessionManager.activeSession()
        require(
            generation == sessionGeneration &&
                current != null && current.serverUrl == expected.serverUrl &&
                current.workspaceId == expected.workspaceId &&
                current.serverInstanceId == expected.serverInstanceId &&
                current.accountId == expected.accountId && current.deviceId == expected.deviceId,
        ) { t("The active Pandary session changed while collections were loading") }
    }

    private fun canonicalUuid(value: String): String = runCatching {
        UUID.fromString(value.trim()).toString()
    }.getOrElse { error("Collection identity is invalid") }

    private fun decodeIds(value: String): List<String> = runCatching {
        Json.decodeFromString<List<String>>(value).map(::canonicalUuid).distinct().sorted()
    }.getOrElse { error("Saved collection intent is invalid") }

    private fun instantMillis(value: String): Long = Instant.parse(value).toEpochMilli()
}

/** Stable non-secret cache namespace for exactly one authenticated mobile identity. */
internal fun StoredServerSession.collectionAuthorityKey(): String = listOf(
    serverInstanceId?.trim()?.takeIf(String::isNotEmpty)
        ?: PandaryPrinterApi.normalizeServerUrl(serverUrl),
    accountId.trim().also { require(it.isNotEmpty()) { "The account identity is missing" } },
    deviceId.trim().also { require(it.isNotEmpty()) { "The device identity is missing" } },
).joinToString("|")

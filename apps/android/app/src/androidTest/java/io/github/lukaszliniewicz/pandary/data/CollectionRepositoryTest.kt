package io.github.lukaszliniewicz.pandary.data

import android.content.Context
import androidx.room.Room
import androidx.room.withTransaction
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import io.github.lukaszliniewicz.pandary.data.local.SettingEntity
import io.github.lukaszliniewicz.pandary.data.local.SyncedNodeEntity
import io.github.lukaszliniewicz.pandary.domain.OutboxOperation
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import io.github.lukaszliniewicz.pandary.sync.CatalogueSyncApi
import io.github.lukaszliniewicz.pandary.sync.MobileSessionManager
import io.github.lukaszliniewicz.pandary.sync.MobileSessionStore
import io.github.lukaszliniewicz.pandary.sync.NodeCollectionsOperationPayload
import io.github.lukaszliniewicz.pandary.sync.RemoteNodeCollection
import io.github.lukaszliniewicz.pandary.sync.RemoteNodeDetail
import io.github.lukaszliniewicz.pandary.sync.RemoteNodeKind
import io.github.lukaszliniewicz.pandary.sync.StoredServerSession
import java.lang.reflect.Proxy
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class CollectionRepositoryTest {
    private lateinit var database: PandaryDatabase
    private lateinit var sessionStore: TestSessionStore
    private lateinit var scope: CoroutineScope

    @Before
    fun setUp() {
        val context = ApplicationProvider.getApplicationContext<Context>()
        database = Room.inMemoryDatabaseBuilder(context, PandaryDatabase::class.java)
            .allowMainThreadQueries()
            .build()
        sessionStore = TestSessionStore(expiredSession())
        scope = CoroutineScope(SupervisorJob() + Dispatchers.Unconfined)
    }

    @After
    fun tearDown() {
        scope.cancel()
        sessionStore.clear()
        database.close()
    }

    @Test
    fun expiredStoredSessionQueuesCollectionIntentWithoutRefreshingOrCallingCatalogueApi() =
        runBlocking {
            val session = requireNotNull(sessionStore.load())
            database.pandaryDao().upsertSyncedNode(
                SyncedNodeEntity(
                    id = NODE_ID,
                    workspaceId = session.workspaceId,
                    parentId = null,
                    kindKey = "item",
                    title = "Offline item",
                    recordState = "captured",
                    version = 3,
                    detailJson = "{}",
                    updatedAt = 100L,
                    collectionMembershipVersion = 7,
                ),
            )
            var refreshCalls = 0
            val manager = MobileSessionManager(
                store = sessionStore,
                applicationScope = scope,
                apiFactory = {
                    refreshCalls += 1
                    error("offline collection intent must not refresh authentication")
                },
            )
            var catalogueCalls = 0
            val repository = CollectionRepository(
                database = database,
                sessionManager = manager,
                apiFactory = {
                    catalogueCalls += 1
                    error("offline collection intent must not call the catalogue API")
                },
                now = { 1234L },
            )

            val intent = repository.replaceNodeCollections(NODE_ID, setOf(COLLECTION_ID))
            val outbox = requireNotNull(database.pandaryDao().getOutbox(intent.outboxId))
            val payload = PrinterJson.format.decodeFromString<NodeCollectionsOperationPayload>(
                outbox.payloadJson,
            )

            assertEquals(0, refreshCalls)
            assertEquals(0, catalogueCalls)
            assertEquals(session.collectionAuthorityKey(), intent.authorityKey)
            assertEquals(session.workspaceId, intent.workspaceId)
            assertEquals(NODE_ID, intent.nodeId)
            assertEquals("[\"$COLLECTION_ID\"]", intent.desiredCollectionIdsJson)
            assertEquals(7, intent.expectedMembershipVersion)
            assertEquals(SyncState.Pending.name, intent.state)
            assertEquals(OutboxOperation.ReplaceNodeCollections.name, outbox.operation)
            assertEquals(session.workspaceId, outbox.workspaceId)
            assertEquals("node_collection_membership", outbox.aggregateType)
            assertEquals(SyncState.Pending.name, outbox.state)
            assertEquals(NODE_ID, payload.nodeId)
            assertEquals(7, payload.expectedMembershipVersion)
            assertEquals(listOf(COLLECTION_ID), payload.collectionIds)
            assertNotNull(outbox.id)
        }

    @Test
    fun staleUseServerReadCannotRollBackAcceptedNodeMembershipOrCursorAndKeepsNewIntent() =
        runBlocking {
            val session = prepareActiveSession()
            val started = CompletableDeferred<String>()
            val response = CompletableDeferred<RemoteNodeDetail>()
            val useServer = repository { requestedNodeId ->
                started.complete(requestedNodeId)
                response.await()
            }
            val addIntent = repository { error("replaceNodeCollections must remain offline") }
            val stale =
                remoteNode(NODE_ID, version = 3, membershipVersion = 4, title = "Delayed GET")

            val pendingUseServer = async { useServer.useServer(NODE_ID) }
            assertEquals(NODE_ID, started.await())

            val newer = remoteNode(
                NODE_ID,
                version = 5,
                membershipVersion = 8,
                title = "Accepted feed",
            )
                .copy(collections = listOf(collection(COLLECTION_ID, "Feed membership")))
            val cursorKey = "sync_cursor:test:opaque"
            database.withTransaction {
                SyncedNodePublisher(database, now = { 77L }).publish(
                    workspaceId = session.workspaceId,
                    node = newer,
                    collectionAuthorityKey = session.collectionAuthorityKey(),
                )
                database.pandaryDao().upsertSetting(
                    SettingEntity(cursorKey, "cursor:opaque:committed"),
                )
            }
            val intent = addIntent.replaceNodeCollections(NODE_ID, setOf(COLLECTION_ID))
            response.complete(stale)
            pendingUseServer.await()

            val row =
                requireNotNull(database.pandaryDao().getSyncedNode(session.workspaceId, NODE_ID))
            val detail = PrinterJson.format.decodeFromString<RemoteNodeDetail>(row.detailJson)
            assertEquals(5, row.version)
            assertEquals(8, row.collectionMembershipVersion)
            assertEquals("Accepted feed", detail.provisionalName)
            assertEquals(listOf(COLLECTION_ID), detail.collections.map(RemoteNodeCollection::id))
            assertEquals(
                "cursor:opaque:committed",
                database.pandaryDao().getSetting(cursorKey)?.value,
            )
            assertEquals(
                intent.outboxId,
                database.pandaryDao()
                    .getNodeCollectionIntent(
                        session.collectionAuthorityKey(),
                        session.workspaceId,
                        NODE_ID,
                    )?.outboxId,
            )
            assertEquals(
                SyncState.Pending.name,
                database.pandaryDao().getOutbox(intent.outboxId)?.state,
            )
        }

    @Test
    fun retryMineRebasesExistingUuidOnLatestAcceptedMembershipVersion() = runBlocking {
        val session = prepareActiveSession()
        seedNode(
            session,
            remoteNode(NODE_ID, version = 3, membershipVersion = 5, title = "Current"),
        )
        val initialRepository = repository { requestedNodeId ->
            assertEquals(NODE_ID, requestedNodeId)
            error("The immediate retry test does not use this response")
        }
        val intent = initialRepository.replaceNodeCollections(NODE_ID, setOf(COLLECTION_ID))
        val delayedStart = CompletableDeferred<Unit>()
        val delayedResponse = CompletableDeferred<RemoteNodeDetail>()
        val retryRepository = repository { requestedNodeId ->
            assertEquals(NODE_ID, requestedNodeId)
            delayedStart.complete(Unit)
            delayedResponse.await()
        }
        val retry = async { retryRepository.retryMine(NODE_ID) }
        delayedStart.await()

        SyncedNodePublisher(database).publish(
            workspaceId = session.workspaceId,
            node = remoteNode(
                NODE_ID,
                version = 6,
                membershipVersion = 9,
                title = "New accepted state",
            ),
            collectionAuthorityKey = session.collectionAuthorityKey(),
        )
        delayedResponse.complete(
            remoteNode(NODE_ID, version = 4, membershipVersion = 6, title = "Delayed GET"),
        )
        retry.await()

        val retained = requireNotNull(
            database.pandaryDao()
                .getNodeCollectionIntent(
                    session.collectionAuthorityKey(),
                    session.workspaceId,
                    NODE_ID,
                ),
        )
        val outbox = requireNotNull(database.pandaryDao().getOutbox(intent.outboxId))
        val payload = PrinterJson.format.decodeFromString<NodeCollectionsOperationPayload>(
            outbox.payloadJson,
        )
        assertEquals(intent.outboxId, retained.outboxId)
        assertEquals("[\"$COLLECTION_ID\"]", retained.desiredCollectionIdsJson)
        assertEquals(9, retained.expectedMembershipVersion)
        assertEquals(9, payload.expectedMembershipVersion)
        assertEquals(listOf(COLLECTION_ID), payload.collectionIds)
        assertEquals(SyncState.Pending.name, outbox.state)
        val acceptedRow =
            requireNotNull(database.pandaryDao().getSyncedNode(session.workspaceId, NODE_ID))
        assertEquals(6, acceptedRow.version)
        assertEquals(9, acceptedRow.collectionMembershipVersion)
    }

    @Test
    fun useServerDoesNotSupersedeAnIntentReplacedWhileGetWasPending() = runBlocking {
        val session = prepareActiveSession()
        seedNode(
            session,
            remoteNode(NODE_ID, version = 3, membershipVersion = 5, title = "Current"),
        )
        val initialIntentRepository = repository { error("unused") }
        val original = initialIntentRepository.replaceNodeCollections(NODE_ID, setOf(COLLECTION_ID))
        val started = CompletableDeferred<Unit>()
        val response = CompletableDeferred<RemoteNodeDetail>()
        val useServer = repository {
            started.complete(Unit)
            response.await()
        }
        val replacementRepository = repository { error("unused") }
        val pendingUseServer = async { useServer.useServer(NODE_ID) }
        started.await()
        val replacement = replacementRepository.replaceNodeCollections(
            NODE_ID,
            setOf(COLLECTION_ID_2),
        )
        response.complete(remoteNode(NODE_ID, version = 4, membershipVersion = 6, title = "Server"))
        pendingUseServer.await()

        val current = requireNotNull(
            database.pandaryDao()
                .getNodeCollectionIntent(
                    session.collectionAuthorityKey(),
                    session.workspaceId,
                    NODE_ID,
                ),
        )
        assertEquals(original.outboxId, database.pandaryDao().getOutbox(original.outboxId)?.id)
        assertEquals(
            SyncState.Superseded.name,
            database.pandaryDao().getOutbox(original.outboxId)?.state,
        )
        assertEquals(replacement.outboxId, current.outboxId)
        assertEquals("[\"$COLLECTION_ID_2\"]", current.desiredCollectionIdsJson)
        assertEquals(
            SyncState.Pending.name,
            database.pandaryDao().getOutbox(replacement.outboxId)?.state,
        )
    }

    @Test
    fun useServerSupersedesTheOriginalIntentWhenItStillMatches() = runBlocking {
        val session = prepareActiveSession()
        seedNode(
            session,
            remoteNode(NODE_ID, version = 3, membershipVersion = 5, title = "Current"),
        )
        val repository =
            repository { remoteNode(NODE_ID, version = 4, membershipVersion = 6, title = "Server") }
        val original = repository.replaceNodeCollections(NODE_ID, setOf(COLLECTION_ID))

        repository.useServer(NODE_ID)

        assertNull(
            database.pandaryDao()
                .getNodeCollectionIntent(
                    session.collectionAuthorityKey(),
                    session.workspaceId,
                    NODE_ID,
                ),
        )
        assertEquals(
            SyncState.Superseded.name,
            database.pandaryDao().getOutbox(original.outboxId)?.state,
        )
    }

    @Test
    fun useServerWithNoOriginalIntentLeavesIntentCreatedDuringGetPending() = runBlocking {
        val session = prepareActiveSession()
        seedNode(
            session,
            remoteNode(NODE_ID, version = 3, membershipVersion = 5, title = "Current"),
        )
        val started = CompletableDeferred<Unit>()
        val response = CompletableDeferred<RemoteNodeDetail>()
        val useServer = repository {
            started.complete(Unit)
            response.await()
        }
        val addIntent = repository { error("unused") }
        val pendingUseServer = async { useServer.useServer(NODE_ID) }
        started.await()
        val intent = addIntent.replaceNodeCollections(NODE_ID, setOf(COLLECTION_ID))
        response.complete(remoteNode(NODE_ID, version = 4, membershipVersion = 6, title = "Server"))
        pendingUseServer.await()

        val current = requireNotNull(
            database.pandaryDao()
                .getNodeCollectionIntent(
                    session.collectionAuthorityKey(),
                    session.workspaceId,
                    NODE_ID,
                ),
        )
        assertEquals(intent.outboxId, current.outboxId)
        assertEquals(SyncState.Pending.name, current.state)
        assertEquals(
            SyncState.Pending.name,
            database.pandaryDao().getOutbox(intent.outboxId)?.state,
        )
    }

    @Test
    fun rejectedTombstoneHydrationLeavesRetryIntentPending() = runBlocking {
        val session = prepareActiveSession()
        database.pandaryDao().upsertSyncedNode(
            SyncedNodeEntity(
                id = NODE_ID,
                workspaceId = session.workspaceId,
                parentId = null,
                kindKey = "unknown",
                title = null,
                recordState = "deleted",
                version = 3,
                detailJson = "{}",
                deletedAt = 10L,
                tombstoneId = "tombstone-active",
                tombstoneDeletionVersion = 3,
                tombstonePurgeAfter = 20L,
                updatedAt = 10L,
                collectionMembershipVersion = 2,
            ),
        )
        val repository =
            repository {
                remoteNode(NODE_ID, version = 4, membershipVersion = 3, title = "Live GET")
            }
        val intent = repository.replaceNodeCollections(NODE_ID, setOf(COLLECTION_ID))

        val error = runCatching { repository.retryMine(NODE_ID) }.exceptionOrNull()

        assertTrue(error is IllegalArgumentException)
        assertEquals(
            intent,
            database.pandaryDao()
                .getNodeCollectionIntent(
                    session.collectionAuthorityKey(),
                    session.workspaceId,
                    NODE_ID,
                ),
        )
        assertEquals(
            SyncState.Pending.name,
            database.pandaryDao().getOutbox(intent.outboxId)?.state,
        )
        assertEquals(
            "tombstone-active",
            database.pandaryDao()
                .getSyncedNode(session.workspaceId, NODE_ID)?.tombstoneId,
        )
    }

    @Test
    fun persistedGenerationChangeWhileGetIsPendingPreventsRetryPublication() = runBlocking {
        val session = prepareActiveSession()
        seedNode(
            session,
            remoteNode(NODE_ID, version = 3, membershipVersion = 5, title = "Current"),
        )
        val repository = repository { error("unused") }
        val intent = repository.replaceNodeCollections(NODE_ID, setOf(COLLECTION_ID))
        val started = CompletableDeferred<Unit>()
        val response = CompletableDeferred<RemoteNodeDetail>()
        val delayedRepository = repository {
            started.complete(Unit)
            response.await()
        }
        val retry = async { runCatching { delayedRepository.retryMine(NODE_ID) } }
        started.await()
        database.pandaryDao().upsertSetting(SettingEntity(ACTIVE_SESSION_GENERATION, "99"))
        response.complete(
            remoteNode(NODE_ID, version = 8, membershipVersion = 9, title = "Wrong session"),
        )

        assertTrue(retry.await().isFailure)
        assertEquals(
            "Current",
            PrinterJson.format.decodeFromString<RemoteNodeDetail>(
                requireNotNull(
                    database.pandaryDao().getSyncedNode(session.workspaceId, NODE_ID),
                ).detailJson,
            ).provisionalName,
        )
        assertEquals(
            intent.outboxId,
            database.pandaryDao()
                .getNodeCollectionIntent(
                    session.collectionAuthorityKey(),
                    session.workspaceId,
                    NODE_ID,
                )?.outboxId,
        )
        assertEquals(
            SyncState.Pending.name,
            database.pandaryDao().getOutbox(intent.outboxId)?.state,
        )
    }

    @Test
    fun workspaceIdentityChangeWhileGetIsPendingPreventsPublication() = runBlocking {
        val session = prepareActiveSession()
        val started = CompletableDeferred<Unit>()
        val response = CompletableDeferred<RemoteNodeDetail>()
        val repository = repository {
            started.complete(Unit)
            response.await()
        }
        val useServer = async { runCatching { repository.useServer(NODE_ID) } }
        started.await()
        sessionStore.save(session.copy(workspaceId = OTHER_WORKSPACE_ID))
        response.complete(
            remoteNode(NODE_ID, version = 2, membershipVersion = 2, title = "Wrong workspace"),
        )

        assertTrue(useServer.await().isFailure)
        assertNull(database.pandaryDao().getSyncedNode(session.workspaceId, NODE_ID))
        assertNull(database.pandaryDao().getSyncedNode(OTHER_WORKSPACE_ID, NODE_ID))
    }

    @Test
    fun foreignAuthorityChangeWhileGetIsPendingPreventsPublication() = runBlocking {
        val session = prepareActiveSession()
        val started = CompletableDeferred<Unit>()
        val response = CompletableDeferred<RemoteNodeDetail>()
        val repository = repository {
            started.complete(Unit)
            response.await()
        }
        val useServer = async { runCatching { repository.useServer(NODE_ID) } }
        started.await()
        database.pandaryDao().upsertSetting(
            SettingEntity(ACTIVE_AUTHORITY_KEY, "foreign-authority"),
        )
        response.complete(
            remoteNode(NODE_ID, version = 2, membershipVersion = 2, title = "Wrong authority"),
        )

        assertTrue(useServer.await().isFailure)
        assertNull(database.pandaryDao().getSyncedNode(session.workspaceId, NODE_ID))
    }

    @Test
    fun mismatchedNodeIdentityCannotPublishOrClearIntent() = runBlocking {
        val session = prepareActiveSession()
        seedNode(
            session,
            remoteNode(NODE_ID, version = 3, membershipVersion = 5, title = "Current"),
        )
        val repository =
            repository {
                remoteNode(OTHER_NODE_ID, version = 4, membershipVersion = 6, title = "Foreign")
            }
        val intent = repository.replaceNodeCollections(NODE_ID, setOf(COLLECTION_ID))

        val error = runCatching { repository.useServer(NODE_ID) }.exceptionOrNull()

        assertTrue(error is IllegalArgumentException)
        assertEquals(
            "Current",
            PrinterJson.format.decodeFromString<RemoteNodeDetail>(
                requireNotNull(
                    database.pandaryDao().getSyncedNode(session.workspaceId, NODE_ID),
                ).detailJson,
            ).provisionalName,
        )
        assertEquals(
            intent.outboxId,
            database.pandaryDao()
                .getNodeCollectionIntent(
                    session.collectionAuthorityKey(),
                    session.workspaceId,
                    NODE_ID,
                )?.outboxId,
        )
    }

    @Test
    fun collectionListCannotPublishAfterPersistedSessionGenerationChanges() = runBlocking {
        val session = prepareActiveSession()
        val started = CompletableDeferred<Unit>()
        val response =
            CompletableDeferred<List<io.github.lukaszliniewicz.pandary.sync.RemoteCollection>>()
        val api = object : CatalogueSyncApi by unusedCatalogueApi() {
            override suspend fun collections(
                includeArchived: Boolean,
            ): List<io.github.lukaszliniewicz.pandary.sync.RemoteCollection> {
                started.complete(Unit)
                return response.await()
            }
        }
        val repository = CollectionRepository(
            database,
            MobileSessionManager(sessionStore, scope) { error("No authentication refresh") },
            apiFactory = { api },
        )
        val pending = async { runCatching { repository.refreshCollections() } }
        started.await()
        database.pandaryDao().upsertSetting(SettingEntity(ACTIVE_SESSION_GENERATION, "8"))
        response.complete(emptyList())
        assertTrue(pending.await().isFailure)
        assertEquals("8", database.pandaryDao().getSetting(ACTIVE_SESSION_GENERATION)?.value)
        assertEquals(
            session.collectionAuthorityKey(),
            database.pandaryDao().getSetting(ACTIVE_AUTHORITY_KEY)?.value,
        )
    }

    private suspend fun prepareActiveSession(): StoredServerSession {
        val session = activeSession()
        sessionStore.save(session)
        val dao = database.pandaryDao()
        dao.upsertSetting(SettingEntity(ACTIVE_AUTHORITY_KEY, session.collectionAuthorityKey()))
        dao.upsertSetting(SettingEntity(ACTIVE_SESSION_GENERATION, "7"))
        return session
    }

    private suspend fun seedNode(session: StoredServerSession, node: RemoteNodeDetail) {
        SyncedNodePublisher(database).publish(
            workspaceId = session.workspaceId,
            node = node,
            collectionAuthorityKey = session.collectionAuthorityKey(),
        )
    }

    private fun repository(nodeHandler: suspend (String) -> RemoteNodeDetail) =
        CollectionRepository(
            database = database,
            sessionManager = MobileSessionManager(
                store = sessionStore,
                applicationScope = scope,
                apiFactory = { error("This test must not refresh authentication") },
            ),
            apiFactory = { NodeOnlyCatalogueApi(nodeHandler) },
            now = { 1234L },
        )

    private fun remoteNode(id: String, version: Int, membershipVersion: Int, title: String) =
        RemoteNodeDetail(
            id = id,
            parentId = null,
            kind = RemoteNodeKind("item", "Item"),
            provisionalName = title,
            description = null,
            recordState = "ready",
            version = version,
            collectionMembershipVersion = membershipVersion,
            collections = emptyList(),
            properties = kotlinx.serialization.json.buildJsonObject {},
            createdAt = "2026-10-07T10:00:00Z",
            updatedAt = "2026-10-07T10:00:00Z",
            archivedAt = null,
        )

    private fun collection(id: String, name: String) = RemoteNodeCollection(
        id = id,
        displayName = name,
        revision = 1,
    )

    private inner class NodeOnlyCatalogueApi(
        private val nodeHandler: suspend (String) -> RemoteNodeDetail,
    ) : CatalogueSyncApi by unusedCatalogueApi() {
        override suspend fun node(nodeId: String): RemoteNodeDetail = nodeHandler(nodeId)
    }

    private fun unusedCatalogueApi(): CatalogueSyncApi = Proxy.newProxyInstance(
        CatalogueSyncApi::class.java.classLoader,
        arrayOf(CatalogueSyncApi::class.java),
    ) { _, method, _ ->
        throw UnsupportedOperationException("Unused catalogue method ${method.name}")
    } as CatalogueSyncApi

    private class TestSessionStore(initial: StoredServerSession?) : MobileSessionStore {
        private var value = initial

        override fun load(): StoredServerSession? = value

        override fun save(value: StoredServerSession) {
            this.value = value
        }

        override fun clear() {
            value = null
        }
    }

    private companion object {
        const val NODE_ID = "node-offline-collection"
        const val COLLECTION_ID = "0198d903-704d-7a00-a062-41df48cc9503"
        const val COLLECTION_ID_2 = "0198d903-704d-7a00-a062-41df48cc9505"
        const val OTHER_NODE_ID = "node-foreign-collection"
        const val OTHER_WORKSPACE_ID = "workspace-foreign-collection"

        fun expiredSession() = StoredServerSession(
            serverUrl = "https://pandary.example.test",
            accessToken = "expired-access",
            expiresAt = 0L,
            accountEmail = "field@example.test",
            workspaceName = "Home",
            accountId = "0198d903-704d-7a00-a062-41df48cc9501",
            workspaceId = "0198d903-704d-7a00-a062-41df48cc9502",
            deviceId = "0198d903-704d-7a00-a062-41df48cc9504",
            refreshToken = "refresh-for-offline-regression",
            refreshExpiresAt = System.currentTimeMillis() + 60_000L,
        )

        fun activeSession() = expiredSession().copy(
            accessToken = "active-access",
            expiresAt = System.currentTimeMillis() + 300_000L,
            refreshToken = null,
            refreshExpiresAt = null,
        )
    }
}

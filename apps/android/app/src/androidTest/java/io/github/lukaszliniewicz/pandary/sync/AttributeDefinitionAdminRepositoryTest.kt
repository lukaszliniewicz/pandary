package io.github.lukaszliniewicz.pandary.sync

import android.content.Context
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import io.github.lukaszliniewicz.pandary.data.PandaryRepository
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import java.io.IOException
import java.time.Instant
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class AttributeDefinitionAdminRepositoryTest {
    private lateinit var database: PandaryDatabase
    private lateinit var api: FakeAdminApi
    private lateinit var sessions: MemorySessionStore
    private lateinit var repository: AttributeDefinitionAdminRepository

    @Before
    fun setUp() {
        val context = ApplicationProvider.getApplicationContext<Context>()
        database = Room.inMemoryDatabaseBuilder(context, PandaryDatabase::class.java)
            .allowMainThreadQueries()
            .build()
        api = FakeAdminApi()
        sessions = MemorySessionStore(ownerSession())
        repository = AttributeDefinitionAdminRepository(
            database = database,
            repository = PandaryRepository(database),
            sessionManager = MobileSessionManager(
                store = sessions,
                applicationScope = CoroutineScope(SupervisorJob() + Dispatchers.Unconfined),
                apiFactory = { error("The unexpired session must not refresh in this test") },
            ),
            apiFactory = { api },
        )
    }

    @After
    fun tearDown() = database.close()

    @Test
    fun memberFailsClosedBeforeAnyManagementCall() = runBlocking {
        sessions.value = ownerSession(role = "member")

        repository.refresh()

        assertEquals(
            AttributeDefinitionAdminAccess.AdministratorRequired,
            repository.state.value.access,
        )
        assertEquals(0, api.calls)
    }

    @Test
    fun successfulLifecycleMutationsRefreshManagedAndActiveRoomDefinitions() = runBlocking {
        repository.refresh()
        assertEquals(listOf("finish"), activeKeys())

        repository.create(
            AttributeDefinitionCreateRequest(
                stableKey = "material",
                displayName = "Material",
                valueType = "text",
                valueSchema = JsonObject(emptyMap()),
                applicableKindKeys = listOf("item"),
            ),
        )
        val material = repository.state.value.definitions.single { it.key == "material" }
        assertTrue(activeKeys().contains("material"))

        repository.revise(
            material.id,
            AttributeDefinitionRevisionRequest(
                expectedRevision = material.revision,
                displayName = "Material finish",
            ),
        )
        val activeMaterial = repository.state.value.definitions.single {
            it.key == "material" && it.retiredAt == null
        }
        assertEquals(2, activeMaterial.revision)

        repository.retire(activeMaterial.id, activeMaterial.revision)
        assertTrue(activeKeys().none { it == "material" })

        val oldMaterial = repository.state.value.definitions.single {
            it.key == "material" && it.revision == 1
        }
        repository.restore(oldMaterial.id, oldMaterial.revision)
        assertTrue(activeKeys().contains("material"))
        assertEquals(
            1,
            repository.state.value.definitions.single {
                it.key == "material" && it.retiredAt == null
            }.revision,
        )
    }

    @Test
    fun conflictReloadsAuthoritativeDefinitionsWithoutDiscardingPublishedState() = runBlocking {
        repository.refresh()
        api.managed = listOf(api.definition(key = "colour", revision = 2))
        api.active = api.managed
        api.conflictOnCreate = true

        assertFailsSuspend<AttributeDefinitionConflictException> {
            repository.create(
                AttributeDefinitionCreateRequest(
                    stableKey = "material",
                    displayName = "Material",
                    valueType = "text",
                    valueSchema = JsonObject(emptyMap()),
                    applicableKindKeys = listOf("item"),
                ),
            )
        }

        assertEquals(listOf("colour"), repository.state.value.definitions.map { it.key })
        assertEquals(listOf("colour"), activeKeys())
        assertTrue(repository.state.value.error.orEmpty().contains("Review the current revision"))
    }

    @Test
    fun malformedManagedResponseDoesNotReplaceLastKnownActiveRoomGeneration() = runBlocking {
        repository.refresh()
        api.managed = listOf(api.definition(), api.definition())

        assertFailsSuspend<IllegalArgumentException> { repository.refresh() }

        assertEquals(listOf("finish"), activeKeys())
    }

    @Test
    fun missingPinnedMutationCapabilityFailsClosedWithoutReplacingRoomCache() = runBlocking {
        repository.refresh()
        api.managed = listOf(api.definition().copy(mutationPinSupported = false))

        assertFailsSuspend<IllegalArgumentException> { repository.refresh() }

        assertEquals(listOf("finish"), activeKeys())
    }

    @Test
    fun archivedArchetypeHistoryDoesNotBreakActiveAdministrationChoices() = runBlocking {
        api.managedKinds = api.activeKinds + RemoteManagedNodeKind(
            id = "019ff900-0000-7000-8000-000000000004",
            key = "legacy_box",
            displayName = "Legacy box",
            version = 2,
            archivedAt = "2026-08-13T00:00:00Z",
        )
        api.managed = listOf(api.definition().copy(applicableKindKeys = listOf("legacy_box")))
        api.active = api.managed

        repository.refresh()

        assertEquals(listOf("item"), repository.state.value.nodeKinds.map { it.key })
        assertEquals(listOf("finish"), activeKeys())
    }

    @Test
    fun restoringHistoricalDefinitionWithArchivedArchetypeRefreshesAuthoritatively() = runBlocking {
        val archivedKind = RemoteManagedNodeKind(
            id = "019ff900-0000-7000-8000-000000000004",
            key = "legacy_box",
            displayName = "Legacy box",
            version = 2,
            archivedAt = "2026-08-13T00:00:00Z",
        )
        val historical = api.definition(retiredAt = "2026-08-13T00:00:00Z")
            .copy(applicableKindKeys = listOf(archivedKind.key))
        api.managedKinds = api.activeKinds + archivedKind
        api.managed = listOf(historical)
        api.active = emptyList()
        repository.refresh()

        repository.restore(historical.id, historical.revision)

        assertEquals(AttributeDefinitionAdminAccess.Allowed, repository.state.value.access)
        assertEquals(listOf("finish"), activeKeys())
        assertEquals(
            listOf("legacy_box"),
            repository.state.value.definitions.single { it.retiredAt == null }.applicableKindKeys,
        )
    }

    @Test
    fun mutationAuthorizationFailureRemovesManagementControlsFromPublishedState() = runBlocking {
        repository.refresh()
        api.forbidOnCreate = true

        assertFailsSuspend<PandaryApiException> {
            repository.create(
                AttributeDefinitionCreateRequest(
                    stableKey = "material",
                    displayName = "Material",
                    valueType = "text",
                    valueSchema = JsonObject(emptyMap()),
                    applicableKindKeys = listOf("item"),
                ),
            )
        }

        assertEquals(
            AttributeDefinitionAdminAccess.AdministratorRequired,
            repository.state.value.access,
        )
    }

    @Test
    fun successfulMutationIsNotReplayedWhenItsAuthoritativeRefreshNeedsNewCredentials() =
        runBlocking {
            val current = ownerSession().copy(
                accessToken = "old-access",
                refreshToken = "refresh-token",
                refreshExpiresAt = Long.MAX_VALUE,
            )
            sessions.value = current
            val manager = MobileSessionManager(
                store = sessions,
                applicationScope = CoroutineScope(SupervisorJob() + Dispatchers.Unconfined),
                apiFactory = {
                    object : MobileAuthenticationApi {
                        override suspend fun refresh(request: MobileRefreshRequest) =
                            refreshedAuth()
                    }
                },
            )
            repository = AttributeDefinitionAdminRepository(
                database = database,
                repository = PandaryRepository(database),
                sessionManager = manager,
                apiFactory = { api },
            )
            repository.refresh()
            api.unauthorizedOnNextManagedKinds = true

            repository.create(
                AttributeDefinitionCreateRequest(
                    stableKey = "material",
                    displayName = "Material",
                    valueType = "text",
                    valueSchema = JsonObject(emptyMap()),
                    applicableKindKeys = listOf("item"),
                ),
            )

            assertEquals(1, api.createCalls)
            assertEquals(AttributeDefinitionAdminAccess.Allowed, repository.state.value.access)
            assertEquals("rotated-access", sessions.value?.accessToken)
            assertTrue(activeKeys().contains("material"))
        }

    @Test
    fun rejectedSessionRefreshPublishesSignInRequiredInsteadOfOffline() = runBlocking {
        sessions.value = ownerSession().copy(
            expiresAt = 0,
            refreshToken = "rejected-refresh",
            refreshExpiresAt = Long.MAX_VALUE,
        )
        repository = AttributeDefinitionAdminRepository(
            database = database,
            repository = PandaryRepository(database),
            sessionManager = MobileSessionManager(
                store = sessions,
                applicationScope = CoroutineScope(SupervisorJob() + Dispatchers.Unconfined),
                apiFactory = {
                    object : MobileAuthenticationApi {
                        override suspend fun refresh(
                            request: MobileRefreshRequest,
                        ): MobileAuthResponse = throw PandaryApiException(401, "Refresh rejected")
                    }
                },
            ),
            apiFactory = { api },
        )

        repository.refresh()

        assertEquals(AttributeDefinitionAdminAccess.SignInRequired, repository.state.value.access)
        assertEquals(0, api.calls)
    }

    @Test
    fun cancellationDuringAdminGetPropagatesWithoutPublishingAnError() = runBlocking {
        val cancellation = CancellationException("cancel admin definitions GET")
        api.failureOnNextManagedKinds = cancellation

        val failure = runCatching { repository.refresh() }.exceptionOrNull()

        assertSame(cancellation, failure)
        assertNull(repository.state.value.error)
        assertTrue(repository.state.value.access != AttributeDefinitionAdminAccess.SignInRequired)
    }

    @Test
    fun cancellationWhileObtainingSessionDoesNotBecomeSignInRequired() = runBlocking {
        val cancellation = CancellationException("cancel active session refresh")
        sessions.value = ownerSession().copy(
            expiresAt = 0,
            refreshToken = "refresh-token",
            refreshExpiresAt = Long.MAX_VALUE,
        )
        val manager = MobileSessionManager(
            store = sessions,
            applicationScope = CoroutineScope(SupervisorJob() + Dispatchers.Unconfined),
            apiFactory = {
                object : MobileAuthenticationApi {
                    override suspend fun refresh(
                        request: MobileRefreshRequest,
                    ): MobileAuthResponse = throw cancellation
                }
            },
        )
        repository = AttributeDefinitionAdminRepository(
            database = database,
            repository = PandaryRepository(database),
            sessionManager = manager,
            apiFactory = { api },
        )

        val failure = runCatching { repository.refresh() }.exceptionOrNull()

        assertSame(cancellation, failure)
        assertTrue(repository.state.value.access != AttributeDefinitionAdminAccess.SignInRequired)
        assertNull(repository.state.value.error)
        assertEquals(0, api.calls)
    }

    @Test
    fun acknowledgedMutationReturnsSuccessWhenOnlyItsCacheRefreshIsOffline() = runBlocking {
        repository.refresh()
        api.failureOnNextManagedKinds = IOException("Network unavailable")

        val result = repository.create(
            AttributeDefinitionCreateRequest(
                stableKey = "material",
                displayName = "Material",
                valueType = "text",
                valueSchema = JsonObject(emptyMap()),
                applicableKindKeys = listOf("item"),
            ),
        )

        assertEquals("material", result.key)
        assertEquals(1, api.createCalls)
        // The editor stays open so the "accepted" message is actually shown.
        assertEquals(AttributeDefinitionAdminAccess.Allowed, repository.state.value.access)
        assertTrue(repository.state.value.error.orEmpty().contains("change was accepted"))
        assertEquals(listOf("finish"), activeKeys())
    }

    @Test
    fun aRejectedChangeKeepsTheEditorOpenWithTheRealMessage() = runBlocking {
        repository.refresh()

        val failure = runCatching {
            repository.create(
                AttributeDefinitionCreateRequest(
                    stableKey = "Not A Key",
                    displayName = "Material",
                    valueType = "text",
                    valueSchema = JsonObject(emptyMap()),
                    applicableKindKeys = listOf("item"),
                ),
            )
        }.exceptionOrNull()

        assertTrue(failure != null)
        assertEquals(0, api.createCalls)
        assertEquals(AttributeDefinitionAdminAccess.Allowed, repository.state.value.access)
        assertTrue(repository.state.value.error.orEmpty().contains("lowercase letters"))
    }

    @Test
    fun sharedCacheCoordinatorCannotPublishAnOlderFetchAfterANewerRefresh() = runBlocking {
        val coordinator = AttributeDefinitionCacheCoordinator(database)
        val olderFetchStarted = CompletableDeferred<Unit>()
        val releaseOlderFetch = CompletableDeferred<Unit>()
        val older = api.definition(revision = 1)
        val newer = api.definition(
            id = "019ff900-0000-7000-8000-000000000014",
            revision = 2,
        )

        val first = async {
            coordinator.refresh(WORKSPACE_ID) {
                olderFetchStarted.complete(Unit)
                releaseOlderFetch.await()
                listOf(older)
            }
        }
        olderFetchStarted.await()
        val second = async { coordinator.refresh(WORKSPACE_ID) { listOf(newer) } }
        releaseOlderFetch.complete(Unit)
        first.await()
        second.await()

        val cached = database.pandaryDao().observeAttributeDefinitions(WORKSPACE_ID).first()
        assertEquals(listOf(2), cached.map { it.revision })
    }

    private suspend fun activeKeys(): List<String> = database.pandaryDao()
        .observeAttributeDefinitions(WORKSPACE_ID)
        .first()
        .map { it.stableKey }

    private fun ownerSession(role: String = "owner") = StoredServerSession(
        serverUrl = "https://pandary.example",
        accessToken = "access-token",
        expiresAt = Long.MAX_VALUE,
        accountEmail = "owner@example.test",
        workspaceName = "Home",
        accountId = "019ff900-0000-7000-8000-000000000001",
        workspaceId = WORKSPACE_ID,
        deviceId = "019ff900-0000-7000-8000-0000000000d1",
        role = role,
    )

    private fun refreshedAuth() = MobileAuthResponse(
        account = RemoteAccount(
            id = "019ff900-0000-7000-8000-000000000001",
            email = "owner@example.test",
        ),
        workspace = RemoteWorkspace(
            id = WORKSPACE_ID,
            name = "Home",
            slug = "home",
        ),
        expiresAt = Instant.now().plusSeconds(600).toString(),
        refreshExpiresAt = Instant.now().plusSeconds(3_600).toString(),
        role = "owner",
        accessToken = "rotated-access",
        refreshToken = "rotated-refresh",
        tokenType = "bearer",
    )

    private suspend inline fun <reified T : Throwable> assertFailsSuspend(
        block: suspend () -> Unit,
    ) {
        try {
            block()
            throw AssertionError("Expected ${T::class.simpleName}")
        } catch (error: Throwable) {
            assertTrue(
                "Expected ${T::class.simpleName}, received ${error::class.simpleName}",
                error is T,
            )
        }
    }

    private class MemorySessionStore(var value: StoredServerSession?) : MobileSessionStore {
        override fun load(): StoredServerSession? = value
        override fun save(value: StoredServerSession) {
            this.value = value
        }
        override fun clear() {
            value = null
        }
    }

    private class FakeAdminApi : AttributeDefinitionAdminApi {
        private var next = 11
        var calls = 0
        var conflictOnCreate = false
        var forbidOnCreate = false
        var unauthorizedOnNextManagedKinds = false
        var failureOnNextManagedKinds: Throwable? = null
        var createCalls = 0
        var managed = listOf(definition())
        var active = managed
        val activeKinds = listOf(
            RemoteManagedNodeKind(
                id = "019ff900-0000-7000-8000-000000000002",
                key = "item",
                displayName = "Item",
                version = 1,
            ),
        )
        var managedKinds = activeKinds

        fun definition(
            id: String = "019ff900-0000-7000-8000-000000000010",
            key: String = "finish",
            revision: Int = 1,
            retiredAt: String? = null,
        ) = RemoteAttributeDefinition(
            id = id,
            key = key,
            revision = revision,
            displayName = key.replaceFirstChar(Char::titlecase),
            valueType = "text",
            valueSchema = JsonObject(emptyMap()),
            facetable = false,
            searchable = true,
            displayPriority = 0,
            searchWeight = 1.0,
            applicableKindKeys = listOf("item"),
            isSystem = false,
            retiredAt = retiredAt,
            mutationPinSupported = true,
        )

        override suspend fun managedAttributeDefinitions(): List<RemoteAttributeDefinition> {
            calls += 1
            return managed
        }

        override suspend fun nodeKinds(): List<RemoteManagedNodeKind> {
            calls += 1
            return activeKinds
        }

        override suspend fun managedNodeKinds(): List<RemoteManagedNodeKind> {
            calls += 1
            failureOnNextManagedKinds?.let { error ->
                failureOnNextManagedKinds = null
                throw error
            }
            if (unauthorizedOnNextManagedKinds) {
                unauthorizedOnNextManagedKinds = false
                throw PandaryApiException(401, "Access token expired")
            }
            return managedKinds
        }

        override suspend fun attributeDefinitions(): List<RemoteAttributeDefinition> {
            calls += 1
            return active
        }

        override suspend fun createAttributeDefinition(
            request: AttributeDefinitionCreateRequest,
        ): RemoteAttributeDefinition {
            calls += 1
            createCalls += 1
            if (conflictOnCreate) throw PandaryApiException(409, "Property revision changed")
            if (forbidOnCreate) throw PandaryApiException(403, "Administrator required")
            val created = definition(
                id = nextId(),
                key = request.stableKey,
                revision = 1,
            ).copy(
                displayName = request.displayName,
                valueType = request.valueType,
                valueSchema = request.valueSchema,
                facetable = request.facetable,
                searchable = request.searchable,
                displayPriority = request.displayPriority,
                searchWeight = request.searchWeight,
                applicableKindKeys = request.applicableKindKeys,
            )
            managed = managed + created
            active = active + created
            return created
        }

        override suspend fun createAttributeDefinitionRevision(
            definitionId: String,
            request: AttributeDefinitionRevisionRequest,
        ): RemoteAttributeDefinition {
            calls += 1
            val current = requireNotNull(managed.firstOrNull { it.id == definitionId })
            if (current.revision !=
                request.expectedRevision
            ) {
                throw PandaryApiException(409, "Property revision changed")
            }
            val retired = current.copy(retiredAt = "2026-08-13T00:00:00Z")
            val successor = current.copy(
                id = nextId(),
                revision =
                    managed.filter {
                        it.key == current.key
                    }.maxOf(RemoteAttributeDefinition::revision) +
                        1,
                displayName = request.displayName ?: current.displayName,
                valueSchema = request.valueSchema ?: current.valueSchema,
                facetable = request.facetable ?: current.facetable,
                searchable = request.searchable ?: current.searchable,
                displayPriority = request.displayPriority ?: current.displayPriority,
                searchWeight = request.searchWeight ?: current.searchWeight,
                applicableKindKeys = request.applicableKindKeys ?: current.applicableKindKeys,
                retiredAt = null,
            )
            managed = managed.map { if (it.id == current.id) retired else it } + successor
            active = active.filterNot { it.id == current.id } + successor
            return successor
        }

        override suspend fun retireAttributeDefinition(
            definitionId: String,
            request: AttributeDefinitionLifecycleRequest,
        ): RemoteAttributeDefinition {
            calls += 1
            val current = requireNotNull(managed.firstOrNull { it.id == definitionId })
            if (current.revision !=
                request.expectedRevision
            ) {
                throw PandaryApiException(409, "Property revision changed")
            }
            val retired = current.copy(retiredAt = "2026-08-13T00:00:00Z")
            managed = managed.map { if (it.id == current.id) retired else it }
            active = active.filterNot { it.id == current.id }
            return retired
        }

        override suspend fun restoreAttributeDefinition(
            definitionId: String,
            request: AttributeDefinitionLifecycleRequest,
        ): RemoteAttributeDefinition {
            calls += 1
            val target = requireNotNull(managed.firstOrNull { it.id == definitionId })
            if (target.revision !=
                request.expectedRevision
            ) {
                throw PandaryApiException(409, "Property revision changed")
            }
            val retiredOthers = managed.map { current ->
                if (current.key == target.key && current.id != target.id &&
                    current.retiredAt == null
                ) {
                    current.copy(retiredAt = "2026-08-13T00:00:00Z")
                } else {
                    current
                }
            }
            val restored = target.copy(retiredAt = null)
            managed = retiredOthers.map { if (it.id == target.id) restored else it }
            active = managed.filter { it.retiredAt == null }
            return restored
        }

        private fun nextId(): String =
            "019ff900-0000-7000-8000-${next++.toString().padStart(12, '0')}"
    }

    private companion object {
        const val WORKSPACE_ID = "019ff900-0000-7000-8000-000000000003"
    }
}

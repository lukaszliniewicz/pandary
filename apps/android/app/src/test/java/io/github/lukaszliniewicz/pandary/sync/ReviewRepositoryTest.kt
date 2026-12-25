package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.domain.ReviewDecompositionProposal
import java.time.Instant
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class ReviewRepositoryTest {
    private lateinit var store: TestStore
    private lateinit var scope: CoroutineScope

    @Before
    fun setUp() {
        store = TestStore(session("old-access", "old-refresh"))
        scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    }

    @After
    fun tearDown() {
        scope.cancel()
    }

    @Test
    fun refreshRetriesOneUnauthorizedRequestAndClearsAcrossWorkspace() = runBlocking {
        val manager = MobileSessionManager(
            store = store,
            applicationScope = scope,
            apiFactory = { FakeAuthApi },
        )
        var oldCalls = 0
        var refreshedCalls = 0
        val repository = ReviewRepository(manager) { active ->
            object : ReviewApi {
                override suspend fun reviewInbox(limit: Int): List<ReviewDecompositionProposal> {
                    if (active.accessToken == "old-access") {
                        oldCalls += 1
                        throw PandaryApiException(401, "expired")
                    }
                    refreshedCalls += 1
                    return emptyList()
                }

                override suspend fun nodeKinds(): List<RemoteManagedNodeKind> = listOf(kind())
            }
        }

        repository.refresh()

        assertTrue(repository.state.value.loaded)
        assertEquals("rotated-access", store.load()?.accessToken)
        assertEquals(1, oldCalls)
        assertEquals(1, refreshedCalls)
        repository.clearForWorkspace("other-workspace")
        assertFalse(repository.state.value.loaded)
        assertTrue(repository.state.value.proposals.isEmpty())
    }

    @Test
    fun synchronousClearPreventsAnInFlightOldWorkspaceResponseFromRepublishing() = runBlocking {
        val manager =
            MobileSessionManager(store = store, applicationScope = scope, apiFactory = {
                FakeAuthApi
            })
        val requestStarted = CompletableDeferred<Unit>()
        val release = CompletableDeferred<Unit>()
        val repository = ReviewRepository(manager) {
            object : ReviewApi {
                override suspend fun reviewInbox(limit: Int): List<ReviewDecompositionProposal> {
                    requestStarted.complete(Unit)
                    release.await()
                    return emptyList()
                }

                override suspend fun nodeKinds(): List<RemoteManagedNodeKind> = listOf(kind())
            }
        }

        val refresh = async { repository.refresh() }
        requestStarted.await()
        repository.clearForWorkspace(null)
        release.complete(Unit)
        refresh.await()

        assertFalse(repository.state.value.loaded)
        assertNull(repository.state.value.workspaceId)
    }

    @Test
    fun revokedRefreshClearsPreviouslyLoadedReviewProjection() = runBlocking {
        val manager = MobileSessionManager(
            store = store,
            applicationScope = scope,
            apiFactory = { RevokedAuthApi },
        )
        var rejectReview = false
        val repository = ReviewRepository(manager) {
            object : ReviewApi {
                override suspend fun reviewInbox(limit: Int): List<ReviewDecompositionProposal> {
                    if (rejectReview) throw PandaryApiException(401, "expired")
                    return listOf(proposal())
                }

                override suspend fun nodeKinds(): List<RemoteManagedNodeKind> = listOf(kind())
            }
        }

        repository.refresh()
        assertTrue(repository.state.value.loaded)
        assertEquals(1, repository.state.value.affectedRecordCount)

        rejectReview = true
        runCatching { repository.refresh() }

        assertNull(store.load())
        assertFalse(repository.state.value.loaded)
        assertNull(repository.state.value.workspaceId)
        assertTrue(repository.state.value.proposals.isEmpty())
        assertEquals("Sign in again to check Review.", repository.state.value.error)
    }

    @Test
    fun cancelledReviewGetPropagatesWithoutPublishingAFailureSnapshot() = runBlocking {
        val manager = MobileSessionManager(
            store = store,
            applicationScope = scope,
            apiFactory = { FakeAuthApi },
        )
        val cancellation = CancellationException("cancel Review GET")
        val repository = ReviewRepository(manager) {
            object : ReviewApi {
                override suspend fun reviewInbox(limit: Int): List<ReviewDecompositionProposal> =
                    throw cancellation

                override suspend fun nodeKinds(): List<RemoteManagedNodeKind> = listOf(kind())
            }
        }

        val failure = runCatching { repository.refresh() }.exceptionOrNull()

        assertTrue(failure is CancellationException)
        assertSame(
            cancellation,
            generateSequence(failure) { it.cause }.take(16).firstOrNull { it === cancellation },
        )
        assertFalse(repository.state.value.loaded)
        assertTrue(repository.state.value.proposals.isEmpty())
        assertNull(repository.state.value.error)
    }

    @Test
    fun aPartialInboxReadIsMarkedIncomplete() = runBlocking {
        val manager =
            MobileSessionManager(store = store, applicationScope = scope, apiFactory = {
                FakeAuthApi
            })
        val repository = ReviewRepository(manager) {
            object : ReviewApi {
                override suspend fun reviewInbox(limit: Int): List<ReviewDecompositionProposal> =
                    error("Review reads splits with their completeness")

                override suspend fun reviewSplits(limit: Int): ReviewSplitInbox =
                    ReviewSplitInbox(listOf(proposal()), complete = false)

                override suspend fun nodeKinds(): List<RemoteManagedNodeKind> = listOf(kind())
            }
        }

        repository.refresh()

        assertTrue(repository.state.value.loaded)
        assertEquals(1, repository.state.value.affectedRecordCount)
        assertFalse(repository.state.value.complete)
    }

    @Test
    fun accountSessionResetClearsReviewEvenInsideTheSameWorkspace() = runBlocking {
        val manager =
            MobileSessionManager(store = store, applicationScope = scope, apiFactory = {
                FakeAuthApi
            })
        val repository = ReviewRepository(manager) {
            object : ReviewApi {
                override suspend fun reviewInbox(limit: Int): List<ReviewDecompositionProposal> =
                    listOf(proposal())

                override suspend fun nodeKinds(): List<RemoteManagedNodeKind> = listOf(kind())
            }
        }

        repository.refresh()
        val workspaceId = requireNotNull(repository.state.value.workspaceId)
        repository.resetForSession(workspaceId)

        assertEquals(workspaceId, repository.state.value.workspaceId)
        assertFalse(repository.state.value.loaded)
        assertTrue(repository.state.value.proposals.isEmpty())
    }

    private object FakeAuthApi : MobileAuthenticationApi {
        override suspend fun refresh(request: MobileRefreshRequest): MobileAuthResponse =
            MobileAuthResponse(
                account = RemoteAccount(
                    id(1),
                    "owner@example.test",
                    "Owner",
                    mustChangePassword = false,
                ),
                workspace = RemoteWorkspace(id(2), "Home", "home"),
                expiresAt = Instant.now().plusSeconds(300).toString(),
                refreshExpiresAt = Instant.now().plusSeconds(3_600).toString(),
                role = "owner",
                accessToken = "rotated-access",
                refreshToken = "rotated-refresh",
                tokenType = "bearer",
            )
    }

    private object RevokedAuthApi : MobileAuthenticationApi {
        override suspend fun refresh(request: MobileRefreshRequest): MobileAuthResponse =
            throw PandaryApiException(401, "refresh revoked")
    }

    private fun proposal() = ReviewDecompositionProposal(
        id = id(4),
        nodeId = id(5),
        nodeTitle = "Mixed drawer",
        nodeKindKey = "item",
        representativeMediaId = null,
        sourceKind = "decomposition",
        confidence = null,
        evidenceNote = null,
        evidenceMediaIds = emptyList(),
        createdAt = "2026-08-14T00:00:00Z",
        items = listOf(
            io.github.lukaszliniewicz.pandary.domain.ReviewDecompositionItem(
                proposalPosition = 0,
                name = "First object",
                description = "",
                quantity = null,
                kindKey = null,
                mediaAssetIds = emptyList(),
                containsCrop = false,
            ),
            io.github.lukaszliniewicz.pandary.domain.ReviewDecompositionItem(
                proposalPosition = 1,
                name = "Second object",
                description = "",
                quantity = null,
                kindKey = null,
                mediaAssetIds = emptyList(),
                containsCrop = false,
            ),
        ),
    )

    private fun kind() = RemoteManagedNodeKind(
        id = id(3),
        key = "item",
        displayName = "Item",
        version = 1,
    )

    private fun session(access: String, refresh: String) = StoredServerSession(
        serverUrl = "https://pandary.invalid",
        accessToken = access,
        expiresAt = System.currentTimeMillis() + 60_000,
        accountEmail = "owner@example.test",
        workspaceName = "Home",
        accountId = id(1),
        workspaceId = id(2),
        refreshToken = refresh,
        refreshExpiresAt = System.currentTimeMillis() + 60_000,
        role = "owner",
    )

    private class TestStore(initial: StoredServerSession) : MobileSessionStore {
        private var value: StoredServerSession? = initial
        override fun load(): StoredServerSession? = value
        override fun save(value: StoredServerSession) {
            this.value = value
        }
        override fun clear() {
            value = null
        }
    }

    private companion object {
        fun id(value: Int): String = "00000000-0000-0000-0000-${value.toString().padStart(12, '0')}"
    }
}

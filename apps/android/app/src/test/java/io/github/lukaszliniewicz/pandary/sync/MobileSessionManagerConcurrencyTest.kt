package io.github.lukaszliniewicz.pandary.sync

import java.io.IOException
import java.time.Instant
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicReference
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.cancel
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeout
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class MobileSessionManagerConcurrencyTest {
    private lateinit var store: InMemoryMobileSessionStore
    private lateinit var applicationScope: CoroutineScope

    @Before
    fun setUp() {
        store = InMemoryMobileSessionStore(expiredSession())
        applicationScope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    }

    @After
    fun tearDown() {
        applicationScope.cancel()
    }

    @Test
    fun successfulRefreshPersistsRotatedSession() = runBlocking {
        val api = FakeAuthenticationApi(response = successfulRefresh())
        val manager = manager(api)

        val active = requireNotNull(manager.activeSession())

        assertEquals("rotated-access", active.accessToken)
        assertEquals("rotated-refresh", active.refreshToken)
        assertEquals("0198d903-704d-7a00-a062-41df48cc9502", active.workspaceId)
        assertEquals(active, store.load())
        assertEquals(1, api.calls)
    }

    @Test
    fun storedSessionSnapshotDoesNotRefreshExpiredAccessToken() {
        val api = FakeAuthenticationApi(error = AssertionError("offline snapshot must not refresh"))
        val manager = manager(api)

        assertEquals(store.load(), manager.storedSessionSnapshot())
        assertEquals(0, api.calls)
    }

    @Test
    fun storedSessionSnapshotReturnsNullAfterStoreClear() {
        val manager = manager(FakeAuthenticationApi())

        store.clear()

        assertNull(manager.storedSessionSnapshot())
    }

    @Test
    fun successfulRefreshPersistsServerAssignedDeviceIdentity() = runBlocking {
        val submittedDeviceId = "0198d903-704d-7a00-a062-41df48cc9510"
        val authoritativeDeviceId = "0198d903-704d-7a00-a062-41df48cc9511"
        store.save(expiredSession().copy(deviceId = submittedDeviceId))
        val api = FakeAuthenticationApi(
            response = successfulRefresh().copy(deviceId = authoritativeDeviceId),
        )

        val active = requireNotNull(manager(api).activeSession())

        assertEquals(authoritativeDeviceId, active.deviceId)
        assertEquals(authoritativeDeviceId, store.load()?.deviceId)
    }

    @Test
    fun refreshRotationPreservesPlatformPkiSessionTrust() = runBlocking {
        store.save(expiredSession().copy(trust = MobileLoginTrust.PlatformPki))
        val api = FakeAuthenticationApi(response = successfulRefresh())

        val active = requireNotNull(manager(api).activeSession())

        assertEquals(MobileLoginTrust.PlatformPki, active.trust)
        assertEquals(active, store.load())
    }

    @Test
    fun concurrentCallersShareOneRefreshTransaction() = runBlocking {
        val refreshStarted = CompletableDeferred<Unit>()
        val releaseRefresh = CompletableDeferred<Unit>()
        val api = FakeAuthenticationApi(
            response = successfulRefresh(),
            beforeResponse = {
                refreshStarted.complete(Unit)
                releaseRefresh.await()
            },
        )
        val manager = manager(api)

        val first = async { manager.activeSession() }
        withTimeout(1_000) { refreshStarted.await() }
        val second = async(start = CoroutineStart.UNDISPATCHED) { manager.activeSession() }

        assertEquals(1, api.calls)
        assertFalse(first.isCompleted)
        assertFalse(second.isCompleted)

        releaseRefresh.complete(Unit)
        val firstSession = withTimeout(2_000) { first.await() }
        val secondSession = withTimeout(2_000) { second.await() }

        assertEquals(firstSession, secondSession)
        assertEquals(firstSession, store.load())
        assertEquals(1, api.calls)
    }

    @Test
    fun refreshWaitersReceiveStoreSaveFailureBeforeAnySuccess() = runBlocking {
        val refreshStarted = CompletableDeferred<Unit>()
        val releaseRefresh = CompletableDeferred<Unit>()
        val saveStarted = CountDownLatch(1)
        val releaseSave = CountDownLatch(1)
        val saveFailure = IOException("synthetic session-store failure")
        store.beforeSave = {
            saveStarted.countDown()
            check(releaseSave.await(2, TimeUnit.SECONDS)) {
                "timed out waiting to release fake store save"
            }
        }
        store.saveFailure = saveFailure
        val api = FakeAuthenticationApi(
            response = successfulRefresh(),
            beforeResponse = {
                refreshStarted.complete(Unit)
                releaseRefresh.await()
            },
        )
        val manager = manager(api)

        val first = async { runCatching { manager.activeSession() } }
        withTimeout(1_000) { refreshStarted.await() }
        val second = async(start = CoroutineStart.UNDISPATCHED) {
            runCatching { manager.activeSession() }
        }
        assertEquals(1, api.calls)
        assertFalse(first.isCompleted)
        assertFalse(second.isCompleted)

        releaseRefresh.complete(Unit)
        try {
            withTimeout(1_000) {
                withContext(Dispatchers.IO) {
                    check(saveStarted.await(1, TimeUnit.SECONDS)) {
                        "session-store save did not start"
                    }
                }
            }
            assertFalse(first.isCompleted)
            assertFalse(second.isCompleted)
        } finally {
            releaseSave.countDown()
        }

        val firstResult = withTimeout(2_000) { first.await() }
        val secondResult = withTimeout(2_000) { second.await() }

        for (result in listOf(firstResult, secondResult)) {
            val failure = result.exceptionOrNull()
            assertTrue(failure is IOException)
            // Stack-trace recovery may copy the exception across the IO dispatcher boundary.
            assertSame(
                saveFailure,
                generateSequence(failure) { it.cause }.take(16).firstOrNull { it === saveFailure },
            )
        }
        assertNull(firstResult.getOrNull())
        assertNull(secondResult.getOrNull())
        assertEquals("current-refresh", store.load()?.refreshToken)
        assertEquals(1, api.calls)
    }

    @Test
    fun canceledWaiterLeavesRefreshRunningUntilRotatedSessionIsPersisted() = runBlocking {
        val refreshStarted = CompletableDeferred<Unit>()
        val releaseRefresh = CompletableDeferred<Unit>()
        val api = FakeAuthenticationApi(
            response = successfulRefresh(),
            beforeResponse = {
                refreshStarted.complete(Unit)
                releaseRefresh.await()
            },
        )
        val manager = manager(api)

        val waiter = async { manager.activeSession() }
        withTimeout(1_000) { refreshStarted.await() }
        waiter.cancelAndJoin()
        releaseRefresh.complete(Unit)

        withTimeout(2_000) {
            while (store.load()?.refreshToken != "rotated-refresh") delay(10)
        }

        assertTrue(waiter.isCancelled)
        assertEquals("rotated-access", store.load()?.accessToken)
        assertEquals("rotated-refresh", store.load()?.refreshToken)
        assertEquals(1, api.calls)
    }

    @Test
    fun rejectedOldFlightDoesNotClearReplacementWorkspace() = runBlocking {
        val refreshStarted = CompletableDeferred<Unit>()
        val releaseRefresh = CompletableDeferred<Unit>()
        val api = FakeAuthenticationApi(
            error = PandaryApiException(401, "Invalid refresh token"),
            beforeResponse = {
                refreshStarted.complete(Unit)
                releaseRefresh.await()
            },
        )
        val manager = manager(api)

        val refresh = async { runCatching { manager.activeSession() }.exceptionOrNull() }
        withTimeout(1_000) { refreshStarted.await() }
        val replacement = replacementSession()
        store.save(replacement)
        releaseRefresh.complete(Unit)

        assertTrue(withTimeout(2_000) { refresh.await() } is PandaryApiException)
        assertEquals(replacement, store.load())
    }

    @Test
    fun completedOldFlightDoesNotOverwriteReplacementWorkspace() = runBlocking {
        val refreshStarted = CompletableDeferred<Unit>()
        val releaseRefresh = CompletableDeferred<Unit>()
        val api = FakeAuthenticationApi(
            response = successfulRefresh(),
            beforeResponse = {
                refreshStarted.complete(Unit)
                releaseRefresh.await()
            },
        )
        val manager = manager(api)

        val refresh = async { manager.activeSession() }
        withTimeout(1_000) { refreshStarted.await() }
        val replacement = replacementSession()
        store.save(replacement)
        releaseRefresh.complete(Unit)

        assertEquals(replacement, withTimeout(2_000) { refresh.await() })
        assertEquals(replacement, store.load())
    }

    @Test
    fun invalidRotationDoesNotOverwriteCurrentCredential() = runBlocking {
        val current = requireNotNull(store.load())
        val api = FakeAuthenticationApi(
            response = successfulRefresh().copy(refreshToken = current.refreshToken),
        )
        val manager = manager(api)

        val error = runCatching { manager.activeSession() }.exceptionOrNull()

        assertTrue(error is IOException)
        assertEquals(current, store.load())
        assertEquals(1, api.calls)
    }

    private fun manager(api: MobileAuthenticationApi) = MobileSessionManager(
        store = store,
        applicationScope = applicationScope,
        apiFactory = { api },
    )

    private class InMemoryMobileSessionStore(initial: StoredServerSession?) : MobileSessionStore {
        private val value = AtomicReference(initial)

        @Volatile
        var beforeSave: (() -> Unit)? = null

        @Volatile
        var saveFailure: IOException? = null

        override fun load(): StoredServerSession? = value.get()

        override fun save(value: StoredServerSession) {
            beforeSave?.invoke()
            saveFailure?.let { throw it }
            this.value.set(value)
        }

        override fun clear() = value.set(null)
    }

    private class FakeAuthenticationApi(
        private val response: MobileAuthResponse? = null,
        private val error: Throwable? = null,
        private val beforeResponse: suspend () -> Unit = {},
    ) : MobileAuthenticationApi {
        private val callCount = AtomicInteger()
        val calls: Int
            get() = callCount.get()

        override suspend fun refresh(request: MobileRefreshRequest): MobileAuthResponse {
            callCount.incrementAndGet()
            beforeResponse()
            error?.let { throw it }
            return requireNotNull(response)
        }
    }

    private companion object {
        fun expiredSession() = StoredServerSession(
            serverUrl = "https://pandary.invalid",
            accessToken = "expired-access",
            expiresAt = System.currentTimeMillis() - 1,
            accountEmail = "owner@example.test",
            workspaceName = "Home",
            accountId = "0198d903-704d-7a00-a062-41df48cc9501",
            workspaceId = "0198d903-704d-7a00-a062-41df48cc9502",
            refreshToken = "current-refresh",
            refreshExpiresAt = System.currentTimeMillis() + 60_000,
            role = "member",
        )

        fun replacementSession() = expiredSession().copy(
            accessToken = "replacement-access",
            expiresAt = System.currentTimeMillis() + 60_000,
            accountEmail = "replacement@example.test",
            workspaceName = "Replacement",
            workspaceId = "0198d903-704d-7a00-a062-41df48cc9599",
            refreshToken = "replacement-refresh",
        )

        fun successfulRefresh() = MobileAuthResponse(
            account = RemoteAccount(
                id = "0198d903-704d-7a00-a062-41df48cc9501",
                email = "owner@example.test",
                displayName = "Owner",
                mustChangePassword = true,
            ),
            workspace = RemoteWorkspace(
                id = "0198d903-704d-7a00-a062-41df48cc9502",
                name = "Home",
                slug = "home",
            ),
            expiresAt = Instant.now().plusSeconds(300).toString(),
            refreshExpiresAt = Instant.now().plusSeconds(3_600).toString(),
            role = "owner",
            accessToken = "rotated-access",
            refreshToken = "rotated-refresh",
            tokenType = "bearer",
        )
    }
}

package io.github.lukaszliniewicz.pandary.sync

import android.content.Context
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import java.time.Instant
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class MobileSessionManagerTest {
    private lateinit var store: SecureSessionStore

    @Before
    fun setUp() {
        val context = ApplicationProvider.getApplicationContext<Context>()
        store = SecureSessionStore(context).also(SecureSessionStore::clear)
    }

    @After
    fun tearDown() {
        store.clear()
    }

    @Test
    fun expiredAccessTokenIsRotatedAndBothTokensStayEncryptedAtRest() = runBlocking {
        store.save(expiredSession())
        val api = FakeAuthenticationApi(successfulRefresh())
        val manager = MobileSessionManager(store) { api }

        val active = requireNotNull(manager.activeSession())

        assertEquals(1, api.calls)
        assertEquals("rotated-access", active.accessToken)
        assertEquals("rotated-refresh", active.refreshToken)
        assertEquals("owner", active.role)
        assertTrue(active.mustChangePassword)
        assertEquals("0198d903-704d-7a00-a062-41df48cc9501", active.accountId)
        assertEquals("0198d903-704d-7a00-a062-41df48cc9502", active.workspaceId)
        assertEquals(active, store.load())
        val preferences = ApplicationProvider.getApplicationContext<Context>()
            .getSharedPreferences("pandary_secure_session", Context.MODE_PRIVATE)
        assertTrue(
            preferences.all.values.none {
                it == "rotated-access" || it == "rotated-refresh"
            },
        )
    }

    @Test
    fun rejectedRetiredRefreshCredentialClearsTheLocalSession() = runBlocking {
        store.save(expiredSession())
        val manager = MobileSessionManager(store) {
            FakeAuthenticationApi(error = PandaryApiException(401, "Invalid refresh token"))
        }

        val error = runCatching { manager.activeSession() }.exceptionOrNull()

        assertTrue(error is PandaryApiException)
        assertNull(store.load())
    }

    @Test
    fun concurrentCallerReusesAnAlreadyRotatedAccessToken() = runBlocking {
        val current = expiredSession().copy(
            accessToken = "already-rotated",
            expiresAt = System.currentTimeMillis() + 60_000,
        )
        store.save(current)
        val api = FakeAuthenticationApi(successfulRefresh())
        val manager = MobileSessionManager(store) { api }

        val active = manager.refreshAfterUnauthorized("rejected-old-access")

        assertEquals(current, active)
        assertEquals(0, api.calls)
    }

    @Test
    fun unknownPersistedTrustClearsTheSessionInsteadOfDowngradingIt() {
        store.save(expiredSession().copy(trust = MobileLoginTrust.PlatformPki))
        val preferences = ApplicationProvider.getApplicationContext<Context>()
            .getSharedPreferences("pandary_secure_session", Context.MODE_PRIVATE)
        preferences.edit().putString("trust", "unrecognized-policy").apply()

        assertNull(store.load())
        assertTrue(preferences.all.isEmpty())
    }

    private class FakeAuthenticationApi(
        private val response: MobileAuthResponse? = null,
        private val error: Throwable? = null,
    ) : MobileAuthenticationApi {
        var calls = 0

        override suspend fun refresh(request: MobileRefreshRequest): MobileAuthResponse {
            calls += 1
            error?.let { throw it }
            return requireNotNull(response)
        }
    }

    companion object {
        private fun expiredSession() = StoredServerSession(
            serverUrl = "https://pandary.invalid",
            accessToken = "expired-access",
            expiresAt = System.currentTimeMillis() - 1,
            accountEmail = "owner@example.test",
            workspaceName = "Home",
            refreshToken = "current-refresh",
            refreshExpiresAt = System.currentTimeMillis() + 60_000,
            role = "member",
        )

        private fun successfulRefresh() = MobileAuthResponse(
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

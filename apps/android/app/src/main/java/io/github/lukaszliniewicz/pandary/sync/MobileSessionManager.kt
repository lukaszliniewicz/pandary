package io.github.lukaszliniewicz.pandary.sync

import java.io.IOException
import java.time.Instant
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext

internal interface MobileSessionStore {
    fun load(): StoredServerSession?

    fun save(value: StoredServerSession)

    fun clear()
}

private class SecureMobileSessionStore(private val delegate: SecureSessionStore) :
    MobileSessionStore {
    override fun load(): StoredServerSession? = delegate.load()

    override fun save(value: StoredServerSession) = delegate.save(value)

    override fun clear() = delegate.clear()
}

class MobileSessionManager internal constructor(
    private val store: MobileSessionStore,
    private val applicationScope: CoroutineScope,
    private val apiFactory: (StoredServerSession) -> MobileAuthenticationApi,
) {
    constructor(
        store: SecureSessionStore,
        applicationScope: CoroutineScope = defaultApplicationScope,
        apiFactory: (StoredServerSession) -> MobileAuthenticationApi = { session ->
            PandaryPrinterApi(
                session.serverUrl,
                client = clientForStoredServerSession(session),
                serverInstanceId = session.serverInstanceId,
            )
        },
    ) : this(
        store = SecureMobileSessionStore(store),
        applicationScope = applicationScope,
        apiFactory = apiFactory,
    )

    private val refreshMutex = Mutex()
    private var refreshInFlight: RefreshFlight? = null

    suspend fun activeSession(): StoredServerSession? = refreshIfNeeded(
        force = false,
        rejectedAccessToken = null,
    )

    /**
     * Returns the authenticated session currently persisted on the device without
     * checking expiry or attempting a refresh. Local-only durable intents use this
     * identity while offline; network operations must continue through
     * [activeSession] or [refreshAfterUnauthorized].
     */
    internal fun storedSessionSnapshot(): StoredServerSession? = store.load()

    suspend fun refreshAfterUnauthorized(rejectedAccessToken: String): StoredServerSession? =
        refreshIfNeeded(force = true, rejectedAccessToken = rejectedAccessToken)

    private suspend fun refreshIfNeeded(
        force: Boolean,
        rejectedAccessToken: String?,
    ): StoredServerSession? {
        val selection = refreshMutex.withLock {
            val current = store.load() ?: return@withLock RefreshSelection.Ready(null)
            val now = System.currentTimeMillis()
            if (
                force &&
                rejectedAccessToken != null &&
                current.accessToken != rejectedAccessToken &&
                current.expiresAt > now + ACCESS_EXPIRY_SKEW_MS
            ) {
                return@withLock RefreshSelection.Ready(current)
            }
            if (!force && current.expiresAt > now + ACCESS_EXPIRY_SKEW_MS) {
                return@withLock RefreshSelection.Ready(current)
            }

            refreshInFlight
                ?.takeIf { !it.result.isCompleted && it.source.hasSameRefreshCredential(current) }
                ?.let { return@withLock RefreshSelection.Await(it, start = false) }

            val refreshToken = current.refreshToken
            val refreshExpiresAt = current.refreshExpiresAt
            if (
                refreshToken.isNullOrBlank() ||
                refreshExpiresAt == null ||
                refreshExpiresAt <= now
            ) {
                withContext(Dispatchers.IO) { store.clear() }
                return@withLock RefreshSelection.Ready(null)
            }

            val flight = RefreshFlight(
                source = current,
                result = CompletableDeferred(),
            )
            refreshInFlight = flight
            RefreshSelection.Await(flight, start = true)
        }

        return when (selection) {
            is RefreshSelection.Ready -> selection.session

            is RefreshSelection.Await -> {
                if (selection.start) launchRefresh(selection.flight)
                selection.flight.result.await()
            }
        }
    }

    private fun launchRefresh(flight: RefreshFlight) {
        val refreshJob: Job = applicationScope.launch {
            try {
                flight.result.complete(refresh(flight.source))
            } catch (error: Throwable) {
                flight.result.completeExceptionally(error)
                if (error is CancellationException) throw error
            } finally {
                withContext(NonCancellable) {
                    refreshMutex.withLock {
                        if (refreshInFlight === flight) refreshInFlight = null
                    }
                }
            }
        }
        refreshJob.invokeOnCompletion { error ->
            if (error != null) flight.result.completeExceptionally(error)
        }
    }

    private suspend fun refresh(source: StoredServerSession): StoredServerSession? {
        val refreshToken = requireNotNull(source.refreshToken)
        val auth = try {
            apiFactory(source).refresh(MobileRefreshRequest(refreshToken))
        } catch (error: PandaryApiException) {
            if (error.statusCode == 401 || error.statusCode == 403) {
                clearIfCurrent(source)
            }
            throw error
        }
        val rotatedRefresh = auth.refreshToken
            ?.takeIf(String::isNotBlank)
            ?: throw IOException("The Pandary server did not rotate the mobile refresh token")
        val rotatedRefreshExpiry = auth.refreshExpiresAt
            ?.let(::instantMillis)
            ?: throw IOException("The Pandary server omitted the refresh-token expiry")
        if (rotatedRefresh == refreshToken) {
            throw IOException("The Pandary server reused a mobile refresh token")
        }

        return refreshMutex.withLock {
            val current = store.load()
            if (current == null || !source.hasSameRefreshCredential(current)) {
                return@withLock current
            }
            val refreshed = current.copy(
                accessToken = auth.accessToken,
                expiresAt = instantMillis(auth.expiresAt),
                accountEmail = auth.account.email,
                workspaceName = auth.workspace.name,
                accountId = auth.account.id,
                workspaceId = auth.workspace.id,
                deviceId = authoritativeMobileDeviceId(auth, current.deviceId),
                refreshToken = rotatedRefresh,
                refreshExpiresAt = rotatedRefreshExpiry,
                role = auth.role,
                mustChangePassword = auth.account.mustChangePassword,
            )
            withContext(Dispatchers.IO) { store.save(refreshed) }
            refreshed
        }
    }

    private suspend fun clearIfCurrent(source: StoredServerSession) = refreshMutex.withLock {
        val current = store.load()
        if (current != null && source.hasSameRefreshCredential(current)) {
            withContext(Dispatchers.IO) { store.clear() }
        }
    }

    private fun StoredServerSession.hasSameRefreshCredential(other: StoredServerSession): Boolean =
        serverUrl == other.serverUrl && refreshToken == other.refreshToken

    private fun instantMillis(value: String): Long = Instant.parse(value).toEpochMilli()

    private data class RefreshFlight(
        val source: StoredServerSession,
        val result: CompletableDeferred<StoredServerSession?>,
    )

    private sealed interface RefreshSelection {
        data class Ready(val session: StoredServerSession?) : RefreshSelection

        data class Await(val flight: RefreshFlight, val start: Boolean) : RefreshSelection
    }

    private companion object {
        const val ACCESS_EXPIRY_SKEW_MS = 15_000L
        val defaultApplicationScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    }
}

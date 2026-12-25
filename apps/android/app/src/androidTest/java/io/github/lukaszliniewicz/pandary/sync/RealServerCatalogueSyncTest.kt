package io.github.lukaszliniewicz.pandary.sync

import android.content.Context
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import io.github.lukaszliniewicz.pandary.data.PandaryRepository
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import io.github.lukaszliniewicz.pandary.domain.CaptureDraft
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.PandaryIdentity
import io.github.lukaszliniewicz.pandary.domain.SyncState
import java.io.File
import java.time.Instant
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Conditional black-box gate for the real Android HTTP client and a disposable Pandary server.
 *
 * Ordinary device builds skip this suite. Pass the `pandaryServerUrl` instrumentation argument
 * only after bootstrapping an isolated test database with the credentials below.
 */
@RunWith(AndroidJUnit4::class)
class RealServerCatalogueSyncTest {
    private lateinit var context: Context
    private lateinit var database: PandaryDatabase
    private lateinit var repository: PandaryRepository
    private lateinit var sessionStore: SecureSessionStore
    private var firstClientApi: PandaryPrinterApi? = null
    private var secondClientApi: PandaryPrinterApi? = null

    @Before
    fun setUp() {
        context = ApplicationProvider.getApplicationContext()
        sessionStore = SecureSessionStore(context).also(SecureSessionStore::clear)
        database = Room.inMemoryDatabaseBuilder(context, PandaryDatabase::class.java)
            .allowMainThreadQueries()
            .build()
        repository = PandaryRepository(database)
    }

    @After
    fun tearDown() = runBlocking {
        runCatching { secondClientApi?.logout() }
        runCatching { firstClientApi?.logout() }
        sessionStore.clear()
        database.close()
    }

    @Test
    fun realLoginMultiClientPullAndMediaUploadConverge() = runBlocking {
        val serverUrl = InstrumentationRegistry.getArguments()
            .getString(SERVER_URL_ARGUMENT)
            .orEmpty()
            .trim()
        assumeTrue(
            "Pass -Pandroid.testInstrumentationRunnerArguments.$SERVER_URL_ARGUMENT=<url> " +
                "to run the isolated live-server gate",
            serverUrl.isNotEmpty(),
        )

        // Create the first local operation before login. A successful drain must claim it for the
        // authenticated workspace instead of discarding or leaking it.
        repository.ensureInitialized()
        val offlineHome = requireNotNull(repository.observeSnapshot().first().currentLocation)

        val firstDeviceId = PandaryIdentity.newUuidV7().toString()
        val firstAuth = login(serverUrl, firstDeviceId, "RC2 Android client A")
        firstClientApi = PandaryPrinterApi(serverUrl, firstAuth.accessToken)
        sessionStore.save(firstAuth.toStoredSession(serverUrl, firstDeviceId))

        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
        )
        drainToIdle(drainer)
        assertTrue(repository.observeSnapshot().first().outbox.all { it.state == SyncState.Synced })

        // A second authenticated Android client performs the canonical edit. Client A must see it
        // through the opaque change cursor and retain the server version in Room.
        val secondDeviceId = PandaryIdentity.newUuidV7().toString()
        val secondAuth = login(serverUrl, secondDeviceId, "RC2 Android client B")
        secondClientApi = PandaryPrinterApi(serverUrl, secondAuth.accessToken)
        val remoteHome = requireNotNull(secondClientApi).node(offlineHome.id)
        val canonicalName = "Garage from client B"
        requireNotNull(secondClientApi).updateNode(
            offlineHome.id,
            NodeUpdateRequest(
                operationId = PandaryIdentity.newUuidV7().toString(),
                expectedVersion = remoteHome.version,
                provisionalName = canonicalName,
            ),
        )
        drainToIdle(drainer)
        val renamedHome = requireNotNull(repository.observeSnapshot().first().currentLocation)
        assertEquals(canonicalName, renamedHome.name)

        val photo = File(context.cacheDir, "pandary-real-server-evidence.jpg").apply {
            writeBytes(byteArrayOf(0xff.toByte(), 0xd8.toByte(), 0xff.toByte()) + LIVE_MEDIA_BODY)
        }
        try {
            val captureId = repository.allocateCaptureId()
            repository.saveCapture(
                CaptureDraft(
                    id = captureId,
                    locationId = renamedHome.id,
                    mode = CaptureMode.SnapAndWrite,
                    textNote = "A real HTTP transport test wrench",
                    photoPaths = listOf(photo.absolutePath),
                    quantity = 1,
                ),
            )
            drainToIdle(drainer)

            val snapshot = repository.observeSnapshot().first()
            assertEquals(0, snapshot.pendingCount)
            assertTrue(snapshot.outbox.all { it.state == SyncState.Synced })
            val remoteCapture = requireNotNull(firstClientApi).node(captureId)
            assertEquals(renamedHome.id, remoteCapture.parentId)
            assertFalse(remoteCapture.observations.isEmpty())
            assertEquals(
                CATALOGUE_SYNC_CONTRACT_VERSION,
                requireNotNull(firstClientApi).changes(null).contractVersion,
            )
        } finally {
            photo.delete()
        }
    }

    private suspend fun login(
        serverUrl: String,
        deviceId: String,
        displayName: String,
    ): MobileAuthResponse = PandaryPrinterApi(serverUrl).login(
        MobileLoginRequest(
            email = TEST_EMAIL,
            password = TEST_PASSWORD,
            device = MobileDeviceRequest(
                id = deviceId,
                displayName = displayName,
                appVersion = "rc2-live-gate",
            ),
        ),
    )

    private suspend fun drainToIdle(drainer: CatalogueSyncDrainer) {
        repeat(12) {
            val result = drainer.drainAvailable(maxOperations = 10)
            check(result.error == null) { result.error.orEmpty() }
            if (repository.observeSnapshot().first().pendingCount == 0) return
        }
        error("The Android outbox did not drain within the bounded live-server gate")
    }

    private fun MobileAuthResponse.toStoredSession(serverUrl: String, deviceId: String) =
        StoredServerSession(
            serverUrl = serverUrl,
            accessToken = accessToken,
            expiresAt = Instant.parse(expiresAt).toEpochMilli(),
            accountEmail = account.email,
            workspaceName = workspace.name,
            accountId = account.id,
            workspaceId = workspace.id,
            deviceId = deviceId,
            refreshToken = requireNotNull(refreshToken),
            refreshExpiresAt = Instant.parse(requireNotNull(refreshExpiresAt)).toEpochMilli(),
            role = role,
            mustChangePassword = account.mustChangePassword,
        )

    private companion object {
        const val SERVER_URL_ARGUMENT = "pandaryServerUrl"
        const val TEST_EMAIL = "owner@example.test"
        const val TEST_PASSWORD = "a long integration password"
        val LIVE_MEDIA_BODY = "pandary-real-server-media".encodeToByteArray()
    }
}

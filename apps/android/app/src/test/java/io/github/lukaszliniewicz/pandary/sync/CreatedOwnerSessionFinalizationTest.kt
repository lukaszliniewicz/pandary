package io.github.lukaszliniewicz.pandary.sync

import java.io.IOException
import java.time.Instant
import kotlinx.coroutines.CancellationException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class CreatedOwnerSessionFinalizationTest {
    @Test
    fun redeemedPairingGrantCommitsTrustBeforeSavingTheConstructedSession() {
        val auth = created().authentication
        val expected = storedSession()
        var saved: StoredServerSession? = null
        val operations = mutableListOf<String>()

        val result = commitRedeemedPairingGrantSession(
            authentication = auth,
            sessionFactory = { expected },
            pairingImporter = { operations += "import" },
            pairingRestorer = { operations += "restore" },
            sessionSaver = {
                saved = it
                operations += "save"
            },
        )

        assertEquals(expected, result)
        assertEquals(result, saved)
        assertEquals(listOf("import", "save"), operations)
    }

    @Test
    fun redeemedPairingGrantConstructionFailureNeverImportsOrSaves() {
        var importCalls = 0
        var saveCalls = 0

        val error = runCatching {
            commitRedeemedPairingGrantSession(
                authentication = created().authentication,
                sessionFactory = { throw IllegalStateException("refresh token missing") },
                pairingImporter = { importCalls += 1 },
                pairingRestorer = { error("nothing was imported") },
                sessionSaver = { saveCalls += 1 },
            )
        }.exceptionOrNull()

        assertTrue(error is IllegalStateException)
        assertEquals(0, importCalls)
        assertEquals(0, saveCalls)
    }

    @Test
    fun redeemedPairingGrantImportFailureNeverSavesAndRestoresTrust() {
        var saveCalls = 0
        var restoreCalls = 0

        val error = runCatching {
            commitRedeemedPairingGrantSession(
                authentication = created().authentication,
                sessionFactory = { storedSession() },
                pairingImporter = { throw IOException("private CA unavailable") },
                pairingRestorer = { restoreCalls += 1 },
                sessionSaver = { saveCalls += 1 },
            )
        }.exceptionOrNull()

        assertTrue(error is IOException)
        assertEquals(0, saveCalls)
        assertEquals(1, restoreCalls)
    }

    @Test
    fun redeemedPairingGrantSaveFailureRestoresTrustWithoutAnAuthenticatedSession() {
        var persisted: StoredServerSession? = null
        var restoreCalls = 0

        val error = runCatching {
            commitRedeemedPairingGrantSession(
                authentication = created().authentication,
                sessionFactory = { storedSession() },
                pairingImporter = {},
                pairingRestorer = { restoreCalls += 1 },
                sessionSaver = { throw IOException("secure store unavailable") },
            )
        }.exceptionOrNull()

        assertTrue(error is IOException)
        assertNull(persisted)
        assertEquals(1, restoreCalls)
    }

    @Test
    fun saveFailureAfterCreatedOwnerReturnsNonRetrySignInRecovery() {
        val result = runCatching {
            finalizeCreatedOwnerSession(
                created = created(),
                sessionFactory = { storedSession() },
                sessionSaver = { throw IOException("secure store unavailable") },
            )
        }

        assertNull(result.exceptionOrNull())
        val finalization = requireNotNull(result.getOrNull())
        assertTrue(finalization is CreatedOwnerSessionFinalization.SignInRequired)
        assertFalse(finalization is CreatedOwnerSessionFinalization.Stored)
        val outcome = (finalization as CreatedOwnerSessionFinalization.SignInRequired).outcome
        assertEquals(OwnerSignInRecovery.LOCAL_SESSION_NOT_SAVED, outcome.recovery)
        assertFalse(outcome.toString().contains("private-bootstrap-capability"))

        val state = ownerSetupOutcomeState(ORIGIN, "owner@example.test", outcome)
        assertEquals("disconnected", state.status)
        assertFalse(state.authenticated)
        assertTrue(requireNotNull(state.lastError).contains("Sign in"))
    }

    @Test
    fun sessionConstructionFailureAfterCreatedOwnerReturnsNonRetrySignInRecovery() {
        val result = finalizeCreatedOwnerSession(
            created = created(),
            sessionFactory = { throw IllegalStateException("refresh token missing") },
            sessionSaver = { error("session saver must not run") },
        )

        assertTrue(result is CreatedOwnerSessionFinalization.SignInRequired)
        assertEquals(
            OwnerSignInRecovery.LOCAL_SESSION_NOT_SAVED,
            (result as CreatedOwnerSessionFinalization.SignInRequired).outcome.recovery,
        )
    }

    @Test
    fun cancellationDuringFinalizationPropagates() {
        val error = runCatching {
            finalizeCreatedOwnerSession(
                created = created(),
                sessionFactory = { throw CancellationException("cancelled") },
                sessionSaver = { error("session saver must not run") },
            )
        }.exceptionOrNull()

        assertTrue(error is CancellationException)
    }

    private companion object {
        const val ORIGIN = "https://pandary.example"
        const val INSTALLATION_ID = "0198d903-704d-7a00-a062-41df48cc9501"
        const val WORKSPACE_ID = "0198d903-704d-7a00-a062-41df48cc9502"

        fun created() = MobileBootstrapOutcome.Created(
            authentication = MobileAuthResponse(
                account = RemoteAccount(INSTALLATION_ID, "owner@example.test"),
                workspace = RemoteWorkspace(WORKSPACE_ID, "Home", "home"),
                expiresAt = Instant.now().plusSeconds(300).toString(),
                refreshExpiresAt = Instant.now().plusSeconds(3_600).toString(),
                role = "owner",
                accessToken = "access-token",
                refreshToken = "refresh-token",
                tokenType = "bearer",
            ),
            origin = ORIGIN,
            instanceId = INSTALLATION_ID,
        )

        fun storedSession() = StoredServerSession(
            serverUrl = ORIGIN,
            accessToken = "access-token",
            expiresAt = Instant.now().plusSeconds(300).toEpochMilli(),
            accountEmail = "owner@example.test",
            workspaceName = "Home",
            accountId = INSTALLATION_ID,
            workspaceId = WORKSPACE_ID,
            deviceId = "0198d903-704d-7a00-a062-41df48cc9503",
            refreshToken = "refresh-token",
            refreshExpiresAt = Instant.now().plusSeconds(3_600).toEpochMilli(),
            role = "owner",
            serverInstanceId = INSTALLATION_ID,
        )
    }
}

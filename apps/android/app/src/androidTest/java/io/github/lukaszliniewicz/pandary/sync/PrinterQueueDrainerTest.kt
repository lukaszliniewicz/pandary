package io.github.lukaszliniewicz.pandary.sync

import android.content.Context
import android.graphics.Bitmap
import androidx.room.Room
import androidx.room.withTransaction
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import io.github.lukaszliniewicz.pandary.data.ACTIVE_WORKSPACE_KEY
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import io.github.lukaszliniewicz.pandary.data.local.PrintAttemptEntity
import io.github.lukaszliniewicz.pandary.data.local.PrintJobEntity
import io.github.lukaszliniewicz.pandary.data.local.SettingEntity
import io.github.lukaszliniewicz.pandary.printing.RemotePrintExecutor
import io.github.lukaszliniewicz.pandary.printing.RenderedLabel
import io.github.lukaszliniewicz.pandary.printing.driver.PrinterExecutionException
import java.io.IOException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class PrinterQueueDrainerTest {
    private lateinit var context: Context
    private lateinit var database: PandaryDatabase
    private lateinit var sessionStore: SecureSessionStore

    @Before
    fun setUp() = runBlocking {
        context = ApplicationProvider.getApplicationContext()
        database = Room.inMemoryDatabaseBuilder(context, PandaryDatabase::class.java)
            .allowMainThreadQueries()
            .build()
        database.pandaryDao().upsertSetting(SettingEntity(ACTIVE_WORKSPACE_KEY, WORKSPACE_ID))
        sessionStore = SecureSessionStore(context).also {
            it.clear()
            it.save(
                StoredServerSession(
                    serverUrl = "https://pandary.invalid",
                    accessToken = "instrumentation-token",
                    expiresAt = System.currentTimeMillis() + 60_000,
                    accountEmail = "owner@example.test",
                    workspaceName = "Test workspace",
                    accountId = ACCOUNT_ID,
                    workspaceId = WORKSPACE_ID,
                    deviceId = DEVICE_ID,
                    serverInstanceId = SERVER_INSTANCE_ID,
                ),
            )
        }
        database.printingDao().upsertPrintSetting(
            WORKSPACE_ID,
            printAgentSettingBaseKey(
                serverInstanceId = SERVER_INSTANCE_ID,
                workspaceId = WORKSPACE_ID,
                accountId = ACCOUNT_ID,
            ),
            AGENT_ID,
        )
    }

    @After
    fun tearDown() {
        sessionStore.clear()
        database.close()
    }

    @Test
    fun successfulClaimIsJournalledBeforeSendingAndFinishedExactlyOnce() = runBlocking {
        val api = FakeQueueApi(claim())
        val executor = FakePrintExecutor(database, Outcome.PRINTED)
        val drainer = PrinterQueueDrainer(database, executor, sessionStore) { api }

        val result = drainer.drainAvailable()

        val job = requireNotNull(database.printingDao().getPrintJob(WORKSPACE_ID, JOB_ID))
        assertFalse(result.retryRecommended)
        assertEquals(1, executor.physicalExecutions)
        assertEquals(listOf("connecting", "sending", "awaiting_completion"), api.transitions)
        assertEquals(1, api.finishRequests.size)
        assertEquals("printed", api.finishRequests.single().state)
        assertEquals(42, api.finishRequests.single().bytesSent)
        assertEquals("printer_ack", api.finishRequests.single().completionConfidence)
        assertEquals("printed", job.state)
        assertNull(job.leaseToken)
        assertEquals("Synced", job.syncState)
    }

    @Test
    fun bytesSentFailureBecomesUnknownAndNeverRequestsAutomaticRetry() = runBlocking {
        val api = FakeQueueApi(claim())
        val executor = FakePrintExecutor(database, Outcome.UNKNOWN_AFTER_BYTES)
        val drainer = PrinterQueueDrainer(database, executor, sessionStore) { api }

        val result = drainer.drainAvailable()

        val request = api.finishRequests.single()
        val job = requireNotNull(database.printingDao().getPrintJob(WORKSPACE_ID, JOB_ID))
        assertFalse(result.retryRecommended)
        assertEquals("outcome_unknown", request.state)
        assertEquals(17, request.bytesSent)
        assertFalse(request.retryable)
        assertEquals("outcome_unknown", job.state)
        assertNull(job.leaseToken)
    }

    @Test
    fun cancellationWhileRefreshingSessionStopsBeforeQueueApiOrPrintWork() = runBlocking {
        val cancellation = CancellationException("cancel active session refresh")
        val current = requireNotNull(sessionStore.load())
        sessionStore.save(
            current.copy(
                expiresAt = 0,
                refreshToken = "refresh-token",
                refreshExpiresAt = Long.MAX_VALUE,
            ),
        )
        val authApi = object : MobileAuthenticationApi {
            override suspend fun refresh(request: MobileRefreshRequest): MobileAuthResponse =
                throw cancellation
        }
        val manager = MobileSessionManager(sessionStore, apiFactory = { authApi })
        val api = FakeQueueApi(claim())
        val executor = FakePrintExecutor(database, Outcome.PRINTED)
        var apiFactoryCalls = 0
        val drainer = PrinterQueueDrainer(database, executor, sessionStore, manager) {
            apiFactoryCalls += 1
            api
        }

        val failure = runCatching { drainer.drainAvailable() }.exceptionOrNull()

        assertSame(cancellation, failure)
        assertEquals(0, apiFactoryCalls)
        assertEquals(0, api.heartbeatCalls)
        assertEquals(0, api.claimCalls)
        assertEquals(0, executor.physicalExecutions)
    }

    @Test
    fun cancellationFromStartAttemptPreservesJournalWithoutFinishingOrPrinting() {
        val cancellation = CancellationException("cancel start-attempt request")
        val api = FakeQueueApi(claim()).apply { startAttemptFailure = cancellation }
        val executor = FakePrintExecutor(database, Outcome.PRINTED)
        val drainer = PrinterQueueDrainer(database, executor, sessionStore) { api }

        val failure = runBlocking {
            runCatching { drainer.drainAvailable() }.exceptionOrNull()
        }

        assertSame(cancellation, failure)
        assertEquals(1, api.startedAttemptIds.size)
        assertTrue(api.finishRequests.isEmpty())
        assertEquals(0, executor.physicalExecutions)
        val attempt = runBlocking {
            database.printingDao().getPrintAttemptsForJob(WORKSPACE_ID, JOB_ID).single()
        }
        assertEquals(api.startedAttemptIds.single(), attempt.id)
        assertEquals("remote_start_pending", attempt.state)

        runBlocking { drainer.drainAvailable() }

        assertEquals(listOf(attempt.id, attempt.id), api.startedAttemptIds)
        assertEquals(listOf(attempt.id), api.finishedAttemptIds)
        assertEquals(1, executor.physicalExecutions)
    }

    @Test
    fun rawPreSendCancellationPropagatesWithoutZeroByteFinish() = runBlocking {
        val cancellation = CancellationException("cancel before printer send")
        val api = FakeQueueApi(claim())
        var executorCalls = 0
        val executor = object : RemotePrintExecutor {
            override fun driverVersion(driverKey: String): String = "test-driver-1"

            override suspend fun printRemote(
                jobId: String,
                attemptId: String,
                beforeSend: suspend () -> Unit,
            ): RenderedLabel {
                executorCalls += 1
                throw cancellation
            }
        }
        val drainer = PrinterQueueDrainer(database, executor, sessionStore) { api }

        val failure = runCatching { drainer.drainAvailable() }.exceptionOrNull()

        assertSame(cancellation, failure)
        assertEquals(1, executorCalls)
        assertTrue(api.finishRequests.isEmpty())
        assertEquals(1, api.startedAttemptIds.size)
        val attempt = database.printingDao().getPrintAttemptsForJob(WORKSPACE_ID, JOB_ID).single()
        assertEquals(api.startedAttemptIds.single(), attempt.id)
        assertEquals("started", attempt.state)
        assertEquals(0, attempt.bytesSent)
    }

    @Test
    fun wrappedCancellationAfterBytesRemainsOutcomeUnknown() = runBlocking {
        val api = FakeQueueApi(claim())
        val executor = object : RemotePrintExecutor {
            override fun driverVersion(driverKey: String): String = "test-driver-1"

            override suspend fun printRemote(
                jobId: String,
                attemptId: String,
                beforeSend: suspend () -> Unit,
            ): RenderedLabel {
                beforeSend()
                throw PrinterExecutionException(
                    message = "Printer stopped after sending bytes.",
                    cause = CancellationException("driver interrupted after bytes"),
                    bytesSent = 12,
                    retryable = true,
                )
            }
        }
        val drainer = PrinterQueueDrainer(database, executor, sessionStore) { api }

        val result = drainer.drainAvailable()

        val finish = api.finishRequests.single()
        assertFalse(result.retryRecommended)
        assertEquals("outcome_unknown", finish.state)
        assertEquals(12, finish.bytesSent)
        assertFalse(finish.retryable)
    }

    @Test
    fun wrappedZeroByteCancellationPropagatesAndPreservesAttemptIntent() = runBlocking {
        val cancellation = CancellationException("driver interrupted before sending")
        val api = FakeQueueApi(claim())
        val executor = object : RemotePrintExecutor {
            override fun driverVersion(driverKey: String): String = "test-driver-1"

            override suspend fun printRemote(
                jobId: String,
                attemptId: String,
                beforeSend: suspend () -> Unit,
            ): RenderedLabel {
                beforeSend()
                throw PrinterExecutionException(
                    message = "Print interrupted before writing.",
                    cause = cancellation,
                    bytesSent = 0,
                )
            }
        }
        val drainer = PrinterQueueDrainer(database, executor, sessionStore) { api }

        val failure = runCatching { drainer.drainAvailable() }.exceptionOrNull()

        assertSame(cancellation, failure)
        assertTrue(api.finishRequests.isEmpty())
        assertEquals(1, api.startedAttemptIds.size)
        val attempt = database.printingDao()
            .getPrintAttemptsForJob(WORKSPACE_ID, JOB_ID)
            .single()
        assertEquals(api.startedAttemptIds.single(), attempt.id)
        assertTrue(attempt.state !in setOf("failed", "outcome_unknown"))
    }

    @Test
    fun nonRetryableAdmissionFailureKeepsAttemptStableAndNeverInvokesHardware() = runBlocking {
        val api = FakeQueueApi(claim())
        val executor = object : RemotePrintExecutor {
            var physicalInvocations = 0

            override fun driverVersion(driverKey: String): String = "test-driver-1"

            override suspend fun printRemote(
                jobId: String,
                attemptId: String,
                beforeSend: suspend () -> Unit,
            ): RenderedLabel {
                beforeSend()
                throw PrinterExecutionException(
                    message = "The printer configuration changed before sending.",
                    cause = IllegalStateException("configuration changed"),
                    bytesSent = 0,
                    retryable = false,
                )
            }
        }
        val drainer = PrinterQueueDrainer(database, executor, sessionStore) { api }

        val result = drainer.drainAvailable()

        val request = api.finishRequests.single()
        val attempt = requireNotNull(
            database.printingDao().getPrintAttempt(WORKSPACE_ID, api.startedAttemptIds.single()),
        )
        assertFalse(result.retryRecommended)
        assertEquals(0, executor.physicalInvocations)
        assertEquals("failed", request.state)
        assertEquals(0, request.bytesSent)
        assertFalse(request.retryable)
        assertEquals(api.startedAttemptIds.single(), api.finishedAttemptIds.single())
        assertEquals("failed", attempt.state)
        assertEquals("print_configuration_invalid", attempt.errorCode)
    }

    @Test
    fun lostSendingResponseReusesAttemptWithoutPrintingUntilServerConfirms() = runBlocking {
        val api = FakeQueueApi(claim(), loseFirstSendingResponse = true)
        val executor = FakePrintExecutor(database, Outcome.PRINTED)
        val drainer = PrinterQueueDrainer(database, executor, sessionStore) { api }

        val first = drainer.drainAvailable()

        assertTrue(first.retryRecommended)
        assertEquals(0, executor.physicalExecutions)
        assertEquals("claimed", database.printingDao().getPrintJob(WORKSPACE_ID, JOB_ID)?.state)

        val second = drainer.drainAvailable()

        assertFalse(second.retryRecommended)
        assertEquals(1, executor.physicalExecutions)
        assertEquals(2, api.startedAttemptIds.size)
        assertEquals(1, api.startedAttemptIds.toSet().size)
        assertEquals(
            listOf("connecting", "sending", "sending", "awaiting_completion"),
            api.transitions,
        )
        assertEquals("printed", database.printingDao().getPrintJob(WORKSPACE_ID, JOB_ID)?.state)
    }

    @Test
    fun reachingBatchLimitSignalsContinuationUntilQueueIsEmpty() = runBlocking {
        val api = FakeQueueApi(
            listOf(
                claim(),
                claim(jobId = SECOND_JOB_ID, operationId = SECOND_OPERATION_ID),
            ),
        )
        val executor = FakePrintExecutor(database, Outcome.PRINTED)
        val drainer = PrinterQueueDrainer(database, executor, sessionStore) { api }

        val first = drainer.drainAvailable(maxJobs = 1)
        val second = drainer.drainAvailable(maxJobs = 1)
        val empty = drainer.drainAvailable(maxJobs = 1)

        assertEquals(1, first.processedJobs)
        assertTrue(first.continuationRecommended)
        assertEquals(1, second.processedJobs)
        assertTrue(second.continuationRecommended)
        assertEquals(0, empty.processedJobs)
        assertFalse(empty.continuationRecommended)
        assertEquals(2, executor.physicalExecutions)
    }

    @Test
    fun workspaceSwitchBeforeSendPreventsPhysicalPrintingAndLeavesTheOtherWorkspaceUntouched() =
        runBlocking {
            val api = FakeQueueApi(claim())
            val executor = object : RemotePrintExecutor {
                var physicalExecutions = 0

                override fun driverVersion(driverKey: String): String = "test-driver-1"

                override suspend fun printRemote(
                    jobId: String,
                    attemptId: String,
                    beforeSend: suspend () -> Unit,
                ): RenderedLabel {
                    database.pandaryDao().upsertSetting(
                        SettingEntity(ACTIVE_WORKSPACE_KEY, SECOND_WORKSPACE_ID),
                    )
                    beforeSend()
                    physicalExecutions += 1
                    error("The queue drainer should stop before physical printing.")
                }
            }
            val drainer = PrinterQueueDrainer(database, executor, sessionStore) { api }

            val result = drainer.drainAvailable()

            assertEquals(0, executor.physicalExecutions)
            assertEquals(0, api.transitions.count { it == "sending" })
            assertTrue(result.lastError?.contains("workspace changed") == true)
            assertNull(database.printingDao().getPrintJob(SECOND_WORKSPACE_ID, JOB_ID))
        }

    @Test
    fun accountSwitchInSameWorkspacePreventsPhysicalPrinting() = runBlocking {
        val api = FakeQueueApi(claim())
        val executor = object : RemotePrintExecutor {
            var physicalExecutions = 0

            override fun driverVersion(driverKey: String): String = "test-driver-1"

            override suspend fun printRemote(
                jobId: String,
                attemptId: String,
                beforeSend: suspend () -> Unit,
            ): RenderedLabel {
                sessionStore.save(
                    storedSession(
                        accountId = SECOND_ACCOUNT_ID,
                        deviceId = SECOND_DEVICE_ID,
                    ),
                )
                beforeSend()
                physicalExecutions += 1
                error("The stale account must not reach the physical printer.")
            }
        }
        val drainer = PrinterQueueDrainer(database, executor, sessionStore) { api }

        val result = drainer.drainAvailable()

        assertEquals(0, executor.physicalExecutions)
        assertEquals(0, api.transitions.count { it == "sending" })
        assertTrue(result.lastError?.contains("workspace changed") == true)
    }

    @Test
    fun interruptedMarkReReadsAndLeavesAFinishedJobAlone() = runBlocking {
        val dao = database.printingDao()
        val now = System.currentTimeMillis()
        val leaseToken = "7199192c-9787-4735-b289-ed7691cb446e"
        val jobId = "0198d903-704d-7a00-a062-41df48cc96f1"
        val attemptId = "0198d903-704d-7a00-a062-41df48cc96f2"
        dao.upsertPrintJob(leasedJob(jobId, "connecting", now, leaseToken, createdAt = 1L))
        dao.upsertPrintAttempt(attempt(attemptId, jobId, "started", now))
        val stale = requireNotNull(dao.getPrintJob(WORKSPACE_ID, jobId))
        dao.upsertPrintJob(stale.copy(state = "printed", printedAt = now, updatedAt = now))
        dao.upsertPrintAttempt(
            requireNotNull(dao.getPrintAttempt(WORKSPACE_ID, attemptId)).copy(
                state = "printed",
                finishedAt = now,
                bytesSent = 4,
                completionConfidence = "confirmed",
            ),
        )
        val drainer = PrinterQueueDrainer(
            database,
            FakePrintExecutor(database, Outcome.PRINTED),
            sessionStore,
        )

        drainer.markInterruptedRemoteJobUnknown(stale)

        assertEquals("printed", dao.getPrintJob(WORKSPACE_ID, jobId)?.state)
        assertEquals("printed", dao.getPrintAttempt(WORKSPACE_ID, attemptId)?.state)
    }

    @Test
    fun staleLeasedRowCannotOverwriteAJobThatFinishedDuringTheDrain() = runBlocking {
        val dao = database.printingDao()
        val now = System.currentTimeMillis()
        val leaseToken = "7199192c-9787-4735-b289-ed7691cb446e"
        val firstId = "0198d903-704d-7a00-a062-41df48cc96e1"
        val staleId = "0198d903-704d-7a00-a062-41df48cc96e2"
        val firstAttemptId = "0198d903-704d-7a00-a062-41df48cc96e3"
        val staleAttemptId = "0198d903-704d-7a00-a062-41df48cc96e4"
        dao.upsertPrintJob(leasedJob(firstId, "printed", now, leaseToken, createdAt = 1L))
        dao.upsertPrintJob(leasedJob(staleId, "connecting", now, leaseToken, createdAt = 2L))
        dao.upsertPrintAttempt(attempt(firstAttemptId, firstId, "printed", now))
        dao.upsertPrintAttempt(attempt(staleAttemptId, staleId, "started", now))
        val finishes = mutableListOf<Pair<String, PrintAttemptFinishRequest>>()
        val api = object : PrinterQueueApi {
            override suspend fun heartbeatAgent(agentId: String) = RemotePrintAgent(
                id = AGENT_ID,
                deviceId = DEVICE_ID,
                displayName = "Test Android",
                catalogRevision = "5",
                supportedDriverKeys = listOf(DRIVER_KEY),
                capabilities = JsonObject(emptyMap()),
                status = "online",
                lastSeenAt = NOW,
                revokedAt = null,
                createdAt = NOW,
                updatedAt = NOW,
            )

            override suspend fun claimJobs(
                agentId: String,
                request: PrintJobClaimRequest,
            ): List<RemoteClaimedPrintJob> = emptyList()

            override suspend fun startAttempt(
                jobId: String,
                request: PrintAttemptStartRequest,
            ): RemotePrintAttempt = error("No remote attempt should start.")

            override suspend fun transitionAttempt(
                jobId: String,
                attemptId: String,
                request: PrintAttemptTransitionRequest,
            ): RemotePrintJob = error("No remote attempt should transition.")

            override suspend fun finishAttempt(
                jobId: String,
                attemptId: String,
                request: PrintAttemptFinishRequest,
            ): RemotePrintJob {
                finishes += jobId to request
                if (jobId == firstId) {
                    // The local print of the second job finishes while the drain
                    // is still working through the row it read before the loop.
                    val stale = requireNotNull(dao.getPrintJob(WORKSPACE_ID, staleId))
                    val staleAttempt = requireNotNull(
                        dao.getPrintAttempt(WORKSPACE_ID, staleAttemptId),
                    )
                    dao.upsertPrintJob(
                        stale.copy(state = "printed", printedAt = now, updatedAt = now),
                    )
                    dao.upsertPrintAttempt(
                        staleAttempt.copy(
                            state = "printed",
                            finishedAt = now,
                            bytesSent = 4,
                            completionConfidence = "confirmed",
                        ),
                    )
                }
                return RemotePrintJob(
                    id = jobId,
                    labelId = null,
                    printerProfileId = null,
                    targetAgentId = AGENT_ID,
                    clientOperationId = "op-$jobId",
                    kind = "label",
                    copies = 1,
                    state = request.state,
                    documentSnapshot = JsonObject(emptyMap()),
                    templateSnapshot = JsonObject(emptyMap()),
                    mediaSnapshot = JsonObject(emptyMap()),
                    profileSnapshot = JsonObject(emptyMap()),
                    contentSha256 = "frozen",
                    attemptCount = 1,
                    printedAt = NOW.takeIf { request.state == "printed" },
                    lastErrorCode = request.errorCode,
                    lastErrorDetail = request.errorDetail,
                    createdAt = NOW,
                    updatedAt = NOW,
                )
            }
        }
        val executor = FakePrintExecutor(database, Outcome.PRINTED)
        val drainer = PrinterQueueDrainer(database, executor, sessionStore) { api }

        val result = drainer.drainAvailable()

        assertEquals(2, result.processedJobs)
        assertEquals(
            listOf(firstId to "printed", staleId to "printed"),
            finishes.map { it.first to it.second.state },
        )
        assertEquals("printed", dao.getPrintJob(WORKSPACE_ID, staleId)?.state)
        assertEquals("printed", dao.getPrintAttempt(WORKSPACE_ID, staleAttemptId)?.state)
        assertTrue(finishes.none { it.second.state == "outcome_unknown" })
    }

    private suspend fun leasedJob(
        id: String,
        state: String,
        now: Long,
        leaseToken: String,
        createdAt: Long,
    ) = PrintJobEntity(
        id = id,
        workspaceId = WORKSPACE_ID,
        serverId = id,
        labelId = null,
        printerProfileId = null,
        clientOperationId = "op-$id",
        kind = "label",
        copies = 1,
        state = state,
        documentSnapshotJson = "{}",
        templateSnapshotJson = "{}",
        mediaSnapshotJson = "{}",
        profileSnapshotJson = "{}",
        contentSha256 = "frozen-$id",
        attemptCount = 1,
        leaseToken = leaseToken,
        leaseExpiresAt = now + 300_000,
        printedAt = now.takeIf { state == "printed" },
        lastErrorCode = null,
        lastErrorDetail = null,
        syncState = "Synced",
        createdAt = createdAt,
        updatedAt = createdAt,
    )

    private fun attempt(id: String, jobId: String, state: String, now: Long) = PrintAttemptEntity(
        id = id,
        workspaceId = WORKSPACE_ID,
        jobId = jobId,
        sequence = 1,
        state = state,
        driverKey = DRIVER_KEY,
        driverVersion = "test-driver-1",
        startedAt = now,
        finishedAt = now.takeIf { state == "printed" },
        bytesSent = if (state == "printed") 4 else 0,
        completionConfidence = if (state == "printed") "confirmed" else "none",
        errorCode = null,
        errorDetail = null,
        diagnosticsJson = "{}",
    )

    private class FakePrintExecutor(
        private val database: PandaryDatabase,
        private val outcome: Outcome,
    ) : RemotePrintExecutor {
        var physicalExecutions = 0

        override fun driverVersion(driverKey: String): String = "test-driver-1"

        override suspend fun printRemote(
            jobId: String,
            attemptId: String,
            beforeSend: suspend () -> Unit,
        ): RenderedLabel {
            beforeSend()
            physicalExecutions += 1
            val dao = database.printingDao()
            val job = requireNotNull(dao.getPrintJob(WORKSPACE_ID, jobId))
            val attempt = requireNotNull(dao.getPrintAttempt(WORKSPACE_ID, attemptId))
            val now = System.currentTimeMillis()
            val bytes = if (outcome == Outcome.PRINTED) 42 else 17
            database.withTransaction {
                dao.upsertPrintAttempt(
                    attempt.copy(
                        state = if (outcome == Outcome.PRINTED) "printed" else "outcome_unknown",
                        finishedAt = now,
                        bytesSent = bytes,
                        completionConfidence = if (outcome == Outcome.PRINTED) {
                            "confirmed"
                        } else {
                            "unknown"
                        },
                        errorCode = if (outcome == Outcome.PRINTED) null else "link_lost",
                        errorDetail = if (outcome == Outcome.PRINTED) null else "Connection lost",
                    ),
                )
                dao.upsertPrintJob(
                    job.copy(
                        state = if (outcome == Outcome.PRINTED) "printed" else "outcome_unknown",
                        printedAt = if (outcome == Outcome.PRINTED) now else null,
                        lastErrorCode = if (outcome == Outcome.PRINTED) null else "link_lost",
                        lastErrorDetail = if (outcome ==
                            Outcome.PRINTED
                        ) {
                            null
                        } else {
                            "Connection lost"
                        },
                        updatedAt = now,
                    ),
                )
            }
            if (outcome == Outcome.UNKNOWN_AFTER_BYTES) {
                throw PrinterExecutionException("Connection lost", bytesSent = bytes)
            }
            val bitmap = Bitmap.createBitmap(8, 8, Bitmap.Config.ARGB_8888)
            return RenderedLabel(
                bitmap = bitmap,
                previewBitmap = bitmap,
                monochromeBytes = ByteArray(8),
                bytesPerRow = 1,
            )
        }
    }

    private class FakeQueueApi(
        private val claims: List<RemoteClaimedPrintJob>,
        private val loseFirstSendingResponse: Boolean = false,
    ) : PrinterQueueApi {
        constructor(
            firstClaim: RemoteClaimedPrintJob,
            loseFirstSendingResponse: Boolean = false,
        ) : this(listOf(firstClaim), loseFirstSendingResponse)

        val transitions = mutableListOf<String>()
        val finishRequests = mutableListOf<PrintAttemptFinishRequest>()
        val startedAttemptIds = mutableListOf<String>()
        val finishedAttemptIds = mutableListOf<String>()
        var heartbeatCalls = 0
        var claimCalls = 0
        var startAttemptFailure: Throwable? = null
        private var nextClaimIndex = 0
        private var sendingResponseLost = false

        override suspend fun heartbeatAgent(agentId: String): RemotePrintAgent {
            heartbeatCalls += 1
            return RemotePrintAgent(
                id = AGENT_ID,
                deviceId = DEVICE_ID,
                displayName = "Test Android",
                catalogRevision = "5",
                supportedDriverKeys = listOf(DRIVER_KEY),
                capabilities = JsonObject(emptyMap()),
                status = "online",
                lastSeenAt = NOW,
                revokedAt = null,
                createdAt = NOW,
                updatedAt = NOW,
            )
        }

        override suspend fun claimJobs(
            agentId: String,
            request: PrintJobClaimRequest,
        ): List<RemoteClaimedPrintJob> {
            claimCalls += 1
            return claims.getOrNull(nextClaimIndex++)
                ?.let(::listOf)
                .orEmpty()
        }

        override suspend fun startAttempt(
            jobId: String,
            request: PrintAttemptStartRequest,
        ): RemotePrintAttempt {
            startedAttemptIds += request.id
            startAttemptFailure?.let { failure ->
                startAttemptFailure = null
                throw failure
            }
            return RemotePrintAttempt(
                id = request.id,
                jobId = jobId,
                agentId = AGENT_ID,
                sequence = 1,
                state = "started",
                driverKey = request.driverKey,
                driverVersion = request.driverVersion,
                startedAt = NOW,
                finishedAt = null,
                bytesSent = 0,
                completionConfidence = "none",
                errorCode = null,
                errorDetail = null,
                diagnostics = JsonObject(emptyMap()),
            )
        }

        override suspend fun transitionAttempt(
            jobId: String,
            attemptId: String,
            request: PrintAttemptTransitionRequest,
        ): RemotePrintJob {
            transitions += request.state
            if (
                request.state == "sending" &&
                loseFirstSendingResponse &&
                !sendingResponseLost
            ) {
                sendingResponseLost = true
                throw IOException("The sending transition response was lost")
            }
            return claims.first { it.job.id == jobId }.job.copy(
                state = request.state,
                attemptCount = 1,
                updatedAt = NOW,
            )
        }

        override suspend fun finishAttempt(
            jobId: String,
            attemptId: String,
            request: PrintAttemptFinishRequest,
        ): RemotePrintJob {
            finishedAttemptIds += attemptId
            finishRequests += request
            return claims.first { it.job.id == jobId }.job.copy(
                state = request.state,
                attemptCount = 1,
                printedAt = NOW.takeIf { request.state == "printed" },
                lastErrorCode = request.errorCode,
                lastErrorDetail = request.errorDetail,
                updatedAt = NOW,
            )
        }
    }

    private enum class Outcome {
        PRINTED,
        UNKNOWN_AFTER_BYTES,
    }

    companion object {
        private const val WORKSPACE_ID = "0198ca25-1111-7000-8000-000000000001"
        private const val SECOND_WORKSPACE_ID = "0198ca25-1111-7000-8000-000000000002"
        private const val JOB_ID = "0198d903-704d-7a00-a062-41df48cc95e5"
        private const val SECOND_JOB_ID = "0198d903-704d-7a00-a062-41df48cc95f5"
        private const val SECOND_OPERATION_ID = "0198d903-704d-7a00-a062-41df48cc95f8"
        private const val AGENT_ID = "0198d903-704d-7a00-a062-41df48cc95e7"
        private const val DEVICE_ID = "0198d903-704d-7a00-a062-41df48cc95e9"
        private const val ACCOUNT_ID = "0198d903-704d-7a00-a062-41df48cc95ea"
        private const val SECOND_ACCOUNT_ID = "0198d903-704d-7a00-a062-41df48cc95ec"
        private const val SECOND_DEVICE_ID = "0198d903-704d-7a00-a062-41df48cc95ed"
        private const val SERVER_INSTANCE_ID = "0198d903-704d-7a00-a062-41df48cc95eb"
        private const val DRIVER_KEY = "niimbot:d11"
        private const val NOW = "2026-08-04T10:00:00Z"

        private fun storedSession(accountId: String = ACCOUNT_ID, deviceId: String = DEVICE_ID) =
            StoredServerSession(
                serverUrl = "https://pandary.invalid",
                accessToken = "instrumentation-token",
                expiresAt = System.currentTimeMillis() + 60_000,
                accountEmail = "owner@example.test",
                workspaceName = "Test workspace",
                accountId = accountId,
                workspaceId = WORKSPACE_ID,
                deviceId = deviceId,
                serverInstanceId = SERVER_INSTANCE_ID,
            )

        private fun claim(
            jobId: String = JOB_ID,
            operationId: String = "0198d903-704d-7a00-a062-41df48cc95e8",
        ) = RemoteClaimedPrintJob(
            job = RemotePrintJob(
                id = jobId,
                labelId = null,
                printerProfileId = null,
                targetAgentId = AGENT_ID,
                clientOperationId = operationId,
                kind = "test",
                copies = 1,
                state = "claimed",
                documentSnapshot = buildJsonObject {
                    put("schema_version", 1)
                    put("human_code", "TEST")
                },
                templateSnapshot = buildJsonObject {
                    put("specification", buildJsonObject { put("layout", "adaptive") })
                },
                mediaSnapshot = buildJsonObject {
                    put("key", "d11-40x12")
                    put("width_mm", 40.0)
                    put("height_mm", 12.0)
                },
                profileSnapshot = buildJsonObject { put("driver_key", DRIVER_KEY) },
                contentSha256 = "frozen-content",
                attemptCount = 0,
                printedAt = null,
                lastErrorCode = null,
                lastErrorDetail = null,
                createdAt = NOW,
                updatedAt = NOW,
            ),
            leaseToken = "7199192c-9787-4735-b289-ed7691cb446e",
            leaseExpiresAt = "2099-08-04T10:05:00Z",
        )
    }
}

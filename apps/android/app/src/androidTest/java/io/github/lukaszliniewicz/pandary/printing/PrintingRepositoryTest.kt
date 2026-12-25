package io.github.lukaszliniewicz.pandary.printing

import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import io.github.lukaszliniewicz.pandary.data.ACTIVE_WORKSPACE_KEY
import io.github.lukaszliniewicz.pandary.data.local.LabelTemplateEntity
import io.github.lukaszliniewicz.pandary.data.local.LocationEntity
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import io.github.lukaszliniewicz.pandary.data.local.SettingEntity
import io.github.lukaszliniewicz.pandary.data.local.SyncedNodeEntity
import io.github.lukaszliniewicz.pandary.domain.OutboxOperation
import io.github.lukaszliniewicz.pandary.printing.bluetooth.PrinterAssociationCandidate
import io.github.lukaszliniewicz.pandary.printing.bluetooth.PrinterBluetoothCharacteristic
import io.github.lukaszliniewicz.pandary.printing.bluetooth.PrinterBluetoothInspector
import io.github.lukaszliniewicz.pandary.printing.bluetooth.PrinterBluetoothReport
import io.github.lukaszliniewicz.pandary.printing.bluetooth.PrinterBluetoothService
import io.github.lukaszliniewicz.pandary.printing.driver.PhysicalPrintCoordinator
import io.github.lukaszliniewicz.pandary.printing.driver.PrinterChannel
import io.github.lukaszliniewicz.pandary.printing.driver.PrinterChannelFactory
import io.github.lukaszliniewicz.pandary.printing.driver.PrinterDriver
import io.github.lukaszliniewicz.pandary.printing.driver.PrinterDriverRegistry
import io.github.lukaszliniewicz.pandary.printing.driver.PrinterDriverRequest
import io.github.lukaszliniewicz.pandary.printing.driver.PrinterDriverResult
import io.github.lukaszliniewicz.pandary.printing.driver.PrinterEndpoint
import io.github.lukaszliniewicz.pandary.printing.driver.PrinterExecutionException
import io.github.lukaszliniewicz.pandary.sync.MobileSessionManager
import io.github.lukaszliniewicz.pandary.sync.PrintAttemptFinishRequest
import io.github.lukaszliniewicz.pandary.sync.PrintAttemptStartRequest
import io.github.lukaszliniewicz.pandary.sync.PrintAttemptTransitionRequest
import io.github.lukaszliniewicz.pandary.sync.PrintJobClaimRequest
import io.github.lukaszliniewicz.pandary.sync.PrinterQueueApi
import io.github.lukaszliniewicz.pandary.sync.PrinterQueueDrainer
import io.github.lukaszliniewicz.pandary.sync.RemoteClaimedPrintJob
import io.github.lukaszliniewicz.pandary.sync.RemoteNodeDetail
import io.github.lukaszliniewicz.pandary.sync.RemoteNodeKind
import io.github.lukaszliniewicz.pandary.sync.RemotePrintAgent
import io.github.lukaszliniewicz.pandary.sync.RemotePrintAttempt
import io.github.lukaszliniewicz.pandary.sync.RemotePrintJob
import io.github.lukaszliniewicz.pandary.sync.SecureSessionStore
import io.github.lukaszliniewicz.pandary.sync.StoredServerSession
import io.github.lukaszliniewicz.pandary.sync.printAgentSettingBaseKey
import java.io.IOException
import java.util.concurrent.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.supervisorScope
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class PrintingRepositoryTest {
    private lateinit var database: PandaryDatabase
    private lateinit var repository: PrintingRepository

    @Before
    fun setUp() = runBlocking {
        val context = ApplicationProvider.getApplicationContext<android.content.Context>()
        database = Room.inMemoryDatabaseBuilder(context, PandaryDatabase::class.java)
            .allowMainThreadQueries()
            .build()
        database.pandaryDao().upsertSetting(SettingEntity(ACTIVE_WORKSPACE_KEY, WORKSPACE_ID))
        repository = PrintingRepository(database, PrinterCatalogueStore(context))
    }

    @After
    fun tearDown() {
        database.close()
    }

    @Test
    fun simulatedPrintUsesThePinnedCatalogueAndRecordsAnAttempt() = runBlocking {
        repository.ensureInitialized()
        val profileId = repository.saveSimulatedProfile(
            displayName = "Test B1",
            modelKey = "niimbot_b1",
            mediaKey = "niimbot_pre_cut_niimbot_b1_b21_50x30mm",
        )
        val jobId = repository.queueTest(profileId)

        val rendered = repository.simulate(jobId)

        assertEquals(240, rendered.bitmap.width)
        assertEquals(400, rendered.bitmap.height)
        assertEquals("printed", database.printingDao().getPrintJob(WORKSPACE_ID, jobId)?.state)
        assertTrue(rendered.monochromeBytes.isNotEmpty())
    }

    @Test
    fun sentBytesSurviveFailureToPublishThePrintedState() = runBlocking {
        val setup = createPhysicalSetup()
        database.openHelper.writableDatabase.execSQL(
            "CREATE TRIGGER reject_printed_attempt BEFORE INSERT ON print_attempts " +
                "WHEN NEW.state = 'printed' BEGIN " +
                "SELECT RAISE(ABORT, 'reject printed attempt'); END",
        )
        val attemptId = "attempt-publication-failure"

        val failure = runCatching {
            setup.repository.printRemote(setup.jobId, attemptId) {}
        }.exceptionOrNull()

        assertNotNull(failure)
        assertTrue(failure is PrinterExecutionException)
        assertEquals(4, (failure as PrinterExecutionException).bytesSent)
        val attempt = database.printingDao().getPrintAttempt(WORKSPACE_ID, attemptId)
        val job = database.printingDao().getPrintJob(WORKSPACE_ID, setup.jobId)
        assertEquals("outcome_unknown", attempt?.state)
        assertEquals(4, attempt?.bytesSent)
        assertEquals("unknown", attempt?.completionConfidence)
        assertEquals("outcome_unknown", job?.state)
        assertEquals(attemptId, attempt?.id)
    }

    @Test
    fun failedOutcomePublicationIsSuppressedOnTheOriginalPublicationFailure() = runBlocking {
        val setup = createPhysicalSetup()
        database.openHelper.writableDatabase.execSQL(
            "CREATE TRIGGER reject_printed_attempt BEFORE INSERT ON print_attempts " +
                "WHEN NEW.state = 'printed' BEGIN " +
                "SELECT RAISE(ABORT, 'reject printed attempt'); END",
        )
        database.openHelper.writableDatabase.execSQL(
            "CREATE TRIGGER reject_unknown_job BEFORE INSERT ON print_jobs " +
                "WHEN NEW.state = 'outcome_unknown' BEGIN " +
                "SELECT RAISE(ABORT, 'reject unknown job'); END",
        )

        val failure = runCatching {
            setup.repository.printRemote(setup.jobId, "attempt-secondary-publication-failure") {}
        }.exceptionOrNull()

        val executionFailure = failure as PrinterExecutionException
        assertEquals(4, executionFailure.bytesSent)
        assertTrue(executionFailure.suppressed.isNotEmpty())
        assertEquals(
            "connecting",
            database.printingDao()
                .getPrintJob(WORKSPACE_ID, setup.jobId)?.state,
        )
    }

    @Test
    fun workspaceChangeAtBeforeSendBarrierFailsWithoutOpeningAChannel() = runBlocking {
        supervisorScope {
            val setup = createPhysicalSetup()
            val beforeSendEntered = CompletableDeferred<Unit>()
            val releaseBeforeSend = CompletableDeferred<Unit>()
            val attemptId = "attempt-workspace-barrier"
            val printCall = async {
                setup.repository.printRemote(setup.jobId, attemptId) {
                    beforeSendEntered.complete(Unit)
                    releaseBeforeSend.await()
                }
            }

            beforeSendEntered.await()
            database.pandaryDao().upsertSetting(
                SettingEntity(ACTIVE_WORKSPACE_KEY, SECOND_WORKSPACE_ID),
            )
            releaseBeforeSend.complete(Unit)
            val failure = runCatching { printCall.await() }.exceptionOrNull()

            assertNonRetryableAdmissionFailure(failure)
            assertEquals(0, setup.channelFactory.openCalls)
            val attempt = database.printingDao().getPrintAttempt(WORKSPACE_ID, attemptId)
            val job = database.printingDao().getPrintJob(WORKSPACE_ID, setup.jobId)
            assertEquals("failed", attempt?.state)
            assertEquals(attemptId, attempt?.id)
            assertEquals(0, attempt?.bytesSent)
            assertEquals(setup.jobId, job?.id)
            assertEquals("needs_attention", job?.state)
            assertNull(database.printingDao().getPrintAttempt(SECOND_WORKSPACE_ID, attemptId))
        }
    }

    @Test
    fun profileChangeDuringBeforeSendStopsBeforeOpeningAChannel() = runBlocking {
        supervisorScope {
            val setup = createPhysicalSetup()
            val beforeSendEntered = CompletableDeferred<Unit>()
            val releaseBeforeSend = CompletableDeferred<Unit>()
            val attemptId = "attempt-profile-barrier"
            val printCall = async {
                setup.repository.printRemote(setup.jobId, attemptId) {
                    beforeSendEntered.complete(Unit)
                    releaseBeforeSend.await()
                }
            }

            beforeSendEntered.await()
            val loadedProfile = requireNotNull(
                database.printingDao().getPrinterProfile(WORKSPACE_ID, setup.profileId),
            )
            database.printingDao().upsertPrinterProfile(
                loadedProfile.copy(
                    settingOverridesJson = "{\"density\":5}",
                    version = loadedProfile.version + 1,
                    updatedAt = System.currentTimeMillis(),
                ),
            )
            releaseBeforeSend.complete(Unit)
            val failure = runCatching { printCall.await() }.exceptionOrNull()

            assertNonRetryableAdmissionFailure(failure)
            assertEquals(0, setup.channelFactory.openCalls)
            assertTrue(setup.driver.requestedDensities.isEmpty())
            val attempt = database.printingDao().getPrintAttempt(WORKSPACE_ID, attemptId)
            val job = database.printingDao().getPrintJob(WORKSPACE_ID, setup.jobId)
            assertEquals("failed", attempt?.state)
            assertEquals(0, attempt?.bytesSent)
            assertEquals("needs_attention", job?.state)
            val storedProfile = requireNotNull(
                database.printingDao().getPrinterProfile(WORKSPACE_ID, setup.profileId),
            )
            assertEquals(5, density(storedProfile.settingOverridesJson))
        }
    }

    @Test
    fun unchangedProfileAtBeforeSendBarrierAllowsPrint() = runBlocking {
        val setup = createPhysicalSetup()
        val beforeSendEntered = CompletableDeferred<Unit>()
        val releaseBeforeSend = CompletableDeferred<Unit>()
        val attemptId = "attempt-unchanged-profile-barrier"
        val printCall = async {
            setup.repository.printRemote(setup.jobId, attemptId) {
                beforeSendEntered.complete(Unit)
                releaseBeforeSend.await()
            }
        }

        beforeSendEntered.await()
        releaseBeforeSend.complete(Unit)
        printCall.await()

        assertEquals(1, setup.channelFactory.openCalls)
        assertEquals(listOf(2), setup.driver.requestedDensities)
        assertEquals(
            "printed",
            database.printingDao()
                .getPrintJob(WORKSPACE_ID, setup.jobId)?.state,
        )
    }

    @Test
    fun bindingChangeDuringBeforeSendStopsBeforeOpeningAChannel() = runBlocking {
        supervisorScope {
            val setup = createPhysicalSetup()
            val beforeSendEntered = CompletableDeferred<Unit>()
            val releaseBeforeSend = CompletableDeferred<Unit>()
            val attemptId = "attempt-binding-barrier"
            val printCall = async {
                setup.repository.printRemote(setup.jobId, attemptId) {
                    beforeSendEntered.complete(Unit)
                    releaseBeforeSend.await()
                }
            }

            beforeSendEntered.await()
            val capturedBinding = requireNotNull(
                database.printingDao().getPrinterBindingForProfile(WORKSPACE_ID, setup.profileId),
            )
            database.printingDao().upsertPrinterBinding(
                capturedBinding.copy(
                    deviceAddress = "00:11:22:33:44:66",
                    updatedAt = System.currentTimeMillis(),
                ),
            )
            releaseBeforeSend.complete(Unit)
            val failure = runCatching { printCall.await() }.exceptionOrNull()

            assertNonRetryableAdmissionFailure(failure)
            assertEquals(0, setup.channelFactory.openCalls)
            assertTrue(setup.driver.requestedDensities.isEmpty())
            assertEquals(
                "failed",
                database.printingDao()
                    .getPrintAttempt(WORKSPACE_ID, attemptId)?.state,
            )
            assertEquals(
                0,
                database.printingDao()
                    .getPrintAttempt(WORKSPACE_ID, attemptId)?.bytesSent,
            )
        }
    }

    @Test
    fun frozenModelMismatchFailsBeforeOpeningChannel() = runBlocking {
        val setup = createPhysicalSetup()
        val job = requireNotNull(
            database.printingDao().getPrintJob(WORKSPACE_ID, setup.jobId),
        )
        val snapshot = PrinterJson.format.parseToJsonElement(job.profileSnapshotJson).jsonObject
        val mismatchedSnapshot = JsonObject(
            snapshot + ("catalog_model_key" to JsonPrimitive("niimbot_b1")),
        )
        database.printingDao().upsertPrintJob(
            job.copy(profileSnapshotJson = mismatchedSnapshot.toString()),
        )
        val attemptId = "attempt-frozen-model-mismatch"

        val failure = runCatching {
            setup.repository.printRemote(setup.jobId, attemptId) {}
        }.exceptionOrNull()

        assertNonRetryableAdmissionFailure(failure)
        assertEquals(0, setup.channelFactory.openCalls)
        assertTrue(setup.driver.requestedDensities.isEmpty())
        val attempt = database.printingDao().getPrintAttempt(WORKSPACE_ID, attemptId)
        val updatedJob = database.printingDao().getPrintJob(WORKSPACE_ID, setup.jobId)
        assertEquals("failed", attempt?.state)
        assertEquals("print_failed", attempt?.errorCode)
        assertEquals(0, attempt?.bytesSent)
        assertEquals("needs_attention", updatedJob?.state)
        assertEquals("print_failed", updatedJob?.lastErrorCode)
    }

    @Test
    fun profileChangeDuringPhysicalPrintIsPreservedBySuccessBookkeeping() = runBlocking {
        val printEntered = CompletableDeferred<Unit>()
        val releasePrint = CompletableDeferred<Unit>()
        val setup = createPhysicalSetup(
            RecordingPhysicalDriver {
                printEntered.complete(Unit)
                releasePrint.await()
            },
        )
        val attemptId = "attempt-profile-change-in-flight"
        val printCall = async {
            setup.repository.printRemote(setup.jobId, attemptId) {}
        }

        printEntered.await()
        val inFlightProfile = requireNotNull(
            database.printingDao().getPrinterProfile(WORKSPACE_ID, setup.profileId),
        )
        database.printingDao().upsertPrinterProfile(
            inFlightProfile.copy(
                settingOverridesJson = "{\"density\":5}",
                version = inFlightProfile.version + 1,
                updatedAt = System.currentTimeMillis(),
            ),
        )
        releasePrint.complete(Unit)
        printCall.await()

        assertEquals(listOf(2), setup.driver.requestedDensities)
        assertEquals(
            "printed",
            database.printingDao()
                .getPrintJob(WORKSPACE_ID, setup.jobId)?.state,
        )
        val storedProfile = requireNotNull(
            database.printingDao().getPrinterProfile(WORKSPACE_ID, setup.profileId),
        )
        assertEquals(5, density(storedProfile.settingOverridesJson))
    }

    @Test
    fun cancellationAfterSendingBytesStillPublishesUnknownOutcome() = runBlocking {
        supervisorScope {
            val bytesWritten = CompletableDeferred<Unit>()
            val neverReleased = CompletableDeferred<Unit>()
            val setup = createPhysicalSetup(
                RecordingPhysicalDriver {
                    bytesWritten.complete(Unit)
                    neverReleased.await()
                },
            )
            val attemptId = "attempt-cancel-after-send"
            val printCall = async {
                setup.repository.printRemote(setup.jobId, attemptId) {}
            }

            bytesWritten.await()
            printCall.cancel(CancellationException("cancel after send"))
            printCall.join()

            val attempt = database.printingDao().getPrintAttempt(WORKSPACE_ID, attemptId)
            assertEquals("outcome_unknown", attempt?.state)
            assertEquals(4, attempt?.bytesSent)
            assertEquals("unknown", attempt?.completionConfidence)
            assertEquals(
                "outcome_unknown",
                database.printingDao()
                    .getPrintJob(WORKSPACE_ID, setup.jobId)?.state,
            )
        }
    }

    @Test
    fun cancellationDuringPositiveFailurePublicationCannotEraseUnknownOutcome() = runBlocking {
        val bytesWritten = CompletableDeferred<Unit>()
        val releaseFailure = CompletableDeferred<Unit>()
        val setup = createPhysicalSetup(
            RecordingPhysicalDriver(
                afterWrite = {
                    bytesWritten.complete(Unit)
                    withContext(NonCancellable) { releaseFailure.await() }
                },
                failure = IOException("driver failed after sending bytes"),
            ),
        )
        val attemptId = "attempt-cancel-during-positive-failure-publication"

        supervisorScope {
            val printCall = async {
                setup.repository.printRemote(setup.jobId, attemptId) {}
            }
            bytesWritten.await()
            printCall.cancel(CancellationException("cancel during failure publication"))
            releaseFailure.complete(Unit)
            printCall.join()
        }

        val attempt = database.printingDao().getPrintAttempt(WORKSPACE_ID, attemptId)
        val job = database.printingDao().getPrintJob(WORKSPACE_ID, setup.jobId)
        assertEquals("outcome_unknown", attempt?.state)
        assertEquals(4, attempt?.bytesSent)
        assertEquals("unknown", attempt?.completionConfidence)
        assertEquals("outcome_unknown", job?.state)
    }

    @Test
    fun zeroBytePhysicalCancellationPropagatesBeforeFailurePublication() = runBlocking {
        val setup = createPhysicalSetup()
        val cancellation = CancellationException("cancel before physical bytes")
        val attemptId = "attempt-zero-byte-cancel"

        val failure = runCatching {
            setup.repository.printRemote(setup.jobId, attemptId) { throw cancellation }
        }.exceptionOrNull()

        assertSame(cancellation, failure)
        assertEquals(0, setup.channelFactory.openCalls)
        assertEquals(
            "started",
            database.printingDao().getPrintAttempt(WORKSPACE_ID, attemptId)?.state,
        )
        assertEquals(
            "connecting",
            database.printingDao().getPrintJob(WORKSPACE_ID, setup.jobId)?.state,
        )
    }

    @Test
    fun cancelledZeroByteFailurePublicationRethrowsCancellationWithOriginalIoSuppressed() =
        runBlocking {
            val setup = createPhysicalSetup()
            val beforeSendEntered = CompletableDeferred<Unit>()
            val releaseFailure = CompletableDeferred<Unit>()
            val originalFailure = IOException("before-send preparation failed")
            val cancellation = CancellationException("cancel zero-byte failure publication")
            val attemptId = "attempt-cancel-during-zero-byte-publication"

            supervisorScope {
                val printCall = async {
                    setup.repository.printRemote(setup.jobId, attemptId) {
                        beforeSendEntered.complete(Unit)
                        try {
                            withContext(NonCancellable) { releaseFailure.await() }
                        } catch (_: CancellationException) {
                            // Preserve the ordinary I/O error while the parent job is cancelled.
                        }
                        throw originalFailure
                    }
                }
                beforeSendEntered.await()
                printCall.cancel(cancellation)
                releaseFailure.complete(Unit)
                printCall.join()

                val publicationFailure = runCatching { printCall.await() }.exceptionOrNull()
                assertTrue(publicationFailure is CancellationException)
                assertTrue(publicationFailure?.suppressed?.any { it === originalFailure } == true)
            }
        }

    @Test
    fun testLabelsAlwaysPrintOneCopyRegardlessOfPolicyDefault() = runBlocking {
        repository.ensureInitialized()
        val profileId = repository.saveSimulatedProfile(
            displayName = "Copies B1",
            modelKey = "niimbot_b1",
            mediaKey = "niimbot_pre_cut_niimbot_b1_b21_50x30mm",
        )
        val printingDao = database.printingDao()

        printingDao.upsertPrintSetting(WORKSPACE_ID, "printing_policy_copies", "3")
        val copiedJob = requireNotNull(
            printingDao.getPrintJob(WORKSPACE_ID, repository.queueTest(profileId)),
        )
        assertEquals(1, copiedJob.copies)

        printingDao.upsertPrintSetting(WORKSPACE_ID, "printing_policy_copies", "500")
        val clampedJob = requireNotNull(
            printingDao.getPrintJob(WORKSPACE_ID, repository.queueTest(profileId)),
        )
        assertEquals(1, clampedJob.copies)
    }

    @Test
    fun waitingJobsKeepTheirCopiesWhenRoutedToANewProfile() = runBlocking {
        val printingDao = database.printingDao()
        database.pandaryDao().upsertLocation(
            LocationEntity(
                id = "location-waiting-copies",
                workspaceId = WORKSPACE_ID,
                parentId = null,
                parentScope = "",
                name = "Shelf",
                normalizedName = "shelf",
                kind = "shelf",
                markerStrategy = "PrintLabel",
                shortCode = "",
                createdAt = 1L,
            ),
        )
        printingDao.upsertPrintSetting(WORKSPACE_ID, "printing_policy_copies", "3")
        repository.ensureInitialized()
        val waiting = printingDao.getWaitingPrintJobs(WORKSPACE_ID).single()
        printingDao.upsertPrintJob(waiting.copy(copies = 4))

        repository.saveSimulatedProfile(
            displayName = "Routed B1",
            modelKey = "niimbot_b1",
            mediaKey = "niimbot_pre_cut_niimbot_b1_b21_50x30mm",
        )

        val routed = requireNotNull(printingDao.getPrintJob(WORKSPACE_ID, waiting.id))
        assertEquals("queued", routed.state)
        assertEquals(4, routed.copies)
    }

    @Test
    fun reprintKeepsTheOriginalJobCopyCount() = runBlocking {
        repository.ensureInitialized()
        val profileId = repository.saveSimulatedProfile(
            displayName = "Reprint B1",
            modelKey = "niimbot_b1",
            mediaKey = "niimbot_pre_cut_niimbot_b1_b21_50x30mm",
        )
        val printingDao = database.printingDao()
        val originalId = repository.queueTest(profileId)
        val original = requireNotNull(printingDao.getPrintJob(WORKSPACE_ID, originalId))
        printingDao.upsertPrintJob(original.copy(copies = 4, state = "printed"))
        printingDao.upsertPrintSetting(WORKSPACE_ID, "printing_policy_copies", "7")

        val reprintId = repository.requeueForReprint(originalId)

        val reprint = requireNotNull(printingDao.getPrintJob(WORKSPACE_ID, reprintId))
        assertEquals(4, reprint.copies)
    }

    @Test
    fun malformedServerTemplateIsSkippedAndReportedWithoutBreakingSnapshot() = runBlocking {
        val context = ApplicationProvider.getApplicationContext<android.content.Context>()
        val reported = mutableListOf<String>()
        val reportingRepository = PrintingRepository(
            database = database,
            catalogueStore = PrinterCatalogueStore(context),
            onTemplateDecodeError = { template, _ ->
                reported += "${template.stableKey} r${template.revision}"
            },
        )
        reportingRepository.ensureInitialized()
        val brokenProfileId = reportingRepository.saveSimulatedProfile(
            displayName = "Broken template printer",
            modelKey = "niimbot_b1",
            mediaKey = "niimbot_pre_cut_niimbot_b1_b21_50x30mm",
        )
        val healthyProfileId = reportingRepository.saveSimulatedProfile(
            displayName = "Healthy template printer",
            modelKey = "niimbot_d110",
            mediaKey = "niimbot_pre_cut_niimbot_40x12mm",
        )
        val printingDao = database.printingDao()
        val brokenProfile = requireNotNull(
            printingDao.getPrinterProfile(WORKSPACE_ID, brokenProfileId),
        )
        val healthyProfile = requireNotNull(
            printingDao.getPrinterProfile(WORKSPACE_ID, healthyProfileId),
        )
        val goodSpecification = LabelTemplateSpecification(
            layout = "compact",
            marginsMm = 3.0,
        )
        printingDao.upsertLabelTemplate(
            LabelTemplateEntity(
                id = "broken-template",
                workspaceId = WORKSPACE_ID,
                stableKey = "broken",
                revision = 1,
                displayName = "Broken",
                layoutFamily = "adaptive",
                specificationJson = "{not-json",
                lifecycleState = "active",
                syncState = "Synced",
                createdAt = 1L,
            ),
        )
        printingDao.upsertLabelTemplate(
            LabelTemplateEntity(
                id = "healthy-template",
                workspaceId = WORKSPACE_ID,
                stableKey = "custom",
                revision = 2,
                displayName = "Custom",
                layoutFamily = "compact",
                specificationJson = PrinterJson.format.encodeToString(goodSpecification),
                lifecycleState = "active",
                syncState = "Synced",
                createdAt = 1L,
            ),
        )
        printingDao.upsertPrinterProfile(
            brokenProfile.copy(defaultTemplateKey = "broken", defaultTemplateRevision = 1),
        )
        printingDao.upsertPrinterProfile(
            healthyProfile.copy(defaultTemplateKey = "custom", defaultTemplateRevision = 2),
        )

        val snapshot = reportingRepository.observeSnapshot().first()

        assertEquals(2, snapshot.profiles.size)
        assertEquals(
            LabelTemplateSpecification(),
            snapshot.profiles.single { it.id == brokenProfileId }.template,
        )
        assertEquals(
            goodSpecification,
            snapshot.profiles.single { it.id == healthyProfileId }.template,
        )
        assertEquals(listOf("broken r1"), reported.distinct())
    }

    @Test
    fun manualPrintTimeoutBeforeAnyByteEndsInRetryableNeedsAttentionState() = runBlocking {
        val timeout = runCatching {
            withTimeout(1) { awaitCancellation() }
        }.exceptionOrNull() as TimeoutCancellationException
        val setup = createPhysicalSetup(
            RecordingPhysicalDriver(failure = timeout, writesBeforeFailure = false),
        )

        val failure = runCatching { setup.repository.print(setup.jobId) }.exceptionOrNull()

        assertTrue(failure is PrinterExecutionException)
        val executionFailure = failure as PrinterExecutionException
        assertEquals(0, executionFailure.bytesSent)
        assertTrue(executionFailure.retryable)
        assertEquals(AutoLabelPrinter.UNREACHABLE, executionFailure.message)
        val job = requireNotNull(
            database.printingDao().getPrintJob(WORKSPACE_ID, setup.jobId),
        )
        val attempt = requireNotNull(
            database.printingDao().getPrintAttemptsForJob(WORKSPACE_ID, setup.jobId)
                .maxByOrNull { it.sequence },
        )
        assertEquals("needs_attention", job.state)
        assertEquals("print_failed", job.lastErrorCode)
        assertEquals(AutoLabelPrinter.UNREACHABLE, job.lastErrorDetail)
        assertEquals("failed", attempt.state)
        assertEquals("print_failed", attempt.errorCode)
        assertEquals(0, attempt.bytesSent)
        assertEquals(AutoLabelPrinter.UNREACHABLE, attempt.errorDetail)
        assertEquals(1, setup.channelFactory.openCalls)
    }

    @Test
    fun manualPrintWriteTimeoutAfterBytesStaysOutcomeUnknown() = runBlocking {
        val timeout = runCatching {
            withTimeout(1) { awaitCancellation() }
        }.exceptionOrNull() as TimeoutCancellationException
        val setup = createPhysicalSetup(
            RecordingPhysicalDriver(failure = timeout, writesBeforeFailure = true),
        )

        val failure = runCatching { setup.repository.print(setup.jobId) }.exceptionOrNull()

        assertTrue(failure is PrinterExecutionException)
        val executionFailure = failure as PrinterExecutionException
        assertEquals(4, executionFailure.bytesSent)
        assertFalse(executionFailure.retryable)
        val job = requireNotNull(
            database.printingDao().getPrintJob(WORKSPACE_ID, setup.jobId),
        )
        val attempt = requireNotNull(
            database.printingDao().getPrintAttemptsForJob(WORKSPACE_ID, setup.jobId)
                .maxByOrNull { it.sequence },
        )
        assertEquals("outcome_unknown", job.state)
        assertEquals("print_outcome_unknown", job.lastErrorCode)
        assertTrue(
            job.lastErrorDetail?.contains("Confirm the physical label before reprinting.") == true,
        )
        assertEquals("outcome_unknown", attempt.state)
        assertEquals("print_outcome_unknown", attempt.errorCode)
        assertEquals("unknown", attempt.completionConfidence)
        assertEquals(4, attempt.bytesSent)
    }

    @Test
    fun drainerLeavesALiveInProcessPrintAlone() = runBlocking {
        val context = ApplicationProvider.getApplicationContext<android.content.Context>()
        val sessionStore = SecureSessionStore(context)
        val entered = CompletableDeferred<Unit>()
        val release = CompletableDeferred<Unit>()
        try {
            sessionStore.save(storedSession(OWNER_ACCOUNT_ID, OWNER_DEVICE_ID))
            val setup = createPhysicalSetup(
                RecordingPhysicalDriver(
                    afterWrite = {
                        entered.complete(Unit)
                        release.await()
                    },
                ),
            )
            val printingDao = database.printingDao()
            printingDao.upsertPrintSetting(
                WORKSPACE_ID,
                printAgentSettingBaseKey(
                    SERVER_INSTANCE_ID,
                    WORKSPACE_ID,
                    OWNER_ACCOUNT_ID,
                ),
                "0198ca25-1111-7000-8000-000000000099",
            )
            val queued = requireNotNull(
                printingDao.getPrintJob(WORKSPACE_ID, setup.jobId),
            )
            val leaseToken = "7199192c-9787-4735-b289-ed7691cb446e"
            printingDao.upsertPrintJob(
                queued.copy(
                    serverId = setup.jobId,
                    leaseToken = leaseToken,
                    leaseExpiresAt = System.currentTimeMillis() + 300_000,
                ),
            )
            val api = object : PrinterQueueApi {
                override suspend fun heartbeatAgent(agentId: String) = RemotePrintAgent(
                    id = agentId,
                    deviceId = OWNER_DEVICE_ID,
                    displayName = "Test agent",
                    catalogRevision = "test",
                    supportedDriverKeys = listOf("niimbot"),
                    capabilities = JsonObject(emptyMap()),
                    status = "online",
                    lastSeenAt = "2026-08-04T10:00:00Z",
                    revokedAt = null,
                    createdAt = "2026-08-04T09:00:00Z",
                    updatedAt = "2026-08-04T10:00:00Z",
                )

                override suspend fun claimJobs(
                    agentId: String,
                    request: PrintJobClaimRequest,
                ): List<RemoteClaimedPrintJob> = emptyList()

                override suspend fun startAttempt(
                    jobId: String,
                    request: PrintAttemptStartRequest,
                ): RemotePrintAttempt = error("The drainer must not start the live print.")

                override suspend fun transitionAttempt(
                    jobId: String,
                    attemptId: String,
                    request: PrintAttemptTransitionRequest,
                ): RemotePrintJob = error("The drainer must not transition the live print.")

                override suspend fun finishAttempt(
                    jobId: String,
                    attemptId: String,
                    request: PrintAttemptFinishRequest,
                ): RemotePrintJob = error("The drainer must not finish the live print.")
            }
            val drainer = PrinterQueueDrainer(
                database = database,
                printExecutor = setup.repository,
                sessionStore = sessionStore,
                sessionManager = MobileSessionManager(sessionStore),
                apiFactory = { api },
            )
            val print = async { setup.repository.print(setup.jobId) }
            try {
                entered.await()
                assertEquals(
                    "connecting",
                    printingDao.getPrintJob(WORKSPACE_ID, setup.jobId)?.state,
                )

                val result = drainer.drainAvailable()

                assertEquals(
                    "connecting",
                    printingDao.getPrintJob(WORKSPACE_ID, setup.jobId)?.state,
                )
                assertEquals(0, result.processedJobs)
                assertNull(result.lastError)
            } finally {
                release.complete(Unit)
            }
            print.await()
            assertEquals(
                "printed",
                printingDao.getPrintJob(WORKSPACE_ID, setup.jobId)?.state,
            )
        } finally {
            release.complete(Unit)
            sessionStore.clear()
        }
    }

    @Test
    fun d11PreviewKeepsPhysicalOrientationWithoutChangingThePrinterRaster() = runBlocking {
        repository.ensureInitialized()
        val profileId = repository.saveSimulatedProfile(
            displayName = "Test D11",
            modelKey = "niimbot_d110",
            mediaKey = "niimbot_pre_cut_niimbot_40x12mm",
        )

        val rendered = repository.renderPreview(profileId)

        assertEquals(96, rendered.bitmap.width)
        assertEquals(320, rendered.bitmap.height)
        assertEquals(320, rendered.previewBitmap.width)
        assertEquals(96, rendered.previewBitmap.height)
    }

    @Test
    fun d11CatalogueContainsTheOfficialRectangularStockUnion() {
        val model = repository.catalogue.models.single { it.key == "niimbot_d110" }
        val dimensions = repository.catalogue.mediaPresets
            .filter { it.key in model.mediaPresetKeys }
            .map { it.widthMm to it.heightMm }
            .toSet()

        assertEquals(
            setOf(
                22.0 to 12.0,
                30.0 to 12.0,
                40.0 to 12.0,
                75.0 to 12.0,
                109.0 to 12.5,
                25.0 to 14.0,
                28.0 to 14.0,
                30.0 to 14.0,
                40.0 to 14.0,
                50.0 to 14.0,
                60.0 to 14.0,
                30.0 to 15.0,
                50.0 to 15.0,
            ),
            dimensions,
        )
        val tested = repository.catalogue.mediaPresets.single {
            it.key == "niimbot_pre_cut_niimbot_40x12mm"
        }
        assertEquals(
            "physically_verified",
            tested.validationByModel.getValue("niimbot_d110").status,
        )
    }

    @Test
    fun associationInspectionIsPersistedWithoutSendingPrintData() = runBlocking {
        val context = ApplicationProvider.getApplicationContext<android.content.Context>()
        val report = PrinterBluetoothReport(
            transport = "ble",
            deviceName = "B1",
            deviceAddress = "00:11:22:33:44:55",
            bondState = 10,
            deviceType = 2,
            services = listOf(
                PrinterBluetoothService(
                    uuid = "e7810a71-73ae-499d-8c15-faa9aef0c3f2",
                    type = 0,
                    characteristics = emptyList(),
                ),
            ),
            fingerprint = "safe-discovery-fingerprint",
            inspectedAt = 1234L,
        )
        val inspector = object : PrinterBluetoothInspector {
            override suspend fun inspect(transport: String, address: String) = report
        }
        val testRepository = PrintingRepository(
            database = database,
            catalogueStore = PrinterCatalogueStore(context),
            bluetoothInspector = inspector,
        )
        testRepository.ensureInitialized()
        val bindingId = testRepository.rememberPrinterAssociation(
            profileId = null,
            candidate = PrinterAssociationCandidate(
                transport = "ble",
                deviceAddress = report.deviceAddress,
                displayName = report.deviceName,
                associationId = 7,
                bondState = report.bondState,
            ),
        )

        testRepository.inspectPrinterBinding(bindingId)

        val stored = database.printingDao().getPrinterBinding(WORKSPACE_ID, bindingId)
        assertEquals("inspected", stored?.inspectionStatus)
        assertEquals(
            report.fingerprint,
            stored?.let {
                PrinterJson.format.decodeFromString<PrinterBluetoothReport>(
                    it.diagnosticJson!!,
                ).fingerprint
            },
        )
        assertTrue(stored?.candidateModelKeysJson?.contains("niimbot_b1") == true)

        testRepository.forgetPrinterBinding(bindingId)
        assertEquals(null, database.printingDao().getPrinterBinding(WORKSPACE_ID, bindingId))
    }

    @Test
    fun canonicalItemLabelIsDurableWithoutInventingALocalPlace() = runBlocking {
        repository.ensureInitialized()
        val workspaceId = WORKSPACE_ID
        val nodeId = "0198ca25-1111-7000-8000-000000000002"
        val detail = RemoteNodeDetail(
            id = nodeId,
            parentId = null,
            kind = RemoteNodeKind("item", "Item"),
            provisionalName = "Bluetooth printer",
            description = null,
            recordState = "ready",
            version = 4,
            properties = buildJsonObject {},
            createdAt = "2026-08-13T10:00:00Z",
            updatedAt = "2026-08-13T10:00:00Z",
            archivedAt = null,
        )
        database.pandaryDao().upsertSetting(SettingEntity(ACTIVE_WORKSPACE_KEY, workspaceId))
        database.pandaryDao().upsertSyncedNode(
            SyncedNodeEntity(
                id = nodeId,
                workspaceId = workspaceId,
                parentId = null,
                kindKey = "item",
                title = detail.provisionalName,
                recordState = "ready",
                version = 4,
                detailJson = PrinterJson.format.encodeToString(detail),
                updatedAt = 1L,
            ),
        )

        val first = repository.queueLabelForCanonicalNode(nodeId)
        val second = repository.queueLabelForCanonicalNode(nodeId)

        assertTrue(first.bindingQueued)
        assertTrue(!second.bindingQueued)
        assertEquals(first.labelId, second.labelId)
        assertTrue(first.jobId != second.jobId)
        assertEquals(nodeId, database.printingDao().getLabel(workspaceId, first.labelId)?.nodeId)
        assertEquals(null, database.pandaryDao().getLocation(nodeId))
        val bindOperations = database.pandaryDao().observeOutbox(workspaceId).first()
            .filter { it.operation == OutboxOperation.BindLabel.name }
        assertEquals(1, bindOperations.size)
        assertEquals(nodeId, bindOperations.single().aggregateId)
        assertEquals(
            first.humanCode,
            database.printingDao().getPrintJob(workspaceId, first.jobId)?.let { job ->
                PrinterJson.format.decodeFromString<LabelDocument>(
                    job.documentSnapshotJson,
                ).humanCode
            },
        )
    }

    @Test
    fun printerProfilesJobsDefaultsAndAgentsNeverCrossWorkspaceBoundaries() = runBlocking {
        repository.ensureInitialized()
        val profileId = repository.saveSimulatedProfile(
            displayName = "Workspace A printer",
            modelKey = "niimbot_b1",
            mediaKey = "niimbot_pre_cut_niimbot_b1_b21_50x30mm",
        )
        val jobId = repository.queueTest(profileId)
        val printingDao = database.printingDao()
        val agentA = requireNotNull(
            printingDao.getPrintSetting(WORKSPACE_ID, "printing_local_agent_id"),
        ).value

        database.pandaryDao().upsertSetting(
            SettingEntity(ACTIVE_WORKSPACE_KEY, SECOND_WORKSPACE_ID),
        )
        repository.ensureInitialized()

        assertEquals(null, printingDao.getPrinterProfile(SECOND_WORKSPACE_ID, profileId))
        assertEquals(null, printingDao.getPrintJob(SECOND_WORKSPACE_ID, jobId))
        assertEquals(
            null,
            printingDao.getPrintSetting(SECOND_WORKSPACE_ID, "printing_default_profile_id"),
        )
        val agentB = requireNotNull(
            printingDao.getPrintSetting(SECOND_WORKSPACE_ID, "printing_local_agent_id"),
        ).value
        assertTrue(agentA != agentB)
        assertTrue(printingDao.getPrinterProfile(WORKSPACE_ID, profileId) != null)
        assertTrue(printingDao.getPrintJob(WORKSPACE_ID, jobId) != null)
    }

    @Test
    fun printAgentsAreScopedByAccountAndUseCanonicalServerDevices() = runBlocking {
        val context = ApplicationProvider.getApplicationContext<android.content.Context>()
        val sessionStore = SecureSessionStore(context)
        try {
            val scopedRepository = PrintingRepository(
                database = database,
                catalogueStore = PrinterCatalogueStore(context),
                sessionStore = sessionStore,
            )
            sessionStore.save(storedSession(OWNER_ACCOUNT_ID, OWNER_DEVICE_ID))
            scopedRepository.ensureInitialized()
            val ownerKey = printAgentSettingBaseKey(
                SERVER_INSTANCE_ID,
                WORKSPACE_ID,
                OWNER_ACCOUNT_ID,
            )
            val ownerAgentId = requireNotNull(
                database.printingDao().getPrintSetting(WORKSPACE_ID, ownerKey),
            ).value

            sessionStore.save(storedSession(MEMBER_ACCOUNT_ID, MEMBER_DEVICE_ID))
            scopedRepository.ensureInitialized()
            val memberKey = printAgentSettingBaseKey(
                SERVER_INSTANCE_ID,
                WORKSPACE_ID,
                MEMBER_ACCOUNT_ID,
            )
            val memberAgentId = requireNotNull(
                database.printingDao().getPrintSetting(WORKSPACE_ID, memberKey),
            ).value

            assertTrue(ownerAgentId != memberAgentId)
            assertEquals(
                OWNER_DEVICE_ID,
                database.printingDao().getPrintAgent(WORKSPACE_ID, ownerAgentId)?.deviceId,
            )
            assertEquals(
                MEMBER_DEVICE_ID,
                database.printingDao().getPrintAgent(WORKSPACE_ID, memberAgentId)?.deviceId,
            )
        } finally {
            sessionStore.clear()
        }
    }

    @Test
    fun incompleteAuthenticatedAuthorityNeverFallsBackToLegacyAgentKey() = runBlocking {
        val context = ApplicationProvider.getApplicationContext<android.content.Context>()
        val sessionStore = SecureSessionStore(context)
        try {
            sessionStore.save(
                storedSession(OWNER_ACCOUNT_ID, OWNER_DEVICE_ID).copy(serverInstanceId = null),
            )
            val scopedRepository = PrintingRepository(
                database = database,
                catalogueStore = PrinterCatalogueStore(context),
                sessionStore = sessionStore,
            )

            val failure = runCatching { scopedRepository.ensureInitialized() }.exceptionOrNull()

            assertTrue(failure is IllegalArgumentException)
            assertEquals(
                null,
                database.printingDao().getPrintSetting(
                    WORKSPACE_ID,
                    "printing_local_agent_id",
                ),
            )
        } finally {
            sessionStore.clear()
        }
    }

    @Test
    fun initializationWithoutAnActiveWorkspaceFailsClosedInsteadOfSeedingFutureWorkspaceData() =
        runBlocking {
            val context = ApplicationProvider.getApplicationContext<android.content.Context>()
            val unscopedDatabase = Room.inMemoryDatabaseBuilder(
                context,
                PandaryDatabase::class.java,
            ).allowMainThreadQueries().build()
            try {
                val unscopedRepository = PrintingRepository(
                    unscopedDatabase,
                    PrinterCatalogueStore(context),
                )

                unscopedRepository.ensureInitialized()

                val printingDao = unscopedDatabase.printingDao()
                assertTrue(printingDao.getPrinterProfiles(WORKSPACE_ID).isEmpty())
                assertEquals(
                    null,
                    printingDao.getPrintSetting(WORKSPACE_ID, "printing_local_agent_id"),
                )
                assertTrue(
                    printingDao.getInstallationPrintDeviceId()?.isNotBlank() == true,
                )
            } finally {
                unscopedDatabase.close()
            }
        }

    private suspend fun createPhysicalSetup(
        driver: RecordingPhysicalDriver = RecordingPhysicalDriver(),
    ): PhysicalSetup {
        val context = ApplicationProvider.getApplicationContext<android.content.Context>()
        val channel = CountingPhysicalChannel()
        val channelFactory = CountingPhysicalChannelFactory(channel)
        val report = physicalReport()
        val inspector = object : PrinterBluetoothInspector {
            override suspend fun inspect(transport: String, address: String) = report
        }
        val coordinator = PhysicalPrintCoordinator(
            channelFactory = channelFactory,
            driverRegistry = PrinterDriverRegistry(listOf(driver)),
        )
        val physicalRepository = PrintingRepository(
            database = database,
            catalogueStore = PrinterCatalogueStore(context),
            bluetoothInspector = inspector,
            physicalPrintCoordinator = coordinator,
        )
        physicalRepository.ensureInitialized()
        val profileId = physicalRepository.saveSimulatedProfile(
            displayName = "Test D11",
            modelKey = "niimbot_d110",
            mediaKey = "niimbot_pre_cut_niimbot_40x12mm",
        )
        val bindingId = physicalRepository.rememberPrinterAssociation(
            profileId = profileId,
            candidate = PrinterAssociationCandidate(
                transport = "ble",
                deviceAddress = report.deviceAddress,
                displayName = report.deviceName,
                associationId = 1,
                bondState = report.bondState,
            ),
        )
        physicalRepository.inspectPrinterBinding(bindingId)
        physicalRepository.assignPrinterBinding(bindingId, profileId)
        val profile = requireNotNull(
            database.printingDao().getPrinterProfile(WORKSPACE_ID, profileId),
        )
        database.printingDao().upsertPrinterProfile(
            profile.copy(settingOverridesJson = "{\"density\":2}"),
        )
        val jobId = physicalRepository.queueTest(profileId)
        return PhysicalSetup(
            repository = physicalRepository,
            jobId = jobId,
            profileId = profileId,
            channelFactory = channelFactory,
            driver = driver,
        )
    }

    private fun density(settingOverridesJson: String): Int? = PrinterJson.format
        .parseToJsonElement(settingOverridesJson)
        .jsonObject["density"]
        ?.jsonPrimitive
        ?.intOrNull

    private fun assertNonRetryableAdmissionFailure(failure: Throwable?) {
        assertTrue(failure is PrinterExecutionException)
        val executionFailure = failure as PrinterExecutionException
        assertEquals(0, executionFailure.bytesSent)
        assertTrue(!executionFailure.retryable)
    }

    private data class PhysicalSetup(
        val repository: PrintingRepository,
        val jobId: String,
        val profileId: String,
        val channelFactory: CountingPhysicalChannelFactory,
        val driver: RecordingPhysicalDriver,
    )

    private class RecordingPhysicalDriver(
        private val failure: Throwable? = null,
        private val writesBeforeFailure: Boolean = true,
        private val afterWrite: suspend () -> Unit = {},
    ) : PrinterDriver {
        override val key = "niimbot"
        override val version = "test"
        val requestedDensities = mutableListOf<Int?>()

        override suspend fun print(
            channel: PrinterChannel,
            request: PrinterDriverRequest,
        ): PrinterDriverResult {
            requestedDensities += request.density
            if (writesBeforeFailure || failure == null) {
                channel.write(byteArrayOf(1, 2, 3, 4))
            }
            try {
                afterWrite()
            } catch (interruption: CancellationException) {
                if (failure == null) throw interruption
            }
            failure?.let { throw it }
            return PrinterDriverResult(completionConfidence = "confirmed")
        }
    }

    private class CountingPhysicalChannelFactory(private val channel: CountingPhysicalChannel) :
        PrinterChannelFactory {
        var openCalls = 0
            private set

        override suspend fun open(address: String, endpoint: PrinterEndpoint): PrinterChannel {
            openCalls += 1
            return channel
        }
    }

    private class CountingPhysicalChannel : PrinterChannel {
        override var bytesSent: Int = 0
            private set
        override val negotiatedMtu = 185

        override suspend fun write(data: ByteArray) {
            bytesSent += data.size
        }

        override suspend fun receive(timeoutMillis: Long): ByteArray? = null

        override suspend fun close() = Unit
    }

    private companion object {
        const val WORKSPACE_ID = "0198ca25-1111-7000-8000-000000000001"
        const val SECOND_WORKSPACE_ID = "0198ca25-1111-7000-8000-000000000002"
        const val SERVER_INSTANCE_ID = "0198ca25-1111-7000-8000-000000000003"
        const val OWNER_ACCOUNT_ID = "0198ca25-1111-7000-8000-000000000004"
        const val MEMBER_ACCOUNT_ID = "0198ca25-1111-7000-8000-000000000005"
        const val OWNER_DEVICE_ID = "0198ca25-1111-7000-8000-000000000006"
        const val MEMBER_DEVICE_ID = "0198ca25-1111-7000-8000-000000000007"

        fun physicalReport() = PrinterBluetoothReport(
            transport = "ble",
            deviceName = "D11",
            deviceAddress = "00:11:22:33:44:55",
            bondState = 10,
            deviceType = 2,
            services = listOf(
                PrinterBluetoothService(
                    uuid = "e7810a71-73ae-499d-8c15-faa9aef0c3f2",
                    type = 0,
                    characteristics = listOf(
                        PrinterBluetoothCharacteristic(
                            uuid = "bef8d6c9-9c21-4c9e-b632-bd58c1009f9f",
                            properties = listOf("read", "write_without_response", "notify"),
                            descriptorUuids = listOf(
                                "00002902-0000-1000-8000-00805f9b34fb",
                            ),
                        ),
                    ),
                ),
            ),
            fingerprint = "990ec01c513995a04e99a7bc66800d9d2f723d2c71d4692ee2874cd8597259a9",
            inspectedAt = 1,
        )

        fun storedSession(accountId: String, deviceId: String) = StoredServerSession(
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
    }
}

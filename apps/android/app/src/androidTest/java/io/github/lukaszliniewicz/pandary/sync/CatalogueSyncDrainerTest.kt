package io.github.lukaszliniewicz.pandary.sync

import android.content.Context
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import io.github.lukaszliniewicz.pandary.data.ACTIVE_SESSION_GENERATION
import io.github.lukaszliniewicz.pandary.data.ACTIVE_WORKSPACE_KEY
import io.github.lukaszliniewicz.pandary.data.PandaryRepository
import io.github.lukaszliniewicz.pandary.data.availableImageMediaIds
import io.github.lukaszliniewicz.pandary.data.canonicalQuantity
import io.github.lukaszliniewicz.pandary.data.collectionAuthorityKey
import io.github.lukaszliniewicz.pandary.data.local.OutboxEntity
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import io.github.lukaszliniewicz.pandary.data.local.SettingEntity
import io.github.lukaszliniewicz.pandary.data.local.SyncedNodeEntity
import io.github.lukaszliniewicz.pandary.data.placeCoverIntentKey
import io.github.lukaszliniewicz.pandary.data.toEntity
import io.github.lukaszliniewicz.pandary.domain.CaptureDraft
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CaptureProcessingTiming
import io.github.lukaszliniewicz.pandary.domain.LeftAs
import io.github.lukaszliniewicz.pandary.domain.Loan
import io.github.lukaszliniewicz.pandary.domain.LocationKind
import io.github.lukaszliniewicz.pandary.domain.MarkerStrategy
import io.github.lukaszliniewicz.pandary.domain.NewLocationRequest
import io.github.lukaszliniewicz.pandary.domain.NodeKindDefinition
import io.github.lukaszliniewicz.pandary.domain.OutboxOperation
import io.github.lukaszliniewicz.pandary.domain.PandaryIdentity
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import java.io.File
import java.io.IOException
import java.math.BigDecimal
import java.security.MessageDigest
import java.time.LocalDate
import java.util.UUID
import java.util.concurrent.atomic.AtomicInteger
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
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
class CatalogueSyncDrainerTest {
    private lateinit var context: Context
    private lateinit var database: PandaryDatabase
    private lateinit var repository: PandaryRepository
    private lateinit var sessionStore: SecureSessionStore
    private lateinit var collectionAuthority: String

    @Before
    fun setUp() {
        context = ApplicationProvider.getApplicationContext()
        database = Room.inMemoryDatabaseBuilder(context, PandaryDatabase::class.java)
            .allowMainThreadQueries()
            .build()
        repository = PandaryRepository(database)
        sessionStore = SecureSessionStore(context).also { store ->
            store.clear()
            val session = StoredServerSession(
                serverUrl = "https://pandary.example.test",
                accessToken = "access",
                expiresAt = System.currentTimeMillis() + 3_600_000,
                accountEmail = "phone@example.test",
                workspaceName = "Garage",
                accountId = ACCOUNT_ID,
                workspaceId = WORKSPACE_ID,
                deviceId = DEVICE_ID,
            )
            collectionAuthority = session.collectionAuthorityKey()
            store.save(session)
        }
    }

    @After
    fun tearDown() {
        sessionStore.clear()
        database.close()
    }

    /** This phone has synced before, so nothing is left to decide about the place it started with. */
    private suspend fun meetTheHousehold() {
        repository.activateWorkspace(WORKSPACE_ID)
        assertTrue(repository.settleFirstPlace(WORKSPACE_ID, sawEverything = true))
    }

    private fun cursorKey(): String = catalogueSyncCursorKey(WORKSPACE_ID, collectionAuthority)

    @Test
    fun successfulSupplementProcessRefreshCannotPublishAfterAuthorityChangesDuringGet() =
        runBlocking {
            assertSupplementProcessRefreshAuthorityBoundary(conflictRefreshStatus = null)
        }

    @Test
    fun supplementalProcessConflictRefreshCannotPublishAfterAuthorityChangesDuringGet() =
        runBlocking {
            assertSupplementProcessRefreshAuthorityBoundary(conflictRefreshStatus = 200)
        }

    @Test
    fun supplementalProcessConflict404CannotPublishMissingMarkerAfterAuthorityChangesDuringGet() =
        runBlocking {
            assertSupplementProcessRefreshAuthorityBoundary(conflictRefreshStatus = 404)
        }

    private suspend fun assertSupplementProcessRefreshAuthorityBoundary(
        conflictRefreshStatus: Int?,
    ) {
        val dao = database.pandaryDao()
        repository.activateWorkspace(WORKSPACE_ID, collectionAuthority)
        val home = requireNotNull(repository.observeSnapshot().first().currentLocation)
        val target = capturedRemoteNode(PROCESS_NODE_ID, PROCESS_OBSERVATION_ID)
        dao.upsertSyncedNode(target.toEntity())
        val server = FakeCatalogueApi().also { it.nodes[PROCESS_NODE_ID] = target }
        val capture = repository.saveCapture(
            CaptureDraft(
                id = repository.allocateCaptureId(),
                locationId = home.id,
                mode = CaptureMode.Write,
                textNote = "retained supplemental source",
                targetNodeId = PROCESS_NODE_ID,
                targetAuthorityKey = collectionAuthority,
            ),
        )
        drainer(server).drainAvailable(maxPullPages = 0)
        val append = dao.observeOutbox(WORKSPACE_ID).first().single {
            it.operation == OutboxOperation.AppendObservation.name
        }
        assertEquals(SyncState.Synced.name, append.state)
        val process = dao.observeOutbox(WORKSPACE_ID).first().single {
            it.operation == OutboxOperation.ProcessNode.name
        }
        val beforeRefresh = requireNotNull(dao.getSyncedNode(WORKSPACE_ID, PROCESS_NODE_ID))
        server.nodes[PROCESS_NODE_ID] = requireNotNull(server.nodes[PROCESS_NODE_ID]).copy(
            version = beforeRefresh.version + 100,
            provisionalName = "Response from the old account",
            collectionMembershipVersion = 3,
            collections = listOf(
                RemoteNodeCollection(
                    id = "0198ca25-1111-7000-8000-000000000099",
                    displayName = "Old account collection",
                    revision = 1,
                ),
            ),
        )
        if (conflictRefreshStatus != null) {
            server.forcedProcessError = PandaryApiException(409, "Processing conflict")
        }
        var replacementAuthority: String? = null
        server.beforeNextNodeResponse = {
            val replacement = requireNotNull(sessionStore.load()).copy(
                accountId = "0198ca25-1111-7000-8000-000000000098",
            )
            sessionStore.save(replacement)
            replacementAuthority = replacement.collectionAuthorityKey()
            repository.activateWorkspace(WORKSPACE_ID, requireNotNull(replacementAuthority))
            if (conflictRefreshStatus == 404) server.missingNodeIds += PROCESS_NODE_ID
        }

        val result = drainer(server).drainAvailable(maxPullPages = 0)

        assertTrue(result.error.orEmpty().contains("active account changed"))
        assertEquals(beforeRefresh, dao.getSyncedNode(WORKSPACE_ID, PROCESS_NODE_ID))
        assertTrue(
            dao.getNodeCollectionMemberships(
                requireNotNull(replacementAuthority),
                WORKSPACE_ID,
                PROCESS_NODE_ID,
            ).isEmpty(),
        )
        assertTrue(
            dao.getNodeCollectionMemberships(
                collectionAuthority,
                WORKSPACE_ID,
                PROCESS_NODE_ID,
            ).isEmpty(),
        )
        assertEquals(SyncState.Synced.name, requireNotNull(dao.getOutbox(append.id)).state)
        assertEquals(
            "retained supplemental source",
            requireNotNull(dao.getCapture(capture.id)).textNote,
        )
        assertEquals(SyncState.Synced.name, requireNotNull(dao.getCapture(capture.id)).syncState)
        assertEquals(1, server.appendRequests.size)
        assertEquals(SyncState.Retrying.name, requireNotNull(dao.getOutbox(process.id)).state)
        // A successful process acknowledgement is durable before the later detail GET.
        // Conflict refreshes must not fabricate that acknowledgement.
        val runs = dao.observeProcessingRuns(WORKSPACE_ID).first()
        if (conflictRefreshStatus == null) {
            assertEquals(process.id, runs.single().sourceOperationId)
        } else {
            assertTrue(runs.isEmpty())
        }
    }

    @Test
    fun supplementUploadsFirstThenReconcilesLostAppendResponseWithoutDuplicateOrRetargeting() =
        runBlocking {
            val dao = database.pandaryDao()
            repository.activateWorkspace(WORKSPACE_ID, collectionAuthority)
            val home = requireNotNull(repository.observeSnapshot().first().currentLocation)
            val target = capturedRemoteNode(PROCESS_NODE_ID, PROCESS_OBSERVATION_ID)
            dao.upsertSyncedNode(target.toEntity())
            val server = FakeCatalogueApi().also {
                // Concurrent edits must not conflict or replace the target.
                it.nodes[PROCESS_NODE_ID] =
                    target.copy(version = 20, provisionalName = "Concurrent edit")
                it.loseNextAppendResponse = true
            }
            val photo = File.createTempFile("supplement", ".jpg", context.cacheDir).apply {
                writeText("photo bytes")
            }
            val audio = File.createTempFile("supplement", ".m4a", context.cacheDir).apply {
                writeText("audio bytes")
            }
            try {
                val capture = repository.saveCapture(
                    CaptureDraft(
                        id = repository.allocateCaptureId(),
                        locationId = home.id,
                        mode = CaptureMode.SnapAndSpeak,
                        textNote = "  raw note  ",
                        photoPaths = listOf(photo.absolutePath),
                        audioPath = audio.absolutePath,
                        targetNodeId = PROCESS_NODE_ID,
                        targetAuthorityKey = collectionAuthority,
                    ),
                )
                val append = dao.observeOutbox(WORKSPACE_ID).first().single {
                    it.operation == OutboxOperation.AppendObservation.name
                }
                val body: AppendObservationOperationPayload = PrinterJson.format.decodeFromString(
                    append.payloadJson,
                )
                repeat(3) { drainer(server).drainAvailable(maxPullPages = 0) }
                assertEquals(2, server.uploadRequests.size)
                assertTrue(server.uploadRequests.all { it.ingestionEntryId == null })
                assertEquals(1, server.appendRequests.size)
                assertTrue(server.processRequests.isEmpty())
                val retrying = requireNotNull(dao.getOutbox(append.id))
                assertEquals(SyncState.Retrying.name, retrying.state)
                val frozen = PrinterJson.format.decodeFromString<AppendObservationOperationPayload>(
                    retrying.payloadJson,
                )
                assertEquals(body.mediaUploadIds, requireNotNull(frozen.request).mediaAssetIds)
                dao.requeueOutboxWithPayload(append.id, retrying.payloadJson, 0L)
                drainer(server).drainAvailable(maxPullPages = 0)
                drainer(server).drainAvailable(maxPullPages = 0)
                assertEquals(1, server.appendRequests.size)
                assertEquals(1, server.processRequests.size)
                assertEquals(body.observationId, server.processRequests.single().observationId)
                assertEquals(
                    SyncState.Synced.name,
                    requireNotNull(dao.getCapture(capture.id)).syncState,
                )
                assertEquals(
                    21,
                    requireNotNull(dao.getSyncedNode(WORKSPACE_ID, PROCESS_NODE_ID)).version,
                )
                assertNull(dao.getSyncedNode(WORKSPACE_ID, capture.id))
                assertEquals(2, requireNotNull(server.nodes[PROCESS_NODE_ID]).observations.size)
                assertTrue(server.ingestionRequests.isEmpty())
                assertEquals(
                    setOf(photo.absolutePath, audio.absolutePath),
                    repository.referencedCaptureMediaPaths(),
                )
                assertTrue(photo.exists() && audio.exists())
            } finally {
                photo.delete()
                audio.delete()
            }
        }

    @Test
    fun placePhotoBecomesTheCoverOnceItsAppendIsAcknowledged() = runBlocking {
        val dao = database.pandaryDao()
        repository.activateWorkspace(WORKSPACE_ID, collectionAuthority)
        val home = requireNotNull(repository.observeSnapshot().first().currentLocation)
        val target = capturedRemoteNode(PROCESS_NODE_ID, PROCESS_OBSERVATION_ID)
        dao.upsertSyncedNode(target.toEntity())
        val server = FakeCatalogueApi().also {
            it.nodes[PROCESS_NODE_ID] = target
            it.appendMediaMimeType = "image/jpeg"
        }
        repository.requestPlaceCover(PROCESS_NODE_ID)
        val outside = File.createTempFile("outside", ".jpg", context.cacheDir).apply {
            writeText("outside")
        }
        val inside = File.createTempFile("inside", ".jpg", context.cacheDir).apply {
            writeText("inside")
        }
        try {
            repository.saveCapture(
                CaptureDraft(
                    id = repository.allocateCaptureId(),
                    locationId = home.id,
                    mode = CaptureMode.Snap,
                    photoPaths = listOf(outside.absolutePath, inside.absolutePath),
                    targetNodeId = PROCESS_NODE_ID,
                    targetAuthorityKey = collectionAuthority,
                ),
            )
            repeat(4) { drainer(server).drainAvailable(maxPullPages = 0) }

            val append = server.appendRequests.single()
            val node = requireNotNull(server.nodes[PROCESS_NODE_ID])
            assertEquals(append.mediaAssetIds.first(), node.representativeMediaId)
            assertEquals("manual", node.representativeMediaSource)
            assertEquals(1, server.representativeMediaOperationIds.size)
            assertNull(dao.getSetting(placeCoverIntentKey(WORKSPACE_ID, PROCESS_NODE_ID)))
        } finally {
            outside.delete()
            inside.delete()
        }
    }

    @Test
    fun ordinaryAddedEvidenceLeavesTheCoverAlone() = runBlocking {
        val dao = database.pandaryDao()
        repository.activateWorkspace(WORKSPACE_ID, collectionAuthority)
        val home = requireNotNull(repository.observeSnapshot().first().currentLocation)
        val target = capturedRemoteNode(PROCESS_NODE_ID, PROCESS_OBSERVATION_ID)
        dao.upsertSyncedNode(target.toEntity())
        val server = FakeCatalogueApi().also {
            it.nodes[PROCESS_NODE_ID] = target
            it.appendMediaMimeType = "image/jpeg"
        }
        val photo = File.createTempFile("evidence", ".jpg", context.cacheDir).apply {
            writeText("evidence")
        }
        try {
            repository.saveCapture(
                CaptureDraft(
                    id = repository.allocateCaptureId(),
                    locationId = home.id,
                    mode = CaptureMode.Snap,
                    photoPaths = listOf(photo.absolutePath),
                    targetNodeId = PROCESS_NODE_ID,
                    targetAuthorityKey = collectionAuthority,
                ),
            )
            repeat(3) { drainer(server).drainAvailable(maxPullPages = 0) }

            assertEquals(1, server.appendRequests.size)
            assertTrue(server.representativeMediaOperationIds.isEmpty())
        } finally {
            photo.delete()
        }
    }

    @Test
    fun sameTargetOfflineTextSupplementsDeliverIndependentlyAndProcessingFailureCannotRedeliver() =
        runBlocking {
            val dao = database.pandaryDao()
            repository.activateWorkspace(WORKSPACE_ID, collectionAuthority)
            val home = requireNotNull(repository.observeSnapshot().first().currentLocation)
            val target = capturedRemoteNode(PROCESS_NODE_ID, PROCESS_OBSERVATION_ID)
            dao.upsertSyncedNode(target.toEntity())
            val server = FakeCatalogueApi().also {
                it.nodes[PROCESS_NODE_ID] = target
                it.forcedProcessError = PandaryApiException(422, "Processing unavailable")
            }
            repeat(2) { index ->
                repository.saveCapture(
                    CaptureDraft(
                        id = repository.allocateCaptureId(),
                        locationId = home.id,
                        mode = CaptureMode.Write,
                        textNote = "source $index",
                        targetNodeId = PROCESS_NODE_ID,
                        targetAuthorityKey = collectionAuthority,
                    ),
                )
            }
            drainer(server).drainAvailable(maxPullPages = 0)
            repeat(3) { drainer(server).drainAvailable(maxPullPages = 0) }
            assertEquals(2, server.appendRequests.size)
            assertEquals(3, requireNotNull(server.nodes[PROCESS_NODE_ID]).observations.size)
            assertTrue(server.uploadRequests.isEmpty())
            assertTrue(
                dao.observeCaptures(WORKSPACE_ID).first().all {
                    it.syncState ==
                        SyncState.Synced.name
                },
            )
            assertTrue(
                dao.observeOutbox(WORKSPACE_ID).first().filter {
                    it.operation == OutboxOperation.AppendObservation.name
                }.all { it.state == SyncState.Synced.name },
            )
            assertTrue(
                dao.observeOutbox(WORKSPACE_ID).first().filter {
                    it.operation == OutboxOperation.ProcessNode.name
                }.all { it.state == SyncState.Failed.name },
            )
        }

    @Test
    fun absentAppendEndpointRetainsTextAndDoesNotScheduleProcessingWhenLater() = runBlocking {
        val dao = database.pandaryDao()
        repository.activateWorkspace(WORKSPACE_ID, collectionAuthority)
        val home = requireNotNull(repository.observeSnapshot().first().currentLocation)
        val target = capturedRemoteNode(PROCESS_NODE_ID, PROCESS_OBSERVATION_ID)
        dao.upsertSyncedNode(target.toEntity())
        val server = FakeCatalogueApi().also {
            it.nodes[PROCESS_NODE_ID] = target
            it.forcedAppendError = PandaryApiException(404, "Unknown route")
        }
        val capture = repository.saveCapture(
            CaptureDraft(
                id = repository.allocateCaptureId(),
                locationId = home.id,
                mode = CaptureMode.Write,
                textNote = "retained original",
                targetNodeId = PROCESS_NODE_ID,
                targetAuthorityKey = collectionAuthority,
                processingTiming = CaptureProcessingTiming.Later,
            ),
        )
        drainer(server).drainAvailable(maxPullPages = 0)
        val operation = dao.observeOutbox(WORKSPACE_ID).first().single {
            it.aggregateId ==
                capture.id
        }
        assertEquals(SyncState.Failed.name, operation.state)
        assertEquals("append_observation_unavailable", operation.errorCode)
        assertEquals(
            "This record is unavailable, or the server needs an update. " +
                "Your added evidence is kept on this phone.",
            operation.lastError,
        )
        assertEquals("retained original", requireNotNull(dao.getCapture(capture.id)).textNote)
        assertTrue(server.processRequests.isEmpty())
    }

    @Test
    fun switchedAuthorityHoldsSupplementUploadsAndAppendEvenForSameWorkspace() = runBlocking {
        val dao = database.pandaryDao()
        repository.activateWorkspace(WORKSPACE_ID, collectionAuthority)
        val home = requireNotNull(repository.observeSnapshot().first().currentLocation)
        val target = capturedRemoteNode(PROCESS_NODE_ID, PROCESS_OBSERVATION_ID)
        dao.upsertSyncedNode(target.toEntity())
        val photo = File.createTempFile("held-supplement", ".jpg", context.cacheDir).apply {
            writeText("private evidence")
        }
        try {
            repository.saveCapture(
                CaptureDraft(
                    id = repository.allocateCaptureId(),
                    locationId = home.id,
                    mode = CaptureMode.Snap,
                    photoPaths = listOf(photo.absolutePath),
                    targetNodeId = PROCESS_NODE_ID,
                    targetAuthorityKey = collectionAuthority,
                ),
            )
            val session = requireNotNull(
                sessionStore.load(),
            ).copy(accountId = UUID.randomUUID().toString())
            sessionStore.save(session)
            val server = FakeCatalogueApi().also { it.nodes[PROCESS_NODE_ID] = target }
            drainer(server).drainAvailable(maxPullPages = 0)
            assertTrue(server.uploadRequests.isEmpty())
            assertTrue(server.appendRequests.isEmpty())
            assertTrue(server.processRequests.isEmpty())
            assertTrue(photo.exists())
        } finally {
            photo.delete()
        }
    }

    @Test
    fun cancellationWhileObtainingActiveSessionPropagatesBeforeCatalogueApiWork() {
        val cancellation = CancellationException("cancel active session refresh")
        val current = requireNotNull(sessionStore.load())
        sessionStore.save(
            current.copy(
                expiresAt = 0L,
                refreshToken = "refresh",
                refreshExpiresAt = System.currentTimeMillis() + 60_000L,
            ),
        )
        val authApi = object : MobileAuthenticationApi {
            override suspend fun refresh(request: MobileRefreshRequest): MobileAuthResponse =
                throw cancellation
        }
        var catalogueApiCalls = 0
        val manager = MobileSessionManager(sessionStore, apiFactory = { authApi })
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            manager,
            apiFactory = {
                catalogueApiCalls += 1
                error("Catalogue API must not be created before session refresh completes")
            },
        )

        val failure = runBlocking { runCatching { drainer.drainAvailable() }.exceptionOrNull() }

        assertSame(cancellation, failure)
        assertEquals(0, catalogueApiCalls)
    }

    @Test
    fun cancellationDuringPullPreservesOpaqueCursorAndAcceptedRecord() {
        val node = editableRemoteNode(RECOVERY_NODE_ID, "Accepted detail").toEntity()
        val opaqueCursor = "server:cursor/opaque+value"
        val cancellation = CancellationException("cancel changes GET")
        runBlocking {
            repository.activateWorkspace(WORKSPACE_ID)
            database.pandaryDao().upsertSyncedNode(node)
            database.pandaryDao().upsertSetting(SettingEntity(cursorKey(), opaqueCursor))
        }
        val server = FakeCatalogueApi(changesFailure = cancellation)

        val failure = runBlocking {
            runCatching { drainer(server).drainAvailable(maxOperations = 0) }.exceptionOrNull()
        }

        assertSame(cancellation, failure)
        runBlocking {
            assertEquals(opaqueCursor, database.pandaryDao().getSetting(cursorKey())?.value)
            assertEquals(node, database.pandaryDao().getSyncedNode(WORKSPACE_ID, node.id))
        }
    }

    @Test
    fun aHouseholdWithPlacesDoesNotGetTheUnusedPlaceOfANewPhone() = runBlocking {
        repository.ensureInitialized()
        val server = FakeCatalogueApi()
        val house = server.putExisting("Our house", isContainer = true)
        server.publishChanges(server.putExisting("Lamp", isContainer = false), house)

        repeat(2) { assertNull(drainer(server).drainAvailable().error) }

        assertEquals(emptyList<Any>(), server.createdNodeRequests)
        val snapshot = repository.observeSnapshot().first()
        assertEquals(listOf("Our house"), snapshot.places.map { it.name })
        assertEquals(house.entityId, snapshot.currentCaptureDestination?.id)
        assertEquals(emptyList<Any>(), snapshot.outbox)
    }

    @Test
    fun withSeveralPlacesTheHouseholdsNewPhoneAsksForOne() = runBlocking {
        repository.ensureInitialized()
        val server = FakeCatalogueApi()
        server.publishChanges(
            server.putExisting("Flat", isContainer = true),
            server.putExisting("Workshop", isContainer = true),
        )

        drainer(server).drainAvailable()

        val snapshot = repository.observeSnapshot().first()
        assertEquals(listOf("Flat", "Workshop"), snapshot.places.map { it.name })
        assertNull(snapshot.currentCaptureDestination)
    }

    @Test
    fun aPlaceWithSomethingInItStaysWhenThePhoneMeetsTheHousehold() = runBlocking {
        repository.ensureInitialized()
        val home = repository.observeSnapshot().first().currentLocation!!
        repository.saveCapture(
            CaptureDraft(
                id = repository.allocateCaptureId(),
                locationId = home.id,
                mode = CaptureMode.Write,
                textNote = "Written down before there was a server",
            ),
        )
        val server = FakeCatalogueApi()
        server.publishChanges(server.putExisting("Our house", isContainer = true))

        repeat(3) { drainer(server).drainAvailable() }

        assertTrue(home.id in server.nodes)
        assertEquals(1, server.ingestionRequests.size)
        assertEquals(home.id, repository.observeSnapshot().first().currentLocation?.id)
    }

    @Test
    fun whatIsInAPlaceIsSentEvenWhileTheHouseholdCannotBeRead() = runBlocking {
        repository.ensureInitialized()
        val home = repository.observeSnapshot().first().currentLocation!!
        repository.saveCapture(
            CaptureDraft(
                id = repository.allocateCaptureId(),
                locationId = home.id,
                mode = CaptureMode.Write,
                textNote = "A wrench",
            ),
        )
        val server = FakeCatalogueApi(changesFailure = PandaryApiException(500, "Out of order"))

        repeat(2) { drainer(server).drainAvailable() }

        assertTrue(home.id in server.nodes)
        assertEquals(1, server.ingestionRequests.size)
    }

    @Test
    fun thePhoneDecidesOnlyWhenItKnowsEveryPlace() = runBlocking {
        repository.ensureInitialized()
        val server = FakeCatalogueApi()
        server.publishChangePages(
            listOf(server.putExisting("Flat", isContainer = true)),
            listOf(server.putExisting("Workshop", isContainer = true)),
        )

        repeat(2) { drainer(server).drainAvailable(maxPullPages = 1) }

        val snapshot = repository.observeSnapshot().first()
        assertEquals(listOf("Flat", "Workshop"), snapshot.places.map { it.name })
        assertNull(snapshot.currentCaptureDestination)
        assertEquals(emptyList<Any>(), server.createdNodeRequests)
    }

    @Test
    fun anEmptyHouseholdGetsThePlaceOnceItHasBeenSeenWhole() = runBlocking {
        repository.ensureInitialized()
        val home = repository.observeSnapshot().first().currentLocation!!
        val server = FakeCatalogueApi()
        server.publishChangePages(
            listOf(server.putExisting("Lamp", isContainer = false)),
            listOf(server.putExisting("Vase", isContainer = false)),
        )

        drainer(server).drainAvailable(maxPullPages = 1)
        assertFalse(home.id in server.nodes)
        drainer(server).drainAvailable(maxPullPages = 1)

        assertTrue(home.id in server.nodes)
        assertEquals(home.id, repository.observeSnapshot().first().currentLocation?.id)
    }

    @Test
    fun metadataThenBytesConvergeWithoutDuplicateSideEffects() = runBlocking {
        repository.ensureInitialized()
        val home = repository.observeSnapshot().first().currentLocation!!
        val photo = File(context.cacheDir, "sync-evidence.jpg").apply {
            writeBytes(byteArrayOf(0xff.toByte(), 0xd8.toByte(), 0xff.toByte(), 1, 2, 3, 4))
        }
        val captureId = repository.allocateCaptureId()
        repository.saveCapture(
            CaptureDraft(
                id = captureId,
                locationId = home.id,
                mode = CaptureMode.SnapAndWrite,
                textNote = "A wrench; classify it",
                photoPaths = listOf(photo.absolutePath),
            ),
        )
        val server = FakeCatalogueApi()
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = { server },
        )

        repeat(5) { drainer.drainAvailable() }

        val snapshot = repository.observeSnapshot().first()
        assertTrue(snapshot.outbox.all { it.state == SyncState.Synced })
        assertEquals(2, server.nodes.size)
        assertEquals(1, server.ingestionOperations.size)
        assertEquals(1, server.uploadedHashes.size)
        assertEquals(sha256(photo.readBytes()), server.uploadedHashes.single())
        val captureRequest = server.ingestionRequests.single()
        assertEquals("default", captureRequest.processingIntent)
        assertEquals(null, captureRequest.processingProfileRevisionId)
        assertEquals(captureId, captureRequest.entries.single().nodeId)
        assertEquals("A wrench; classify it", captureRequest.title)
        assertEquals("A wrench; classify it", captureRequest.entries.single().provisionalName)
        assertEquals(1, captureRequest.entries.single().expectedUploadCount)
        assertEquals(
            captureRequest.entries.single().id,
            server.uploadRequests.single().ingestionEntryId,
        )

        val captureOperation = snapshot.outbox.single {
            it.aggregateId == captureId &&
                it.operation.name == "CreateObservation"
        }
        database.pandaryDao().deferOperation(
            captureOperation.id,
            SyncState.Pending.name,
            System.currentTimeMillis(),
            null,
            null,
        )
        drainer.drainAvailable()

        assertEquals(1, server.ingestionOperations.size)
        assertEquals(2, server.nodes.size)
        photo.delete()
        Unit
    }

    @Test
    fun fiftyOfflineObservationsSurviveRestartOutagesAndFullReplay() = runBlocking {
        database.close()
        val databaseName = "pandary-fifty-observation-chaos"
        context.deleteDatabase(databaseName)
        database = Room.databaseBuilder(context, PandaryDatabase::class.java, databaseName)
            .allowMainThreadQueries()
            .build()
        repository = PandaryRepository(database)
        repository.ensureInitialized()
        val home = repository.observeSnapshot().first().currentLocation!!
        val files = mutableListOf<File>()
        val expectedHashes = mutableSetOf<String>()
        repeat(50) { index ->
            val photo = File(context.filesDir, "pandary-chaos-$index.jpg").apply {
                writeBytes(
                    byteArrayOf(0xff.toByte(), 0xd8.toByte(), 0xff.toByte(), index.toByte()) +
                        "pandary-$index".encodeToByteArray(),
                )
            }
            files += photo
            expectedHashes += sha256(photo.readBytes())
            repository.saveCapture(
                CaptureDraft(
                    id = repository.allocateCaptureId(),
                    locationId = home.id,
                    mode = CaptureMode.SnapAndWrite,
                    textNote = "Offline object $index",
                    photoPaths = listOf(photo.absolutePath),
                    quantity = (index % 4) + 1,
                ),
            )
        }
        assertEquals(50, repository.observeSnapshot().first().captures.size)

        // Closing and reopening the file database approximates process death after
        // capture but before the first network response.
        database.close()
        database = Room.databaseBuilder(context, PandaryDatabase::class.java, databaseName)
            .allowMainThreadQueries()
            .build()
        repository = PandaryRepository(database)
        assertEquals(50, repository.observeSnapshot().first().captures.size)

        var clock = System.currentTimeMillis()
        val server = FakeCatalogueApi(simulateLostResponses = true)
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = { server },
            now = { clock },
        )
        var rounds = 0
        while (repository.observeSnapshot().first().pendingCount > 0 && rounds < 120) {
            drainer.drainAvailable(maxOperations = 10)
            clock += 60 * 60_000L
            rounds += 1
        }

        var snapshot = repository.observeSnapshot().first()
        assertEquals(0, snapshot.pendingCount)
        assertEquals(51, server.nodes.size)
        assertEquals(50, server.ingestionOperations.size)
        assertEquals(50, server.uploadedHashes.size)
        assertEquals(expectedHashes, server.uploadedHashes.toSet())
        assertTrue(server.lostResponseCount > 0)

        // Force a representative full-response replay after convergence. The fake
        // server behaves like the real idempotent endpoints and returns prior results.
        snapshot.outbox.take(20).forEach { operation ->
            database.pandaryDao().deferOperation(
                operation.id,
                SyncState.Pending.name,
                clock,
                null,
                null,
            )
        }
        repeat(10) {
            drainer.drainAvailable(maxOperations = 10)
            clock += 60 * 60_000L
        }
        snapshot = repository.observeSnapshot().first()
        assertEquals(0, snapshot.pendingCount)
        assertEquals(51, server.nodes.size)
        assertEquals(50, server.ingestionOperations.size)
        assertEquals(50, server.uploadedHashes.size)

        files.forEach(File::delete)
        database.close()
        context.deleteDatabase(databaseName)
        database = Room.inMemoryDatabaseBuilder(context, PandaryDatabase::class.java)
            .allowMainThreadQueries()
            .build()
        repository = PandaryRepository(database)
        Unit
    }

    @Test
    fun canonicalWebEditAndCatalogueFactsPullIntoRoomWithTheOpaqueCursor() = runBlocking {
        repository.ensureInitialized()
        val home = repository.observeSnapshot().first().currentLocation!!
        val server = FakeCatalogueApi()
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = { server },
        )
        drainer.drainAvailable()
        server.publishWebEdit(home.id, "Renamed on the web")

        val result = drainer.drainAvailable()

        val snapshot = repository.observeSnapshot().first()
        assertEquals(1, result.pulled)
        assertEquals("Renamed on the web", snapshot.locations.single().name)
        assertEquals("Renamed on the web", snapshot.syncedNodes.single().title)
        assertEquals(
            "accepted colour",
            snapshot.syncedNodes.single().facts.single { it.key == "colour" }.value,
        )
        assertEquals(listOf("ABCDE-FGHIJ-X"), snapshot.syncedNodes.single().labels)
        assertEquals("updated", snapshot.recentSyncActivity.single().operation)
        val stored = requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, home.id))
        assertTrue("accepted colour" in stored.detailJson)
        assertTrue("label-token" in stored.detailJson)
    }

    @Test
    fun authoritativeDeleteHidesTheProjectionKeepsOnlyReceiptMetadataAndReconcilesOutbox() =
        runBlocking {
            val nodeId = PandaryIdentity.newUuidV7().toString()
            database.pandaryDao().upsertSyncedNode(liveSyncedNode(nodeId, version = 1))
            val unsent =
                nodeEditOperation("delete-unsent", nodeId, SyncState.Pending, attemptCount = 0)
            val attempted =
                nodeEditOperation("delete-attempted", nodeId, SyncState.Retrying, attemptCount = 1)
            database.pandaryDao().insertOutbox(unsent)
            database.pandaryDao().insertOutbox(attempted)
            val server = FakeCatalogueApi().also { it.missingNodeIds += nodeId }
            val deletion = deletionChange(nodeId)
            server.publishChanges(deletion)
            val drainer = drainer(server)

            assertEquals(1, drainer.drainAvailable(maxOperations = 0).pulled)
            val tombstone =
                requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, nodeId))
            assertEquals("deleted", tombstone.recordState)
            assertEquals("{}", tombstone.detailJson)
            assertNull(tombstone.title)
            assertEquals(2, tombstone.version)
            assertEquals(2, tombstone.tombstoneDeletionVersion)
            assertTrue(tombstone.tombstoneId != null)
            assertTrue(tombstone.tombstonePurgeAfter!! > requireNotNull(tombstone.deletedAt))
            assertEquals(
                deletion.id,
                database.pandaryDao().getSetting(cursorKey())?.value,
            )
            val unsentAfterDelete = requireNotNull(database.pandaryDao().getOutbox(unsent.id))
            assertEquals(SyncState.Superseded.name, unsentAfterDelete.state)
            assertEquals("node_tombstoned", unsentAfterDelete.errorCode)
            assertEquals(
                SyncState.Retrying.name,
                requireNotNull(database.pandaryDao().getOutbox(attempted.id)).state,
            )

            // A potentially delivered mutation is not blindly discarded: a precise 404
            // reconciles it as server-won without sending a replay that might recreate it.
            server.missingNodeIds += nodeId
            drainer.drainAvailable()
            val attemptedAfterReconcile =
                requireNotNull(database.pandaryDao().getOutbox(attempted.id))
            assertEquals(SyncState.Superseded.name, attemptedAfterReconcile.state)
            assertEquals("node_tombstoned", attemptedAfterReconcile.errorCode)
            assertTrue(server.updateRequests.isEmpty())
        }

    @Test
    fun attemptedMutationBehindMissingMarkerIsNotReplayedWhenExactGetIsLive() = runBlocking {
        val nodeId = PandaryIdentity.newUuidV7().toString()
        database.pandaryDao().upsertSyncedNode(
            liveSyncedNode(nodeId, version = 2).copy(
                parentId = null,
                kindKey = "unknown",
                title = null,
                recordState = "missing",
                representativeMediaId = null,
                detailJson = "{}",
            ),
        )
        val attempted = nodeEditOperation(
            id = "missing-attempted-before-lifecycle-change",
            nodeId = nodeId,
            state = SyncState.Retrying,
            attemptCount = 1,
        )
        database.pandaryDao().insertOutbox(attempted)
        val server = FakeCatalogueApi().also {
            it.putNode(nodeId, version = 3, name = "Restored elsewhere")
        }

        val result = drainer(server).drainAvailable()

        // The first authenticated drain also uploads its bootstrapped Home location.
        assertEquals(1, result.pushed)
        val resolved = requireNotNull(database.pandaryDao().getOutbox(attempted.id))
        assertEquals(SyncState.Superseded.name, resolved.state)
        assertEquals("node_missing", resolved.errorCode)
        assertTrue(server.updateRequests.isEmpty())
        // GET cannot itself restore this marker: only the cursor feed may hydrate it.
        val marker = requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, nodeId))
        assertEquals("missing", marker.recordState)
        assertNull(marker.tombstoneId)
    }

    @Test
    fun pendingMutationForAnOrdinaryLiveNodeStillDeliversNormally() = runBlocking {
        val nodeId = PandaryIdentity.newUuidV7().toString()
        database.pandaryDao().upsertSyncedNode(liveSyncedNode(nodeId, version = 1))
        val pending = nodeEditOperation(
            id = "ordinary-pending-mutation",
            nodeId = nodeId,
            state = SyncState.Pending,
            attemptCount = 0,
        )
        database.pandaryDao().insertOutbox(pending)
        val server = FakeCatalogueApi().also { it.putNode(nodeId, version = 1, name = "Original") }

        val result = drainer(server).drainAvailable()

        // The result includes the bootstrapped Home location and this node update.
        assertEquals(2, result.pushed)
        assertEquals(
            SyncState.Synced.name,
            requireNotNull(database.pandaryDao().getOutbox(pending.id)).state,
        )
        assertEquals(1, server.updateRequests.size)
        assertEquals("Never send", server.updateRequests.single().provisionalName)
    }

    @Test
    fun malformedPresentTombstoneDoesNotPartiallyApplyOrAdvanceTheCursor() = runBlocking {
        val validNodeId = PandaryIdentity.newUuidV7().toString()
        val malformedNodeId = PandaryIdentity.newUuidV7().toString()
        database.pandaryDao().upsertSyncedNode(liveSyncedNode(validNodeId, version = 7))
        database.pandaryDao().upsertSyncedNode(liveSyncedNode(malformedNodeId, version = 7))
        val malformed = deletionChange(malformedNodeId).copy(tombstone = JsonNull)
        val server = FakeCatalogueApi().also {
            it.missingNodeIds += validNodeId
            it.publishChanges(deletionChange(validNodeId), malformed)
        }

        val result = drainer(server).drainAvailable(maxOperations = 0)

        assertTrue(result.error != null)
        val untouched =
            requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, validNodeId))
        assertEquals("ready", untouched.recordState)
        assertEquals("Private cached detail", untouched.title)
        assertNull(untouched.tombstoneId)
        assertNull(database.pandaryDao().getSetting(cursorKey()))
    }

    @Test
    fun authoritativeTombstoneAndCursorSurviveAProcessStyleDatabaseReopen() = runBlocking {
        val databaseName = "pandary-tombstone-reopen"
        database.close()
        context.deleteDatabase(databaseName)
        database = Room.databaseBuilder(context, PandaryDatabase::class.java, databaseName)
            .allowMainThreadQueries()
            .build()
        repository = PandaryRepository(database)
        val nodeId = PandaryIdentity.newUuidV7().toString()
        database.pandaryDao().upsertSyncedNode(liveSyncedNode(nodeId, version = 1))
        val deletion = deletionChange(nodeId)
        val server = FakeCatalogueApi().also {
            it.missingNodeIds += nodeId
            it.publishChanges(deletion)
        }

        assertEquals(1, drainer(server).drainAvailable(maxOperations = 0).pulled)
        database.close()
        database = Room.databaseBuilder(context, PandaryDatabase::class.java, databaseName)
            .allowMainThreadQueries()
            .build()
        repository = PandaryRepository(database)

        val reopened = requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, nodeId))
        assertEquals("deleted", reopened.recordState)
        assertEquals(TOMBSTONE_ID, reopened.tombstoneId)
        assertEquals(2, reopened.tombstoneDeletionVersion)
        assertEquals(2_000L, reopened.tombstonePurgeAfter)
        assertEquals(deletion.id, database.pandaryDao().getSetting(cursorKey())?.value)

        database.close()
        context.deleteDatabase(databaseName)
        database = Room.inMemoryDatabaseBuilder(context, PandaryDatabase::class.java)
            .allowMainThreadQueries()
            .build()
        repository = PandaryRepository(database)
    }

    @Test
    fun restoredReceiptHydratesTheExactCycleAtItsRestorationVersion() = runBlocking {
        meetTheHousehold()
        val nodeId = PandaryIdentity.newUuidV7().toString()
        database.pandaryDao().upsertSyncedNode(activeTombstone(nodeId))
        val attemptedBeforeDeletion = nodeEditOperation(
            id = "restore-attempted-before-delete",
            nodeId = nodeId,
            state = SyncState.Retrying,
            attemptCount = 1,
        )
        database.pandaryDao().insertOutbox(attemptedBeforeDeletion)
        val server = FakeCatalogueApi().also {
            it.putNode(nodeId, version = 3, name = "Restored exactly")
        }
        server.publishChanges(restorationChange(nodeId, restorationVersion = 3))

        assertEquals(1, drainer(server).drainAvailable().pulled)
        val restored = requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, nodeId))
        assertEquals("ready", restored.recordState)
        assertEquals(3, restored.version)
        assertEquals("Restored exactly", restored.title)
        assertNull(restored.deletedAt)
        assertNull(restored.tombstoneId)
        assertEquals(
            SyncState.Superseded.name,
            requireNotNull(database.pandaryDao().getOutbox(attemptedBeforeDeletion.id)).state,
        )
        assertTrue(server.updateRequests.isEmpty())
    }

    @Test
    fun restoredReceiptAcceptsNewerCurrentTruthForTheExactCycle() = runBlocking {
        val nodeId = PandaryIdentity.newUuidV7().toString()
        database.pandaryDao().upsertSyncedNode(activeTombstone(nodeId))
        val server = FakeCatalogueApi().also {
            it.putNode(nodeId, version = 4, name = "Restored later")
        }
        server.publishChanges(restorationChange(nodeId, restorationVersion = 3))

        assertEquals(1, drainer(server).drainAvailable(maxOperations = 0).pulled)
        val restored = requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, nodeId))
        assertEquals("ready", restored.recordState)
        assertEquals(4, restored.version)
        assertEquals("Restored later", restored.title)
        assertNull(restored.deletedAt)
        assertNull(restored.tombstoneId)
        assertNull(restored.tombstoneDeletionVersion)
        assertNull(restored.tombstonePurgeAfter)
    }

    @Test
    fun restoreHydrationFailureKeepsTheExactCycleHiddenAndCursorUntouched() = runBlocking {
        val nodeId = PandaryIdentity.newUuidV7().toString()
        database.pandaryDao().upsertSyncedNode(activeTombstone(nodeId))
        val server = FakeCatalogueApi()
        server.publishChanges(restorationChange(nodeId, restorationVersion = 3))
        val drainer = drainer(server)

        listOf(
            PandaryApiException(409, "Not ready", errorCode = "version_conflict"),
            IOException("offline while hydrating restoration"),
        ).forEach { failure ->
            server.nodeFailure = failure
            val result = drainer.drainAvailable(maxOperations = 0)
            assertTrue(result.error != null)
            val tombstone =
                requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, nodeId))
            assertEquals("deleted", tombstone.recordState)
            assertEquals(TOMBSTONE_ID, tombstone.tombstoneId)
            assertNull(database.pandaryDao().getSetting(cursorKey()))
        }

        // Not found means deleted again since: the tombstone stays and the feed moves on,
        // so a replay of delete, restore, delete cannot wedge the page.
        server.nodeFailure = PandaryApiException(404, "Not found", errorCode = "not_found")
        val gone = drainer.drainAvailable(maxOperations = 0)
        assertNull(gone.error)
        val tombstone = requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, nodeId))
        assertEquals("deleted", tombstone.recordState)
        assertEquals(TOMBSTONE_ID, tombstone.tombstoneId)
        assertTrue(database.pandaryDao().getSetting(cursorKey()) != null)
    }

    @Test
    fun aDeletionAfterAServerRestoreAppliesWhateverThePhonesOwnVersion() = runBlocking {
        // The phone holds v10; the server was restored to an older backup and then
        // deleted the record at v7. Pandary's current record, not the local version, decides.
        val nodeId = PandaryIdentity.newUuidV7().toString()
        database.pandaryDao().upsertSyncedNode(liveSyncedNode(nodeId, version = 10))
        val server = FakeCatalogueApi()
        server.nodeFailure = PandaryApiException(404, "Not found", errorCode = "not_found")
        server.publishChanges(deletionChange(nodeId, deletionVersion = 7))

        val result = drainer(server).drainAvailable(maxOperations = 0)

        assertNull(result.error)
        val node = requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, nodeId))
        assertEquals("deleted", node.recordState)
        assertEquals(7, node.tombstoneDeletionVersion)
    }

    @Test
    fun lowerVersionDifferentOrUnknownRestoreCycleLeavesTheTombstoneAndCursorUntouched() =
        runBlocking {
            val nodeId = PandaryIdentity.newUuidV7().toString()
            database.pandaryDao().upsertSyncedNode(activeTombstone(nodeId))
            val server = FakeCatalogueApi().also { it.putNode(nodeId, version = 2) }
            server.publishChanges(restorationChange(nodeId, restorationVersion = 3))

            val lower = drainer(server).drainAvailable(maxOperations = 0)
            assertTrue(lower.error != null)
            assertEquals(
                "deleted",
                requireNotNull(
                    database.pandaryDao().getSyncedNode(WORKSPACE_ID, nodeId),
                ).recordState,
            )
            assertNull(database.pandaryDao().getSetting(cursorKey()))

            server.putNode(nodeId, version = 3)
            server.publishChanges(
                restorationChange(nodeId, tombstoneId = PandaryIdentity.newUuidV7().toString()),
            )
            val different = drainer(server).drainAvailable(maxOperations = 0)
            assertTrue(different.error != null)
            assertEquals(
                "deleted",
                requireNotNull(
                    database.pandaryDao().getSyncedNode(WORKSPACE_ID, nodeId),
                ).recordState,
            )
            assertNull(database.pandaryDao().getSetting(cursorKey()))

            // A restoration this phone already holds live (a replay after a cursor reset)
            // is history, not a contradiction: it is recorded and the cursor moves on.
            database.pandaryDao().upsertSyncedNode(liveSyncedNode(nodeId, version = 4))
            server.putNode(nodeId, version = 4)
            val replayed = restorationChange(nodeId, restorationVersion = 3)
            server.publishChanges(replayed)
            val known = drainer(server).drainAvailable(maxOperations = 0)
            assertNull(known.error)
            assertEquals(
                "ready",
                requireNotNull(
                    database.pandaryDao().getSyncedNode(WORKSPACE_ID, nodeId),
                ).recordState,
            )
            assertEquals(replayed.id, database.pandaryDao().getSetting(cursorKey())?.value)
        }

    @Test
    fun replayedDeletionAndRestorationLeaveALiveRecordAndItsPendingEditAlone() = runBlocking {
        val nodeId = PandaryIdentity.newUuidV7().toString()
        database.pandaryDao().upsertSyncedNode(liveSyncedNode(nodeId, version = 4))
        val pendingEdit =
            nodeEditOperation("edit-during-replay", nodeId, SyncState.Pending, attemptCount = 0)
        database.pandaryDao().insertOutbox(pendingEdit)
        val server = FakeCatalogueApi().also { it.putNode(nodeId, version = 4) }
        server.publishChanges(
            deletionChange(nodeId, deletionVersion = 2),
            restorationChange(nodeId, restorationVersion = 3, deletionVersion = 2),
        )

        val result = drainer(server).drainAvailable(maxOperations = 0)

        assertNull(result.error)
        assertEquals(2, result.pulled)
        val node = requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, nodeId))
        assertEquals("ready", node.recordState)
        assertEquals(4, node.version)
        assertNull(node.tombstoneId)
        assertEquals(
            SyncState.Pending.name,
            requireNotNull(database.pandaryDao().getOutbox(pendingEdit.id)).state,
        )
    }

    @Test
    fun pullHydratesPageNodesWithBoundedConcurrencyAndStoresTheWholePage() = runBlocking {
        val server = FakeCatalogueApi()
        val nodeIds = (1..12).map { PandaryIdentity.newUuidV7().toString() }
        nodeIds.forEachIndexed { index, nodeId ->
            server.putNode(nodeId, version = 1, name = "Node $index")
        }
        server.nodeRequestDelayMillis = 25
        val changes = nodeIds.map { nodeId ->
            RemoteChange(
                id = PandaryIdentity.newUuidV7().toString(),
                entityType = "node",
                entityId = nodeId,
                operation = "updated",
                entityVersion = 1,
                changedFields = buildJsonObject {},
                operationId = null,
                createdAt = "2026-08-13T10:00:00Z",
            )
        }
        server.publishChanges(*changes.toTypedArray())

        val result = drainer(server).drainAvailable(maxOperations = 0)

        assertNull(result.error)
        assertEquals(nodeIds.size, result.pulled)
        assertEquals(nodeIds.size, server.nodeRequestCount.get())
        assertTrue(server.maxConcurrentNodeRequests.get() in 2..MAX_CONCURRENT_PULL_NODE_GETS)
        nodeIds.forEachIndexed { index, nodeId ->
            assertTrue(
                requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, nodeId))
                    .title == "Node $index",
            )
        }
        assertEquals(changes.last().id, database.pandaryDao().getSetting(cursorKey())?.value)
    }

    @Test
    fun failedPullNodeLeavesTheWholePageAndCursorUnchanged() = runBlocking {
        val server = FakeCatalogueApi()
        val good = PandaryIdentity.newUuidV7().toString()
        val bad = PandaryIdentity.newUuidV7().toString()
        server.putNode(good, version = 1, name = "Good node")
        server.putNode(bad, version = 1, name = "Bad node")
        server.nodeFailures[bad] = IOException("node hydration failed")
        server.publishChanges(
            RemoteChange(
                id = PandaryIdentity.newUuidV7().toString(),
                entityType = "node",
                entityId = good,
                operation = "updated",
                entityVersion = 1,
                changedFields = buildJsonObject {},
                operationId = null,
                createdAt = "2026-08-13T10:00:00Z",
            ),
            RemoteChange(
                id = PandaryIdentity.newUuidV7().toString(),
                entityType = "node",
                entityId = bad,
                operation = "updated",
                entityVersion = 1,
                changedFields = buildJsonObject {},
                operationId = null,
                createdAt = "2026-08-13T10:00:01Z",
            ),
        )

        val result = drainer(server).drainAvailable(maxOperations = 0)

        assertTrue(result.error != null)
        assertNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, good))
        assertNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, bad))
        assertNull(database.pandaryDao().getSetting(cursorKey()))
    }

    @Test
    fun failingPullPageStopsPrefetchingAndLeavesCursorUnchanged() = runBlocking {
        val server = FakeCatalogueApi().also {
            it.nodeFailure = IOException("server unreachable")
        }
        val nodeIds = (1..100).map { PandaryIdentity.newUuidV7().toString() }
        val changes = nodeIds.map { nodeId ->
            RemoteChange(
                id = PandaryIdentity.newUuidV7().toString(),
                entityType = "node",
                entityId = nodeId,
                operation = "updated",
                entityVersion = 1,
                changedFields = buildJsonObject {},
                operationId = null,
                createdAt = "2026-08-13T10:00:00Z",
            )
        }
        server.publishChanges(*changes.toTypedArray())

        val result = drainer(server).drainAvailable(maxOperations = 0)

        assertTrue(result.error != null)
        assertTrue(
            "node requests were ${server.nodeRequestCount.get()}",
            server.nodeRequestCount.get() in 1..MAX_CONCURRENT_PULL_NODE_GETS,
        )
        assertNull(database.pandaryDao().getSetting(cursorKey()))
        nodeIds.forEach { nodeId ->
            assertNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, nodeId))
        }
    }

    @Test
    fun severalCollectionChangesOnOnePageReadCollectionsOnce() = runBlocking {
        val server = FakeCatalogueApi()
        server.publishChanges(collectionChange(), collectionChange(), collectionChange())

        val result = drainer(server).drainAvailable(maxOperations = 0)

        assertNull(result.error)
        assertEquals(3, result.pulled)
        // The drain's own baseline refresh, then one read for the whole page (not three).
        assertEquals(2, server.collectionReads)
    }

    @Test
    fun invalidCursorReplayKeepsLaterCycleHiddenUntilItsOwnRestorationReceiptCommits() =
        runBlocking {
            val nodeId = PandaryIdentity.newUuidV7().toString()
            val deletionOne = deletionChange(
                nodeId = nodeId,
                deletionVersion = 2,
                tombstoneId = OLDER_TOMBSTONE_ID,
                deletedAt = "1970-01-01T00:00:05.123001Z",
                purgeAfter = "1970-01-01T00:00:06.123001Z",
            )
            val restorationOne = restorationChange(
                nodeId = nodeId,
                restorationVersion = 3,
                deletionVersion = 2,
                tombstoneId = OLDER_TOMBSTONE_ID,
                deletedAt = "1970-01-01T00:00:05.123001Z",
                purgeAfter = "1970-01-01T00:00:06.123001Z",
            )
            val deletionTwo = deletionChange(
                nodeId = nodeId,
                deletionVersion = 4,
                tombstoneId = TOMBSTONE_ID,
                deletedAt = "1970-01-01T00:00:05.123999Z",
                purgeAfter = "1970-01-01T00:00:06.123999Z",
            )
            val restorationTwo = restorationChange(
                nodeId = nodeId,
                restorationVersion = 5,
                deletionVersion = 4,
                tombstoneId = TOMBSTONE_ID,
                deletedAt = "1970-01-01T00:00:05.123999Z",
                purgeAfter = "1970-01-01T00:00:06.123999Z",
            )
            database.pandaryDao().upsertSyncedNode(
                activeTombstone(
                    nodeId = nodeId,
                    tombstoneId = TOMBSTONE_ID,
                    deletionVersion = 4,
                    deletedAt = 5_123L,
                    purgeAfter = 6_123L,
                ),
            )
            database.pandaryDao().upsertSetting(SettingEntity(cursorKey(), "stale-cursor"))
            val server = FakeCatalogueApi().also {
                it.putNode(nodeId, version = 5, name = "Only R2 may restore this")
                it.rejectCursorOnce = "stale-cursor"
                it.publishChangePages(
                    listOf(deletionOne, restorationOne),
                    listOf(deletionTwo, restorationTwo),
                )
            }
            val drainer = drainer(server)

            val firstPage = drainer.drainAvailable(maxOperations = 0, maxPullPages = 1)

            assertEquals(2, firstPage.pulled)
            val afterOlderCycle =
                requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, nodeId))
            assertEquals("deleted", afterOlderCycle.recordState)
            assertEquals(TOMBSTONE_ID, afterOlderCycle.tombstoneId)
            assertEquals(4, afterOlderCycle.tombstoneDeletionVersion)
            assertEquals(restorationOne.id, database.pandaryDao().getSetting(cursorKey())?.value)
            assertEquals(
                setOf(deletionOne.id, restorationOne.id),
                database.pandaryDao().observeSyncChanges(WORKSPACE_ID).first().map {
                    it.id
                }.toSet(),
            )

            val secondPage = drainer.drainAvailable(maxOperations = 0, maxPullPages = 1)

            assertEquals(2, secondPage.pulled)
            val restored = requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, nodeId))
            assertEquals("ready", restored.recordState)
            assertEquals(5, restored.version)
            assertNull(restored.tombstoneId)
            assertEquals(restorationTwo.id, database.pandaryDao().getSetting(cursorKey())?.value)
        }

    @Test
    fun invalidCursorAcceptsHigherDeletionVersionAtTheSameMillisecond() = runBlocking {
        val nodeId = PandaryIdentity.newUuidV7().toString()
        database.pandaryDao().upsertSyncedNode(
            activeTombstone(
                nodeId = nodeId,
                tombstoneId = OLDER_TOMBSTONE_ID,
                deletionVersion = 2,
                deletedAt = 5_123L,
                purgeAfter = 6_123L,
            ),
        )
        database.pandaryDao().upsertSetting(SettingEntity(cursorKey(), "stale-cursor"))
        val deletionTwo = deletionChange(
            nodeId = nodeId,
            deletionVersion = 4,
            tombstoneId = TOMBSTONE_ID,
            // The server distinguishes sub-millisecond instants, but Android persists
            // both as 5_123 ms. The deletion version must still advance the cycle.
            deletedAt = "1970-01-01T00:00:05.123999Z",
            purgeAfter = "1970-01-01T00:00:06.123999Z",
        )
        val restorationTwo = restorationChange(
            nodeId = nodeId,
            restorationVersion = 5,
            deletionVersion = 4,
            tombstoneId = TOMBSTONE_ID,
            deletedAt = "1970-01-01T00:00:05.123999Z",
            purgeAfter = "1970-01-01T00:00:06.123999Z",
        )
        val server = FakeCatalogueApi().also {
            it.putNode(nodeId, version = 5, name = "Newer equal-millisecond cycle")
            it.rejectCursorOnce = "stale-cursor"
            it.publishChangePages(listOf(deletionTwo), listOf(restorationTwo))
        }
        val drainer = drainer(server)

        val deletionPage = drainer.drainAvailable(maxOperations = 0, maxPullPages = 1)

        assertEquals(1, deletionPage.pulled)
        val afterDeletion =
            requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, nodeId))
        assertEquals("deleted", afterDeletion.recordState)
        assertEquals(TOMBSTONE_ID, afterDeletion.tombstoneId)
        assertEquals(4, afterDeletion.tombstoneDeletionVersion)
        assertEquals(deletionTwo.id, database.pandaryDao().getSetting(cursorKey())?.value)

        val restorationPage = drainer.drainAvailable(maxOperations = 0, maxPullPages = 1)

        assertEquals(1, restorationPage.pulled)
        val restored = requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, nodeId))
        assertEquals("ready", restored.recordState)
        assertEquals(5, restored.version)
        assertNull(restored.tombstoneId)
        assertEquals(restorationTwo.id, database.pandaryDao().getSetting(cursorKey())?.value)
    }

    @Test
    fun legacy404IsHiddenAsMissingWithoutInventingDeletionMetadataOrCrossingWorkspaces() =
        runBlocking {
            val nodeId = PandaryIdentity.newUuidV7().toString()
            database.pandaryDao().upsertSyncedNode(liveSyncedNode(nodeId, version = 7))
            database.pandaryDao().upsertSyncedNode(
                liveSyncedNode(
                    nodeId,
                    version = 9,
                ).copy(workspaceId = SECOND_WORKSPACE_ID, title = "Other workspace"),
            )
            val server = FakeCatalogueApi().also { it.missingNodeIds += nodeId }
            server.publishChanges(
                RemoteChange(
                    id = PandaryIdentity.newUuidV7().toString(),
                    entityType = "node",
                    entityId = nodeId,
                    operation = "deleted",
                    entityVersion = 8,
                    changedFields = buildJsonObject {},
                    operationId = null,
                    createdAt = "2026-08-13T10:00:00Z",
                ),
            )

            assertEquals(1, drainer(server).drainAvailable(maxOperations = 0).pulled)
            val missing = requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, nodeId))
            assertEquals("missing", missing.recordState)
            assertNull(missing.deletedAt)
            assertNull(missing.tombstoneId)
            assertNull(missing.tombstoneDeletionVersion)
            assertNull(missing.tombstonePurgeAfter)
            assertEquals(
                "Other workspace",
                requireNotNull(
                    database.pandaryDao().getSyncedNode(SECOND_WORKSPACE_ID, nodeId),
                ).title,
            )
        }

    @Test
    fun canonicalEditUsesPinnedVersionAndReplaysWithoutOverwritingRemoteProperties() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val original = RemoteNodeDetail(
            id = EDIT_NODE_ID,
            parentId = null,
            kind = RemoteNodeKind("item", "Item"),
            provisionalName = "Old field printer",
            description = "Original description",
            recordState = "ready",
            version = 4,
            properties = buildJsonObject {
                put("classification", "printer")
                put("serial", "ABC-123")
            },
            createdAt = "2026-08-12T10:00:00Z",
            updatedAt = "2026-08-12T10:00:00Z",
            archivedAt = null,
        )
        database.pandaryDao().upsertSyncedNode(
            SyncedNodeEntity(
                id = original.id,
                workspaceId = WORKSPACE_ID,
                parentId = null,
                kindKey = "item",
                title = original.provisionalName,
                recordState = original.recordState,
                version = original.version,
                detailJson = PrinterJson.format.encodeToString(original),
                updatedAt = 1L,
            ),
        )
        repository.editCanonicalNode(
            nodeId = EDIT_NODE_ID,
            requestedName = "Corrected field printer",
            requestedDescription = "Corrected description",
            descriptionEdited = true,
        )
        val edit = requireNotNull(
            database.pandaryDao().latestOpenOperation(EDIT_NODE_ID, OutboxOperation.EditNode.name),
        )
        val server = FakeCatalogueApi().also { it.nodes[EDIT_NODE_ID] = original }
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = { server },
        )

        drainer.drainAvailable()

        assertEquals(1, server.acceptedUpdateOperations.size)
        assertEquals(4, server.updateRequests.single().expectedVersion)
        assertEquals(null, server.updateRequests.single().properties)
        assertEquals("Corrected field printer", server.nodes.getValue(EDIT_NODE_ID).provisionalName)
        assertEquals("Corrected description", server.nodes.getValue(EDIT_NODE_ID).description)
        assertEquals(original.properties, server.nodes.getValue(EDIT_NODE_ID).properties)
        assertEquals(
            5,
            requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, EDIT_NODE_ID)).version,
        )

        // A lost acknowledgement can cause a durable row to replay. The same UUID must
        // return the first response, not create another server version.
        database.pandaryDao().deferOperation(
            edit.id,
            SyncState.Pending.name,
            System.currentTimeMillis(),
            null,
            null,
        )
        drainer.drainAvailable()
        assertEquals(1, server.acceptedUpdateOperations.size)
        assertEquals(5, server.nodes.getValue(EDIT_NODE_ID).version)

        repository.editCanonicalNode(
            nodeId = EDIT_NODE_ID,
            requestedName = "Conflicting local name",
            requestedDescription = null,
            descriptionEdited = false,
        )
        val concurrentProperties = buildJsonObject {
            put("classification", "printer")
            put("serial", "CHANGED-ON-SERVER")
            put("server_only", true)
        }
        server.nodes[EDIT_NODE_ID] = server.nodes.getValue(EDIT_NODE_ID).copy(
            version = 6,
            properties = concurrentProperties,
        )
        drainer.drainAvailable()
        val conflict = requireNotNull(
            database.pandaryDao().latestOpenOperation(EDIT_NODE_ID, OutboxOperation.EditNode.name),
        )
        assertEquals(SyncState.Conflict.name, conflict.state)
        assertEquals(
            5,
            PrinterJson.format.decodeFromString<NodeEditOperationPayload>(
                conflict.payloadJson,
            ).expectedVersion,
        )

        repository.resolveConflict(conflict.id, keepLocal = true)
        drainer.drainAvailable()
        drainer.drainAvailable()

        assertEquals("Conflicting local name", server.nodes.getValue(EDIT_NODE_ID).provisionalName)
        assertEquals(concurrentProperties, server.nodes.getValue(EDIT_NODE_ID).properties)
        assertEquals(null, server.updateRequests.last().properties)
        assertEquals(6, server.updateRequests.last().expectedVersion)
    }

    @Test
    fun lifecycleOperationsPersistServerStateAndReplayTheSameUuidAfterAnInterruptedSync() =
        runBlocking {
            repository.activateWorkspace(WORKSPACE_ID)
            val original = editableRemoteNode(EDIT_NODE_ID, "Original description")
            database.pandaryDao().upsertSyncedNode(
                SyncedNodeEntity(
                    id = original.id,
                    workspaceId = WORKSPACE_ID,
                    parentId = null,
                    kindKey = original.kind.key,
                    title = original.provisionalName,
                    recordState = original.recordState,
                    version = original.version,
                    detailJson = PrinterJson.format.encodeToString(original),
                    updatedAt = 1L,
                ),
            )
            repository.setCanonicalNodeArchived(EDIT_NODE_ID, archived = true)
            val archive = requireNotNull(
                database.pandaryDao().latestOpenOperation(
                    EDIT_NODE_ID,
                    OutboxOperation.ArchiveNode.name,
                ),
            )
            val server = FakeCatalogueApi().also { it.nodes[EDIT_NODE_ID] = original }
            val drainer = CatalogueSyncDrainer(
                database,
                repository,
                sessionStore,
                MobileSessionManager(sessionStore),
                apiFactory = { server },
            )

            drainer.drainAvailable()
            assertEquals(listOf(archive.id), server.lifecycleOperationIds)
            assertEquals("archived", server.nodes.getValue(EDIT_NODE_ID).recordState)
            assertEquals(
                "archived",
                requireNotNull(
                    database.pandaryDao().getSyncedNode(WORKSPACE_ID, EDIT_NODE_ID),
                ).recordState,
            )

            requeueAcknowledgedOperationForTestReplay(archive.id)
            drainer.drainAvailable()
            assertEquals(listOf(archive.id, archive.id), server.lifecycleOperationIds)
            assertEquals(5, server.nodes.getValue(EDIT_NODE_ID).version)
            assertEquals(
                SyncState.Synced.name,
                requireNotNull(database.pandaryDao().getOutbox(archive.id)).state,
            )
        }

    @Test
    fun canonicalMovePersistsServerContainmentAndReplaysTheSameUuidWithoutAnotherMove() =
        runBlocking {
            repository.activateWorkspace(WORKSPACE_ID)
            val item = editableRemoteNode(EDIT_NODE_ID, "Original description")
            val shelf = RemoteNodeDetail(
                id = MOVE_DESTINATION_ID,
                parentId = null,
                kind = RemoteNodeKind("shelf", "Shelf", isStructural = true),
                provisionalName = "Workshop shelf",
                description = null,
                recordState = "ready",
                version = 2,
                properties = buildJsonObject {},
                createdAt = "2026-08-12T10:00:00Z",
                updatedAt = "2026-08-12T10:00:00Z",
                archivedAt = null,
            )
            database.pandaryDao().upsertSyncedNode(item.toEntity())
            database.pandaryDao().upsertSyncedNode(shelf.toEntity())
            repository.moveCanonicalItem(EDIT_NODE_ID, MOVE_DESTINATION_ID)
            val move = requireNotNull(
                database.pandaryDao().latestOpenOperation(
                    EDIT_NODE_ID,
                    OutboxOperation.MoveNode.name,
                ),
            )
            val server = FakeCatalogueApi().also {
                it.nodes[EDIT_NODE_ID] = item
                it.nodes[MOVE_DESTINATION_ID] = shelf
            }
            val drainer = CatalogueSyncDrainer(
                database,
                repository,
                sessionStore,
                MobileSessionManager(sessionStore),
                apiFactory = {
                    server
                },
            )

            drainer.drainAvailable()

            assertEquals(MOVE_DESTINATION_ID, server.nodes.getValue(EDIT_NODE_ID).parentId)
            assertEquals(item.version + 1, server.nodes.getValue(EDIT_NODE_ID).version)
            assertEquals(listOf(move.id), server.moveOperationIds)
            val cached =
                requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, EDIT_NODE_ID))
            assertEquals(MOVE_DESTINATION_ID, cached.parentId)
            assertEquals(item.version + 1, cached.version)

            requeueAcknowledgedOperationForTestReplay(move.id)
            drainer.drainAvailable()
            assertEquals(2, server.moveOperationIds.size)
            assertEquals(1, server.acceptedMoveOperations.size)
            assertEquals(item.version + 1, server.nodes.getValue(EDIT_NODE_ID).version)
        }

    @Test
    fun quantitySplitCachesBothResultsAndReplayNeverSplitsTheSourceTwice() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val source = editableRemoteNode(EDIT_NODE_ID, "Original description").copy(
            provisionalName = "Cable ties",
            attributes = quantityAttributes(5),
        )
        database.pandaryDao().upsertSyncedNode(source.toEntity())
        repository.splitCanonicalQuantity(
            nodeId = EDIT_NODE_ID,
            firstQuantity = 2,
            firstName = "Cable ties · drawer",
            secondName = "Cable ties · bench",
        )
        val split = requireNotNull(
            database.pandaryDao().latestOpenOperation(EDIT_NODE_ID, OutboxOperation.SplitNode.name),
        )
        val payload = PrinterJson.format.decodeFromString<NodeSplitOperationPayload>(
            split.payloadJson,
        )
        var clock = System.currentTimeMillis()
        val server = FakeCatalogueApi().also {
            it.nodes[EDIT_NODE_ID] = source
            it.loseNextSplitResponse = true
        }
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = { server },
            now = { clock },
        )

        drainer.drainAvailable()
        // The first server transaction succeeded but its response was lost. Advancing
        // beyond backoff lets the exact durable request/key replay and hydrate all rows.
        clock += 60 * 60_000L
        drainer.drainAvailable()

        val archivedSource = server.nodes.getValue(EDIT_NODE_ID)
        assertEquals("archived", archivedSource.recordState)
        assertEquals(source.version + 1, archivedSource.version)
        payload.parts.forEach { part ->
            val remote = server.nodes.getValue(part.id)
            assertEquals(part.name, remote.provisionalName)
            assertEquals(part.quantity, remote.canonicalQuantity())
            assertEquals(1, remote.version)
            val cached = requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, part.id))
            assertEquals(
                part.quantity,
                PrinterJson.format.decodeFromString<RemoteNodeDetail>(cached.detailJson)
                    .canonicalQuantity(),
            )
        }
        assertEquals(listOf(split.id, split.id), server.splitOperationIds)
        assertEquals(2, server.splitRequestBodies.size)
        assertEquals(server.splitRequestBodies.first(), server.splitRequestBodies.last())
        val replayedRequest = PrinterJson.format.parseToJsonElement(
            server.splitRequestBodies.first(),
        )
            .jsonObject
        assertEquals(split.id, replayedRequest["operation_id"]?.jsonPrimitive?.content)
        assertEquals(
            true,
            replayedRequest["inherit_source_facts"]?.jsonPrimitive?.content?.toBoolean(),
        )
        assertEquals(1, server.acceptedSplitOperations.size)
        assertEquals(source.version + 1, server.nodes.getValue(EDIT_NODE_ID).version)
        // Home is created during first authenticated activation, alongside source and split results.
        assertEquals(4, server.nodes.size)
    }

    @Test
    fun constructedRichSplitWithUnsafeMediaOrDecimalFailsBeforeHttp() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val source = editableRemoteNode(EDIT_NODE_ID, "Original description")
        database.pandaryDao().upsertSyncedNode(source.toEntity())
        val representativeAndCrop = NodeSplitOperationPayload(
            expectedVersion = source.version,
            inheritSourceFacts = false,
            parts = listOf(
                NodeSplitOperationPart(
                    id = "0198ca25-1111-7000-8000-000000000011",
                    provisionalName = "First result",
                    representativeMediaId = "0198ca25-1111-7000-8000-000000000012",
                    crop = NodeSplitCrop(
                        sourceMediaId = "0198ca25-1111-7000-8000-000000000013",
                        rect = NodeSplitCropRect(
                            BigDecimal("0"),
                            BigDecimal("0"),
                            BigDecimal("1"),
                            BigDecimal("1"),
                        ),
                    ),
                ),
                NodeSplitOperationPart(
                    id = "0198ca25-1111-7000-8000-000000000014",
                    provisionalName = "Second result",
                ),
            ),
        )
        val noncanonicalDecimal = """
            {"expected_version":${source.version},"inherit_source_facts":false,"parts":[
               {"id":"0198ca25-1111-7000-8000-000000000011","provisional_name":"First result",
                "crop":{"source_media_id":"0198ca25-1111-7000-8000-000000000013",
                "rect":{"x":0.125000000,"y":0,"width":0.5,"height":1},
                "coordinate_space":"normalized_orientation_v1"}},
               {"id":"0198ca25-1111-7000-8000-000000000014","provisional_name":"Second result"}
             ]}
        """.trimIndent()
        listOf(
            PrinterJson.format.encodeToString(representativeAndCrop),
            noncanonicalDecimal,
        ).forEach { payloadJson ->
            database.pandaryDao().insertOutbox(
                OutboxEntity(
                    id = PandaryIdentity.newUuidV7().toString(),
                    workspaceId = WORKSPACE_ID,
                    aggregateType = "node",
                    aggregateId = EDIT_NODE_ID,
                    operation = OutboxOperation.SplitNode.name,
                    payloadJson = payloadJson,
                    createdAt = System.currentTimeMillis(),
                    state = SyncState.Pending.name,
                ),
            )
        }
        val server = FakeCatalogueApi().also { it.nodes[EDIT_NODE_ID] = source }
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = {
                server
            },
        )

        drainer.drainAvailable()

        assertTrue(server.splitOperationIds.isEmpty())
        val invalidRows = repository.observeSnapshot().first().outbox
            .filter { it.operation == OutboxOperation.SplitNode }
        assertEquals(2, invalidRows.size)
        assertTrue(
            invalidRows.all {
                it.state == SyncState.Failed &&
                    it.errorCode == "split_payload_invalid"
            },
        )
    }

    @Test
    fun splitPayloadRejectsUnknownRootPartAndCropFieldsBeforeHttp() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val source = editableRemoteNode(EDIT_NODE_ID, "Original description")
        database.pandaryDao().upsertSyncedNode(source.toEntity())
        fun payload(
            inheritSourceFacts: String = "false",
            rootExtra: String = "",
            partExtra: String = "",
            cropExtra: String = "",
            rectExtra: String = "",
        ): String = """
            {"expected_version":${source.version},"inherit_source_facts":$inheritSourceFacts,"parts":[
              {"id":"0198ca25-1111-7000-8000-000000000041","provisional_name":"First result",
               "crop":{"source_media_id":"0198ca25-1111-7000-8000-000000000043",
               "rect":{"x":0,"y":0,"width":1,"height":1$rectExtra},
               "coordinate_space":"normalized_orientation_v1"$cropExtra}$partExtra},
              {"id":"0198ca25-1111-7000-8000-000000000042","provisional_name":"Second result"}
            ]$rootExtra}
        """.trimIndent()

        listOf(
            payload(rootExtra = ",\"unexpected_root\":true"),
            payload(partExtra = ",\"unexpected_part\":true"),
            payload(cropExtra = ",\"unexpected_crop\":true"),
            payload(rectExtra = ",\"unexpected_rect\":true"),
            payload(inheritSourceFacts = "null"),
            payload(inheritSourceFacts = "\"true\""),
            payload(inheritSourceFacts = "1"),
        ).forEach { payloadJson ->
            database.pandaryDao().insertOutbox(
                OutboxEntity(
                    id = PandaryIdentity.newUuidV7().toString(),
                    workspaceId = WORKSPACE_ID,
                    aggregateType = "node",
                    aggregateId = EDIT_NODE_ID,
                    operation = OutboxOperation.SplitNode.name,
                    payloadJson = payloadJson,
                    createdAt = System.currentTimeMillis(),
                    state = SyncState.Pending.name,
                ),
            )
        }
        val server = FakeCatalogueApi().also { it.nodes[EDIT_NODE_ID] = source }
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = {
                server
            },
        )

        drainer.drainAvailable()

        assertTrue(server.splitOperationIds.isEmpty())
        val invalidRows = repository.observeSnapshot().first().outbox
            .filter { it.operation == OutboxOperation.SplitNode }
        assertEquals(7, invalidRows.size)
        assertTrue(
            invalidRows.all {
                it.state == SyncState.Failed &&
                    it.errorCode == "split_payload_invalid"
            },
        )
    }

    @Test
    fun coverSelectionCachesExactServerResultAndReplayDoesNotIncrementTwice() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val observationId = "00000000-0000-0000-0000-000000000101"
        val firstMediaId = "00000000-0000-0000-0000-000000000201"
        val secondMediaId = "00000000-0000-0000-0000-000000000202"
        val source = editableRemoteNode(EDIT_NODE_ID, "Original description").copy(
            observations = listOf(
                buildJsonObject {
                    put("id", observationId)
                    putJsonArray("media") {
                        listOf(firstMediaId, secondMediaId).forEachIndexed { index, mediaId ->
                            add(
                                buildJsonObject {
                                    put("id", mediaId)
                                    put("mime_type", "image/jpeg")
                                    put("position", index)
                                },
                            )
                        }
                    }
                },
            ),
            representativeMediaId = firstMediaId,
            representativeMediaSource = "automatic",
        )
        database.pandaryDao().upsertSyncedNode(source.toEntity())
        repository.setCanonicalRepresentativeMedia(EDIT_NODE_ID, secondMediaId)
        val selection = requireNotNull(
            database.pandaryDao().latestOpenOperation(
                EDIT_NODE_ID,
                OutboxOperation.SetRepresentativeMedia.name,
            ),
        )
        val server = FakeCatalogueApi().also { it.nodes[EDIT_NODE_ID] = source }
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = {
                server
            },
        )

        drainer.drainAvailable()

        val selected = server.nodes.getValue(EDIT_NODE_ID)
        assertEquals(secondMediaId, selected.representativeMediaId)
        assertEquals("manual", selected.representativeMediaSource)
        assertEquals(source.version + 1, selected.version)
        assertEquals(listOf(selection.id), server.representativeMediaOperationIds)
        val cached = requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, EDIT_NODE_ID))
        assertEquals(secondMediaId, cached.representativeMediaId)
        assertEquals(source.version + 1, cached.version)

        requeueAcknowledgedOperationForTestReplay(selection.id)
        drainer.drainAvailable()
        assertEquals(listOf(selection.id, selection.id), server.representativeMediaOperationIds)
        assertEquals(1, server.acceptedRepresentativeMediaOperations.size)
        assertEquals(source.version + 1, server.nodes.getValue(EDIT_NODE_ID).version)
    }

    @Test
    fun lifecycleConflictKeepMineRebasesOnlyWhenRemoteHasNotReachedDesiredState() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val original = editableRemoteNode(EDIT_NODE_ID, "Original description")
        database.pandaryDao().upsertSyncedNode(
            SyncedNodeEntity(
                id = original.id,
                workspaceId = WORKSPACE_ID,
                parentId = null,
                kindKey = original.kind.key,
                title = original.provisionalName,
                recordState = original.recordState,
                version = original.version,
                detailJson = PrinterJson.format.encodeToString(original),
                updatedAt = 1L,
            ),
        )
        repository.setCanonicalNodeArchived(EDIT_NODE_ID, archived = true, LeftAs.Sold)
        val server = FakeCatalogueApi().also {
            it.nodes[EDIT_NODE_ID] = original.copy(version = original.version + 1)
        }
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = { server },
        )

        drainer.drainAvailable()
        val conflict = requireNotNull(
            database.pandaryDao().latestOpenOperation(
                EDIT_NODE_ID,
                OutboxOperation.ArchiveNode.name,
            ),
        )
        assertEquals(SyncState.Conflict.name, conflict.state)
        repository.resolveConflict(conflict.id, keepLocal = true)
        drainer.drainAvailable()
        drainer.drainAvailable()
        assertEquals("archived", server.nodes.getValue(EDIT_NODE_ID).recordState)
        assertEquals(2, server.lifecycleOperationIds.size)
        assertTrue(server.lifecycleOperationIds[0] != server.lifecycleOperationIds[1])
        // The reason survives the conflict.
        assertEquals(listOf<String?>("sold", "sold"), server.archiveReasons)
        assertEquals(
            SyncState.Superseded.name,
            requireNotNull(database.pandaryDao().getOutbox(conflict.id)).state,
        )
    }

    @Test
    fun aSecondKeepMineForTheSameConflictQueuesNoSecondReplacement() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val original = editableRemoteNode(EDIT_NODE_ID, "Description")
        database.pandaryDao().upsertSyncedNode(
            SyncedNodeEntity(
                id = original.id,
                workspaceId = WORKSPACE_ID,
                parentId = null,
                kindKey = original.kind.key,
                title = original.provisionalName,
                recordState = original.recordState,
                version = original.version,
                detailJson = PrinterJson.format.encodeToString(original),
                updatedAt = 1L,
            ),
        )
        repository.setCanonicalNodeArchived(EDIT_NODE_ID, archived = true)
        val server = FakeCatalogueApi().also {
            it.nodes[EDIT_NODE_ID] = original.copy(version = original.version + 1)
        }
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = { server },
        )
        drainer.drainAvailable()
        val conflict = requireNotNull(
            database.pandaryDao().latestOpenOperation(
                EDIT_NODE_ID,
                OutboxOperation.ArchiveNode.name,
            ),
        )

        // Tapped twice before the phone synced: the second resolution finds the
        // conflict already resolved and must not rebase the archive again.
        repository.resolveConflict(conflict.id, keepLocal = true)
        repository.resolveConflict(conflict.id, keepLocal = true)
        drainer.drainAvailable()
        drainer.drainAvailable()

        assertEquals("archived", server.nodes.getValue(EDIT_NODE_ID).recordState)
        // The original attempt and exactly one replacement; nothing left queued.
        assertEquals(2, server.lifecycleOperationIds.size)
        assertEquals(
            null,
            database.pandaryDao().latestOpenOperation(
                EDIT_NODE_ID,
                OutboxOperation.ArchiveNode.name,
            ),
        )
    }

    @Test
    fun lifecycleConflictKeepMineSupersedesWhenServerAlreadyReachedTheDesiredState() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val archived = editableRemoteNode(EDIT_NODE_ID, "Description").copy(
            recordState = "archived",
            version = 5,
            archivedAt = "2026-08-12T10:01:00Z",
        )
        database.pandaryDao().insertOutbox(
            conflictedLifecycleOperation(LIFECYCLE_ALREADY_DESIRED_OPERATION_ID, EDIT_NODE_ID),
        )
        val server = FakeCatalogueApi().also { it.nodes[EDIT_NODE_ID] = archived }
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = {
                server
            },
        )

        repository.resolveConflict(LIFECYCLE_ALREADY_DESIRED_OPERATION_ID, keepLocal = true)
        drainer.drainAvailable()

        assertEquals(
            SyncState.Superseded.name,
            requireNotNull(
                database.pandaryDao().getOutbox(LIFECYCLE_ALREADY_DESIRED_OPERATION_ID),
            ).state,
        )
        assertTrue(server.lifecycleOperationIds.isEmpty())
        assertEquals(
            "archived",
            requireNotNull(
                database.pandaryDao().getSyncedNode(WORKSPACE_ID, EDIT_NODE_ID),
            ).recordState,
        )
    }

    @Test
    fun lifecycleConflictKeepMineDoesNotResurrectADeletedServerRecord() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        database.pandaryDao().upsertSyncedNode(
            SyncedNodeEntity(
                id = EDIT_NODE_ID,
                workspaceId = WORKSPACE_ID,
                parentId = null,
                kindKey = "item",
                title = "Local cached record",
                recordState = "ready",
                version = 4,
                detailJson = PrinterJson.format.encodeToString(
                    editableRemoteNode(EDIT_NODE_ID, "Description"),
                ),
                updatedAt = 1L,
            ),
        )
        database.pandaryDao().insertOutbox(
            conflictedLifecycleOperation(LIFECYCLE_DELETED_OPERATION_ID, EDIT_NODE_ID),
        )
        val server = FakeCatalogueApi().also { it.missingNodeIds += EDIT_NODE_ID }
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = {
                server
            },
        )

        repository.resolveConflict(LIFECYCLE_DELETED_OPERATION_ID, keepLocal = true)
        drainer.drainAvailable()

        assertEquals(
            SyncState.Superseded.name,
            requireNotNull(database.pandaryDao().getOutbox(LIFECYCLE_DELETED_OPERATION_ID)).state,
        )
        assertTrue(server.lifecycleOperationIds.isEmpty())
        val missing =
            requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, EDIT_NODE_ID))
        assertEquals("missing", missing.recordState)
        assertNull(missing.deletedAt)
    }

    @Test
    fun keepLocalConflictAgainstArchivedRemoteSupersedesEditAndKeepsServerState() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val original = RemoteNodeDetail(
            id = EDIT_NODE_ID,
            parentId = null,
            kind = RemoteNodeKind("item", "Item"),
            provisionalName = "Old field printer",
            description = "Original description",
            recordState = "ready",
            version = 4,
            properties = buildJsonObject { put("classification", "printer") },
            createdAt = "2026-08-12T10:00:00Z",
            updatedAt = "2026-08-12T10:00:00Z",
            archivedAt = null,
        )
        database.pandaryDao().upsertSyncedNode(
            SyncedNodeEntity(
                id = original.id,
                workspaceId = WORKSPACE_ID,
                parentId = null,
                kindKey = "item",
                title = original.provisionalName,
                recordState = original.recordState,
                version = original.version,
                detailJson = PrinterJson.format.encodeToString(original),
                updatedAt = 1L,
            ),
        )
        repository.editCanonicalNode(
            nodeId = EDIT_NODE_ID,
            requestedName = "Local rename",
            requestedDescription = null,
            descriptionEdited = false,
        )
        val server = FakeCatalogueApi().also {
            it.nodes[EDIT_NODE_ID] = original.copy(
                recordState = "archived",
                version = 5,
                archivedAt = "2026-08-12T10:05:00Z",
            )
        }
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = { server },
        )

        drainer.drainAvailable()
        val conflict = requireNotNull(
            database.pandaryDao().latestOpenOperation(EDIT_NODE_ID, OutboxOperation.EditNode.name),
        )
        assertEquals(SyncState.Conflict.name, conflict.state)

        repository.resolveConflict(conflict.id, keepLocal = true)
        drainer.drainAvailable()

        val editRows = repository.observeSnapshot().first().outbox.filter {
            it.aggregateId == EDIT_NODE_ID && it.operation == OutboxOperation.EditNode
        }
        assertEquals(1, editRows.size)
        assertEquals(SyncState.Superseded, editRows.single().state)
        assertEquals(0, server.acceptedUpdateOperations.size)
        val cached = requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, EDIT_NODE_ID))
        assertEquals("archived", cached.recordState)
        assertTrue(cached.archivedAt != null)
    }

    @Test
    fun keepLocalMoveConflictAgainstArchivedRemoteDoesNotMoveTheArchivedRecord() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val original = editableRemoteNode(EDIT_NODE_ID, "Description")
        database.pandaryDao().upsertSyncedNode(original.toEntity())
        database.pandaryDao().insertOutbox(
            OutboxEntity(
                id = MOVE_CONFLICT_OPERATION_ID,
                workspaceId = WORKSPACE_ID,
                aggregateType = "node",
                aggregateId = EDIT_NODE_ID,
                operation = OutboxOperation.MoveNode.name,
                payloadJson = PrinterJson.format.encodeToString(
                    NodeMoveOperationPayload(
                        expectedVersion = original.version,
                        newParentId = MOVE_DESTINATION_ID,
                    ),
                ),
                createdAt = 1L,
                state = SyncState.Conflict.name,
            ),
        )
        val archived = original.copy(
            recordState = "archived",
            version = original.version + 1,
            archivedAt = "2026-08-12T10:05:00Z",
        )
        val server = FakeCatalogueApi().also { it.nodes[EDIT_NODE_ID] = archived }
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = {
                server
            },
        )

        repository.resolveConflict(MOVE_CONFLICT_OPERATION_ID, keepLocal = true)
        drainer.drainAvailable()

        assertEquals(
            SyncState.Superseded.name,
            requireNotNull(database.pandaryDao().getOutbox(MOVE_CONFLICT_OPERATION_ID)).state,
        )
        assertEquals(archived.parentId, server.nodes.getValue(EDIT_NODE_ID).parentId)
        assertEquals(
            1,
            repository.observeSnapshot().first().outbox.count {
                it.aggregateId == EDIT_NODE_ID && it.operation == OutboxOperation.MoveNode
            },
        )
        val cached = requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, EDIT_NODE_ID))
        assertEquals("archived", cached.recordState)
    }

    @Test
    fun legacyTitleOnlyRowsUseSparseWireEvenAfterAnEarlierAttempt() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val rawLegacyTitleOnly =
            """{"expected_version":4,"provisional_name":"Legacy title","description":null,"properties":null}"""
        database.pandaryDao().insertOutbox(
            OutboxEntity(
                id = LEGACY_UNATTEMPTED_OPERATION_ID,
                workspaceId = WORKSPACE_ID,
                aggregateType = "node",
                aggregateId = LEGACY_UNATTEMPTED_NODE_ID,
                operation = OutboxOperation.EditNode.name,
                payloadJson = rawLegacyTitleOnly,
                createdAt = 10L,
                state = SyncState.Pending.name,
            ),
        )
        database.pandaryDao().insertOutbox(
            OutboxEntity(
                id = LEGACY_REPLAY_OPERATION_ID,
                workspaceId = WORKSPACE_ID,
                aggregateType = "node",
                aggregateId = LEGACY_REPLAY_NODE_ID,
                operation = OutboxOperation.EditNode.name,
                payloadJson = rawLegacyTitleOnly,
                createdAt = 11L,
                state = SyncState.Pending.name,
                // Retained after a transport failure or post-commit lost acknowledgement.
                attemptCount = 1,
            ),
        )
        val server = FakeCatalogueApi().also {
            it.nodes[LEGACY_UNATTEMPTED_NODE_ID] = editableRemoteNode(
                LEGACY_UNATTEMPTED_NODE_ID,
                "Original server description",
            )
            it.nodes[LEGACY_REPLAY_NODE_ID] = editableRemoteNode(
                LEGACY_REPLAY_NODE_ID,
                "Original replay description",
            )
        }
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = { server },
        )

        drainer.drainAvailable()

        val firstAttempt = server.updateRequests.single {
            it.operationId == LEGACY_UNATTEMPTED_OPERATION_ID
        }
        assertEquals(null, firstAttempt.description)
        assertEquals(null, firstAttempt.properties)
        assertEquals(
            "Original server description",
            server.nodes.getValue(LEGACY_UNATTEMPTED_NODE_ID).description,
        )

        val replay = server.updateRequests.single { it.operationId == LEGACY_REPLAY_OPERATION_ID }
        assertEquals(null, replay.description)
        assertEquals(null, replay.properties)
        // update_node normalizes absent and null fields in its idempotency digest.
        assertEquals(
            "Original replay description",
            server.nodes.getValue(LEGACY_REPLAY_NODE_ID).description,
        )
    }

    @Test
    fun interruptedSyncingEditRecoversOnlyItsWorkspaceAndReplaysItsOperationId() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val payload = PrinterJson.format.encodeToString(
            NodeEditOperationPayload(
                expectedVersion = 4,
                provisionalName = "Recovered title",
                descriptionEdited = false,
            ),
        )
        database.pandaryDao().insertOutbox(
            OutboxEntity(
                id = RECOVERY_OPERATION_ID,
                workspaceId = WORKSPACE_ID,
                aggregateType = "node",
                aggregateId = RECOVERY_NODE_ID,
                operation = OutboxOperation.EditNode.name,
                payloadJson = payload,
                createdAt = 8L,
                state = SyncState.Syncing.name,
                attemptCount = 1,
                lastAttemptAt = 7L,
            ),
        )
        database.pandaryDao().insertOutbox(
            OutboxEntity(
                id = OTHER_WORKSPACE_OPERATION_ID,
                workspaceId = OTHER_WORKSPACE_ID,
                aggregateType = "node",
                aggregateId = "other-node",
                operation = OutboxOperation.EditNode.name,
                payloadJson = payload,
                createdAt = 9L,
                state = SyncState.Syncing.name,
                attemptCount = 1,
            ),
        )
        val committed = editableRemoteNode(RECOVERY_NODE_ID, "Existing description").copy(
            provisionalName = "Recovered title",
            version = 5,
        )
        val server = FakeCatalogueApi().also {
            it.nodes[RECOVERY_NODE_ID] = committed
            // This simulates a server commit whose acknowledgement was lost before
            // the app process died. The retry must use the same operation identity.
            it.acceptedUpdateOperations[RECOVERY_OPERATION_ID] = committed
        }
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = { server },
        )

        drainer.drainAvailable()

        val recovered = requireNotNull(database.pandaryDao().getOutbox(RECOVERY_OPERATION_ID))
        assertEquals(SyncState.Synced.name, recovered.state)
        assertEquals(2, recovered.attemptCount)
        assertEquals(payload, recovered.payloadJson)
        assertEquals(listOf(RECOVERY_OPERATION_ID), server.updateOperationIds)
        assertEquals(5, server.nodes.getValue(RECOVERY_NODE_ID).version)

        val otherWorkspace = requireNotNull(
            database.pandaryDao().getOutbox(OTHER_WORKSPACE_OPERATION_ID),
        )
        assertEquals(SyncState.Syncing.name, otherWorkspace.state)
        assertEquals(1, otherWorkspace.attemptCount)
    }

    @Test
    fun cancelledCommittedNodeUpdateKeepsItsOperationIdForNextRunReplay() {
        val payload = PrinterJson.format.encodeToString(
            NodeEditOperationPayload(
                expectedVersion = 4,
                provisionalName = "Recovered after cancel",
                descriptionEdited = false,
            ),
        )
        val localNode = editableRemoteNode(RECOVERY_NODE_ID, "Existing description")
        runBlocking {
            repository.activateWorkspace(WORKSPACE_ID)
            database.pandaryDao().upsertSyncedNode(localNode.toEntity())
            database.pandaryDao().insertOutbox(
                OutboxEntity(
                    id = RECOVERY_OPERATION_ID,
                    workspaceId = WORKSPACE_ID,
                    aggregateType = "node",
                    aggregateId = RECOVERY_NODE_ID,
                    operation = OutboxOperation.EditNode.name,
                    payloadJson = payload,
                    createdAt = 8L,
                    state = SyncState.Pending.name,
                    attemptCount = 0,
                ),
            )
        }
        val cancellation = CancellationException("cancel after server commit")
        val server = FakeCatalogueApi().also {
            it.nodes[RECOVERY_NODE_ID] = localNode
            it.cancelAfterNextUpdateCommit = cancellation
        }
        val drainer = drainer(server)

        val firstFailure = runBlocking {
            runCatching { drainer.drainAvailable(maxPullPages = 0) }.exceptionOrNull()
        }

        assertSame(cancellation, firstFailure)
        val interrupted = runBlocking {
            requireNotNull(database.pandaryDao().getOutbox(RECOVERY_OPERATION_ID))
        }
        assertEquals(SyncState.Syncing.name, interrupted.state)
        assertEquals(1, interrupted.attemptCount)
        assertEquals(payload, interrupted.payloadJson)
        assertEquals(listOf(RECOVERY_OPERATION_ID), server.updateOperationIds)
        assertEquals(
            "Recovered after cancel",
            server.nodes.getValue(RECOVERY_NODE_ID).provisionalName,
        )

        val recoveredResult = runBlocking { drainer.drainAvailable(maxPullPages = 0) }

        // The cancelled update and first-workspace Home upload are both recovered here.
        assertEquals(2, recoveredResult.pushed)
        val recovered = runBlocking {
            requireNotNull(database.pandaryDao().getOutbox(RECOVERY_OPERATION_ID))
        }
        assertEquals(SyncState.Synced.name, recovered.state)
        assertEquals(2, recovered.attemptCount)
        assertEquals(payload, recovered.payloadJson)
        assertEquals(
            listOf(RECOVERY_OPERATION_ID, RECOVERY_OPERATION_ID),
            server.updateOperationIds,
        )
        assertEquals(5, server.nodes.getValue(RECOVERY_NODE_ID).version)
    }

    @Test
    fun interruptedSyncingLifecycleRecoversWithTheStableUuidWithoutTouchingOtherWorkspace() =
        runBlocking {
            repository.activateWorkspace(WORKSPACE_ID)
            val payload = PrinterJson.format.encodeToString(
                NodeLifecycleOperationPayload(expectedVersion = 4),
            )
            database.pandaryDao().insertOutbox(
                OutboxEntity(
                    id = LIFECYCLE_RECOVERY_OPERATION_ID,
                    workspaceId = WORKSPACE_ID,
                    aggregateType = "node",
                    aggregateId = LIFECYCLE_RECOVERY_NODE_ID,
                    operation = OutboxOperation.ArchiveNode.name,
                    payloadJson = payload,
                    createdAt = 12L,
                    state = SyncState.Syncing.name,
                    attemptCount = 1,
                ),
            )
            database.pandaryDao().insertOutbox(
                OutboxEntity(
                    id = LIFECYCLE_OTHER_WORKSPACE_OPERATION_ID,
                    workspaceId = OTHER_WORKSPACE_ID,
                    aggregateType = "node",
                    aggregateId = "other-lifecycle-node",
                    operation = OutboxOperation.ArchiveNode.name,
                    payloadJson = payload,
                    createdAt = 13L,
                    state = SyncState.Syncing.name,
                    attemptCount = 1,
                ),
            )
            val committed = editableRemoteNode(LIFECYCLE_RECOVERY_NODE_ID, "Description").copy(
                recordState = "archived",
                version = 5,
                archivedAt = "2026-08-12T10:01:00Z",
            )
            val server = FakeCatalogueApi().also {
                it.nodes[LIFECYCLE_RECOVERY_NODE_ID] = committed
                it.acceptedLifecycleOperations[LIFECYCLE_RECOVERY_OPERATION_ID] = committed
            }
            val drainer = CatalogueSyncDrainer(
                database,
                repository,
                sessionStore,
                MobileSessionManager(sessionStore),
                apiFactory = { server },
            )

            drainer.drainAvailable()

            val recovered =
                requireNotNull(database.pandaryDao().getOutbox(LIFECYCLE_RECOVERY_OPERATION_ID))
            assertEquals(SyncState.Synced.name, recovered.state)
            assertEquals(2, recovered.attemptCount)
            assertEquals(payload, recovered.payloadJson)
            assertEquals(listOf(LIFECYCLE_RECOVERY_OPERATION_ID), server.lifecycleOperationIds)
            assertEquals(
                "archived",
                requireNotNull(
                    database.pandaryDao().getSyncedNode(WORKSPACE_ID, LIFECYCLE_RECOVERY_NODE_ID),
                ).recordState,
            )
            assertEquals(
                SyncState.Syncing.name,
                requireNotNull(
                    database.pandaryDao().getOutbox(LIFECYCLE_OTHER_WORKSPACE_OPERATION_ID),
                ).state,
            )
        }

    @Test
    fun processResponseLossRecoversTheStableUuidAndPersistsOnlyAQueuedRun() = runBlocking {
        database.close()
        val databaseName = "pandary-process-replay"
        context.deleteDatabase(databaseName)
        database = Room.databaseBuilder(context, PandaryDatabase::class.java, databaseName)
            .allowMainThreadQueries()
            .build()
        repository = PandaryRepository(database)
        repository.activateWorkspace(WORKSPACE_ID)
        val remote = capturedRemoteNode(PROCESS_NODE_ID, PROCESS_OBSERVATION_ID)
        database.pandaryDao().upsertSyncedNode(remote.toEntity())
        val server = FakeCatalogueApi(loseNextProcessResponse = true).also {
            it.nodes[PROCESS_NODE_ID] = remote
        }
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = { server },
        )

        repository.requestCanonicalNodeProcessing(
            nodeId = PROCESS_NODE_ID,
            observationId = PROCESS_OBSERVATION_ID,
            contextNote = "Run-only instruction",
        )
        val queued = requireNotNull(
            database.pandaryDao().latestOpenOperation(
                PROCESS_NODE_ID,
                OutboxOperation.ProcessNode.name,
            ),
        )

        drainer.drainAvailable()

        val afterLostAcknowledgement = requireNotNull(database.pandaryDao().getOutbox(queued.id))
        assertEquals(SyncState.Retrying.name, afterLostAcknowledgement.state)
        assertEquals(1, server.processRequests.size)
        assertEquals(queued.id, server.processRequests.single().idempotencyKey)
        assertEquals("Run-only instruction", server.processRequests.single().contextNote)
        val runId = server.processingRuns.keys.single()
        assertEquals(null, database.pandaryDao().getProcessingRun(WORKSPACE_ID, runId))

        // Simulate process death after the server committed but before Android could
        // persist the response. Recovery must reuse the original outbox UUID.
        assertEquals(
            1,
            database.pandaryDao().markOperationSyncing(
                queued.id,
                WORKSPACE_ID,
                collectionAuthority,
                System.currentTimeMillis(),
            ),
        )
        database.close()
        database = Room.databaseBuilder(context, PandaryDatabase::class.java, databaseName)
            .allowMainThreadQueries()
            .build()
        repository = PandaryRepository(database)
        val restartedDrainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = { server },
        )
        restartedDrainer.drainAvailable()

        val recovered = requireNotNull(database.pandaryDao().getOutbox(queued.id))
        assertEquals(SyncState.Synced.name, recovered.state)
        assertTrue(recovered.attemptCount >= 2)
        assertEquals(1, server.processRequests.size)
        val run = requireNotNull(database.pandaryDao().getProcessingRun(WORKSPACE_ID, runId))
        assertEquals(PROCESS_NODE_ID, run.nodeId)
        assertEquals(PROCESS_OBSERVATION_ID, run.observationId)
        assertEquals("pending", run.state)
        assertEquals(false, run.retryIdempotencySupported)
        assertEquals(
            7,
            requireNotNull(
                database.pandaryDao().getSyncedNode(WORKSPACE_ID, PROCESS_NODE_ID),
            ).version,
        )

        database.close()
        context.deleteDatabase(databaseName)
        database = Room.inMemoryDatabaseBuilder(context, PandaryDatabase::class.java)
            .allowMainThreadQueries()
            .build()
        repository = PandaryRepository(database)
    }

    @Test
    fun correctionDeliveryPersistsIndependentReviewStateWithoutMutatingTheNode() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val remote = capturedRemoteNode(PROCESS_NODE_ID, PROCESS_OBSERVATION_ID).copy(
            recordState = "ready",
            provisionalName = "Power bank",
            observations = listOf(
                buildJsonObject {
                    put("id", PROCESS_OBSERVATION_ID)
                    putJsonArray("media") {
                        add(
                            buildJsonObject {
                                put("id", "0198ca25-1111-7000-8000-000000000099")
                                put("mime_type", "image/jpeg")
                            },
                        )
                    }
                },
            ),
        )
        database.pandaryDao().upsertSyncedNode(remote.toEntity())
        val server = FakeCatalogueApi().also { it.nodes[PROCESS_NODE_ID] = remote }
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = { server },
        )

        repository.requestCanonicalNodeReclassification(
            PROCESS_NODE_ID,
            PROCESS_OBSERVATION_ID,
            "This is a Bluetooth printer",
        )
        val queued = requireNotNull(
            database.pandaryDao().latestOpenOperation(
                PROCESS_NODE_ID,
                OutboxOperation.RequestReclassification.name,
            ),
        )
        drainer.drainAvailable()

        assertEquals(
            SyncState.Synced.name,
            requireNotNull(database.pandaryDao().getOutbox(queued.id)).state,
        )
        val correction = repository.observeSnapshot().first().reclassifications.single()
        assertEquals("generating", correction.state)
        assertEquals(PROCESS_OBSERVATION_ID, correction.sourceObservationId)
        assertEquals(queued.id, correction.sourceOperationId)
        val unchanged =
            requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, PROCESS_NODE_ID))
        assertEquals(7, unchanged.version)
        assertEquals("Power bank", unchanged.title)

        server.reclassifications[correction.id] = requireNotNull(
            server.reclassifications[correction.id],
        ).copy(state = "proposed", version = 2, updatedAt = "2026-08-12T10:01:00Z")
        drainer.refreshNodeReclassification(correction.id)
        assertEquals(
            "proposed",
            repository.observeSnapshot().first().reclassifications.single().state,
        )
    }

    @Test
    fun explicitCachedNodeDetailRefreshPersistsTheWholeCropStatusWithoutEnqueuingWork() =
        runBlocking {
            repository.activateWorkspace(WORKSPACE_ID)
            val cached = capturedRemoteNode(PROCESS_NODE_ID, PROCESS_OBSERVATION_ID)
            database.pandaryDao().upsertSyncedNode(cached.toEntity())
            val refreshed = cached.copy(
                provisionalName = "Crop-ready power bank",
                version = cached.version + 1,
                cropDerivativeStatus = buildJsonObject {
                    put("state", "ready")
                    put("lineage_event_id", "0198ca25-1111-7000-8000-000000000011")
                    put("source_media_id", "0198ca25-1111-7000-8000-000000000012")
                    put("derivative_media_id", "0198ca25-1111-7000-8000-000000000013")
                    put("active_representative", true)
                    put("outbox_event_id", "0198ca25-1111-7000-8000-000000000014")
                    put("outbox_state", "completed")
                    put("attempts", 1)
                    put("retry_generation", 0)
                    put("next_attempt_at", JsonNull)
                    put("failure_code", JsonNull)
                    put("retryable", false)
                },
            )
            val server = FakeCatalogueApi().also { it.nodes[PROCESS_NODE_ID] = refreshed }
            val drainer = CatalogueSyncDrainer(
                database,
                repository,
                sessionStore,
                MobileSessionManager(sessionStore),
                apiFactory = { server },
            )

            val bootstrapResult = drainer.drainAvailable()
            assertNull(bootstrapResult.error)
            val outboxBeforeRefresh =
                database.pandaryDao().observeOutbox(WORKSPACE_ID).first()

            drainer.refreshCachedNodeDetail(PROCESS_NODE_ID)

            val stored =
                requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, PROCESS_NODE_ID))
            assertEquals("Crop-ready power bank", stored.title)
            assertTrue(stored.detailJson.contains("crop_derivative_status"))
            assertTrue(stored.detailJson.contains("active_representative"))
            assertEquals(
                outboxBeforeRefresh,
                database.pandaryDao().observeOutbox(WORKSPACE_ID).first(),
            )
        }

    @Test
    fun explicitNodeRefreshDoesNotPublishAfterWorkspaceGenerationChangesDuringGet() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID, collectionAuthority)
        val cached = capturedRemoteNode(PROCESS_NODE_ID, PROCESS_OBSERVATION_ID)
        database.pandaryDao().upsertSyncedNode(cached.toEntity())
        val server = FakeCatalogueApi().also {
            it.nodes[PROCESS_NODE_ID] = cached.copy(
                provisionalName = "Stale response",
                version = cached.version + 1,
            )
            it.beforeNextNodeResponse = {
                repository.activateWorkspace("workspace-other", "authority-other")
            }
        }
        val drainer = drainer(server)

        val failure = runCatching { drainer.refreshCachedNodeDetail(PROCESS_NODE_ID) }
            .exceptionOrNull()

        assertTrue(failure is IllegalStateException)
        assertEquals(
            cached.version,
            database.pandaryDao().getSyncedNode(WORKSPACE_ID, PROCESS_NODE_ID)?.version,
        )
        assertEquals(
            "workspace-other",
            database.pandaryDao().getSetting(ACTIVE_WORKSPACE_KEY)?.value,
        )
    }

    @Test
    fun ordinaryAuthenticatedDrainCachesOnlyValidatedActiveNodeKinds() = runBlocking {
        val server = FakeCatalogueApi().also { api ->
            api.nodeKindsFailure = null
            api.nodeKindsForSync += RemoteManagedNodeKind(
                id = "archive-crate-id",
                key = "archive-crate",
                displayName = "Archive crate",
                suggestsChildren = true,
                usuallyPortable = true,
                version = 2,
            )
            api.nodeKindsForSync += RemoteManagedNodeKind(
                id = "retired-type-id",
                key = "retired-type",
                displayName = "Retired type",
                version = 1,
                archivedAt = "2026-10-01T00:00:00Z",
            )
        }

        val result = drainer(server).drainAvailable()

        assertNull(result.error)
        assertEquals(
            listOf(
                NodeKindDefinition(
                    "archive-crate-id",
                    "archive-crate",
                    "Archive crate",
                    suggestsChildren = true,
                    usuallyPortable = true,
                    version = 2,
                ),
            ),
            repository.cachedNodeKinds(WORKSPACE_ID, collectionAuthority),
        )
        val snapshot = repository.observeSnapshot().first()
        assertEquals(collectionAuthority, snapshot.authorityKey)
        assertEquals(listOf("archive-crate"), snapshot.nodeKinds.map(NodeKindDefinition::key))
    }

    @Test
    fun nodeKindResponseAfterAuthorityChangeDoesNotReplaceEitherNamespace() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID, collectionAuthority)
        val generation = database.pandaryDao().getSetting(ACTIVE_SESSION_GENERATION)
            ?.value?.toLongOrNull() ?: 0L
        val existing = NodeKindDefinition("old-type-id", "old-type", "Old type")
        assertTrue(
            repository.cacheNodeKinds(
                WORKSPACE_ID,
                collectionAuthority,
                generation,
                listOf(existing),
            ),
        )
        val server = FakeCatalogueApi().also { api ->
            api.nodeKindsFailure = null
            api.nodeKindsForSync += RemoteManagedNodeKind(
                id = "new-type-id",
                key = "new-type",
                displayName = "New type",
                suggestsChildren = true,
                version = 1,
            )
            api.beforeNextNodeKindsResponse = {
                repository.activateWorkspace("workspace-other", "authority-other")
            }
        }

        val result = drainer(server).drainAvailable()

        assertNull(result.error)
        assertEquals(
            listOf(existing),
            repository.cachedNodeKinds(WORKSPACE_ID, collectionAuthority),
        )
        assertTrue(repository.cachedNodeKinds("workspace-other", "authority-other").isEmpty())
        assertEquals(
            "workspace-other",
            database.pandaryDao().getSetting(ACTIVE_WORKSPACE_KEY)?.value,
        )
    }

    @Test
    fun customContainerOutboxSendsCanonicalKindAndResponseKeepsItInLocalMirror() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID, collectionAuthority)
        val generation = database.pandaryDao().getSetting(ACTIVE_SESSION_GENERATION)
            ?.value?.toLongOrNull() ?: 0L
        val kind = NodeKindDefinition(
            id = "archive-crate-id",
            key = "archive-crate",
            displayName = "Archive crate",
            suggestsChildren = true,
            usuallyPortable = true,
        )
        assertTrue(
            repository.cacheNodeKinds(WORKSPACE_ID, collectionAuthority, generation, listOf(kind)),
        )
        val parent = requireNotNull(repository.observeSnapshot().first().currentLocation)
        val created = repository.createLocation(
            NewLocationRequest(
                parentId = parent.id,
                name = "Storage crate",
                kind = LocationKind.OtherSpace,
                markerStrategy = MarkerStrategy.MarkLater,
                canonicalKindKey = kind.key,
            ),
        )
        val server = FakeCatalogueApi().also {
            it.nodeKindsFailure = null
            it.nodeKindsForSync += RemoteManagedNodeKind(
                id = kind.id,
                key = kind.key,
                displayName = kind.displayName,
                suggestsChildren = kind.suggestsChildren,
                usuallyPortable = kind.usuallyPortable,
                isStructural = kind.isStructural,
                version = kind.version,
            )
        }

        val syncDrainer = drainer(server)
        repeat(3) {
            assertNull(syncDrainer.drainAvailable().error)
        }
        val createRequest = server.createdNodeRequests.first { it.id == created.id }
        assertEquals(kind.key, createRequest.kindKey)
        assertEquals(
            "OtherSpace",
            createRequest.properties["android_location_kind"]?.jsonPrimitive?.content,
        )
        val local =
            requireNotNull(database.pandaryDao().getLocationInWorkspace(WORKSPACE_ID, created.id))
        assertEquals(kind.key, local.kind)
        val snapshotLocation = repository.observeSnapshot().first().locations.first {
            it.id ==
                created.id
        }
        assertEquals(kind.key, snapshotLocation.canonicalKindKey)
        assertEquals(kind.displayName, snapshotLocation.kindLabel)
    }

    @Test
    fun aPlaceCanBeCreatedInsideASyncedContainer() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID, collectionAuthority)
        // Known on this phone only from sync: no local place row exists for it.
        val shelf = RemoteNodeDetail(
            id = MOVE_DESTINATION_ID,
            parentId = null,
            kind = RemoteNodeKind("shelf", "Shelf", isStructural = true),
            provisionalName = "Workshop shelf",
            description = null,
            recordState = "ready",
            version = 2,
            properties = buildJsonObject {},
            createdAt = "2026-08-12T10:00:00Z",
            updatedAt = "2026-08-12T10:00:00Z",
            archivedAt = null,
        )
        database.pandaryDao().upsertSyncedNode(shelf.toEntity())
        repository.selectLocation(shelf.id)

        val created = repository.createLocation(
            NewLocationRequest(
                parentId = shelf.id,
                name = "Top drawer",
                kind = LocationKind.OtherSpace,
                markerStrategy = MarkerStrategy.MarkLater,
            ),
        )
        val server = FakeCatalogueApi().also { it.nodes[shelf.id] = shelf }
        val syncDrainer = drainer(server)
        repeat(2) { assertNull(syncDrainer.drainAvailable().error) }

        assertEquals(
            shelf.id,
            server.createdNodeRequests.single { it.id == created.id }.parentId,
        )
    }

    @Test
    fun legacyRoomAndBoxPayloadsKeepTheirHistoricalCanonicalKeys() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID, collectionAuthority)
        val parent = requireNotNull(repository.observeSnapshot().first().currentLocation)
        val room = repository.createLocation(
            NewLocationRequest(
                parent.id,
                "Legacy room",
                LocationKind.Room,
                MarkerStrategy.MarkLater,
            ),
        )
        val box = repository.createLocation(
            NewLocationRequest(parent.id, "Legacy box", LocationKind.Box, MarkerStrategy.MarkLater),
        )
        val dao = database.pandaryDao()
        listOf(room to "Room", box to "Box").forEach { (location, legacyKind) ->
            val operation = requireNotNull(dao.latestOpenNodeOperation(location.id))
            val legacyPayload = PrinterJson.format.encodeToString(
                buildJsonObject {
                    put("parent_id", location.parentId?.let(::JsonPrimitive) ?: JsonNull)
                    put("name", location.name)
                    put("kind", legacyKind)
                    put("marker_strategy", location.markerStrategy.name)
                    put("short_code", location.shortCode)
                    put("created_at", location.createdAt)
                },
            )
            dao.requeueOutboxWithPayload(operation.id, legacyPayload, System.currentTimeMillis())
        }
        val server = FakeCatalogueApi()

        val syncDrainer = drainer(server)
        repeat(3) {
            assertNull(syncDrainer.drainAvailable().error)
        }
        assertEquals("room", server.createdNodeRequests.first { it.id == room.id }.kindKey)
        assertEquals("box", server.createdNodeRequests.first { it.id == box.id }.kindKey)
    }

    @Test
    fun retryRefreshesTheExactRunRequiresCapabilityAndReusesTheOutboxUuid() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val remote = capturedRemoteNode(PROCESS_NODE_ID, PROCESS_OBSERVATION_ID)
        database.pandaryDao().upsertSyncedNode(remote.toEntity())
        val server = FakeCatalogueApi().also { it.nodes[PROCESS_NODE_ID] = remote }
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = { server },
        )

        repository.requestCanonicalNodeProcessing(PROCESS_NODE_ID, PROCESS_OBSERVATION_ID, null)
        drainer.drainAvailable()
        val runId = server.processingRuns.keys.single()
        val acceptedRun =
            requireNotNull(database.pandaryDao().getProcessingRun(WORKSPACE_ID, runId))
        assertEquals("pending", acceptedRun.state)

        server.processingRuns[runId] = requireNotNull(server.processingRuns[runId]).copy(
            state = "failed_permanent",
            failureCode = "invalid_input",
            failureDetail = "Need a clearer photo",
            retryIdempotencySupported = true,
        )
        drainer.refreshProcessingRun(PROCESS_NODE_ID, runId)
        val refreshed = requireNotNull(database.pandaryDao().getProcessingRun(WORKSPACE_ID, runId))
        assertEquals("failed_permanent", refreshed.state)
        assertTrue(refreshed.retryIdempotencySupported)

        repository.retryProcessingRun(runId)
        val retry = requireNotNull(
            database.pandaryDao().latestOpenOperation(
                runId,
                OutboxOperation.RetryProcessingRun.name,
            ),
        )
        drainer.drainAvailable()

        assertEquals(
            SyncState.Synced.name,
            requireNotNull(database.pandaryDao().getOutbox(retry.id)).state,
        )
        assertEquals(listOf(retry.id), server.retryOperationIds)
        assertEquals(
            "runnable",
            requireNotNull(
                database.pandaryDao().getProcessingRun(WORKSPACE_ID, runId),
            ).state,
        )
        // A processing retry changes server-run state, not the cached canonical record.
        assertEquals(
            "captured",
            requireNotNull(
                database.pandaryDao().getSyncedNode(WORKSPACE_ID, PROCESS_NODE_ID),
            ).recordState,
        )
    }

    @Test
    fun refreshHydratesAnAutomaticRunOnlyWhenCachedDetailBindsItsNodeAndEvidence() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val automaticRunId = "0198ca25-1111-7000-8000-000000000099"
        val cached = capturedRemoteNode(PROCESS_NODE_ID, PROCESS_OBSERVATION_ID).copy(
            processingSummary = RemoteProcessingSummary(
                activeRun = RemoteProcessingSummaryRun(
                    id = automaticRunId,
                    observationId = PROCESS_OBSERVATION_ID,
                    state = "running",
                    source = "ingestion",
                    origin = "automatic",
                    requestedAt = "2026-08-12T10:00:00Z",
                ),
            ),
        )
        database.pandaryDao().upsertSyncedNode(cached.toEntity())
        val server = FakeCatalogueApi().also {
            it.nodes[PROCESS_NODE_ID] = cached
            it.processingRuns[automaticRunId] = RemoteProcessingRun(
                id = automaticRunId,
                profileRevisionId = PROCESS_PROFILE_REVISION_ID,
                observationId = PROCESS_OBSERVATION_ID,
                state = "failed_permanent",
                failureCode = "invalid_input",
                createdAt = "2026-08-12T10:00:00Z",
                updatedAt = "2026-08-12T10:01:00Z",
                retryIdempotencySupported = true,
            )
        }
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = { server },
        )

        drainer.refreshProcessingRun(PROCESS_NODE_ID, automaticRunId)

        val hydrated =
            requireNotNull(database.pandaryDao().getProcessingRun(WORKSPACE_ID, automaticRunId))
        assertEquals(PROCESS_NODE_ID, hydrated.nodeId)
        assertEquals(PROCESS_OBSERVATION_ID, hydrated.observationId)
        assertEquals("failed_permanent", hydrated.state)
        assertTrue(hydrated.retryIdempotencySupported)
    }

    @Test
    fun refreshDoesNotCacheAnAutomaticRunWhenServerEvidenceDiffersFromTheBoundSummary() =
        runBlocking {
            repository.activateWorkspace(WORKSPACE_ID)
            val automaticRunId = "0198ca25-1111-7000-8000-000000000098"
            val cached = capturedRemoteNode(PROCESS_NODE_ID, PROCESS_OBSERVATION_ID).copy(
                processingSummary = RemoteProcessingSummary(
                    activeRun = RemoteProcessingSummaryRun(
                        id = automaticRunId,
                        observationId = PROCESS_OBSERVATION_ID,
                        state = "running",
                        source = "ingestion",
                        origin = "automatic",
                        requestedAt = "2026-08-12T10:00:00Z",
                    ),
                ),
            )
            database.pandaryDao().upsertSyncedNode(cached.toEntity())
            val server = FakeCatalogueApi().also {
                it.nodes[PROCESS_NODE_ID] = cached
                it.processingRuns[automaticRunId] = RemoteProcessingRun(
                    id = automaticRunId,
                    profileRevisionId = PROCESS_PROFILE_REVISION_ID,
                    observationId = "0198ca25-1111-7000-8000-000000000097",
                    state = "failed_permanent",
                    createdAt = "2026-08-12T10:00:00Z",
                    updatedAt = "2026-08-12T10:01:00Z",
                    retryIdempotencySupported = true,
                )
            }
            val drainer = CatalogueSyncDrainer(
                database,
                repository,
                sessionStore,
                MobileSessionManager(sessionStore),
                apiFactory = { server },
            )

            val failure = runCatching {
                drainer.refreshProcessingRun(PROCESS_NODE_ID, automaticRunId)
            }.exceptionOrNull()

            assertTrue(failure is IllegalArgumentException)
            assertNull(database.pandaryDao().getProcessingRun(WORKSPACE_ID, automaticRunId))
        }

    @Test
    fun refreshDoesNotCacheADifferentRunReturnedForTheSameBoundEvidence() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val requestedRunId = "0198ca25-1111-7000-8000-000000000096"
        val returnedRunId = "0198ca25-1111-7000-8000-000000000095"
        val cached = capturedRemoteNode(PROCESS_NODE_ID, PROCESS_OBSERVATION_ID).copy(
            processingSummary = RemoteProcessingSummary(
                activeRun = RemoteProcessingSummaryRun(
                    id = requestedRunId,
                    observationId = PROCESS_OBSERVATION_ID,
                    state = "running",
                    source = "ingestion",
                    origin = "automatic",
                    requestedAt = "2026-08-12T10:00:00Z",
                ),
            ),
        )
        database.pandaryDao().upsertSyncedNode(cached.toEntity())
        val server = FakeCatalogueApi().also {
            it.nodes[PROCESS_NODE_ID] = cached
            it.processingRuns[requestedRunId] = RemoteProcessingRun(
                id = returnedRunId,
                profileRevisionId = PROCESS_PROFILE_REVISION_ID,
                observationId = PROCESS_OBSERVATION_ID,
                state = "failed_permanent",
                createdAt = "2026-08-12T10:00:00Z",
                updatedAt = "2026-08-12T10:01:00Z",
                retryIdempotencySupported = true,
            )
        }
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = { server },
        )

        val failure = runCatching {
            drainer.refreshProcessingRun(PROCESS_NODE_ID, requestedRunId)
        }.exceptionOrNull()

        assertTrue(failure is IllegalArgumentException)
        assertNull(database.pandaryDao().getProcessingRun(WORKSPACE_ID, requestedRunId))
        assertNull(database.pandaryDao().getProcessingRun(WORKSPACE_ID, returnedRunId))
    }

    @Test
    fun processingConflictRefreshesTheRecordAndCanOnlyResolveServerFirst() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val cached = capturedRemoteNode(PROCESS_NODE_ID, PROCESS_OBSERVATION_ID)
        database.pandaryDao().upsertSyncedNode(cached.toEntity())
        val server = FakeCatalogueApi().also {
            // It changed after this phone cached the captured state, so processing
            // readiness is authoritative server feedback rather than a mutation to
            // rebase and resend as "keep mine".
            it.nodes[PROCESS_NODE_ID] = cached.copy(recordState = "ready")
        }
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = { server },
        )

        repository.requestCanonicalNodeProcessing(PROCESS_NODE_ID, PROCESS_OBSERVATION_ID, null)
        val process = requireNotNull(
            database.pandaryDao().latestOpenOperation(
                PROCESS_NODE_ID,
                OutboxOperation.ProcessNode.name,
            ),
        )
        drainer.drainAvailable()

        val storedConflict = requireNotNull(database.pandaryDao().getOutbox(process.id))
        assertEquals(SyncState.Conflict.name, storedConflict.state)
        assertEquals("http_409", storedConflict.errorCode)
        assertTrue(storedConflict.lastError.orEmpty().contains("Only an active captured record"))
        assertEquals(
            "ready",
            requireNotNull(
                database.pandaryDao().getSyncedNode(WORKSPACE_ID, PROCESS_NODE_ID),
            ).recordState,
        )

        repository.resolveConflict(process.id, keepLocal = true)
        drainer.drainAvailable()

        assertEquals(
            SyncState.Superseded.name,
            requireNotNull(database.pandaryDao().getOutbox(process.id)).state,
        )
        assertEquals(0, server.processRequests.size)
    }

    @Test
    fun duplicateProcessingConflictUsesTheRefreshedServerRunAsItsExplanation() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val cached = capturedRemoteNode(PROCESS_NODE_ID, PROCESS_OBSERVATION_ID)
        database.pandaryDao().upsertSyncedNode(cached.toEntity())
        val activeRunId = "0198ca25-1111-7000-8000-000000000099"
        val server = FakeCatalogueApi().also {
            it.nodes[PROCESS_NODE_ID] = cached.copy(
                processingSummary = RemoteProcessingSummary(
                    activeRun = RemoteProcessingSummaryRun(
                        id = activeRunId,
                        observationId = PROCESS_OBSERVATION_ID,
                        state = "running",
                        source = "ingestion",
                        origin = "automatic",
                    ),
                ),
            )
            it.forcedProcessError = PandaryApiException(409, "A processing run is already active")
        }
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = { server },
        )

        repository.requestCanonicalNodeProcessing(PROCESS_NODE_ID, PROCESS_OBSERVATION_ID, null)
        drainer.drainAvailable()

        val conflict = repository.observeSnapshot().first().outbox.single {
            it.operation == OutboxOperation.ProcessNode
        }
        assertEquals(SyncState.Conflict, conflict.state)
        assertEquals("processing_already_active", conflict.errorCode)
        assertTrue(conflict.lastError.orEmpty().contains("already processing"))
        val refreshed = PrinterJson.format.decodeFromString<RemoteNodeDetail>(
            requireNotNull(
                database.pandaryDao().getSyncedNode(WORKSPACE_ID, PROCESS_NODE_ID),
            ).detailJson,
        )
        assertEquals(activeRunId, refreshed.processingSummary?.activeRun?.id)
    }

    @Test
    fun freshRetryWhoseExactRunAlreadyChangedBecomesAVisibleConflictWithoutSending() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val remote = capturedRemoteNode(PROCESS_NODE_ID, PROCESS_OBSERVATION_ID)
        database.pandaryDao().upsertSyncedNode(remote.toEntity())
        val server = FakeCatalogueApi().also { it.nodes[PROCESS_NODE_ID] = remote }
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = { server },
        )

        repository.requestCanonicalNodeProcessing(PROCESS_NODE_ID, PROCESS_OBSERVATION_ID, null)
        drainer.drainAvailable()
        val runId = server.processingRuns.keys.single()
        server.processingRuns[runId] = requireNotNull(server.processingRuns[runId]).copy(
            state = "failed_permanent",
            retryIdempotencySupported = true,
        )
        drainer.refreshProcessingRun(PROCESS_NODE_ID, runId)
        repository.retryProcessingRun(runId)
        val retry = requireNotNull(
            database.pandaryDao().latestOpenOperation(
                runId,
                OutboxOperation.RetryProcessingRun.name,
            ),
        )

        // Another actor made it runnable before this new retry left the phone. The
        // drainer's exact GET wins and it must not issue a second retry mutation.
        server.processingRuns[runId] =
            requireNotNull(server.processingRuns[runId]).copy(state = "runnable")
        drainer.drainAvailable()

        assertEquals(
            SyncState.Conflict.name,
            requireNotNull(database.pandaryDao().getOutbox(retry.id)).state,
        )
        assertEquals(
            "runnable",
            requireNotNull(
                database.pandaryDao().getProcessingRun(WORKSPACE_ID, runId),
            ).state,
        )
        assertEquals(emptyList<String>(), server.retryOperationIds)
    }

    @Test
    fun retryFailsClosedWhenTheExactRefreshNoLongerAdvertisesIdempotency() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val remote = capturedRemoteNode(PROCESS_NODE_ID, PROCESS_OBSERVATION_ID)
        database.pandaryDao().upsertSyncedNode(remote.toEntity())
        val server = FakeCatalogueApi().also { it.nodes[PROCESS_NODE_ID] = remote }
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = { server },
        )

        repository.requestCanonicalNodeProcessing(PROCESS_NODE_ID, PROCESS_OBSERVATION_ID, null)
        drainer.drainAvailable()
        val runId = server.processingRuns.keys.single()
        server.processingRuns[runId] = requireNotNull(server.processingRuns[runId]).copy(
            state = "failed_permanent",
            retryIdempotencySupported = true,
        )
        drainer.refreshProcessingRun(PROCESS_NODE_ID, runId)
        repository.retryProcessingRun(runId)
        val retry = requireNotNull(
            database.pandaryDao().latestOpenOperation(
                runId,
                OutboxOperation.RetryProcessingRun.name,
            ),
        )

        // A deployment rollback/older server omission is not a transport error: do
        // not send a retry whose UUID cannot be replayed safely.
        server.processingRuns[runId] = requireNotNull(server.processingRuns[runId]).copy(
            retryIdempotencySupported = false,
        )
        drainer.drainAvailable()

        val failed = requireNotNull(database.pandaryDao().getOutbox(retry.id))
        assertEquals(SyncState.Failed.name, failed.state)
        assertEquals("retry_idempotency_unsupported", failed.errorCode)
        assertEquals(emptyList<String>(), server.retryOperationIds)
    }

    @Test
    fun consecutivePullFailuresBackOffAndASuccessfulDrainResetsThem() = runBlocking {
        repository.ensureInitialized()
        val server = FakeCatalogueApi(changesFailure = IOException("Server unreachable"))
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = { server },
        )

        // 5 s, 10 s, 20 s, each plus up to a quarter of jitter.
        val delays = List(3) { requireNotNull(drainer.drainAvailable().retryAfterMillis) }
        assertTrue(delays.toString(), delays[0] in 5_000L until 6_250L)
        assertTrue(delays.toString(), delays[1] in 10_000L until 12_500L)
        assertTrue(delays.toString(), delays[2] in 20_000L until 25_000L)

        server.changesFailure = null
        assertEquals(null, drainer.drainAvailable().error)
        server.changesFailure = IOException("Server unreachable")
        val afterRecovery = requireNotNull(drainer.drainAvailable().retryAfterMillis)
        assertTrue(afterRecovery.toString(), afterRecovery in 5_000L until 6_250L)
    }

    @Test
    fun transientPullFailureReturnsTheServerRetryAfterFloor() = runBlocking {
        repository.ensureInitialized()
        meetTheHousehold()
        val server = FakeCatalogueApi(
            changesFailure = PandaryApiException(
                statusCode = 429,
                message = "Slow down",
                retryAfterMillis = 12_000,
            ),
        )
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = { server },
        )

        val result = drainer.drainAvailable()

        assertEquals(12_000L, result.retryAfterMillis)
        assertEquals("Slow down", result.error)
        assertTrue(repository.observeSnapshot().first().outbox.all { it.state == SyncState.Synced })
    }

    @Test
    fun typedPropertySetClearAndDefinitionRefreshConvergeFromOneDurableOperation() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val server = FakeCatalogueApi().also { api ->
            api.attributeDefinitions += attributeDefinition("quantity", "number")
        }
        val initial = editableRemoteNode(EDIT_NODE_ID, "Printer").copy(
            attributes = listOf(
                buildJsonObject {
                    put("key", "quantity")
                    put("display_name", "Quantity")
                    put("value", 1)
                    put("review_state", "accepted")
                },
                buildJsonObject {
                    put("key", "dimensions")
                    put("display_name", "Dimensions")
                    put("value", "18 × 10 mm")
                    put("review_state", "accepted")
                },
            ),
        )
        server.nodes[EDIT_NODE_ID] = initial
        database.pandaryDao().upsertSyncedNode(initial.toEntity())
        database.pandaryDao().replaceAttributeDefinitions(
            WORKSPACE_ID,
            listOf(attributeDefinition("quantity", "number").toEntity(WORKSPACE_ID)),
        )
        repository.setCanonicalNodeAttribute(EDIT_NODE_ID, "quantity", JsonPrimitive(2))
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = {
                server
            },
        )

        drainer.drainAvailable()

        assertEquals(1, server.attributeRequests.size)
        assertEquals(5, requireNotNull(server.nodes[EDIT_NODE_ID]).version)
        assertEquals(
            listOf("quantity"),
            repository.observeSnapshot().first().attributeDefinitions.map { it.stableKey },
        )
        assertTrue(
            repository.observeSnapshot().first().outbox.single {
                it.operation == OutboxOperation.SetNodeAttribute
            }.state == SyncState.Synced,
        )
        assertEquals(
            "18 × 10 mm",
            requireNotNull(server.nodes[EDIT_NODE_ID]).attributes
                .single { it["key"]?.jsonPrimitive?.content == "dimensions" }
                ["value"]?.jsonPrimitive?.content,
        )

        repository.clearCanonicalNodeAttribute(EDIT_NODE_ID, "quantity")
        drainer.drainAvailable()
        assertEquals(2, server.attributeRequests.size)
        assertTrue(
            requireNotNull(server.nodes[EDIT_NODE_ID]).attributes.none {
                it["key"]?.jsonPrimitive?.content == "quantity"
            },
        )
    }

    private suspend fun lendableDrill(server: FakeCatalogueApi) = editableDrill(
        server,
        attributeDefinition("lent_to", "text"),
        attributeDefinition("lent_on", "date"),
        attributeDefinition("due_back", "date"),
    )

    private suspend fun editableDrill(
        server: FakeCatalogueApi,
        vararg definitions: RemoteAttributeDefinition,
    ): CatalogueSyncDrainer {
        repository.activateWorkspace(WORKSPACE_ID)
        val drill = editableRemoteNode(EDIT_NODE_ID, "Drill")
        server.nodes[EDIT_NODE_ID] = drill
        database.pandaryDao().upsertSyncedNode(drill.toEntity())
        server.attributeDefinitions += definitions
        database.pandaryDao().replaceAttributeDefinitions(
            WORKSPACE_ID,
            definitions.map { it.toEntity(WORKSPACE_ID) },
        )
        return CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = { server },
        )
    }

    private suspend fun loanOperations() = repository.observeSnapshot().first().outbox
        .filter { it.operation == OutboxOperation.SetNodeLoan }

    private suspend fun cachedLoan(): Map<String, String?> =
        PrinterJson.format.decodeFromString<RemoteNodeDetail>(
            requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, EDIT_NODE_ID))
                .detailJson,
        ).attributes.associate {
            requireNotNull(it["key"]).jsonPrimitive.content to it["value"]?.jsonPrimitive?.content
        }.filterKeys { it in setOf("lent_to", "lent_on", "due_back") }

    @Test
    fun aLoanWhoseAnswerWasLostIsSentAgainAsTheSameOne() = runBlocking {
        val server = FakeCatalogueApi().apply { loseNextCommandResponse = true }
        val drainer = lendableDrill(server)
        repository.setCanonicalNodeLoan(
            EDIT_NODE_ID,
            Loan(" Anna ", LocalDate.of(2026, 12, 23), LocalDate.of(2027, 1, 10)),
        )
        assertEquals(
            listOf("lent_to", "lent_on", "due_back"),
            loanOperations().single().attributeChanges.map { it.stableKey },
        )
        assertTrue(
            runCatching { repository.setCanonicalNodeLoan(EDIT_NODE_ID, null) }.isFailure,
        )

        drainer.drainAvailable()
        assertEquals(SyncState.Retrying, loanOperations().single().state)
        makeRetryingPropertyOperationDue(EDIT_NODE_ID, OutboxOperation.SetNodeLoan)
        drainer.drainAvailable()

        assertEquals(SyncState.Synced, loanOperations().single().state)
        assertEquals(1, server.commandRequests.size)
        assertEquals("lend", server.commandRequests.single().commands.single().op)
        val loan = mapOf("lent_to" to "Anna", "lent_on" to "2026-12-23", "due_back" to "2027-01-10")
        assertEquals(loan, cachedLoan())

        repository.setCanonicalNodeLoan(EDIT_NODE_ID, null)
        drainer.drainAvailable()
        assertEquals("return", server.commandRequests.last().commands.single().op)
        assertEquals(emptyMap<String, String?>(), cachedLoan())
    }

    @Test
    fun aReturnDoesNotEndALoanMadeElsewhereUnlessThePersonSaysSo() = runBlocking {
        val server = FakeCatalogueApi()
        val drainer = lendableDrill(server)
        repository.setCanonicalNodeLoan(EDIT_NODE_ID, null)
        server.setLoan(EDIT_NODE_ID, "Tom", "2026-12-23", null)

        drainer.drainAvailable()

        val conflict = loanOperations().single()
        assertEquals(SyncState.Conflict, conflict.state)
        assertTrue(conflict.attributeChanges.isEmpty())
        assertEquals("Tom", cachedLoan()["lent_to"])
        assertTrue(server.commandRequests.isEmpty())

        repository.resolveConflict(conflict.id, keepLocal = true)
        drainer.drainAvailable()
        drainer.drainAvailable()

        assertEquals("return", server.commandRequests.single().commands.single().op)
        assertEquals(emptyMap<String, String?>(), cachedLoan())
    }

    @Test
    fun aLoanTheServerRefusesCanBeDroppedAndDoesNotBlockTheRecord() = runBlocking {
        val server = FakeCatalogueApi().apply { refuseCommands = true }
        val drainer = lendableDrill(server)
        repository.setCanonicalNodeLoan(EDIT_NODE_ID, Loan("Anna", LocalDate.of(2026, 12, 23)))

        drainer.drainAvailable()

        val refused = loanOperations().single()
        assertEquals(SyncState.Conflict, refused.state)
        repository.resolveConflict(refused.id, keepLocal = false)
        drainer.drainAvailable()
        assertEquals(emptyMap<String, String?>(), cachedLoan())
        repository.setCanonicalNodeLoan(EDIT_NODE_ID, Loan("Tom"))
    }

    @Test
    fun theSameLoanRecordedElsewhereIsNoConflict() = runBlocking {
        val server = FakeCatalogueApi()
        val drainer = lendableDrill(server)
        repository.setCanonicalNodeLoan(EDIT_NODE_ID, Loan("Anna", LocalDate.of(2026, 12, 23)))
        server.setLoan(EDIT_NODE_ID, "Anna", "2026-12-23", null)

        drainer.drainAvailable()

        assertEquals(SyncState.Synced, loanOperations().single().state)
        assertTrue(server.commandRequests.isEmpty())
    }

    private suspend fun stockedDrill(server: FakeCatalogueApi) = editableDrill(
        server,
        attributeDefinition("quantity", "number").copy(
            valueSchema = buildJsonObject {
                put("integer", true)
                put("minimum", 0)
            },
        ),
        attributeDefinition("minimum_quantity", "number"),
        attributeDefinition("to_buy", "number"),
    )

    private suspend fun stockOperations(operation: OutboxOperation) =
        repository.observeSnapshot().first().outbox.filter { it.operation == operation }
            .sortedBy { it.createdAt }

    @Test
    fun countsQueueUpOfflineAndEachCountsOnce() = runBlocking {
        val server = FakeCatalogueApi().apply { loseNextCommandResponse = true }
        val drainer = stockedDrill(server)
        repository.changeCanonicalNodeQuantity(EDIT_NODE_ID, 6)
        repository.changeCanonicalNodeQuantity(EDIT_NODE_ID, -1)
        repository.changeCanonicalNodeQuantity(EDIT_NODE_ID, -1)
        assertEquals(
            listOf(-1, -1, 6),
            stockOperations(OutboxOperation.ChangeNodeQuantity).map { it.quantityChange }
                .sortedBy { it },
        )
        assertTrue(
            "An edit pins a version the counts will move on",
            runCatching {
                repository.setCanonicalNodeStock(
                    EDIT_NODE_ID,
                    cachedVersion(),
                    mapOf("minimum_quantity" to 4),
                )
            }.isFailure,
        )
        // Somebody else changes the record meanwhile, which is no conflict for a count.
        server.setNumber(EDIT_NODE_ID, "quantity", 10)

        drainer.drainAvailable()
        makeRetryingPropertyOperationDue(EDIT_NODE_ID, OutboxOperation.ChangeNodeQuantity)
        drainer.drainAvailable()

        val counts = stockOperations(OutboxOperation.ChangeNodeQuantity)
        assertTrue(counts.all { it.state == SyncState.Synced && it.quantityChange == null })
        assertEquals(3, server.commandRequests.size)
        assertEquals("The lost one was sent twice", 4, server.commandOperationIds.size)
        assertEquals(14, server.number(EDIT_NODE_ID, "quantity"))
        assertEquals(14, cachedNumber("quantity"))
        assertEquals(null, server.commandRequests.first().commands.single().expectedVersion)
    }

    @Test
    fun aLaterCountDoesNotOvertakeOneThatWaitsToRetry() = runBlocking {
        val server = FakeCatalogueApi()
        val drainer = stockedDrill(server)
        server.setNumber(EDIT_NODE_ID, "quantity", 0)
        server.commandFailure = IOException("Away from home")
        repository.changeCanonicalNodeQuantity(EDIT_NODE_ID, 6)
        drainer.drainAvailable()
        server.commandFailure = null
        repository.changeCanonicalNodeQuantity(EDIT_NODE_ID, -1)

        drainer.drainAvailable()
        assertTrue("The use waits for the purchase", server.commandRequests.isEmpty())
        makeRetryingPropertyOperationDue(EDIT_NODE_ID, OutboxOperation.ChangeNodeQuantity)
        drainer.drainAvailable()

        assertEquals(
            listOf(6, -1),
            server.commandRequests.map { it.commands.single().by },
        )
        assertEquals(5, server.number(EDIT_NODE_ID, "quantity"))
    }

    @Test
    fun fittingReachesTheServerAsAFitting() = runBlocking {
        val server = FakeCatalogueApi()
        val drainer = stockedDrill(server)
        val whole = editableRemoteNode(MOVE_DESTINATION_ID, "The thing it is fitted in")
        server.nodes[MOVE_DESTINATION_ID] = whole
        database.pandaryDao().upsertSyncedNode(
            SyncedNodeEntity(
                id = whole.id,
                workspaceId = WORKSPACE_ID,
                parentId = null,
                kindKey = whole.kind.key,
                title = whole.provisionalName,
                recordState = whole.recordState,
                version = whole.version,
                detailJson = PrinterJson.format.encodeToString(whole),
                updatedAt = 1L,
            ),
        )

        repository.moveCanonicalItem(EDIT_NODE_ID, MOVE_DESTINATION_ID, asPart = true)
        drainer.drainAvailable()

        assertEquals(
            true to MOVE_DESTINATION_ID,
            server.nodes.getValue(EDIT_NODE_ID).run { isPart to parentId },
        )
    }

    @Test
    fun aReasonStillReachesARecordSomebodyElseArchived() = runBlocking {
        val server = FakeCatalogueApi()
        val drainer = stockedDrill(server)
        repository.setCanonicalNodeArchived(EDIT_NODE_ID, archived = true, LeftAs.Sold)
        val renamed = server.nodes.getValue(EDIT_NODE_ID).let { it.copy(version = it.version + 1) }
        server.nodes[EDIT_NODE_ID] = renamed
        drainer.drainAvailable()
        val conflict = requireNotNull(
            database.pandaryDao()
                .latestOpenOperation(EDIT_NODE_ID, OutboxOperation.ArchiveNode.name),
        )
        server.nodes[EDIT_NODE_ID] =
            renamed.copy(version = renamed.version + 1, recordState = "archived")

        repository.resolveConflict(conflict.id, keepLocal = true)
        repeat(2) { drainer.drainAvailable() }

        assertEquals(listOf<String?>("sold", "sold"), server.archiveReasons)
    }

    @Test
    fun oneOfALotIsTakenOnTheServerAndOnlyOnce() = runBlocking {
        val server = FakeCatalogueApi()
        val drainer = stockedDrill(server)
        server.setNumber(EDIT_NODE_ID, "quantity", 8)
        drainer.refreshCachedNodeDetail(EDIT_NODE_ID)
        val version = cachedVersion()

        repeat(2) { drainer.fitOneOfLot(EDIT_NODE_ID, MOVE_DESTINATION_ID, "operation-1") }

        assertEquals(7, server.number(EDIT_NODE_ID, "quantity"))
        assertEquals(
            CatalogueCommand(
                op = "take",
                node = EDIT_NODE_ID,
                expectedVersion = version,
                count = 1,
                to = MOVE_DESTINATION_ID,
                asPart = true,
            ),
            server.commandRequests.single().commands.single(),
        )

        repository.changeCanonicalNodeQuantity(EDIT_NODE_ID, -1)
        val waiting = runCatching {
            drainer.fitOneOfLot(EDIT_NODE_ID, MOVE_DESTINATION_ID, "operation-2")
        }
        assertTrue(waiting.exceptionOrNull()?.message.orEmpty().contains("waiting to sync"))
    }

    @Test
    fun numbersEnteredOverAnOlderVersionAreNotSaved() = runBlocking {
        val server = FakeCatalogueApi()
        stockedDrill(server)
        val opened = cachedVersion()
        server.setNumber(EDIT_NODE_ID, "quantity", 4)
        database.pandaryDao().upsertSyncedNode(
            requireNotNull(server.nodes[EDIT_NODE_ID]).toEntity(),
        )

        val refused = runCatching {
            repository.setCanonicalNodeStock(EDIT_NODE_ID, opened, mapOf("quantity" to 5))
        }

        assertTrue(refused.exceptionOrNull() is IllegalArgumentException)
        assertTrue(stockOperations(OutboxOperation.SetNodeStock).isEmpty())
    }

    private suspend fun cachedVersion(): Int =
        requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, EDIT_NODE_ID)).version

    private suspend fun cachedNumber(key: String): Int? =
        PrinterJson.format.decodeFromString<RemoteNodeDetail>(
            requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, EDIT_NODE_ID))
                .detailJson,
        ).attributes.firstOrNull { it["key"]?.jsonPrimitive?.content == key }
            ?.get("value")?.jsonPrimitive?.content?.toInt()

    @Test
    fun aRefusedCountCanBeDroppedOrSentAgain() = runBlocking {
        val server = FakeCatalogueApi().apply { refuseCommands = true }
        val drainer = stockedDrill(server)
        repository.changeCanonicalNodeQuantity(EDIT_NODE_ID, 2)
        drainer.drainAvailable()

        val refused = stockOperations(OutboxOperation.ChangeNodeQuantity).single()
        assertEquals(SyncState.Conflict, refused.state)
        server.refuseCommands = false
        repository.resolveConflict(refused.id, keepLocal = true)
        drainer.drainAvailable()
        drainer.drainAvailable()
        assertEquals(3, server.number(EDIT_NODE_ID, "quantity"))
        repository.setCanonicalNodeStock(
            EDIT_NODE_ID,
            cachedVersion(),
            mapOf("minimum_quantity" to 4),
        )
    }

    @Test
    fun theNumbersEnteredAreSavedTogetherAndDoNotOverwriteNewerOnes() = runBlocking {
        val server = FakeCatalogueApi()
        val drainer = stockedDrill(server)
        server.setNumber(EDIT_NODE_ID, "to_buy", 3)
        database.pandaryDao().upsertSyncedNode(
            requireNotNull(server.nodes[EDIT_NODE_ID]).toEntity(),
        )
        repository.setCanonicalNodeStock(
            EDIT_NODE_ID,
            cachedVersion(),
            mapOf("quantity" to 0, "minimum_quantity" to 4, "to_buy" to null),
        )
        drainer.drainAvailable()
        assertEquals(
            listOf("set_property", "set_property", "clear_property"),
            server.commandRequests.single().commands.map { it.op },
        )
        assertEquals(
            listOf(0, 4, null),
            listOf("quantity", "minimum_quantity", "to_buy").map { cachedNumber(it) },
        )

        repository.setCanonicalNodeStock(EDIT_NODE_ID, cachedVersion(), mapOf("quantity" to 5))
        server.setNumber(EDIT_NODE_ID, "quantity", 7)
        drainer.drainAvailable()
        assertEquals(
            SyncState.Conflict,
            stockOperations(OutboxOperation.SetNodeStock).last().state,
        )
        assertEquals(7, cachedNumber("quantity"))
    }

    @Test
    fun aChosenUnitIsSentAndADifferentOneOnTheServerIsAConflict() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val server = FakeCatalogueApi(loseNextAttributeResponse = true)
        val definition = attributeDefinition("interval", "number").copy(
            valueSchema = buildJsonObject {
                putJsonArray("units") {
                    add(JsonPrimitive("weeks"))
                    add(JsonPrimitive("months"))
                }
            },
        )
        val initial = editableRemoteNode(EDIT_NODE_ID, "Boiler")
        server.nodes[EDIT_NODE_ID] = initial
        server.attributeDefinitions += definition
        database.pandaryDao().upsertSyncedNode(initial.toEntity())
        database.pandaryDao().replaceAttributeDefinitions(
            WORKSPACE_ID,
            listOf(definition.toEntity(WORKSPACE_ID)),
        )
        assertTrue(
            runCatching {
                repository.setCanonicalNodeAttribute(
                    EDIT_NODE_ID,
                    "interval",
                    JsonPrimitive(3),
                    "fortnights",
                )
            }.isFailure,
        )
        repository.setCanonicalNodeAttribute(EDIT_NODE_ID, "interval", JsonPrimitive(3), "weeks")
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = { server },
        )

        drainer.drainAvailable()
        assertEquals("weeks", server.attributeRequests.single().second.unit)

        // The answer was lost and somebody chose months meanwhile: 3 is not the same 3.
        val stored = requireNotNull(server.nodes[EDIT_NODE_ID])
        server.nodes[EDIT_NODE_ID] = stored.copy(
            attributes = stored.attributes.map { value ->
                JsonObject(value + ("unit" to JsonPrimitive("months")))
            },
        )
        makeRetryingPropertyOperationDue(EDIT_NODE_ID)
        drainer.drainAvailable()

        assertEquals(1, server.attributeRequests.size)
        assertEquals(
            SyncState.Conflict,
            repository.observeSnapshot().first().outbox.single {
                it.operation == OutboxOperation.SetNodeAttribute
            }.state,
        )
    }

    @Test
    fun responseLossReconcilesAlreadyReachedPropertyWithoutSendingItTwice() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val server = FakeCatalogueApi(loseNextAttributeResponse = true)
        val initial = editableRemoteNode(EDIT_NODE_ID, "Printer")
        server.nodes[EDIT_NODE_ID] = initial
        database.pandaryDao().upsertSyncedNode(initial.toEntity())
        database.pandaryDao().replaceAttributeDefinitions(
            WORKSPACE_ID,
            listOf(attributeDefinition("colour", "text").toEntity(WORKSPACE_ID)),
        )
        server.attributeDefinitions += attributeDefinition("colour", "text")
        repository.setCanonicalNodeAttribute(EDIT_NODE_ID, "colour", JsonPrimitive("grey"))
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = {
                server
            },
        )

        drainer.drainAvailable()
        assertEquals(
            SyncState.Retrying,
            repository.observeSnapshot().first().outbox.single {
                it.operation == OutboxOperation.SetNodeAttribute
            }.state,
        )
        makeRetryingPropertyOperationDue(EDIT_NODE_ID)
        drainer.drainAvailable()

        assertEquals(1, server.attributeRequests.size)
        assertEquals(
            SyncState.Synced,
            repository.observeSnapshot().first().outbox.single {
                it.operation == OutboxOperation.SetNodeAttribute
            }.state,
        )
        assertEquals(
            "grey",
            requireNotNull(server.nodes[EDIT_NODE_ID]).attributes.single()
                ["value"]?.jsonPrimitive?.content,
        )
    }

    @Test
    fun responseLossReconcilesEquivalentServerNormalizedDecimal() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val server = FakeCatalogueApi(loseNextAttributeResponse = true)
        val definition = attributeDefinition("weight", "number").copy(
            valueSchema = buildJsonObject {
            },
        )
        val initial = editableRemoteNode(EDIT_NODE_ID, "Scale")
        server.nodes[EDIT_NODE_ID] = initial
        server.attributeDefinitions += definition
        database.pandaryDao().upsertSyncedNode(initial.toEntity())
        database.pandaryDao().replaceAttributeDefinitions(
            WORKSPACE_ID,
            listOf(definition.toEntity(WORKSPACE_ID)),
        )
        repository.setCanonicalNodeAttribute(
            EDIT_NODE_ID,
            "weight",
            JsonPrimitive(BigDecimal("1.20")),
        )
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = {
                server
            },
        )

        drainer.drainAvailable()
        makeRetryingPropertyOperationDue(EDIT_NODE_ID)
        drainer.drainAvailable()

        assertEquals(1, server.attributeRequests.size)
        assertEquals(
            SyncState.Synced,
            repository.observeSnapshot().first().outbox.single {
                it.operation == OutboxOperation.SetNodeAttribute
            }.state,
        )
        assertEquals(
            "1.2",
            requireNotNull(server.nodes[EDIT_NODE_ID]).attributes.single()
                ["value"]?.jsonPrimitive?.content,
        )
    }

    @Test
    fun truePropertyConflictPersistsServerAndUsesExistingConflictState() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val server = FakeCatalogueApi()
        val local = editableRemoteNode(EDIT_NODE_ID, "Printer")
        database.pandaryDao().upsertSyncedNode(local.toEntity())
        server.nodes[EDIT_NODE_ID] = local.copy(
            version = 5,
            attributes = listOf(
                buildJsonObject {
                    put("key", "colour")
                    put("display_name", "Colour")
                    put("value", "red")
                    put("review_state", "accepted")
                },
            ),
        )
        database.pandaryDao().replaceAttributeDefinitions(
            WORKSPACE_ID,
            listOf(attributeDefinition("colour", "text").toEntity(WORKSPACE_ID)),
        )
        server.attributeDefinitions += attributeDefinition("colour", "text")
        repository.setCanonicalNodeAttribute(EDIT_NODE_ID, "colour", JsonPrimitive("grey"))
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = {
                server
            },
        )

        drainer.drainAvailable()

        assertEquals(
            SyncState.Conflict,
            repository.observeSnapshot().first().outbox.single {
                it.operation == OutboxOperation.SetNodeAttribute
            }.state,
        )
        assertEquals(
            5,
            requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, EDIT_NODE_ID)).version,
        )
        assertEquals(
            "red",
            requireNotNull(server.nodes[EDIT_NODE_ID]).attributes.single()
                ["value"]?.jsonPrimitive?.content,
        )
    }

    @Test
    fun revisedPropertyDefinitionConflictsAndKeepLocalCannotRebaseAcrossItsMeaning() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val server = FakeCatalogueApi()
        val remote = editableRemoteNode(EDIT_NODE_ID, "Printer")
        server.nodes[EDIT_NODE_ID] = remote
        database.pandaryDao().upsertSyncedNode(remote.toEntity())
        val revisionOne = attributeDefinition("colour", "text")
        database.pandaryDao().replaceAttributeDefinitions(
            WORKSPACE_ID,
            listOf(revisionOne.toEntity(WORKSPACE_ID)),
        )
        repository.setCanonicalNodeAttribute(EDIT_NODE_ID, "colour", JsonPrimitive("grey"))
        server.attributeDefinitions += revisionOne.copy(
            id = "definition-colour-r2",
            revision = 2,
            displayName = "Finish colour",
        )
        val drainer = CatalogueSyncDrainer(
            database,
            repository,
            sessionStore,
            MobileSessionManager(sessionStore),
            apiFactory = {
                server
            },
        )

        drainer.drainAvailable()

        val conflict = repository.observeSnapshot().first().outbox.single {
            it.operation == OutboxOperation.SetNodeAttribute
        }
        assertEquals(SyncState.Conflict, conflict.state)
        assertEquals(2, repository.observeSnapshot().first().attributeDefinitions.single().revision)
        assertTrue(server.attributeRequests.isEmpty())

        repository.resolveConflict(conflict.id, keepLocal = true)
        drainer.drainAvailable()

        val operations = repository.observeSnapshot().first().outbox
        assertEquals(SyncState.Conflict, operations.single { it.id == conflict.id }.state)
        assertEquals(
            SyncState.Failed,
            operations.single { it.operation == OutboxOperation.ResolveConflict }.state,
        )
        assertTrue(server.attributeRequests.isEmpty())
    }

    private fun editableRemoteNode(id: String, description: String) = RemoteNodeDetail(
        id = id,
        parentId = null,
        kind = RemoteNodeKind("item", "Item"),
        provisionalName = "Legacy title",
        description = description,
        recordState = "ready",
        version = 4,
        properties = buildJsonObject {},
        createdAt = "2026-08-12T10:00:00Z",
        updatedAt = "2026-08-12T10:00:00Z",
        archivedAt = null,
    )

    private fun capturedRemoteNode(id: String, observationId: String) = RemoteNodeDetail(
        id = id,
        parentId = null,
        kind = RemoteNodeKind("item", "Item"),
        provisionalName = "Captured fixture",
        description = null,
        recordState = "captured",
        version = 7,
        properties = buildJsonObject {},
        observations = listOf(buildJsonObject { put("id", observationId) }),
        createdAt = "2026-08-12T10:00:00Z",
        updatedAt = "2026-08-12T10:00:00Z",
        archivedAt = null,
    )

    private fun RemoteNodeDetail.toEntity() = SyncedNodeEntity(
        id = id,
        workspaceId = WORKSPACE_ID,
        parentId = parentId,
        kindKey = kind.key,
        title = provisionalName,
        recordState = recordState,
        version = version,
        representativeMediaId = representativeMediaId,
        detailJson = PrinterJson.format.encodeToString(this),
        archivedAt = archivedAt?.let { 1L },
        updatedAt = 1L,
    )

    private fun attributeDefinition(key: String, type: String) = RemoteAttributeDefinition(
        id = "definition-$key",
        key = key,
        revision = 1,
        displayName = key.replaceFirstChar { it.titlecase() },
        valueType = type,
        valueSchema = buildJsonObject {
            if (type == "number") {
                put("integer", true)
                put("minimum", 1)
            }
        },
        facetable = false,
        searchable = true,
        displayPriority = 0,
        searchWeight = 1.0,
        applicableKindKeys = listOf("item"),
        isSystem = true,
        retiredAt = null,
        mutationPinSupported = true,
    )

    private fun conflictedLifecycleOperation(id: String, nodeId: String) = OutboxEntity(
        id = id,
        workspaceId = WORKSPACE_ID,
        aggregateType = "node",
        aggregateId = nodeId,
        operation = OutboxOperation.ArchiveNode.name,
        payloadJson = PrinterJson.format.encodeToString(
            NodeLifecycleOperationPayload(expectedVersion = 4),
        ),
        createdAt = 1L,
        state = SyncState.Conflict.name,
    )

    private fun drainer(server: FakeCatalogueApi): CatalogueSyncDrainer = CatalogueSyncDrainer(
        database,
        repository,
        sessionStore,
        MobileSessionManager(sessionStore),
        apiFactory = { server },
    )

    private suspend fun requeueAcknowledgedOperationForTestReplay(operationId: String) {
        val dao = database.pandaryDao()
        val acknowledged = requireNotNull(dao.getOutbox(operationId))
        assertEquals(SyncState.Synced.name, acknowledged.state)
        assertEquals(
            1,
            dao.requeueOutboxWithPayload(
                id = acknowledged.id,
                payloadJson = acknowledged.payloadJson,
                now = 0L,
            ),
        )
        val replay = requireNotNull(dao.getOutbox(operationId))
        assertEquals(acknowledged.id, replay.id)
        assertEquals(acknowledged.payloadJson, replay.payloadJson)
        assertEquals(acknowledged.attemptCount, replay.attemptCount)
        assertEquals(0L, replay.availableAt)
        assertEquals(SyncState.Pending.name, replay.state)
        assertNull(replay.acknowledgedAt)
    }

    private suspend fun makeRetryingPropertyOperationDue(
        nodeId: String,
        operation: OutboxOperation = OutboxOperation.SetNodeAttribute,
    ) {
        val dao = database.pandaryDao()
        val retrying = dao.observeOutbox(WORKSPACE_ID).first().single {
            it.aggregateId == nodeId && it.operation == operation.name &&
                it.state == SyncState.Retrying.name
        }
        database.openHelper.writableDatabase.execSQL(
            "UPDATE outbox SET available_at = 0 WHERE id = ? AND state = 'Retrying'",
            arrayOf(retrying.id),
        )
        assertEquals(
            retrying.copy(availableAt = 0L),
            requireNotNull(dao.getOutbox(retrying.id)),
        )
    }

    private fun liveSyncedNode(nodeId: String, version: Int): SyncedNodeEntity = SyncedNodeEntity(
        id = nodeId,
        workspaceId = WORKSPACE_ID,
        parentId = null,
        kindKey = "item",
        title = "Private cached detail",
        recordState = "ready",
        version = version,
        representativeMediaId = "private-media",
        detailJson = "{\"private\":true}",
        updatedAt = 1L,
    )

    private fun activeTombstone(
        nodeId: String,
        tombstoneId: String = TOMBSTONE_ID,
        deletionVersion: Int = 2,
        deletedAt: Long = 1_000L,
        purgeAfter: Long = 2_000L,
    ): SyncedNodeEntity = SyncedNodeEntity(
        id = nodeId,
        workspaceId = WORKSPACE_ID,
        parentId = null,
        kindKey = "unknown",
        title = null,
        recordState = "deleted",
        version = deletionVersion,
        detailJson = "{}",
        deletedAt = deletedAt,
        tombstoneId = tombstoneId,
        tombstoneDeletionVersion = deletionVersion,
        tombstonePurgeAfter = purgeAfter,
        updatedAt = deletedAt,
    )

    private fun nodeEditOperation(
        id: String,
        nodeId: String,
        state: SyncState,
        attemptCount: Int,
    ): OutboxEntity = OutboxEntity(
        id = id,
        workspaceId = WORKSPACE_ID,
        aggregateType = "node",
        aggregateId = nodeId,
        operation = OutboxOperation.EditNode.name,
        payloadJson = PrinterJson.format.encodeToString(
            NodeEditOperationPayload(expectedVersion = 1, provisionalName = "Never send"),
        ),
        createdAt = 1L,
        state = state.name,
        attemptCount = attemptCount,
    )

    private fun deletionChange(
        nodeId: String,
        deletionVersion: Int = 2,
        tombstoneId: String = TOMBSTONE_ID,
        deletedAt: String = "1970-01-01T00:00:01Z",
        purgeAfter: String = "1970-01-01T00:00:02Z",
    ): RemoteChange = RemoteChange(
        id = PandaryIdentity.newUuidV7().toString(),
        entityType = "node",
        entityId = nodeId,
        operation = "deleted",
        entityVersion = deletionVersion,
        changedFields = buildJsonObject {},
        operationId = PandaryIdentity.newUuidV7().toString(),
        createdAt = "2026-08-13T10:00:00Z",
        tombstone = tombstoneJson(
            nodeId = nodeId,
            state = "active",
            deletionVersion = deletionVersion,
            restorationVersion = null,
            tombstoneId = tombstoneId,
            deletedAt = deletedAt,
            purgeAfter = purgeAfter,
        ),
    )

    private fun collectionChange(): RemoteChange = RemoteChange(
        id = PandaryIdentity.newUuidV7().toString(),
        entityType = "collection",
        entityId = PandaryIdentity.newUuidV7().toString(),
        operation = "updated",
        entityVersion = 1,
        changedFields = buildJsonObject {},
        operationId = PandaryIdentity.newUuidV7().toString(),
        createdAt = "2026-08-13T10:00:00Z",
    )

    private fun restorationChange(
        nodeId: String,
        restorationVersion: Int = 3,
        deletionVersion: Int = 2,
        tombstoneId: String = TOMBSTONE_ID,
        deletedAt: String = "1970-01-01T00:00:01Z",
        purgeAfter: String = "1970-01-01T00:00:02Z",
    ): RemoteChange = RemoteChange(
        id = PandaryIdentity.newUuidV7().toString(),
        entityType = "node",
        entityId = nodeId,
        operation = "restored",
        entityVersion = restorationVersion,
        changedFields = buildJsonObject {},
        operationId = PandaryIdentity.newUuidV7().toString(),
        createdAt = "2026-08-13T10:01:00Z",
        tombstone = tombstoneJson(
            nodeId = nodeId,
            state = "restored",
            deletionVersion = deletionVersion,
            restorationVersion = restorationVersion,
            tombstoneId = tombstoneId,
            deletedAt = deletedAt,
            purgeAfter = purgeAfter,
        ),
    )

    private fun tombstoneJson(
        nodeId: String,
        state: String,
        deletionVersion: Int,
        restorationVersion: Int?,
        tombstoneId: String = TOMBSTONE_ID,
        deletedAt: String = "1970-01-01T00:00:01Z",
        purgeAfter: String = "1970-01-01T00:00:02Z",
    ) = PrinterJson.format.parseToJsonElement(
        """
        {"tombstone_id":"$tombstoneId","node_id":"$nodeId","state":"$state",
         "deleted_at":"$deletedAt","deletion_version":$deletionVersion,
         "purge_after":"$purgeAfter",
         "restored_at":${if (restorationVersion == null) "null" else "\"$deletedAt\""},
         "restoration_version":${restorationVersion ?: "null"}}
        """.trimIndent(),
    )

    private class FakeCatalogueApi(
        private val simulateLostResponses: Boolean = false,
        var changesFailure: Throwable? = null,
        private var loseNextProcessResponse: Boolean = false,
        var loseNextAttributeResponse: Boolean = false,
        var loseNextSplitResponse: Boolean = false,
    ) : CatalogueSyncApi {
        val nodes = linkedMapOf<String, RemoteNodeDetail>()
        val createdNodeRequests = mutableListOf<NodeCreateRequest>()
        val archiveReasons = mutableListOf<String?>()
        val appendRequests = mutableListOf<NodeObservationAppendRequest>()
        var loseNextAppendResponse = false
        var appendMediaMimeType: String? = null
        var forcedAppendError: PandaryApiException? = null
        val nodeKindsForSync = mutableListOf<RemoteManagedNodeKind>()
        var nodeKindsFailure: Throwable? = UnsupportedOperationException(
            "This catalogue API does not expose node kinds",
        )
        var beforeNextNodeResponse: (suspend () -> Unit)? = null
        var beforeNextNodeKindsResponse: (suspend () -> Unit)? = null
        var nodeRequestDelayMillis: Long = 0
        val nodeRequestCount = AtomicInteger(0)
        private val activeNodeRequests = AtomicInteger(0)
        val maxConcurrentNodeRequests = AtomicInteger(0)
        val nodeFailures = mutableMapOf<String, Throwable>()
        val moveOperationIds = mutableListOf<String>()
        val acceptedMoveOperations = mutableMapOf<String, RemoteNodeDetail>()
        val splitOperationIds = mutableListOf<String>()
        val splitRequestBodies = mutableListOf<String>()
        val acceptedSplitOperations = mutableMapOf<String, RemoteNodeLineageResult>()
        val representativeMediaOperationIds = mutableListOf<String>()
        val acceptedRepresentativeMediaOperations = mutableMapOf<String, RemoteNodeDetail>()
        val ingestionOperations = linkedSetOf<String>()
        val ingestionRequests = mutableListOf<IngestionBatchRequest>()
        val updateRequests = mutableListOf<NodeUpdateRequest>()
        val updateOperationIds = mutableListOf<String>()
        var cancelAfterNextUpdateCommit: CancellationException? = null
        val attributeDefinitions = mutableListOf<RemoteAttributeDefinition>()
        val attributeRequests = mutableListOf<Pair<String, NodeAttributeOperationPayload>>()
        val acceptedUpdateOperations = mutableMapOf<String, RemoteNodeDetail>()
        val lifecycleOperationIds = mutableListOf<String>()
        val acceptedLifecycleOperations = mutableMapOf<String, RemoteNodeDetail>()
        val processRequests = mutableListOf<NodeProcessRequest>()
        val acceptedProcessOperations = mutableMapOf<String, RemoteNodeProcess>()
        val retryOperationIds = mutableListOf<String>()
        val acceptedRetryOperations = mutableMapOf<String, RemoteProcessingRun>()
        val processingRuns = mutableMapOf<String, RemoteProcessingRun>()
        var forcedProcessError: PandaryApiException? = null
        val reclassifications = mutableMapOf<String, RemoteNodeReclassification>()
        val missingNodeIds = mutableSetOf<String>()
        var nodeFailure: Throwable? = null
        val uploadedHashes = mutableListOf<String>()
        private val uploads = mutableMapOf<String, UploadSessionRequest>()
        val uploadRequests = mutableListOf<UploadSessionRequest>()
        private val committedUploads = mutableSetOf<String>()
        private val lostResponses = mutableSetOf<String>()
        private var publishedChanges: List<RemoteChange> = emptyList()
        private var publishedChangePages: List<List<RemoteChange>>? = null
        var rejectCursorOnce: String? = null
        val lostResponseCount: Int
            get() = lostResponses.size

        override suspend fun me(): MobileSessionView = error("Session identity is already stored")

        var collectionReads = 0

        override suspend fun collections(includeArchived: Boolean): List<RemoteCollection> {
            collectionReads += 1
            return emptyList()
        }

        override suspend fun changes(afterCursor: String?, limit: Int): RemoteChangePage {
            changesFailure?.let { throw it }
            if (afterCursor != null && afterCursor == rejectCursorOnce) {
                rejectCursorOnce = null
                throw PandaryApiException(
                    409,
                    "Sync cursor expired",
                    errorCode = "invalid_sync_cursor",
                )
            }
            publishedChangePages?.let { pages ->
                val pageIndex = when (afterCursor) {
                    null -> 0
                    else -> pages.indexOfFirst { page -> page.lastOrNull()?.id == afterCursor } + 1
                }
                if (pageIndex in pages.indices) {
                    val page = pages[pageIndex]
                    return RemoteChangePage(
                        contractVersion = CATALOGUE_SYNC_CONTRACT_VERSION,
                        changes = page,
                        nextCursor = page.lastOrNull()?.id,
                        hasMore = pageIndex < pages.lastIndex,
                    )
                }
                return RemoteChangePage(
                    CATALOGUE_SYNC_CONTRACT_VERSION,
                    emptyList(),
                    afterCursor,
                    false,
                )
            }
            val changes = publishedChanges
            val cursor = changes.lastOrNull()?.id
            return if (changes.isNotEmpty() && afterCursor != cursor) {
                RemoteChangePage(CATALOGUE_SYNC_CONTRACT_VERSION, changes, cursor, false)
            } else {
                RemoteChangePage(CATALOGUE_SYNC_CONTRACT_VERSION, emptyList(), afterCursor, false)
            }
        }

        override suspend fun attributeDefinitions(): List<RemoteAttributeDefinition> =
            attributeDefinitions.toList()

        override suspend fun nodeKinds(): List<RemoteManagedNodeKind> {
            nodeKindsFailure?.let { throw it }
            beforeNextNodeKindsResponse?.let { callback ->
                beforeNextNodeKindsResponse = null
                callback()
            }
            return nodeKindsForSync.toList()
        }

        override suspend fun node(nodeId: String): RemoteNodeDetail {
            nodeRequestCount.incrementAndGet()
            val current = activeNodeRequests.incrementAndGet()
            maxConcurrentNodeRequests.accumulateAndGet(current, ::maxOf)
            try {
                beforeNextNodeResponse?.let { callback ->
                    beforeNextNodeResponse = null
                    callback()
                }
                if (nodeRequestDelayMillis > 0) delay(nodeRequestDelayMillis)
                nodeFailures[nodeId]?.let { throw it }
                nodeFailure?.let { throw it }
                if (nodeId in missingNodeIds) {
                    throw PandaryApiException(404, "Record was deleted", errorCode = "not_found")
                }
                return requireNotNull(nodes[nodeId])
            } finally {
                activeNodeRequests.decrementAndGet()
            }
        }

        override suspend fun appendNodeObservation(
            nodeId: String,
            request: NodeObservationAppendRequest,
        ): RemoteNodeDetail {
            forcedAppendError?.let { throw it }
            appendRequests += request
            require(request.mediaAssetIds.all { it in committedUploads })
            val current = requireNotNull(nodes[nodeId])
            if (current.observations.any {
                    it["id"]?.jsonPrimitive?.content == request.observationId
                }
            ) {
                return current
            }
            val observation = buildJsonObject {
                put("id", request.observationId)
                put("kind", "note")
                put("raw_user_text", request.rawUserText?.let(::JsonPrimitive) ?: JsonNull)
                put("captured_at", request.capturedAt?.let(::JsonPrimitive) ?: JsonNull)
                putJsonArray("media") {
                    request.mediaAssetIds.forEachIndexed { index, id ->
                        add(
                            buildJsonObject {
                                put("id", id)
                                put("position", index)
                                appendMediaMimeType?.let { put("mime_type", it) }
                            },
                        )
                    }
                }
            }
            val updated = current.copy(
                version = current.version + 1,
                observations =
                    current.observations + observation,
            )
            nodes[nodeId] = updated
            if (loseNextAppendResponse) {
                loseNextAppendResponse = false
                throw IOException("Lost append response after commit")
            }
            return updated
        }

        override suspend fun createNode(
            request: NodeCreateRequest,
            idempotencyKey: String,
        ): RemoteNodeDetail {
            createdNodeRequests += request
            val node = nodes.getOrPut(request.id) {
                remoteNode(
                    request.id,
                    request.parentId,
                    request.kindKey,
                    request.provisionalName,
                    1,
                )
            }
            maybeLoseResponse("node:${request.operationId}")
            return node
        }

        override suspend fun updateNode(
            nodeId: String,
            request: NodeUpdateRequest,
        ): RemoteNodeDetail {
            updateOperationIds += request.operationId
            acceptedUpdateOperations[request.operationId]?.let { return it }
            val current = requireNotNull(nodes[nodeId])
            if (request.expectedVersion != current.version) {
                throw PandaryApiException(
                    statusCode = 409,
                    message = "This record changed on the server",
                    errorCode = "version_conflict",
                    expectedVersion = request.expectedVersion,
                    currentVersion = current.version,
                )
            }
            updateRequests += request
            val updated = current.copy(
                provisionalName = request.provisionalName,
                description = when (val description = request.description) {
                    null -> current.description
                    JsonNull -> null
                    is JsonPrimitive -> description.content
                    else -> error("Description must be a JSON string or null")
                },
                properties = when (val properties = request.properties) {
                    null, JsonNull -> current.properties
                    is JsonObject -> properties
                    else -> error("Properties must be a JSON object or null")
                },
                version = current.version + 1,
                updatedAt = "2026-08-12T10:01:00Z",
            ).also { updated ->
                nodes[nodeId] = updated
                acceptedUpdateOperations[request.operationId] = updated
            }
            cancelAfterNextUpdateCommit?.let { cancellation ->
                cancelAfterNextUpdateCommit = null
                throw cancellation
            }
            return updated
        }

        override suspend fun setNodeAttribute(
            nodeId: String,
            attributeKey: String,
            request: NodeAttributeValueRequest,
        ): RemoteNodeDetail {
            val current = requireNotNull(nodes[nodeId])
            val definition = attributeDefinitions.singleOrNull { it.key == attributeKey }
            if (
                definition == null || definition.id != request.expectedDefinitionId ||
                definition.revision != request.expectedDefinitionRevision
            ) {
                throw PandaryApiException(
                    409,
                    "This property definition changed",
                    "definition_conflict",
                )
            }
            if (request.expectedVersion != current.version) {
                throw PandaryApiException(
                    409,
                    "This record changed on the server",
                    "version_conflict",
                )
            }
            attributeRequests += attributeKey to NodeAttributeOperationPayload(
                expectedVersion = request.expectedVersion,
                stableKey = attributeKey,
                definitionId = request.expectedDefinitionId,
                definitionRevision = request.expectedDefinitionRevision,
                value = request.value,
                unit = request.unit,
            )
            val storedValue = (request.value as? JsonPrimitive)
                ?.takeUnless(JsonPrimitive::isString)
                ?.content
                ?.toBigDecimalOrNull()
                ?.stripTrailingZeros()
                ?.let(::JsonPrimitive)
                ?: request.value
            return current.copy(
                attributes =
                    current.attributes.filterNot {
                        it["key"]?.jsonPrimitive?.content == attributeKey
                    } +
                        buildJsonObject {
                            put("key", attributeKey)
                            put("display_name", attributeKey.replaceFirstChar { it.titlecase() })
                            put("value", storedValue)
                            put("review_state", "accepted")
                        },
                version = current.version + 1,
                updatedAt = "2026-08-13T10:01:00Z",
            ).also { updated ->
                nodes[nodeId] = updated
                if (loseNextAttributeResponse) {
                    loseNextAttributeResponse = false
                    throw IOException("Simulated property response loss after server commit")
                }
            }
        }

        override suspend fun clearNodeAttribute(
            nodeId: String,
            attributeKey: String,
            request: NodeAttributeClearRequest,
        ): RemoteNodeDetail {
            val current = requireNotNull(nodes[nodeId])
            val definition = attributeDefinitions.singleOrNull { it.key == attributeKey }
            if (
                definition == null || definition.id != request.expectedDefinitionId ||
                definition.revision != request.expectedDefinitionRevision
            ) {
                throw PandaryApiException(
                    409,
                    "This property definition changed",
                    "definition_conflict",
                )
            }
            if (request.expectedVersion != current.version) {
                throw PandaryApiException(
                    409,
                    "This record changed on the server",
                    "version_conflict",
                )
            }
            attributeRequests += attributeKey to NodeAttributeOperationPayload(
                expectedVersion = request.expectedVersion,
                stableKey = attributeKey,
                definitionId = request.expectedDefinitionId,
                definitionRevision = request.expectedDefinitionRevision,
            )
            return current.copy(
                attributes = current.attributes.filterNot {
                    it["key"]?.jsonPrimitive?.content ==
                        attributeKey
                },
                version = if (current.attributes.any {
                        it["key"]?.jsonPrimitive?.content ==
                            attributeKey
                    }
                ) {
                    current.version + 1
                } else {
                    current.version
                },
                updatedAt = "2026-08-13T10:01:00Z",
            ).also { updated -> nodes[nodeId] = updated }
        }

        val commandRequests = mutableListOf<CatalogueCommandRequest>()
        val commandOperationIds = mutableListOf<String>()
        var loseNextCommandResponse = false
        var refuseCommands = false
        var commandFailure: IOException? = null

        /** Like the command endpoint: a known operation is answered again, not repeated. */
        override suspend fun runCommands(request: CatalogueCommandRequest) {
            commandOperationIds += request.operationId
            commandFailure?.let { throw it }
            if (commandRequests.any { it.operationId == request.operationId }) return
            if (refuseCommands) throw PandaryApiException(422, "Command 0 failed: not in use")
            val first = request.commands.first()
            val current = requireNotNull(nodes[first.node])
            if (first.expectedVersion != null && first.expectedVersion != current.version) {
                throw PandaryApiException(409, "Command 0 failed: version conflict")
            }
            commandRequests += request
            request.commands.forEach { command ->
                when (command.op) {
                    "take" -> setNumber(
                        command.node,
                        "quantity",
                        number(command.node, "quantity")!! - command.count!!,
                    )

                    "lend", "return" ->
                        setLoan(command.node, command.lentTo, command.lentOn, command.dueBack)

                    "change_quantity" -> setNumber(
                        command.node,
                        "quantity",
                        maxOf(0, (number(command.node, "quantity") ?: 1) + command.by!!),
                    )

                    else -> setNumber(command.node, requireNotNull(command.key), command.value)
                }
            }
            if (loseNextCommandResponse) {
                loseNextCommandResponse = false
                throw IOException("Simulated response loss after server commit")
            }
        }

        fun number(nodeId: String, key: String): Int? = requireNotNull(nodes[nodeId]).attributes
            .firstOrNull { it["key"]?.jsonPrimitive?.content == key }
            ?.get("value")?.jsonPrimitive?.content?.toInt()

        fun setNumber(nodeId: String, key: String, value: Int?) {
            val current = requireNotNull(nodes[nodeId])
            nodes[nodeId] = current.copy(
                attributes = current.attributes.filterNot {
                    it["key"]?.jsonPrimitive?.content == key
                } + listOfNotNull(
                    value?.let {
                        buildJsonObject {
                            put("key", key)
                            put("display_name", key)
                            put("value", it)
                            put("review_state", "accepted")
                        }
                    },
                ),
                version = current.version + 1,
            )
        }

        fun setLoan(nodeId: String, lentTo: String?, lentOn: String?, dueBack: String?) {
            val current = requireNotNull(nodes[nodeId])
            val loan = mapOf("lent_to" to lentTo, "lent_on" to lentOn, "due_back" to dueBack)
            nodes[nodeId] = current.copy(
                attributes = current.attributes.filterNot {
                    it["key"]?.jsonPrimitive?.content in loan
                } + loan.mapNotNull { (key, value) ->
                    value?.let {
                        buildJsonObject {
                            put("key", key)
                            put("display_name", key)
                            put("value", it)
                            put("review_state", "accepted")
                        }
                    }
                },
                version = current.version + 1,
            )
        }

        override suspend fun moveNode(nodeId: String, request: NodeMoveRequest): RemoteNodeDetail {
            moveOperationIds += request.operationId
            acceptedMoveOperations[request.operationId]?.let { return it }
            val current = requireNotNull(nodes[nodeId])
            if (request.expectedVersion != current.version) {
                throw PandaryApiException(
                    statusCode = 409,
                    message = "This record changed on the server",
                    errorCode = "version_conflict",
                    expectedVersion = request.expectedVersion,
                    currentVersion = current.version,
                )
            }
            return current.copy(
                parentId = request.newParentId,
                isPart = request.asPart,
                version = current.version + 1,
                updatedAt = "2026-08-12T10:01:00Z",
            ).also { moved ->
                nodes[nodeId] = moved
                acceptedMoveOperations[request.operationId] = moved
            }
        }

        override suspend fun splitNode(
            nodeId: String,
            request: NodeSplitRequest,
            idempotencyKey: String,
        ): RemoteNodeLineageResult {
            splitOperationIds += idempotencyKey
            splitRequestBodies += PrinterJson.format.encodeToString(request)
            acceptedSplitOperations[idempotencyKey]?.let { return it }
            val current = requireNotNull(nodes[nodeId])
            if (request.expectedVersion != current.version) {
                throw PandaryApiException(
                    statusCode = 409,
                    message = "This record changed on the server",
                    errorCode = "version_conflict",
                    expectedVersion = request.expectedVersion,
                    currentVersion = current.version,
                )
            }
            request.parts.forEach { part ->
                nodes[part.id] = current.copy(
                    id = part.id,
                    provisionalName = part.provisionalName,
                    attributes = quantityAttributes(requireNotNull(part.quantity)),
                    version = 1,
                    recordState = "ready",
                    archivedAt = null,
                    updatedAt = "2026-08-12T10:01:00Z",
                )
            }
            nodes[nodeId] = current.copy(
                version = current.version + 1,
                recordState = "archived",
                archivedAt = "2026-08-12T10:01:00Z",
                updatedAt = "2026-08-12T10:01:00Z",
            )
            val response = RemoteNodeLineageResult(
                eventId = UUID.nameUUIDFromBytes(
                    "lineage:$idempotencyKey".encodeToByteArray(),
                ).toString(),
                operationId = request.operationId,
                eventType = "split",
                sourceNodeIds = listOf(nodeId),
                resultNodeIds = request.parts.map(NodeSplitPartRequest::id),
            ).also { result -> acceptedSplitOperations[idempotencyKey] = result }
            if (loseNextSplitResponse) {
                loseNextSplitResponse = false
                throw IOException("Lost split response")
            }
            return response
        }

        override suspend fun setRepresentativeMedia(
            nodeId: String,
            request: NodeRepresentativeMediaRequest,
            idempotencyKey: String,
        ): RemoteNodeDetail {
            representativeMediaOperationIds += idempotencyKey
            acceptedRepresentativeMediaOperations[idempotencyKey]?.let { return it }
            val current = requireNotNull(nodes[nodeId])
            if (request.expectedVersion != current.version) {
                throw PandaryApiException(
                    statusCode = 409,
                    message = "This record changed on the server",
                    errorCode = "version_conflict",
                    expectedVersion = request.expectedVersion,
                    currentVersion = current.version,
                )
            }
            request.mediaAssetId?.let { selected ->
                require(selected in current.availableImageMediaIds())
            }
            val automatic = current.availableImageMediaIds().firstOrNull()
            val desiredId = request.mediaAssetId ?: automatic
            val desiredSource = when {
                request.mediaAssetId != null -> "manual"
                desiredId != null -> "automatic"
                else -> null
            }
            return current.copy(
                representativeMediaId = desiredId,
                representativeMediaSource = desiredSource,
                version = current.version + 1,
                updatedAt = "2026-08-12T10:01:00Z",
            ).also { updated ->
                nodes[nodeId] = updated
                acceptedRepresentativeMediaOperations[idempotencyKey] = updated
            }
        }

        override suspend fun archiveNode(
            nodeId: String,
            expectedVersion: Int,
            operationId: String,
            reason: String?,
        ): RemoteNodeDetail {
            archiveReasons += reason
            return lifecycleNodeMutation(
                nodeId = nodeId,
                expectedVersion = expectedVersion,
                operationId = operationId,
                archived = true,
            )
        }

        override suspend fun restoreNode(
            nodeId: String,
            expectedVersion: Int,
            operationId: String,
        ): RemoteNodeDetail = lifecycleNodeMutation(
            nodeId = nodeId,
            expectedVersion = expectedVersion,
            operationId = operationId,
            archived = false,
        )

        override suspend fun processNode(
            nodeId: String,
            request: NodeProcessRequest,
        ): RemoteNodeProcess {
            acceptedProcessOperations[request.idempotencyKey]?.let { return it }
            forcedProcessError?.let { throw it }
            val node = requireNotNull(nodes[nodeId])
            if (node.recordState != "captured" || node.archivedAt != null) {
                throw PandaryApiException(409, "Only an active captured record can be processed")
            }
            require(
                node.observations.any {
                    it["id"]?.jsonPrimitive?.content ==
                        request.observationId
                },
            )
            processRequests += request
            val runId = UUID.nameUUIDFromBytes(
                "run:${request.idempotencyKey}".encodeToByteArray(),
            ).toString()
            val response = RemoteNodeProcess(
                runId = runId,
                state = "pending",
                profileRevisionId = PROCESS_PROFILE_REVISION_ID,
                observationId = request.observationId,
                reused = false,
            )
            acceptedProcessOperations[request.idempotencyKey] = response
            processingRuns[runId] = processingRun(response, retrySupported = true)
            if (loseNextProcessResponse) {
                loseNextProcessResponse = false
                throw IOException("Simulated processing response loss after server commit")
            }
            maybeLoseResponse("process:${request.idempotencyKey}")
            return response
        }

        override suspend fun processingRun(runId: String): RemoteProcessingRun =
            requireNotNull(processingRuns[runId])

        override suspend fun retryProcessingRun(
            runId: String,
            idempotencyKey: String,
        ): RemoteProcessingRun {
            acceptedRetryOperations[idempotencyKey]?.let { return it }
            val current = requireNotNull(processingRuns[runId])
            if (current.state !in setOf("failed_permanent", "partially_succeeded", "retry_wait")) {
                throw PandaryApiException(409, "Run cannot be retried")
            }
            retryOperationIds += idempotencyKey
            return current.copy(state = "runnable", failureCode = null, failureDetail = null).also {
                acceptedRetryOperations[idempotencyKey] = it
                processingRuns[runId] = it
            }
        }

        override suspend fun requestNodeReclassification(
            nodeId: String,
            request: NodeReclassificationRequest,
        ): RemoteNodeReclassification {
            reclassifications.values.firstOrNull {
                it.nodeId == nodeId && it.sourceObservationId == request.observationId &&
                    it.correctionNote == request.correctionNote
            }?.let { return it.copy(reused = true) }
            val node = requireNotNull(nodes[nodeId])
            require(node.recordState == "ready" && node.archivedAt == null)
            val id = UUID.nameUUIDFromBytes(
                "correction:${request.idempotencyKey}".encodeToByteArray(),
            ).toString()
            return RemoteNodeReclassification(
                id = id,
                nodeId = nodeId,
                sourceObservationId = request.observationId,
                processingRunId = UUID.nameUUIDFromBytes(
                    "correction-run:$id".encodeToByteArray(),
                ).toString(),
                state = "generating",
                correctionNote = request.correctionNote,
                version = 1,
                createdAt = "2026-08-12T10:00:00Z",
                updatedAt = "2026-08-12T10:00:00Z",
            ).also { reclassifications[id] = it }
        }

        override suspend fun nodeReclassification(
            reclassificationId: String,
        ): RemoteNodeReclassification = requireNotNull(reclassifications[reclassificationId])

        override suspend fun nodeReclassifications(
            nodeId: String,
            limit: Int,
        ): RemoteNodeReclassificationList = RemoteNodeReclassificationList(
            reclassifications.values.filter { it.nodeId == nodeId }.take(limit),
        )

        override suspend fun createIngestionBatch(
            request: IngestionBatchRequest,
            idempotencyKey: String,
        ): RemoteIngestionBatch {
            ingestionOperations += request.clientOperationId
            ingestionRequests += request
            val entry = request.entries.single()
            nodes.putIfAbsent(
                entry.nodeId,
                remoteNode(entry.nodeId, entry.destinationNodeId, "item", entry.provisionalName, 1),
            )
            maybeLoseResponse("ingestion:${request.clientOperationId}")
            return RemoteIngestionBatch(
                request.id,
                request.clientOperationId,
                "accepted",
                request.mode,
                request.destinationNodeId,
                null,
                listOf(
                    RemoteIngestionEntry(
                        entry.id,
                        entry.clientEntryId,
                        entry.nodeId,
                        entry.observationId,
                        "accepted",
                        entry.provisionalName,
                    ),
                ),
            )
        }

        override suspend fun createUploadSession(
            request: UploadSessionRequest,
        ): RemoteUploadSession {
            uploads[request.clientUploadId] = request
            uploadRequests += request
            return uploadView(request, committed = request.clientUploadId in committedUploads)
        }

        override suspend fun uploadMedia(uploadUrl: String, file: File): RemoteUploadSession {
            val id = uploadUrl.substringAfterLast('/')
            val request = requireNotNull(uploads[id])
            if (committedUploads.add(id)) uploadedHashes += sha256(file.readBytes())
            val response = uploadView(request, committed = true)
            maybeLoseResponse("upload:$id")
            return response
        }

        override suspend fun createLabel(request: LabelCreateRequest): List<RemoteLabel> =
            error("Not used")

        private fun lifecycleNodeMutation(
            nodeId: String,
            expectedVersion: Int,
            operationId: String,
            archived: Boolean,
        ): RemoteNodeDetail {
            lifecycleOperationIds += operationId
            acceptedLifecycleOperations[operationId]?.let { return it }
            val current = requireNotNull(nodes[nodeId])
            val currentlyArchived = current.archivedAt != null || current.recordState == "archived"
            if (currentlyArchived != archived && current.version != expectedVersion) {
                throw PandaryApiException(
                    statusCode = 409,
                    message = "This record changed on the server",
                    errorCode = "version_conflict",
                    expectedVersion = expectedVersion,
                    currentVersion = current.version,
                )
            }
            return if (currentlyArchived == archived) {
                current
            } else {
                current.copy(
                    recordState = if (archived) "archived" else "ready",
                    archivedAt = if (archived) "2026-08-12T10:01:00Z" else null,
                    version = current.version + 1,
                    updatedAt = "2026-08-12T10:01:00Z",
                ).also { updated -> nodes[nodeId] = updated }.also {
                    acceptedLifecycleOperations[operationId] = it
                }
            }
        }

        private fun uploadView(
            request: UploadSessionRequest,
            committed: Boolean,
        ): RemoteUploadSession = RemoteUploadSession(
            id = request.clientUploadId,
            clientUploadId = request.clientUploadId,
            ingestionEntryId = request.ingestionEntryId,
            expectedSha256 = request.expectedSha256,
            expectedSize = request.expectedSize,
            committedSize = if (committed) request.expectedSize else 0,
            mimeType = request.mimeType,
            status = if (committed) "committed" else "pending",
            expiresAt = "2026-08-05T10:00:00Z",
            media = if (committed) {
                RemoteMediaAsset(
                    id = request.clientUploadId,
                    sha256 = request.expectedSha256,
                    mimeType = request.mimeType,
                    byteSize = request.expectedSize,
                    status = "available",
                )
            } else {
                null
            },
            uploadUrl = if (committed) null else "/api/v1/media/uploads/${request.clientUploadId}",
        )

        private fun remoteNode(
            id: String,
            parentId: String?,
            kind: String,
            name: String?,
            version: Int,
        ) = RemoteNodeDetail(
            id = id,
            parentId = parentId,
            kind = RemoteNodeKind(kind, kind),
            provisionalName = name,
            description = null,
            recordState = "ready",
            version = version,
            properties = buildJsonObject { put("android_location_kind", "House") },
            createdAt = "2026-08-04T10:00:00Z",
            updatedAt = "2026-08-04T10:00:00Z",
            archivedAt = null,
        )

        private fun processingRun(response: RemoteNodeProcess, retrySupported: Boolean) =
            RemoteProcessingRun(
                id = response.runId,
                profileRevisionId = response.profileRevisionId,
                observationId = response.observationId,
                state = response.state,
                createdAt = "2026-08-12T10:00:00Z",
                updatedAt = "2026-08-12T10:00:00Z",
                retryIdempotencySupported = retrySupported,
            )

        fun publishWebEdit(nodeId: String, name: String) {
            val existing = requireNotNull(nodes[nodeId])
            val changeId = PandaryIdentity.newUuidV7().toString()
            nodes[nodeId] = existing.copy(
                provisionalName = name,
                version = existing.version + 1,
                attributes = listOf(
                    buildJsonObject {
                        put("id", PandaryIdentity.newUuidV7().toString())
                        put("key", "colour")
                        put("display_name", "Colour")
                        put("value", "accepted colour")
                        put("source_kind", "user")
                        put("review_state", "accepted")
                    },
                ),
                labels = listOf(
                    buildJsonObject {
                        put("id", PandaryIdentity.newUuidV7().toString())
                        put("token", "label-token")
                        put("human_code", "ABCDE-FGHIJ-X")
                        put("template_revision", "standard-v2")
                        put("status", "active")
                    },
                ),
                updatedAt = "2026-08-04T10:05:00Z",
            )
            publishedChangePages = null
            publishedChanges = listOf(
                RemoteChange(
                    id = changeId,
                    entityType = "node",
                    entityId = nodeId,
                    operation = "updated",
                    entityVersion = existing.version + 1,
                    changedFields = buildJsonObject { put("provisional_name", name) },
                    operationId = PandaryIdentity.newUuidV7().toString(),
                    createdAt = "2026-08-04T10:05:00Z",
                ),
            )
        }

        fun putNode(nodeId: String, version: Int, name: String = "Server record") {
            nodes[nodeId] = remoteNode(nodeId, null, "item", name, version)
        }

        /** A record the server had before this phone, and the change that announces it. */
        fun putExisting(name: String, isContainer: Boolean): RemoteChange {
            val id = PandaryIdentity.newUuidV7().toString()
            nodes[id] = remoteNode(id, null, if (isContainer) "house" else "item", name, 1)
                .copy(isContainer = isContainer)
            return RemoteChange(
                id = PandaryIdentity.newUuidV7().toString(),
                entityType = "node",
                entityId = id,
                operation = "created",
                entityVersion = 1,
                changedFields = buildJsonObject {},
                operationId = null,
                createdAt = "2026-08-13T10:00:00Z",
            )
        }

        fun publishChanges(vararg changes: RemoteChange) {
            publishedChangePages = null
            publishedChanges = changes.toList()
        }

        fun publishChangePages(vararg pages: List<RemoteChange>) {
            publishedChanges = emptyList()
            publishedChangePages = pages.toList()
        }

        private fun maybeLoseResponse(key: String) {
            if (
                simulateLostResponses &&
                key.hashCode().mod(7) == 0 &&
                lostResponses.add(key)
            ) {
                throw IOException("Simulated connection loss after server commit")
            }
        }
    }

    private companion object {
        const val ACCOUNT_ID = "0198ca25-1111-7000-8000-000000000001"
        const val WORKSPACE_ID = "0198ca25-1111-7000-8000-000000000002"
        const val DEVICE_ID = "0198ca25-1111-7000-8000-000000000003"
        const val SECOND_WORKSPACE_ID = "0198ca25-1111-7000-8000-000000000101"
        const val TOMBSTONE_ID = "0198ca25-1111-7000-8000-000000000102"
        const val OLDER_TOMBSTONE_ID = "0198ca25-1111-7000-8000-000000000103"
        const val EDIT_NODE_ID = "0198ca25-1111-7000-8000-000000000004"
        const val LEGACY_UNATTEMPTED_NODE_ID = "0198ca25-1111-7000-8000-000000000005"
        const val LEGACY_REPLAY_NODE_ID = "0198ca25-1111-7000-8000-000000000006"
        const val LEGACY_UNATTEMPTED_OPERATION_ID = "0198ca25-1111-7000-8000-000000000007"
        const val LEGACY_REPLAY_OPERATION_ID = "0198ca25-1111-7000-8000-000000000008"
        const val RECOVERY_NODE_ID = "0198ca25-1111-7000-8000-000000000009"
        const val RECOVERY_OPERATION_ID = "0198ca25-1111-7000-8000-000000000010"
        const val OTHER_WORKSPACE_ID = "0198ca25-1111-7000-8000-000000000011"
        const val OTHER_WORKSPACE_OPERATION_ID = "0198ca25-1111-7000-8000-000000000012"
        const val LIFECYCLE_RECOVERY_NODE_ID = "0198ca25-1111-7000-8000-000000000013"
        const val LIFECYCLE_RECOVERY_OPERATION_ID = "0198ca25-1111-7000-8000-000000000014"
        const val LIFECYCLE_OTHER_WORKSPACE_OPERATION_ID = "0198ca25-1111-7000-8000-000000000015"
        const val LIFECYCLE_ALREADY_DESIRED_OPERATION_ID = "0198ca25-1111-7000-8000-000000000016"
        const val LIFECYCLE_DELETED_OPERATION_ID = "0198ca25-1111-7000-8000-000000000017"
        const val PROCESS_NODE_ID = "0198ca25-1111-7000-8000-000000000018"
        const val PROCESS_OBSERVATION_ID = "0198ca25-1111-7000-8000-000000000019"
        const val PROCESS_PROFILE_REVISION_ID = "0198ca25-1111-7000-8000-000000000020"
        const val MOVE_CONFLICT_OPERATION_ID = "0198ca25-1111-7000-8000-000000000021"
        const val MOVE_DESTINATION_ID = "0198ca25-1111-7000-8000-000000000022"

        fun quantityAttributes(quantity: Int): List<JsonObject> = listOf(
            buildJsonObject {
                put("key", "quantity")
                put("value", quantity)
                put("review_state", "accepted")
            },
        )

        fun sha256(bytes: ByteArray): String = MessageDigest.getInstance("SHA-256")
            .digest(bytes)
            .joinToString("") { "%02x".format(it) }
    }
}

package io.github.lukaszliniewicz.pandary.data

import android.content.Context
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import io.github.lukaszliniewicz.pandary.data.local.AttributeDefinitionEntity
import io.github.lukaszliniewicz.pandary.data.local.CaptureEntity
import io.github.lukaszliniewicz.pandary.data.local.LocationEntity
import io.github.lukaszliniewicz.pandary.data.local.MediaUploadEntity
import io.github.lukaszliniewicz.pandary.data.local.OutboxEntity
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import io.github.lukaszliniewicz.pandary.data.local.ProcessingRunEntity
import io.github.lukaszliniewicz.pandary.data.local.SyncedNodeEntity
import io.github.lukaszliniewicz.pandary.domain.CaptureDraft
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CapturePersistenceState
import io.github.lukaszliniewicz.pandary.domain.CaptureProcessingTiming
import io.github.lukaszliniewicz.pandary.domain.DuplicateLocationNameException
import io.github.lukaszliniewicz.pandary.domain.LeftAs
import io.github.lukaszliniewicz.pandary.domain.LocationKind
import io.github.lukaszliniewicz.pandary.domain.ManualSplitMode
import io.github.lukaszliniewicz.pandary.domain.MarkerStrategy
import io.github.lukaszliniewicz.pandary.domain.NewLocationRequest
import io.github.lukaszliniewicz.pandary.domain.NodeKindDefinition
import io.github.lukaszliniewicz.pandary.domain.OutboxOperation
import io.github.lukaszliniewicz.pandary.domain.SplitDraft
import io.github.lukaszliniewicz.pandary.domain.SplitDraftEvidenceImage
import io.github.lukaszliniewicz.pandary.domain.SplitDraftKind
import io.github.lukaszliniewicz.pandary.domain.SplitDraftPart
import io.github.lukaszliniewicz.pandary.domain.SplitDraftSource
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.media.SplitCropLocalSource
import io.github.lukaszliniewicz.pandary.media.verifySplitCropLocalSource
import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import io.github.lukaszliniewicz.pandary.sync.AppendObservationOperationPayload
import io.github.lukaszliniewicz.pandary.sync.CaptureOperationPayload
import io.github.lukaszliniewicz.pandary.sync.LocationOperationPayload
import io.github.lukaszliniewicz.pandary.sync.NORMALIZED_ORIENTATION_V1
import io.github.lukaszliniewicz.pandary.sync.NodeAttributeOperationPayload
import io.github.lukaszliniewicz.pandary.sync.NodeEditOperationPayload
import io.github.lukaszliniewicz.pandary.sync.NodeLifecycleOperationPayload
import io.github.lukaszliniewicz.pandary.sync.NodeMoveOperationPayload
import io.github.lukaszliniewicz.pandary.sync.NodeRepresentativeMediaOperationPayload
import io.github.lukaszliniewicz.pandary.sync.NodeSplitCrop
import io.github.lukaszliniewicz.pandary.sync.NodeSplitCropRect
import io.github.lukaszliniewicz.pandary.sync.NodeSplitOperationPayload
import io.github.lukaszliniewicz.pandary.sync.ProcessNodeOperationPayload
import io.github.lukaszliniewicz.pandary.sync.RemoteNodeDetail
import io.github.lukaszliniewicz.pandary.sync.RemoteNodeKind
import io.github.lukaszliniewicz.pandary.sync.RequestNodeReclassificationOperationPayload
import io.github.lukaszliniewicz.pandary.sync.RetryProcessingRunOperationPayload
import java.io.File
import java.math.BigDecimal
import java.security.MessageDigest
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class PandaryRepositoryTest {
    private lateinit var database: PandaryDatabase
    private lateinit var repository: PandaryRepository

    @Before
    fun setUp() {
        val context = ApplicationProvider.getApplicationContext<Context>()
        database = Room.inMemoryDatabaseBuilder(context, PandaryDatabase::class.java)
            .allowMainThreadQueries()
            .build()
        repository = PandaryRepository(database, context.filesDir)
    }

    @After
    fun tearDown() {
        database.close()
    }

    @Test
    fun manualReadyAndNeedsReviewProcessingUsesTheExactFlaggedSourceAndFrozenAuthority() =
        runBlocking {
            val dao = database.pandaryDao()
            repository.activateWorkspace(WORKSPACE_ID, "initiating-authority")
            for (state in listOf("ready", "needs_review")) {
                val remote = remoteNode(NODE_ID, "Ready fixture", null, 7).copy(
                    recordState = state,
                    observations = listOf(
                        buildJsonObject {
                            put("id", OBSERVATION_ID)
                            put("raw_user_text", "  added source stays raw  ")
                            put("processing_eligible", true)
                        },
                    ),
                )
                dao.upsertSyncedNode(remote.toEntity())
                val before = requireNotNull(dao.getSyncedNode(WORKSPACE_ID, NODE_ID))
                repository.requestCanonicalNodeProcessing(NODE_ID, OBSERVATION_ID, "run hint")
                val operation =
                    requireNotNull(
                        dao.latestOpenOperation(NODE_ID, OutboxOperation.ProcessNode.name),
                    )
                val payload = PrinterJson.format.decodeFromString<ProcessNodeOperationPayload>(
                    operation.payloadJson,
                )
                assertEquals(OBSERVATION_ID, payload.observationId)
                assertEquals("initiating-authority", payload.authorityKey)
                assertEquals("run hint", payload.contextNote)
                assertEquals(before, dao.getSyncedNode(WORKSPACE_ID, NODE_ID))
                dao.supersedeOperation(operation.id, 20L)
            }
        }

    @Test
    fun manualReadyProcessingRejectsOriginAndMissingFlagSourcesButAcceptsStructuralRecords() =
        runBlocking {
            val dao = database.pandaryDao()
            repository.activateWorkspace(WORKSPACE_ID, "initiating-authority")
            val origin = buildJsonObject {
                put("id", OBSERVATION_ID)
                put("role", "origin")
                put("source_kind", "ingestion")
                put("processing_eligible", false)
            }
            val oldServer = buildJsonObject { put("id", OBSERVATION_ID) }
            val eligible =
                buildJsonObject {
                    put("id", OBSERVATION_ID)
                    put("processing_eligible", true)
                }
            val fixtures = listOf(
                remoteNode(NODE_ID, "Origin", null, 7).copy(observations = listOf(origin)),
                remoteNode(NODE_ID, "Older server", null, 7).copy(observations = listOf(oldServer)),
            )
            for (remote in fixtures) {
                dao.upsertSyncedNode(remote.toEntity())
                val before = dao.observeOutbox(WORKSPACE_ID).first()
                val failure = runCatching {
                    repository.requestCanonicalNodeProcessing(NODE_ID, OBSERVATION_ID, null)
                }.exceptionOrNull()
                assertTrue(failure?.message.orEmpty().contains("no eligible evidence"))
                assertEquals(before, dao.observeOutbox(WORKSPACE_ID).first())
            }
            // Places and containers are processed like any record since b5ed8d4.
            dao.upsertSyncedNode(
                remoteNode(
                    NODE_ID,
                    "Shelf",
                    null,
                    7,
                    kind = RemoteNodeKind("shelf", "Shelf", isStructural = true),
                )
                    .copy(observations = listOf(eligible))
                    .toEntity(),
            )
            repository.requestCanonicalNodeProcessing(NODE_ID, OBSERVATION_ID, null)
            assertEquals(
                OBSERVATION_ID,
                PrinterJson.format.decodeFromString<ProcessNodeOperationPayload>(
                    requireNotNull(
                        dao.latestOpenOperation(NODE_ID, OutboxOperation.ProcessNode.name),
                    ).payloadJson,
                ).observationId,
            )
        }

    @Test
    fun completedPreviousProcessingDoesNotBlockAnIndependentEligibleSupplement() = runBlocking {
        val dao = database.pandaryDao()
        repository.activateWorkspace(WORKSPACE_ID, "initiating-authority")
        val newObservationId = "0198ca25-1111-7000-8000-000000000098"
        val remote = remoteNode(NODE_ID, "Ready fixture", null, 7).copy(
            observations = listOf(
                buildJsonObject {
                    put("id", OBSERVATION_ID)
                    put("processing_eligible", false)
                },
                buildJsonObject {
                    put("id", newObservationId)
                    put("processing_eligible", true)
                },
            ),
        )
        dao.upsertSyncedNode(remote.toEntity())
        dao.upsertProcessingRun(
            ProcessingRunEntity(
                id = RUN_ID, workspaceId = WORKSPACE_ID, nodeId = NODE_ID,
                observationId = OBSERVATION_ID, profileRevisionId = PROFILE_ID,
                state = "succeeded", requestedAt = 10L, completedAt = 20L, updatedAt = 20L,
            ),
        )
        repository.requestCanonicalNodeProcessing(NODE_ID, newObservationId, null)
        val operation =
            requireNotNull(dao.latestOpenOperation(NODE_ID, OutboxOperation.ProcessNode.name))
        val payload = PrinterJson.format.decodeFromString<ProcessNodeOperationPayload>(
            operation.payloadJson,
        )
        assertEquals(newObservationId, payload.observationId)
        assertEquals("initiating-authority", payload.authorityKey)
        assertEquals("succeeded", requireNotNull(dao.getProcessingRun(WORKSPACE_ID, RUN_ID)).state)
    }

    @Test
    fun supplementalDraftFreezesTargetAndAuthorityWithoutSchedulingWork() = runBlocking {
        val dao = database.pandaryDao()
        repository.activateWorkspace(WORKSPACE_ID, "authority-a")
        val home = requireNotNull(repository.observeSnapshot().first().currentLocation)
        val book = remoteNode(NODE_ID, "Glasses", null, 1).copy(
            provisionalName = null,
            kind = RemoteNodeKind("book", "Book"),
            book = buildJsonObject {
                put("title", "Glasses")
                put("review_state", "accepted")
            },
        )
        dao.upsertSyncedNode(book.toEntity())
        val draft = CaptureDraft(
            id = repository.allocateCaptureId(),
            locationId = home.id,
            mode = CaptureMode.Write,
            textNote = "  Original note  ",
            targetNodeId = NODE_ID,
            targetNodeTitle = "UI must not supply authority",
            targetAuthorityKey = "authority-a",
        )
        val first = repository.persistCaptureDraft(draft)
        assertEquals("Glasses", first.targetNodeTitle)
        assertEquals("Add to Glasses", first.title)
        assertEquals("authority-a", first.targetAuthorityKey)
        assertEquals("  Original note  ", first.textNote)
        assertTrue(dao.getMediaUploads(first.id).isEmpty())
        assertTrue(dao.observeOutbox(WORKSPACE_ID).first().none { it.aggregateId == first.id })
        dao.upsertSyncedNode(remoteNode(NODE_ID, "Updated title", null, 2).toEntity())
        assertEquals("Glasses", repository.persistCaptureDraft(draft).targetNodeTitle)
        assertTrue(
            runCatching {
                repository.persistCaptureDraft(draft.copy(targetNodeId = null))
            }.isFailure,
        )
        assertTrue(
            runCatching {
                repository.persistCaptureDraft(draft.copy(targetNodeId = SECOND_NODE_ID))
            }.isFailure,
        )
        repository.activateWorkspace(WORKSPACE_ID, "authority-b")
        assertTrue(runCatching { repository.persistCaptureDraft(draft) }.isFailure)
        assertTrue(runCatching { repository.finalizeCaptureDraft(draft.id) }.isFailure)
        repository.activateWorkspace(OTHER_WORKSPACE_ID, "authority-a")
        assertTrue(runCatching { repository.finalizeCaptureDraft(draft.id) }.isFailure)
        assertEquals("Draft", requireNotNull(dao.getCapture(first.id)).persistenceState)
    }

    @Test
    fun normalDraftCannotBecomeSupplementAndUnavailableTargetsAreRejected() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID, "authority-a")
        val home = requireNotNull(repository.observeSnapshot().first().currentLocation)
        val draft =
            CaptureDraft(
                repository.allocateCaptureId(),
                home.id,
                CaptureMode.Write,
                textNote = "note",
            )
        repository.persistCaptureDraft(draft)
        assertTrue(
            runCatching {
                repository.persistCaptureDraft(
                    draft.copy(targetNodeId = NODE_ID, targetAuthorityKey = "authority-a"),
                )
            }.isFailure,
        )
        repository.discardCaptureDraft(draft.id)
        val supplement = draft.copy(targetNodeId = NODE_ID, targetAuthorityKey = "authority-a")
        assertTrue(runCatching { repository.persistCaptureDraft(supplement) }.isFailure)
        val node = remoteNode(NODE_ID, "Archived", null, 1)
        database.pandaryDao().upsertSyncedNode(node.toEntity(archivedAt = 1))
        assertTrue(runCatching { repository.persistCaptureDraft(supplement) }.isFailure)
        database.pandaryDao().upsertSyncedNode(node.toEntity(deletedAt = 1))
        assertTrue(runCatching { repository.persistCaptureDraft(supplement) }.isFailure)
    }

    @Test
    fun supplementalFinalizationAllocatesOneUploadChainAppendAndSeparateProcess() = runBlocking {
        val dao = database.pandaryDao()
        repository.activateWorkspace(WORKSPACE_ID, "authority-a")
        val home = requireNotNull(repository.observeSnapshot().first().currentLocation)
        dao.upsertSyncedNode(
            remoteNode(NODE_ID, "Glasses", null, 1).copy(recordState = "captured").toEntity(),
        )
        val draft = CaptureDraft(
            id = repository.allocateCaptureId(),
            locationId = home.id,
            mode = CaptureMode.SnapAndSpeak,
            textNote = "note",
            photoPaths = listOf("/original/1.jpg", "/original/2.jpg"),
            audioPath = "/original/note.m4a",
            targetNodeId = NODE_ID,
            targetAuthorityKey = "authority-a",
        )
        repository.persistCaptureDraft(draft)
        val first = repository.finalizeCaptureDraft(draft.id)
        val operations = dao.observeOutbox(WORKSPACE_ID).first()
        val append = operations.single { it.operation == OutboxOperation.AppendObservation.name }
        val payload = PrinterJson.format.decodeFromString<AppendObservationOperationPayload>(
            append.payloadJson,
        )
        val uploads = payload.mediaUploadIds.map { requireNotNull(dao.getOutbox(it)) }
        assertNull(uploads.first().dependencyId)
        assertEquals(uploads[0].id, uploads[1].dependencyId)
        assertEquals(uploads[1].id, uploads[2].dependencyId)
        assertEquals(uploads.last().id, append.dependencyId)
        val process = operations.single { it.operation == OutboxOperation.ProcessNode.name }
        assertEquals(append.id, process.dependencyId)
        val processPayload = PrinterJson.format.decodeFromString<ProcessNodeOperationPayload>(
            process.payloadJson,
        )
        assertEquals(payload.observationId, processPayload.observationId)
        assertEquals(NODE_ID, processPayload.nodeId)
        assertEquals("authority-a", processPayload.authorityKey)
        assertEquals(first, repository.finalizeCaptureDraft(draft.id))
        assertEquals(operations, dao.observeOutbox(WORKSPACE_ID).first())
        val capture = requireNotNull(dao.getCapture(draft.id))
        assertNull(capture.ingestionBatchId)
        assertNull(capture.ingestionEntryId)
        assertNull(capture.clientEntryId)
        assertEquals(payload.observationId, capture.observationId)
        assertEquals(
            setOf("/original/1.jpg", "/original/2.jpg", "/original/note.m4a"),
            repository.referencedCaptureMediaPaths(),
        )
        assertEquals(
            0,
            repository.observeSnapshot().first().locations.single {
                it.id == home.id
            }.directCaptureCount,
        )
        assertTrue(
            dao.observeOutbox(WORKSPACE_ID).first().none {
                it.operation ==
                    OutboxOperation.CreateObservation.name
            },
        )
        repository.activateWorkspace(WORKSPACE_ID, "authority-b")
        assertTrue(
            dao.eligibleOperations(WORKSPACE_ID, "authority-b", Long.MAX_VALUE, 100).none {
                it.id in payload.mediaUploadIds || it.id == append.id || it.id == process.id
            },
        )
    }

    @Test
    fun structuralSupplementKeepsItsTimingAndTextOnlyNeedsNoUpload() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID, "authority-a")
        val home = requireNotNull(repository.observeSnapshot().first().currentLocation)
        database.pandaryDao().upsertSyncedNode(
            remoteNode(
                NODE_ID,
                "Shelf",
                null,
                1,
                kind = RemoteNodeKind("shelf", "Shelf", isStructural = true),
            ).toEntity(),
        )
        val record = repository.saveCapture(
            CaptureDraft(
                id = repository.allocateCaptureId(),
                locationId = home.id,
                mode = CaptureMode.Write,
                textNote = "shelf note",
                targetNodeId = NODE_ID,
                targetAuthorityKey = "authority-a",
            ),
        )
        // Places and containers are processed like any record since b5ed8d4, so the
        // chosen timing is kept and a processing request follows the text-only append.
        assertEquals(CaptureProcessingTiming.Now, record.processingTiming)
        assertTrue(database.pandaryDao().getMediaUploads(record.id).isEmpty())
        val operations = database.pandaryDao().observeOutbox(WORKSPACE_ID).first()
        val append = operations.single { it.operation == OutboxOperation.AppendObservation.name }
        assertNull(append.dependencyId)
        assertEquals(
            append.id,
            operations.single { it.operation == OutboxOperation.ProcessNode.name }.dependencyId,
        )
    }

    @Test
    fun nodeKindCacheIsAuthorityScopedAndSnapshotReportsItsCurrentIdentity() = runBlocking {
        val workspaceId = "node-kind-workspace"
        val firstAuthority = "node-kind-authority-a"
        val secondAuthority = "node-kind-authority-b"
        val definition = NodeKindDefinition("kind-a", "archive-crate", "Archive crate")
        repository.activateWorkspace(workspaceId, firstAuthority)
        val firstGeneration = database.pandaryDao().getSetting(ACTIVE_SESSION_GENERATION)
            ?.value?.toLongOrNull() ?: 0L

        assertTrue(
            repository.cacheNodeKinds(
                workspaceId,
                firstAuthority,
                firstGeneration,
                listOf(definition),
            ),
        )
        assertEquals(listOf(definition), repository.cachedNodeKinds(workspaceId, firstAuthority))
        assertTrue(repository.cachedNodeKinds(workspaceId, secondAuthority).isEmpty())
        val firstSnapshot = repository.observeSnapshot().first()
        assertEquals(firstAuthority, firstSnapshot.authorityKey)
        assertEquals(listOf(definition), firstSnapshot.nodeKinds)

        repository.activateWorkspace(workspaceId, secondAuthority)
        val secondSnapshot = repository.observeSnapshot().first()
        assertEquals(secondAuthority, secondSnapshot.authorityKey)
        assertTrue(secondSnapshot.nodeKinds.isEmpty())
        assertEquals(
            false,
            repository.cacheNodeKinds(
                workspaceId,
                firstAuthority,
                firstGeneration,
                listOf(definition.copy(displayName = "Stale response")),
            ),
        )
        assertTrue(repository.cachedNodeKinds(workspaceId, secondAuthority).isEmpty())
    }

    @Test
    fun malformedNodeKindsPreserveCacheAndRetiredCustomContainersCannotBeCreated() = runBlocking {
        val workspaceId = "node-kind-create-workspace"
        val authority = "node-kind-create-authority"
        repository.activateWorkspace(workspaceId, authority)
        val dao = database.pandaryDao()
        val generation = dao.getSetting(ACTIVE_SESSION_GENERATION)?.value?.toLongOrNull() ?: 0L
        val definition = NodeKindDefinition(
            id = "archive-crate-id",
            key = "archive-crate",
            displayName = "Archive crate",
            icon = "archive",
            suggestsChildren = true,
            usuallyPortable = true,
        )
        assertTrue(
            repository.cacheNodeKinds(workspaceId, authority, generation, listOf(definition)),
        )

        val invalid = definition.copy(id = "duplicate-id")
        val invalidResponse = runCatching {
            repository.cacheNodeKinds(
                workspaceId,
                authority,
                generation,
                listOf(definition, invalid),
            )
        }.exceptionOrNull()
        assertTrue(invalidResponse is IllegalArgumentException)
        assertEquals(listOf(definition), repository.cachedNodeKinds(workspaceId, authority))

        val parent = requireNotNull(repository.observeSnapshot().first().currentLocation)
        val created = repository.createLocation(
            NewLocationRequest(
                parentId = parent.id,
                name = "Photo archive",
                kind = LocationKind.OtherSpace,
                markerStrategy = MarkerStrategy.MarkLater,
                canonicalKindKey = definition.key,
            ),
        )
        assertEquals(LocationKind.OtherSpace, created.kind)
        assertEquals(definition.key, created.canonicalKindKey)
        assertEquals(definition.displayName, created.kindLabel)
        assertTrue(created.isStorage)
        assertEquals(definition.icon, created.kindIcon)
        val createOperation = requireNotNull(dao.latestOpenNodeOperation(created.id))
        val payload = PrinterJson.format.decodeFromString<LocationOperationPayload>(
            createOperation.payloadJson,
        )
        assertEquals(definition.key, payload.canonicalKindKey)
        assertEquals(definition.key, dao.getLocationInWorkspace(workspaceId, created.id)?.kind)

        assertTrue(repository.cacheNodeKinds(workspaceId, authority, generation, emptyList()))
        val beforeCount = dao.countLocations(workspaceId)
        val retiredTypeFailure = runCatching {
            repository.createLocation(
                NewLocationRequest(
                    parentId = parent.id,
                    name = "Retired type",
                    kind = LocationKind.OtherSpace,
                    markerStrategy = MarkerStrategy.MarkLater,
                    canonicalKindKey = definition.key,
                ),
            )
        }.exceptionOrNull()
        assertEquals(
            "Refresh place types before choosing this type.",
            retiredTypeFailure?.message,
        )
        assertEquals(beforeCount, dao.countLocations(workspaceId))
    }

    @Test
    fun siblingNamesAreUniqueAfterNormalizationButReusableElsewhere() = runBlocking {
        repository.ensureInitialized()
        val home = repository.observeSnapshot().first().currentLocation!!
        val garage = repository.createLocation(
            NewLocationRequest(home.id, "Garage", LocationKind.Garage, MarkerStrategy.MarkLater),
        )

        val duplicate = runCatching {
            repository.createLocation(
                NewLocationRequest(
                    home.id,
                    "  GARAGE  ",
                    LocationKind.Room,
                    MarkerStrategy.MarkLater,
                ),
            )
        }.exceptionOrNull()
        assertTrue(duplicate is DuplicateLocationNameException)

        val nestedGarage = repository.createLocation(
            NewLocationRequest(
                garage.id,
                "Garage",
                LocationKind.OtherSpace,
                MarkerStrategy.MarkLater,
            ),
        )
        assertEquals(garage.id, nestedGarage.parentId)
    }

    @Test
    fun rootNamesAreAlsoUnique() = runBlocking {
        repository.ensureInitialized()

        val duplicate = runCatching {
            repository.createLocation(
                NewLocationRequest(null, "home", LocationKind.House, MarkerStrategy.MarkLater),
            )
        }.exceptionOrNull()

        assertTrue(duplicate is DuplicateLocationNameException)
    }

    @Test
    fun initializationQueuesTheRootExactlyOnce() = runBlocking {
        repository.ensureInitialized()
        repository.ensureInitialized()

        val snapshot = repository.observeSnapshot().first()
        assertEquals(1, snapshot.locations.size)
        assertEquals(
            1,
            snapshot.outbox.count { it.operation == OutboxOperation.CreateLocation },
        )
    }

    @Test
    fun workspaceActivationClaimsOfflineRowsOnlyOnceAndRestoresEachCurrentLocation() = runBlocking {
        repository.ensureInitialized()
        repository.activateWorkspace("workspace-a")
        val homeA = requireNotNull(repository.observeSnapshot().first().currentLocation)
        val roomA = repository.createLocation(
            NewLocationRequest(homeA.id, "Room A", LocationKind.Room, MarkerStrategy.MarkLater),
        )

        val now = System.currentTimeMillis()
        database.pandaryDao().insertLocation(
            LocationEntity(
                id = "location-b",
                workspaceId = "workspace-b",
                parentId = null,
                parentScope = "__root__",
                name = "Home B",
                normalizedName = "home b",
                kind = LocationKind.House.name,
                markerStrategy = MarkerStrategy.MarkLater.name,
                shortCode = "WKB000000001",
                createdAt = now,
            ),
        )
        database.pandaryDao().insertLocation(
            LocationEntity(
                id = "offline-after-login",
                workspaceId = null,
                parentId = null,
                parentScope = "__root__",
                name = "Offline later",
                normalizedName = "offline later",
                kind = LocationKind.OtherSpace.name,
                markerStrategy = MarkerStrategy.MarkLater.name,
                shortCode = "OFF000000001",
                createdAt = now + 1,
            ),
        )

        repository.activateWorkspace("workspace-b")
        val workspaceB = repository.observeSnapshot().first()
        assertEquals("location-b", workspaceB.currentLocation?.id)
        assertEquals(listOf("location-b"), workspaceB.locations.map { it.id })
        assertNull(database.pandaryDao().getLocation("offline-after-login")?.workspaceId)

        repository.activateWorkspace("workspace-a")
        val workspaceA = repository.observeSnapshot().first()
        assertEquals(roomA.id, workspaceA.currentLocation?.id)
        assertTrue(workspaceA.locations.all { it.id != "location-b" })
        assertTrue(workspaceA.locations.all { it.id != "offline-after-login" })
    }

    @Test
    fun inactiveWorkspaceCountIsOpaqueScopedAndDoesNotDoubleCountFallbackRows() = runBlocking {
        repository.activateWorkspace("workspace-a")
        val now = System.currentTimeMillis()
        val dao = database.pandaryDao()
        val nonTerminalStates = listOf(
            SyncState.Pending,
            SyncState.Syncing,
            SyncState.Retrying,
            SyncState.Failed,
            SyncState.Conflict,
        )
        nonTerminalStates.forEachIndexed { index, state ->
            dao.insertOutbox(
                OutboxEntity(
                    id = "inactive-operation-$index",
                    workspaceId = "workspace-b",
                    aggregateType = "node",
                    aggregateId = "inactive-aggregate-$index",
                    operation = OutboxOperation.EditNode.name,
                    createdAt = now + index,
                    state = state.name,
                ),
            )
        }
        dao.insertOutbox(
            OutboxEntity(
                id = "terminal-inactive-operation",
                workspaceId = "workspace-b",
                aggregateType = "node",
                aggregateId = "terminal-inactive",
                operation = OutboxOperation.EditNode.name,
                createdAt = now + 10,
                state = SyncState.Synced.name,
            ),
        )
        dao.insertOutbox(
            OutboxEntity(
                id = "unscoped-operation",
                aggregateType = "node",
                aggregateId = "unscoped",
                operation = OutboxOperation.EditNode.name,
                createdAt = now + 11,
                state = SyncState.Pending.name,
            ),
        )
        dao.upsertCapture(
            CaptureEntity(
                id = "fallback-capture",
                workspaceId = "workspace-b",
                locationId = "missing-location",
                mode = CaptureMode.Snap.name,
                title = "Fallback capture",
                textNote = null,
                photoPath = null,
                audioPath = null,
                quantity = null,
                createdAt = now,
                updatedAt = now,
                syncState = SyncState.Pending.name,
                persistenceState = CapturePersistenceState.Finalized.name,
            ),
        )
        dao.upsertCapture(
            CaptureEntity(
                id = "represented-capture",
                workspaceId = "workspace-b",
                locationId = "missing-location",
                mode = CaptureMode.Snap.name,
                title = "Represented capture",
                textNote = null,
                photoPath = null,
                audioPath = null,
                quantity = null,
                createdAt = now,
                updatedAt = now,
                syncState = SyncState.Pending.name,
                persistenceState = CapturePersistenceState.Finalized.name,
            ),
        )
        dao.insertOutbox(
            OutboxEntity(
                id = "represented-capture-operation",
                workspaceId = "workspace-b",
                aggregateType = "capture",
                aggregateId = "represented-capture",
                operation = OutboxOperation.CreateObservation.name,
                createdAt = now + 12,
                state = SyncState.Pending.name,
            ),
        )
        dao.upsertMediaUpload(
            MediaUploadEntity(
                id = "fallback-media",
                workspaceId = "workspace-b",
                captureId = "represented-capture",
                mediaKind = "photo",
                position = 0,
                path = "/captures/fallback-media.jpg",
                mimeType = "image/jpeg",
                state = SyncState.Pending.name,
                createdAt = now,
                updatedAt = now,
            ),
        )

        val inactive = repository.observeSnapshot().first()
        assertEquals(8, inactive.inactiveWorkspaceRetainedCount)
        assertTrue(inactive.outbox.none { it.id == "unscoped-operation" })
        assertEquals(
            listOf("unscoped-operation"),
            inactive.unscopedOutbox.map { it.id },
        )

        repository.activateWorkspace("workspace-b")
        val switched = repository.observeSnapshot().first()
        assertEquals(1, switched.inactiveWorkspaceRetainedCount)
        assertEquals(
            listOf("unscoped-operation"),
            switched.unscopedOutbox.map { it.id },
        )
    }

    @Test
    fun tombstonedOrMissingCanonicalIdsHideLocalPlacesAndCapturesWithoutDeletingEvidence() =
        runBlocking {
            val workspaceId = "workspace-tombstone-projection"
            repository.activateWorkspace(workspaceId)
            val hiddenPlace = requireNotNull(repository.observeSnapshot().first().currentLocation)
            val safePlace = repository.createLocation(
                NewLocationRequest(
                    hiddenPlace.id,
                    "Still available",
                    LocationKind.Room,
                    MarkerStrategy.MarkLater,
                ),
                makeCurrent = false,
            )
            val missingPlace = repository.createLocation(
                NewLocationRequest(
                    safePlace.id,
                    "Missing remotely",
                    LocationKind.Box,
                    MarkerStrategy.MarkLater,
                ),
                makeCurrent = false,
            )
            repository.saveCapture(
                CaptureDraft(
                    id = hiddenPlace.id,
                    locationId = safePlace.id,
                    mode = CaptureMode.Snap,
                    textNote = "Durable local evidence must remain on disk and in Room.",
                    photoPaths = listOf("/tmp/tombstone-projection.jpg"),
                ),
            )
            repository.saveCapture(
                CaptureDraft(
                    id = missingPlace.id,
                    locationId = safePlace.id,
                    mode = CaptureMode.Snap,
                    textNote = "Legacy 404 markers must not leak local projections either.",
                    photoPaths = listOf("/tmp/missing-projection.jpg"),
                ),
            )
            database.pandaryDao().upsertSyncedNode(
                SyncedNodeEntity(
                    id = hiddenPlace.id,
                    workspaceId = workspaceId,
                    parentId = null,
                    kindKey = "unknown",
                    title = null,
                    recordState = "deleted",
                    version = 2,
                    detailJson = "{}",
                    deletedAt = 1_000L,
                    tombstoneId = "0198ca25-1111-7000-8000-000000000201",
                    tombstoneDeletionVersion = 2,
                    tombstonePurgeAfter = 2_000L,
                    updatedAt = 1_000L,
                ),
            )
            database.pandaryDao().upsertSyncedNode(
                SyncedNodeEntity(
                    id = missingPlace.id,
                    workspaceId = workspaceId,
                    parentId = null,
                    kindKey = "unknown",
                    title = null,
                    recordState = "missing",
                    version = 0,
                    detailJson = "{}",
                    updatedAt = 1_500L,
                ),
            )

            repository.reconcileActiveWorkspace()
            val snapshot = repository.observeSnapshot().first()

            assertTrue(snapshot.locations.none { it.id == hiddenPlace.id })
            assertTrue(snapshot.locations.none { it.id == missingPlace.id })
            assertTrue(snapshot.captures.none { it.id == hiddenPlace.id })
            assertTrue(snapshot.captures.none { it.id == missingPlace.id })
            assertEquals(safePlace.id, snapshot.currentLocationId)
            assertEquals(safePlace.id, snapshot.currentLocation?.id)
            assertTrue(
                database.pandaryDao().getLocationInWorkspace(workspaceId, hiddenPlace.id) != null,
            )
            assertTrue(
                database.pandaryDao().getLocationInWorkspace(workspaceId, missingPlace.id) != null,
            )
            assertTrue(
                database.pandaryDao().getCaptureInWorkspace(workspaceId, hiddenPlace.id) != null,
            )
            assertTrue(
                database.pandaryDao().getCaptureInWorkspace(workspaceId, missingPlace.id) != null,
            )
            assertTrue(runCatching { repository.selectLocation(hiddenPlace.id) }.isFailure)
            assertTrue(runCatching { repository.selectLocation(missingPlace.id) }.isFailure)
        }

    @Test
    fun anArchivedPlaceIsOfferedNowhereAndComesBackWhenRestored() = runBlocking {
        val workspaceId = "workspace-archived-place"
        repository.activateWorkspace(workspaceId)
        val dao = database.pandaryDao()
        val archived = requireNotNull(repository.observeSnapshot().first().currentLocation)
        val shelf = repository.createLocation(
            NewLocationRequest(null, "Shelf", LocationKind.Shelf, MarkerStrategy.MarkLater),
            makeCurrent = false,
        )
        val row = requireNotNull(dao.getLocation(archived.id))
        dao.upsertLocation(row.copy(archivedAt = 1_000L))
        repository.reconcileActiveWorkspace()

        val without = repository.observeSnapshot().first()
        assertEquals(listOf(shelf.id), without.places.map { it.id })
        assertEquals(listOf(shelf.id), without.captureDestinations.map { it.id })
        // Where the next photos go is for the person to say, not the first place in the list.
        assertNull(without.currentLocationId)
        assertNull(without.currentCaptureDestination)

        dao.upsertLocation(row)
        val back = repository.observeSnapshot().first()
        assertTrue(back.places.any { it.id == archived.id })
        assertEquals(archived.id, back.currentLocationId)

        dao.upsertLocation(row.copy(archivedAt = 2_000L))
        val again = repository.createLocation(
            NewLocationRequest(null, archived.name, LocationKind.House, MarkerStrategy.MarkLater),
        )
        assertEquals(again.id, repository.observeSnapshot().first().currentLocationId)
    }

    @Test
    fun captureAndPrintIntentAreWrittenToDurableOutbox() = runBlocking {
        repository.ensureInitialized()
        val home = repository.observeSnapshot().first().currentLocation!!
        val box = repository.createLocation(
            NewLocationRequest(home.id, "Blue box", LocationKind.Box, MarkerStrategy.PrintLabel),
        )
        val captureId = repository.allocateCaptureId()
        repository.saveCapture(
            CaptureDraft(
                id = captureId,
                locationId = box.id,
                mode = CaptureMode.SnapAndWrite,
                textNote = "Odd wrench; classify later",
                photoPaths = listOf("/captures/wrench-1.jpg", "/captures/wrench-2.jpg"),
                quantity = 3,
            ),
        )

        val snapshot = repository.observeSnapshot().first()
        assertEquals(1, snapshot.captures.size)
        assertEquals("Home › Blue box", snapshot.captures.single().locationBreadcrumb)
        assertEquals(2, snapshot.captures.single().photoPaths.size)
        assertEquals(3, snapshot.captures.single().quantity)
        assertTrue(snapshot.outbox.any { it.operation == OutboxOperation.CreateLocation })
        assertTrue(snapshot.outbox.any { it.operation == OutboxOperation.BindLabel })
        assertTrue(snapshot.outbox.any { it.operation == OutboxOperation.CreateObservation })
        assertEquals(2, snapshot.outbox.count { it.operation == OutboxOperation.UploadMedia })
        assertEquals(snapshot.outbox.size, snapshot.outbox.map { it.id }.distinct().size)
        assertEquals(
            setOf("/captures/wrench-1.jpg", "/captures/wrench-2.jpg"),
            repository.referencedCaptureMediaPaths(),
        )
    }

    @Test
    fun firstDraftIsDurableButCreatesNoIngestionOrMediaWork() = runBlocking {
        repository.ensureInitialized()
        val home = repository.observeSnapshot().first().currentLocation!!
        val draft = CaptureDraft(
            id = repository.allocateCaptureId(),
            locationId = home.id,
            mode = CaptureMode.Snap,
            photoPaths = listOf("/captures/draft-first.jpg"),
            processingTiming = CaptureProcessingTiming.Later,
        )

        val persisted = repository.persistCaptureDraft(draft)
        val entity = requireNotNull(database.pandaryDao().getCapture(draft.id))
        val snapshot = repository.observeSnapshot().first()

        assertEquals(CapturePersistenceState.Draft, persisted.persistenceState)
        assertEquals("Draft", entity.persistenceState)
        assertEquals("Later", entity.processingTiming)
        assertEquals("none", entity.processingIntent)
        assertNull(entity.ingestionBatchId)
        assertNull(entity.ingestionEntryId)
        assertNull(entity.clientEntryId)
        assertNull(entity.observationId)
        assertTrue(snapshot.captures.isEmpty())
        assertEquals(draft.id, snapshot.activeCaptureDraft?.id)
        assertEquals(CapturePersistenceState.Draft, snapshot.activeCaptureDraft?.persistenceState)
        assertTrue(snapshot.outbox.none { it.aggregateId == draft.id })
        assertTrue(database.pandaryDao().getMediaUploads(draft.id).isEmpty())
        assertEquals(setOf("/captures/draft-first.jpg"), repository.referencedCaptureMediaPaths())
    }

    @Test
    fun amendingDraftReplacesTheExactOrderedPhotoRowsUnderTheSameId() = runBlocking {
        repository.ensureInitialized()
        val home = repository.observeSnapshot().first().currentLocation!!
        val captureId = repository.allocateCaptureId()
        repository.persistCaptureDraft(
            CaptureDraft(
                id = captureId,
                locationId = home.id,
                mode = CaptureMode.Snap,
                photoPaths = listOf("/captures/first.jpg"),
            ),
        )
        repository.persistCaptureDraft(
            CaptureDraft(
                id = captureId,
                locationId = home.id,
                mode = CaptureMode.Snap,
                photoPaths = listOf(
                    "/captures/replacement-second.jpg",
                    "/captures/replacement-first.jpg",
                ),
            ),
        )

        val photos = database.pandaryDao().getCapturePhotos(captureId)
        assertEquals(
            listOf("/captures/replacement-second.jpg", "/captures/replacement-first.jpg"),
            photos.map { it.path },
        )
        assertEquals(listOf(0, 1), photos.map { it.position })
        assertEquals(
            CapturePersistenceState.Draft,
            repository.observeSnapshot().first().activeCaptureDraft?.persistenceState,
        )
        assertTrue(repository.observeSnapshot().first().outbox.none { it.aggregateId == captureId })

        val blocked = runCatching {
            repository.persistCaptureDraft(
                CaptureDraft(
                    id = repository.allocateCaptureId(),
                    locationId = home.id,
                    mode = CaptureMode.Snap,
                    photoPaths = listOf("/captures/another.jpg"),
                ),
            )
        }.exceptionOrNull()
        assertTrue(blocked?.message.orEmpty().contains("Finish or discard"))
    }

    @Test
    fun aRequestIsSentAsOneAndNotWithoutWords() = runBlocking {
        repository.ensureInitialized()
        val home = repository.observeSnapshot().first().currentLocation!!
        val draft = CaptureDraft(
            id = repository.allocateCaptureId(),
            locationId = home.id,
            mode = CaptureMode.Snap,
            photoPaths = listOf("/captures/sensor.jpg"),
            processingTiming = CaptureProcessingTiming.Request,
        )
        repository.persistCaptureDraft(draft)
        val refused = runCatching { repository.finalizeCaptureDraft(draft.id) }.exceptionOrNull()
        assertEquals("Say or write what you want done.", refused?.message)

        repository.persistCaptureDraft(
            draft.copy(mode = CaptureMode.SnapAndSpeak, audioPath = "/captures/request.m4a"),
        )
        repository.finalizeCaptureDraft(draft.id)
        val operation = repository.observeSnapshot().first().outbox.single {
            it.aggregateId == draft.id && it.operation == OutboxOperation.CreateObservation
        }
        val payload = PrinterJson.format.decodeFromString<CaptureOperationPayload>(
            requireNotNull(database.pandaryDao().getOutbox(operation.id)).payloadJson,
        )
        assertTrue(payload.isRequest)
        assertEquals("none", payload.processingIntent)
    }

    @Test
    fun finalizationCreatesOneObservationAndAllMediaExactlyOnce() = runBlocking {
        repository.ensureInitialized()
        val home = repository.observeSnapshot().first().currentLocation!!
        val captureId = repository.allocateCaptureId()
        repository.persistCaptureDraft(
            CaptureDraft(
                id = captureId,
                locationId = home.id,
                mode = CaptureMode.SnapAndSpeak,
                photoPaths = listOf("/captures/first.jpg", "/captures/second.jpg"),
                audioPath = "/captures/note.m4a",
                processingTiming = CaptureProcessingTiming.Later,
            ),
        )

        val first = repository.finalizeCaptureDraft(captureId)
        val identities = requireNotNull(database.pandaryDao().getCapture(captureId)).let {
            listOf(it.ingestionBatchId, it.ingestionEntryId, it.clientEntryId, it.observationId)
        }
        val repeated = repository.finalizeCaptureDraft(captureId)
        val snapshot = repository.observeSnapshot().first()
        val captureOperation = snapshot.outbox.single {
            it.aggregateId == captureId && it.operation == OutboxOperation.CreateObservation
        }
        val payloadJson = requireNotNull(
            database.pandaryDao().getOutbox(captureOperation.id),
        ).payloadJson
        val payload = PrinterJson.format.decodeFromString<CaptureOperationPayload>(payloadJson)

        assertEquals(CapturePersistenceState.Finalized, first.persistenceState)
        assertEquals(CapturePersistenceState.Finalized, repeated.persistenceState)
        assertEquals(
            identities,
            requireNotNull(database.pandaryDao().getCapture(captureId)).let {
                listOf(it.ingestionBatchId, it.ingestionEntryId, it.clientEntryId, it.observationId)
            },
        )
        assertEquals("none", payload.processingIntent)
        assertFalse("is_request" in payloadJson)
        assertEquals(
            1,
            snapshot.outbox.count {
                it.aggregateId == captureId && it.operation == OutboxOperation.CreateObservation
            },
        )
        assertEquals(3, database.pandaryDao().getMediaUploads(captureId).size)
        assertEquals(3, snapshot.outbox.count { it.operation == OutboxOperation.UploadMedia })
        assertEquals(listOf(captureId), snapshot.captures.map { it.id })
        assertNull(snapshot.activeCaptureDraft)
    }

    @Test
    fun discardingDraftDeletesOnlyTheDurableRowsAndReturnsFormerPaths() = runBlocking {
        repository.ensureInitialized()
        val home = repository.observeSnapshot().first().currentLocation!!
        val captureId = repository.allocateCaptureId()
        repository.persistCaptureDraft(
            CaptureDraft(
                id = captureId,
                locationId = home.id,
                mode = CaptureMode.SnapAndSpeak,
                photoPaths = listOf("/captures/discard-first.jpg", "/captures/discard-second.jpg"),
                audioPath = "/captures/discard-note.m4a",
            ),
        )

        val paths = repository.discardCaptureDraft(captureId)

        assertEquals(
            listOf(
                "/captures/discard-first.jpg",
                "/captures/discard-second.jpg",
                "/captures/discard-note.m4a",
            ),
            paths,
        )
        assertNull(database.pandaryDao().getCapture(captureId))
        assertTrue(database.pandaryDao().getCapturePhotos(captureId).isEmpty())
        assertTrue(database.pandaryDao().getMediaUploads(captureId).isEmpty())
        assertTrue(repository.observeSnapshot().first().outbox.none { it.aggregateId == captureId })
        assertTrue(repository.observeSnapshot().first().captures.none { it.id == captureId })
        assertNull(repository.observeSnapshot().first().activeCaptureDraft)
        assertTrue(repository.discardCaptureDraft(captureId).isEmpty())
    }

    @Test
    fun processingTimingPersistsDefaultOrNoneWithoutPinningARevision() = runBlocking {
        repository.ensureInitialized()
        val home = repository.observeSnapshot().first().currentLocation!!
        val nowCaptureId = repository.allocateCaptureId()
        val laterCaptureId = repository.allocateCaptureId()
        repository.saveCapture(
            CaptureDraft(
                id = nowCaptureId,
                locationId = home.id,
                mode = CaptureMode.Write,
                textNote = "Process this now",
            ),
        )
        repository.saveCapture(
            CaptureDraft(
                id = laterCaptureId,
                locationId = home.id,
                mode = CaptureMode.Snap,
                photoPaths = listOf("/captures/later.jpg"),
                processingTiming = CaptureProcessingTiming.Later,
            ),
        )

        val operations = repository.observeSnapshot().first().outbox
        suspend fun payloadFor(captureId: String): Pair<String, CaptureOperationPayload> {
            val operationId = operations.single {
                it.aggregateId == captureId && it.operation == OutboxOperation.CreateObservation
            }.id
            val payloadJson = requireNotNull(
                database.pandaryDao().getOutbox(operationId),
            ).payloadJson
            return payloadJson to
                PrinterJson.format.decodeFromString<CaptureOperationPayload>(payloadJson)
        }

        val (nowJson, nowPayload) = payloadFor(nowCaptureId)
        val (laterJson, laterPayload) = payloadFor(laterCaptureId)
        assertEquals("default", nowPayload.processingIntent)
        assertEquals("none", laterPayload.processingIntent)
        assertTrue("processing_profile_revision_id" !in nowJson)
        assertTrue("processing_profile_revision_id" !in laterJson)
    }

    @Test
    fun editsAndMovesAppendOrderedOperationsInsteadOfOverwritingIntent() = runBlocking {
        repository.ensureInitialized()
        val home = repository.observeSnapshot().first().currentLocation!!
        val room = repository.createLocation(
            NewLocationRequest(home.id, "Workshop", LocationKind.Room, MarkerStrategy.MarkLater),
        )
        repository.renameLocation(room.id, "Small workshop")
        repository.moveLocation(room.id, null)

        val operations = repository.observeSnapshot().first().outbox
            .filter { it.aggregateId == room.id }
        assertEquals(
            setOf(
                OutboxOperation.CreateLocation,
                OutboxOperation.EditNode,
                OutboxOperation.MoveNode,
            ),
            operations.map { it.operation }.toSet(),
        )
        assertEquals(3, operations.map { it.id }.distinct().size)
    }

    @Test
    fun titleOnlyCanonicalEditQueuesSparsePayloadButPreservesCachedDetailAndServerVersion() =
        runBlocking {
            repository.activateWorkspace(WORKSPACE_ID)
            val description = "d".repeat(100_000)
            val remote = remoteNode(
                id = NODE_ID,
                name = "Old printer",
                description = description,
                version = 7,
                properties = buildJsonObject {
                    put("classification", "bluetooth-printer")
                    put("important", true)
                },
            )
            database.pandaryDao().upsertSyncedNode(remote.toEntity())

            repository.editCanonicalNode(
                nodeId = NODE_ID,
                requestedName = "  Field printer  ",
                requestedDescription = null,
                descriptionEdited = false,
            )

            val operation = requireNotNull(
                database.pandaryDao().latestOpenOperation(NODE_ID, OutboxOperation.EditNode.name),
            )
            val payload = PrinterJson.format.decodeFromString<NodeEditOperationPayload>(
                operation.payloadJson,
            )
            assertEquals(7, payload.expectedVersion)
            assertEquals("Field printer", payload.provisionalName)
            assertEquals(null, payload.description)
            assertEquals(false, payload.descriptionEdited)
            assertEquals(null, payload.properties)
            assertTrue(operation.payloadJson.contains("\"description_edited\":false"))

            val optimistic =
                requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, NODE_ID))
            assertEquals(7, optimistic.version)
            assertEquals("Field printer", optimistic.title)
            assertEquals(
                description,
                PrinterJson.format.decodeFromString<RemoteNodeDetail>(
                    optimistic.detailJson,
                ).description,
            )

            val repeatedSave = runCatching {
                repository.editCanonicalNode(
                    NODE_ID,
                    "Another printer",
                    null,
                    descriptionEdited = false,
                )
            }.exceptionOrNull()
            assertTrue(repeatedSave?.message.orEmpty().contains("waiting to sync"))
            assertEquals(
                1,
                repository.observeSnapshot().first().outbox.count {
                    it.aggregateId == NODE_ID && it.operation == OutboxOperation.EditNode
                },
            )
        }

    @Test
    fun explicitDescriptionClearIsDurableWhileMissingStaleAndTerminalCachesFailClosed() =
        runBlocking {
            repository.activateWorkspace(WORKSPACE_ID)
            val editable = remoteNode(
                id = NODE_ID,
                name = "Editable record",
                description = "Existing description",
                version = 3,
            )
            database.pandaryDao().upsertSyncedNode(editable.toEntity())

            repository.editCanonicalNode(
                NODE_ID,
                "Editable record",
                "   ",
                descriptionEdited = true,
            )
            val edit = requireNotNull(
                database.pandaryDao().latestOpenOperation(NODE_ID, OutboxOperation.EditNode.name),
            )
            assertTrue(edit.payloadJson.contains("\"description\":null"))
            assertEquals(
                null,
                PrinterJson.format.decodeFromString<NodeEditOperationPayload>(
                    edit.payloadJson,
                ).description,
            )
            assertTrue(
                PrinterJson.format.decodeFromString<NodeEditOperationPayload>(
                    edit.payloadJson,
                ).descriptionEdited,
            )
            assertEquals(
                null,
                PrinterJson.format.decodeFromString<NodeEditOperationPayload>(
                    edit.payloadJson,
                ).properties,
            )

            val missing = runCatching {
                repository.editCanonicalNode("missing", "Missing", null, descriptionEdited = false)
            }.exceptionOrNull()
            assertTrue(missing?.message.orEmpty().contains("not stored"))

            val archived = remoteNode("archived", "Archived", null, version = 1).toEntity(
                archivedAt = 10,
            )
            val deleted = remoteNode("deleted", "Deleted", null, version = 1).toEntity(
                deletedAt = 10,
            )
            val stale = remoteNode("stale", "Stale", null, version = 2).toEntity().copy(version = 1)
            for (node in listOf(archived, deleted, stale)) {
                database.pandaryDao().upsertSyncedNode(node)
            }

            listOf("archived", "deleted", "stale").forEach { nodeId ->
                val failure = runCatching {
                    repository.editCanonicalNode(nodeId, "Changed", null, descriptionEdited = false)
                }.exceptionOrNull()
                assertTrue(failure != null)
            }
            assertTrue(
                repository.observeSnapshot().first().outbox.none {
                    it.aggregateId in setOf("archived", "deleted", "stale") &&
                        it.operation == OutboxOperation.EditNode
                },
            )
        }

    @Test
    fun typedPropertySetAndClearAreDurableVersionedAndPreserveCompleteCachedDetail() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val remote = remoteNode(NODE_ID, "Field printer", null, version = 7).copy(
            attributes = listOf(
                buildJsonObject {
                    put("key", "quantity")
                    put("display_name", "Quantity")
                    put("value", 3)
                    put("review_state", "accepted")
                },
                buildJsonObject {
                    put("key", "dimensions")
                    put("display_name", "Dimensions")
                    put("value", "20 × 10 mm")
                    put("review_state", "accepted")
                },
            ),
        )
        database.pandaryDao().upsertSyncedNode(remote.toEntity())
        database.pandaryDao().replaceAttributeDefinitions(
            WORKSPACE_ID,
            listOf(
                definition("quantity", "number", "{\"integer\":true,\"minimum\":1}"),
                definition("dimensions", "measurement", "{}"),
            ),
        )

        repository.setCanonicalNodeAttribute(NODE_ID, "quantity", JsonPrimitive(4))
        val set = requireNotNull(
            database.pandaryDao().latestOpenOperation(
                NODE_ID,
                OutboxOperation.SetNodeAttribute.name,
            ),
        )
        val setPayload = PrinterJson.format.decodeFromString<NodeAttributeOperationPayload>(
            set.payloadJson,
        )
        assertEquals(7, setPayload.expectedVersion)
        assertEquals("quantity", setPayload.stableKey)
        assertEquals("definition-quantity", setPayload.definitionId)
        assertEquals(1, setPayload.definitionRevision)
        assertEquals(JsonPrimitive(4), setPayload.value)
        val unchanged = requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, NODE_ID))
        assertEquals(7, unchanged.version)
        assertEquals(
            remote.attributes,
            PrinterJson.format.decodeFromString<RemoteNodeDetail>(unchanged.detailJson).attributes,
        )

        database.pandaryDao().supersedeOperation(set.id, 20L)
        val unsupported = runCatching {
            repository.setCanonicalNodeAttribute(NODE_ID, "dimensions", JsonPrimitive("20 × 10 mm"))
        }.exceptionOrNull()
        assertTrue(unsupported?.message.orEmpty().contains("only show"))
        repository.clearCanonicalNodeAttribute(NODE_ID, "quantity")
        val clear = requireNotNull(
            database.pandaryDao().latestOpenOperation(
                NODE_ID,
                OutboxOperation.ClearNodeAttribute.name,
            ),
        )
        val clearPayload = PrinterJson.format.decodeFromString<NodeAttributeOperationPayload>(
            clear.payloadJson,
        )
        assertEquals(7, clearPayload.expectedVersion)
        assertEquals("quantity", clearPayload.stableKey)
        assertEquals("definition-quantity", clearPayload.definitionId)
        assertEquals(1, clearPayload.definitionRevision)
        assertEquals(null, clearPayload.value)
    }

    @Test
    fun canonicalItemMovePinsVersionUpdatesLocalContainmentAndRejectsUnsafeDestinations() =
        runBlocking {
            repository.activateWorkspace(WORKSPACE_ID)
            val destination = remoteNode(
                id = DESTINATION_ID,
                name = "Workshop shelf",
                description = null,
                version = 4,
                kind = RemoteNodeKind("shelf", "Shelf", isStructural = true),
            )
            val source = remoteNode(
                id = NODE_ID,
                name = "Field printer",
                description = "Ready",
                version = 7,
                parentId = OLD_PARENT_ID,
            )
            val itemDestination = remoteNode(
                id = NON_STRUCTURAL_DESTINATION_ID,
                name = "Another item",
                description = null,
                version = 2,
            )
            listOf(source, destination, itemDestination).forEach { remote ->
                database.pandaryDao().upsertSyncedNode(remote.toEntity())
            }

            repository.moveCanonicalItem(NODE_ID, DESTINATION_ID)

            val operation = requireNotNull(
                database.pandaryDao().latestOpenOperation(NODE_ID, OutboxOperation.MoveNode.name),
            )
            val payload = PrinterJson.format.decodeFromString<NodeMoveOperationPayload>(
                operation.payloadJson,
            )
            assertEquals(7, payload.expectedVersion)
            assertEquals(DESTINATION_ID, payload.newParentId)
            assertEquals("Android catalogue move", payload.reason)
            val optimistic =
                requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, NODE_ID))
            assertEquals(DESTINATION_ID, optimistic.parentId)
            assertEquals(7, optimistic.version)
            val optimisticDetail = PrinterJson.format.decodeFromString<RemoteNodeDetail>(
                optimistic.detailJson,
            )
            assertEquals(DESTINATION_ID, optimisticDetail.parentId)
            assertTrue(optimisticDetail.breadcrumb.isEmpty())

            val repeat = runCatching {
                repository.moveCanonicalItem(NODE_ID, null)
            }.exceptionOrNull()
            assertTrue(repeat?.message.orEmpty().contains("waiting to sync"))

            val secondSource = source.copy(id = SECOND_NODE_ID, parentId = null)
            database.pandaryDao().upsertSyncedNode(secondSource.toEntity())
            val unsafe = runCatching {
                repository.moveCanonicalItem(SECOND_NODE_ID, NON_STRUCTURAL_DESTINATION_ID)
            }.exceptionOrNull()
            assertTrue(unsafe?.message.orEmpty().contains("place or container"))
            assertEquals(
                null,
                database.pandaryDao().latestOpenOperation(
                    SECOND_NODE_ID,
                    OutboxOperation.MoveNode.name,
                ),
            )
        }

    @Test
    fun fittingRemembersWhereAPartWasKeptAndAnOrdinaryMoveEndsIt() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val board = remoteNode(NODE_ID, "ESP32", null, version = 7)
            .copy(parentId = OLD_PARENT_ID)
        val sensor = remoteNode(NON_STRUCTURAL_DESTINATION_ID, "Sensor", null, version = 2)
        val second = sensor.copy(id = SECOND_NODE_ID)
        val room = remoteNode(DESTINATION_ID, "Living room", null, version = 1).let {
            it.copy(kind = it.kind.copy(key = "room", isStructural = true))
        }
        listOf(board, sensor, second, room).forEach { remote ->
            database.pandaryDao().upsertSyncedNode(remote.toEntity())
        }
        suspend fun detail(): RemoteNodeDetail = PrinterJson.format.decodeFromString(
            requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, NODE_ID)).detailJson,
        )
        suspend fun move(to: String?, asPart: Boolean): NodeMoveOperationPayload {
            repository.moveCanonicalItem(NODE_ID, to, asPart)
            val queued = requireNotNull(
                database.pandaryDao()
                    .latestOpenOperation(NODE_ID, OutboxOperation.MoveNode.name),
            )
            database.pandaryDao().supersedeOperation(queued.id, 1L)
            return PrinterJson.format.decodeFromString(queued.payloadJson)
        }

        val refused = runCatching { repository.moveCanonicalItem(NODE_ID, DESTINATION_ID, true) }
        assertTrue(refused.exceptionOrNull()?.message.orEmpty().contains("no parts"))

        assertTrue(move(NON_STRUCTURAL_DESTINATION_ID, asPart = true).asPart)
        assertEquals(true to OLD_PARENT_ID, detail().run { isPart to keptBeforeId })
        // Straight into another thing, it still goes back to its old place.
        move(SECOND_NODE_ID, asPart = true)
        assertEquals(true to OLD_PARENT_ID, detail().run { isPart to keptBeforeId })
        assertFalse(move(null, asPart = false).asPart)
        assertEquals(false to null, detail().run { isPart to keptBeforeId })
    }

    @Test
    fun quantitySplitPinsTheExactPartitionAndLeavesCanonicalCacheUntouchedUntilAck() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val source = remoteNode(
            id = NODE_ID,
            name = "Cable ties",
            description = "One bundle",
            version = 7,
        ).copy(
            attributes = listOf(
                buildJsonObject {
                    put("key", "quantity")
                    put("value", 5)
                    put("review_state", "accepted")
                },
            ),
        )
        database.pandaryDao().upsertSyncedNode(source.toEntity())

        repository.splitCanonicalQuantity(
            nodeId = NODE_ID,
            firstQuantity = 2,
            firstName = "Cable ties · drawer",
            secondName = "Cable ties · bench",
        )

        val operation = requireNotNull(
            database.pandaryDao().latestOpenOperation(NODE_ID, OutboxOperation.SplitNode.name),
        )
        val payload = PrinterJson.format.decodeFromString<NodeSplitOperationPayload>(
            operation.payloadJson,
        )
        assertEquals(7, payload.expectedVersion)
        assertEquals(5, payload.sourceQuantity)
        assertEquals(listOf(2, 3), payload.parts.map { it.quantity })
        assertEquals(
            listOf("Cable ties · drawer", "Cable ties · bench"),
            payload.parts.map { it.name },
        )
        assertEquals(2, payload.parts.map { it.id }.distinct().size)
        payload.parts.forEach { part -> java.util.UUID.fromString(part.id) }
        val unchanged = requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, NODE_ID))
        assertEquals(7, unchanged.version)
        assertEquals("ready", unchanged.recordState)

        val repeat = runCatching {
            repository.splitCanonicalQuantity(NODE_ID, 1, "First", "Second")
        }.exceptionOrNull()
        assertTrue(repeat?.message.orEmpty().contains("waiting to sync"))
    }

    @Test
    fun manualDivideSplitPinsRichPayloadExactEvidenceAndOutboxIdentityAtomically() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val mediaId = "00000000-0000-0000-0000-000000000201"
        val source = remoteNode(NODE_ID, "Cable ties", "One bundle", version = 7).copy(
            attributes = listOf(
                buildJsonObject {
                    put("key", "quantity")
                    put("value", 5)
                    put("review_state", "accepted")
                },
            ),
            observations = listOf(
                buildJsonObject {
                    put("id", OBSERVATION_ID)
                    putJsonArray("media") {
                        add(
                            buildJsonObject {
                                put("id", mediaId)
                                put("mime_type", "image/jpeg")
                                put("position", 0)
                            },
                        )
                    }
                },
            ),
        )
        database.pandaryDao().upsertSyncedNode(source.toEntity())
        val firstResultId = "0198ca25-1111-7000-8000-000000000013"
        val secondResultId = "0198ca25-1111-7000-8000-000000000014"
        val draft = SplitDraft(
            source = SplitDraftSource(
                workspaceId = WORKSPACE_ID,
                nodeId = NODE_ID,
                expectedVersion = 7,
                kindKey = "item",
                kindLabel = "Item",
                title = "Cable ties",
                canonicalQuantity = 5,
                evidenceImages = listOf(
                    SplitDraftEvidenceImage(mediaId, "image/jpeg · evidence 1", localPath = null),
                ),
            ),
            mode = ManualSplitMode.DivideQuantity,
            parts = listOf(
                SplitDraftPart(
                    id = firstResultId,
                    name = "  Cable ties · drawer  ",
                    description = "  Near the bench  ",
                    quantityText = "2",
                    representativeMediaId = mediaId,
                ),
                SplitDraftPart(
                    id = secondResultId,
                    name = "Cable ties · shelf",
                    quantityText = "3",
                ),
            ),
            note = "  Separate storage groups  ",
        )

        repository.queueManualSplit(draft)

        val operation = requireNotNull(
            database.pandaryDao().latestOpenOperation(NODE_ID, OutboxOperation.SplitNode.name),
        )
        java.util.UUID.fromString(operation.id)
        val payload = PrinterJson.format.decodeFromString<NodeSplitOperationPayload>(
            operation.payloadJson,
        )
        assertEquals(7, payload.expectedVersion)
        assertNull(payload.sourceQuantity)
        assertNull(payload.proposalId)
        assertEquals(true, payload.inheritSourceFacts)
        assertEquals("Separate storage groups", payload.note)
        assertEquals(listOf(firstResultId, secondResultId), payload.parts.map { it.id })
        assertEquals(listOf("item", "item"), payload.parts.map { it.kindKey })
        assertEquals(
            listOf("Cable ties · drawer", "Cable ties · shelf"),
            payload.parts.map {
                it.provisionalName
            },
        )
        assertEquals(listOf(2, 3), payload.parts.map { it.quantity })
        assertEquals("Near the bench", payload.parts.first().description)
        assertEquals(mediaId, payload.parts.first().representativeMediaId)
        assertTrue(
            payload.parts.all {
                it.name == null && it.proposalPosition == null &&
                    it.crop == null
            },
        )
        val unchanged = requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, NODE_ID))
        assertEquals(7, unchanged.version)
        assertEquals("ready", unchanged.recordState)

        val repeat = runCatching { repository.queueManualSplit(draft) }.exceptionOrNull()
        assertTrue(repeat?.message.orEmpty().contains("waiting to sync"))
    }

    @Test
    fun untouchedReviewSplitQueuesPositionsWithoutUserOverrideFields() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val mediaId = "00000000-0000-0000-0000-000000000201"
        val proposalId = "0198ca25-1111-7000-8000-000000000010"
        val source = remoteNode(NODE_ID, "Desk capture", null, version = 7).copy(
            observations = listOf(
                buildJsonObject {
                    put("id", OBSERVATION_ID)
                    putJsonArray("media") {
                        add(
                            buildJsonObject {
                                put("id", mediaId)
                                put("mime_type", "image/jpeg")
                                put("position", 0)
                            },
                        )
                    }
                },
            ),
        )
        database.pandaryDao().upsertSyncedNode(source.toEntity())
        val draft = SplitDraft(
            source = SplitDraftSource(
                workspaceId = WORKSPACE_ID,
                nodeId = NODE_ID,
                expectedVersion = 7,
                kindKey = "item",
                kindLabel = "Item",
                title = "Desk capture",
                canonicalQuantity = null,
                evidenceImages = listOf(SplitDraftEvidenceImage(mediaId, "image/jpeg", null)),
                availableKinds = listOf(SplitDraftKind("item", "Item")),
            ),
            mode = ManualSplitMode.CreateDistinctItems,
            proposalId = proposalId,
            parts = listOf(
                SplitDraftPart(
                    id = "0198ca25-1111-7000-8000-000000000013",
                    name = "Book",
                    quantityText = "1",
                    proposalPosition = 0,
                    kindKey = "item",
                    kindLabel = "Item",
                    allowedEvidenceMediaIds = listOf(mediaId),
                    proposalOriginalName = "Book",
                    proposalOriginalDescription = "",
                    proposalOriginalQuantity = 1,
                    proposalOriginalKindKey = "item",
                ),
                SplitDraftPart(
                    id = "0198ca25-1111-7000-8000-000000000014",
                    name = "Cable",
                    proposalPosition = 1,
                    kindKey = "item",
                    kindLabel = "Item",
                    proposalOriginalName = "Cable",
                    proposalOriginalDescription = "",
                    proposalOriginalKindKey = "item",
                ),
            ),
        )

        repository.queueSplit(draft)

        val operation = requireNotNull(
            database.pandaryDao().latestOpenOperation(NODE_ID, OutboxOperation.SplitNode.name),
        )
        val payload = PrinterJson.format.decodeFromString<NodeSplitOperationPayload>(
            operation.payloadJson,
        )
        assertEquals(proposalId, payload.proposalId)
        assertEquals(listOf(0, 1), payload.parts.map { part -> part.proposalPosition })
        assertTrue(
            payload.parts.all { part ->
                part.provisionalName == null && part.description == null && part.quantity == null &&
                    part.kindKey == null && part.representativeMediaId == null && part.crop == null
            },
        )
    }

    @Test
    fun verifiedLocalCropQueuesExactPayloadAndRejectsChangedDetachedOrIncompleteOriginals() =
        runBlocking {
            repository.activateWorkspace(WORKSPACE_ID)
            val mediaId = "0198ca25-1111-7000-8000-000000000201"
            val uploadId = "0198ca25-1111-7000-8000-000000000202"
            val photo = File(
                ApplicationProvider.getApplicationContext<Context>().filesDir,
                "captures/photos/crop-${System.nanoTime()}.jpg",
            ).apply {
                parentFile?.mkdirs()
                writeBytes(byteArrayOf(1, 2, 3, 4, 5, 6))
            }
            try {
                val digest = sha256(photo.readBytes())
                val source = remoteNode(NODE_ID, "Crop source", null, version = 7).copy(
                    observations = listOf(
                        buildJsonObject {
                            put("id", OBSERVATION_ID)
                            putJsonArray("media") {
                                add(
                                    buildJsonObject {
                                        put("id", mediaId)
                                        put("mime_type", "image/jpeg")
                                    },
                                )
                            }
                        },
                    ),
                )
                database.pandaryDao().upsertSyncedNode(source.toEntity())
                insertCropCapture()
                fun upload(
                    serverMediaId: String? = mediaId,
                    sha: String? = digest,
                    size: Long? = photo.length(),
                    path: String = photo.absolutePath,
                ) = MediaUploadEntity(
                    id = uploadId,
                    workspaceId = WORKSPACE_ID,
                    captureId = NODE_ID,
                    mediaKind = "photo",
                    position = 0,
                    path = path,
                    mimeType = "image/jpeg",
                    sha256 = sha,
                    byteSize = size,
                    serverMediaId = serverMediaId,
                    state = SyncState.Synced.name,
                    createdAt = 1L,
                    updatedAt = 1L,
                )
                database.pandaryDao().upsertMediaUpload(upload())
                val draft = cropDraft(mediaId, uploadId, photo.absolutePath, digest, photo.length())
                val sourceManifest = requireNotNull(
                    verifySplitCropLocalSource(
                        SplitCropLocalSource(
                            uploadId,
                            mediaId,
                            photo.absolutePath,
                            digest,
                            photo.length(),
                        ),
                        ApplicationProvider.getApplicationContext<Context>().filesDir,
                    ),
                )
                assertEquals(photo.absolutePath, sourceManifest.path)
                assertEquals(digest, sourceManifest.sha256)
                assertEquals(photo.length(), sourceManifest.byteSize)
                assertEquals(
                    upload(),
                    database.pandaryDao().getMediaUploadInWorkspace(WORKSPACE_ID, uploadId),
                )

                repository.queueSplit(draft)

                val operation =
                    requireNotNull(
                        database.pandaryDao().latestOpenOperation(
                            NODE_ID,
                            OutboxOperation.SplitNode.name,
                        ),
                    )
                val payload = PrinterJson.format.decodeFromString<NodeSplitOperationPayload>(
                    operation.payloadJson,
                )
                assertEquals(mediaId, payload.parts.first().crop?.sourceMediaId)
                assertNull(payload.parts.first().representativeMediaId)
            } finally {
                photo.delete()
            }
        }

    @Test
    fun unsafeCropSourcesNeverCreateAnOutboxRow() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val mediaId = "0198ca25-1111-7000-8000-000000000211"
        val uploadId = "0198ca25-1111-7000-8000-000000000212"
        val photo = File(
            ApplicationProvider.getApplicationContext<Context>().filesDir,
            "captures/photos/crop-failure-${System.nanoTime()}.jpg",
        ).apply {
            parentFile?.mkdirs()
            writeBytes(byteArrayOf(7, 8, 9))
        }
        try {
            val expectedDigest = sha256(photo.readBytes())
            val source = remoteNode(NODE_ID, "Crop source", null, version = 7).copy(
                observations = listOf(
                    buildJsonObject {
                        put("id", OBSERVATION_ID)
                        putJsonArray("media") {
                            add(
                                buildJsonObject {
                                    put("id", mediaId)
                                    put("mime_type", "image/jpeg")
                                },
                            )
                        }
                    },
                ),
            )
            database.pandaryDao().upsertSyncedNode(source.toEntity())
            insertCropCapture()
            fun upload(
                serverMediaId: String? = mediaId,
                sha: String? = expectedDigest,
                size: Long? = photo.length(),
            ) = MediaUploadEntity(
                id = uploadId,
                workspaceId = WORKSPACE_ID,
                captureId = NODE_ID,
                mediaKind = "photo",
                position = 0,
                path = photo.absolutePath,
                mimeType = "image/jpeg",
                sha256 = sha,
                byteSize = size,
                serverMediaId = serverMediaId,
                state = SyncState.Synced.name,
                createdAt = 1L,
                updatedAt = 1L,
            )
            val draft =
                cropDraft(mediaId, uploadId, photo.absolutePath, expectedDigest, photo.length())

            listOf(
                upload(serverMediaId = "0198ca25-1111-7000-8000-000000000299"),
                upload(sha = null),
            ).forEach { unsafe ->
                database.pandaryDao().upsertMediaUpload(unsafe)
                val failure = runCatching { repository.queueSplit(draft) }.exceptionOrNull()
                assertTrue(failure != null)
                assertNull(
                    database.pandaryDao().latestOpenOperation(
                        NODE_ID,
                        OutboxOperation.SplitNode.name,
                    ),
                )
            }
            database.pandaryDao().upsertMediaUpload(upload())
            photo.writeBytes(byteArrayOf(1, 1, 1, 1))
            val corrupt = runCatching { repository.queueSplit(draft) }.exceptionOrNull()
            assertTrue(corrupt?.message.orEmpty().contains("not available for a safe crop"))
            assertNull(
                database.pandaryDao().latestOpenOperation(NODE_ID, OutboxOperation.SplitNode.name),
            )
        } finally {
            photo.delete()
        }
    }

    @Test
    fun manualSplitFailsClosedWhenTheCapturedVersionIsStaleWithoutWritingAnOutboxRow() =
        runBlocking {
            repository.activateWorkspace(WORKSPACE_ID)
            database.pandaryDao().upsertSyncedNode(
                remoteNode(NODE_ID, "Cable ties", null, version = 8).toEntity(),
            )
            val draft = SplitDraft(
                source = SplitDraftSource(
                    workspaceId = WORKSPACE_ID,
                    nodeId = NODE_ID,
                    expectedVersion = 7,
                    kindKey = "item",
                    kindLabel = "Item",
                    title = "Cable ties",
                    canonicalQuantity = null,
                    evidenceImages = emptyList(),
                ),
                mode = ManualSplitMode.CreateDistinctItems,
                parts = listOf(
                    SplitDraftPart("0198ca25-1111-7000-8000-000000000015", "Cable ties · one"),
                    SplitDraftPart("0198ca25-1111-7000-8000-000000000016", "Cable ties · two"),
                ),
            )

            val failure = runCatching { repository.queueManualSplit(draft) }.exceptionOrNull()

            assertTrue(failure?.message.orEmpty().contains("changed while the split was open"))
            assertNull(
                database.pandaryDao().latestOpenOperation(NODE_ID, OutboxOperation.SplitNode.name),
            )
        }

    @Test
    fun coverSelectionPinsExactAttachedImageAndLeavesCanonicalCacheUntouchedUntilAck() =
        runBlocking {
            repository.activateWorkspace(WORKSPACE_ID)
            val observationId = "00000000-0000-0000-0000-000000000101"
            val firstMediaId = "00000000-0000-0000-0000-000000000201"
            val secondMediaId = "00000000-0000-0000-0000-000000000202"
            val source = remoteNode(NODE_ID, "Photo set", null, version = 7).copy(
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

            repository.setCanonicalRepresentativeMedia(NODE_ID, secondMediaId)

            val operation = requireNotNull(
                database.pandaryDao().latestOpenOperation(
                    NODE_ID,
                    OutboxOperation.SetRepresentativeMedia.name,
                ),
            )
            val payload = PrinterJson.format.decodeFromString<
                NodeRepresentativeMediaOperationPayload,
                >(
                operation.payloadJson,
            )
            assertEquals(7, payload.expectedVersion)
            assertEquals(secondMediaId, payload.mediaAssetId)
            val unchanged =
                requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, NODE_ID))
            assertEquals(firstMediaId, unchanged.representativeMediaId)
            assertEquals(7, unchanged.version)

            val duplicate = runCatching {
                repository.setCanonicalRepresentativeMedia(NODE_ID, firstMediaId)
            }.exceptionOrNull()
            assertTrue(duplicate?.message.orEmpty().contains("waiting to sync"))

            database.pandaryDao().supersedeOperation(operation.id, 20L)
            val manual = source.copy(
                representativeMediaId = secondMediaId,
                representativeMediaSource = "manual",
            )
            database.pandaryDao().upsertSyncedNode(manual.toEntity())
            repository.setCanonicalRepresentativeMedia(NODE_ID, null)
            val automatic = requireNotNull(
                database.pandaryDao().latestOpenOperation(
                    NODE_ID,
                    OutboxOperation.SetRepresentativeMedia.name,
                ),
            )
            assertEquals(
                null,
                PrinterJson.format.decodeFromString<NodeRepresentativeMediaOperationPayload>(
                    automatic.payloadJson,
                ).mediaAssetId,
            )
        }

    @Test
    fun archiveAndRestoreQueueOnlyDurablePinnedLifecycleIntentWithoutChangingTheCache() =
        runBlocking {
            repository.activateWorkspace(WORKSPACE_ID)
            val active = remoteNode(NODE_ID, "Field printer", "Ready", version = 7)
            database.pandaryDao().upsertSyncedNode(active.toEntity())

            repository.setCanonicalNodeArchived(NODE_ID, archived = true, LeftAs.WornOut)

            val archive = requireNotNull(
                database.pandaryDao().latestOpenOperation(
                    NODE_ID,
                    OutboxOperation.ArchiveNode.name,
                ),
            )
            assertEquals(
                NodeLifecycleOperationPayload(expectedVersion = 7, reason = "worn_out"),
                PrinterJson.format.decodeFromString<NodeLifecycleOperationPayload>(
                    archive.payloadJson,
                ),
            )
            assertEquals(SyncState.Pending.name, archive.state)
            val unchanged =
                requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, NODE_ID))
            assertEquals(7, unchanged.version)
            assertEquals("ready", unchanged.recordState)
            assertEquals(null, unchanged.archivedAt)

            val repeat = runCatching {
                repository.setCanonicalNodeArchived(NODE_ID, archived = true)
            }.exceptionOrNull()
            assertTrue(repeat?.message.orEmpty().contains("waiting to sync"))

            database.pandaryDao().supersedeOperation(archive.id, 20L)
            database.pandaryDao().upsertSyncedNode(
                active.copy(
                    recordState = "archived",
                    archivedAt = "2026-08-12T10:01:00Z",
                    version = 8,
                ).toEntity(archivedAt = 20L),
            )
            repository.setCanonicalNodeArchived(NODE_ID, archived = false)
            val restore = requireNotNull(
                database.pandaryDao().latestOpenOperation(
                    NODE_ID,
                    OutboxOperation.RestoreNode.name,
                ),
            )
            assertEquals(
                8,
                PrinterJson.format.decodeFromString<NodeLifecycleOperationPayload>(
                    restore.payloadJson,
                ).expectedVersion,
            )

            val deleted = active.copy(
                recordState = "deleted",
                version = 9,
            ).toEntity(deletedAt = 30L)
            database.pandaryDao().upsertSyncedNode(deleted)
            val failure = runCatching {
                repository.setCanonicalNodeArchived(NODE_ID, archived = true)
            }.exceptionOrNull()
            assertTrue(failure?.message.orEmpty().contains("deleted"))
        }

    @Test
    fun processQueuesOnlyAnExactCachedCapturedObservationWithoutMutatingCanonicalState() =
        runBlocking {
            repository.activateWorkspace(WORKSPACE_ID)
            val captured = remoteNode(NODE_ID, "Field fixture", null, version = 7).copy(
                recordState = "captured",
                observations = listOf(
                    buildJsonObject { put("id", OBSERVATION_ID) },
                    buildJsonObject { put("id", "not-a-uuid") },
                ),
            )
            database.pandaryDao().upsertSyncedNode(captured.toEntity())

            repository.requestCanonicalNodeProcessing(
                nodeId = NODE_ID,
                observationId = OBSERVATION_ID,
                contextNote = "  Run-only hint  ",
            )

            val operation = requireNotNull(
                database.pandaryDao().latestOpenOperation(
                    NODE_ID,
                    OutboxOperation.ProcessNode.name,
                ),
            )
            val payload = PrinterJson.format.decodeFromString<ProcessNodeOperationPayload>(
                operation.payloadJson,
            )
            assertEquals(NODE_ID, payload.nodeId)
            assertEquals(OBSERVATION_ID, payload.observationId)
            assertEquals("Run-only hint", payload.contextNote)
            assertNull(payload.authorityKey)
            assertEquals(SyncState.Pending.name, operation.state)
            val unchanged =
                requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, NODE_ID))
            assertEquals(7, unchanged.version)
            assertEquals("captured", unchanged.recordState)

            val repeat = runCatching {
                repository.requestCanonicalNodeProcessing(NODE_ID, OBSERVATION_ID, null)
            }.exceptionOrNull()
            assertTrue(repeat?.message.orEmpty().contains("already waiting"))

            database.pandaryDao().supersedeOperation(operation.id, 20L)
            val invalid = runCatching {
                repository.requestCanonicalNodeProcessing(NODE_ID, "not-a-uuid", null)
            }.exceptionOrNull()
            assertTrue(invalid?.message.orEmpty().contains("valid cached evidence"))
        }

    @Test
    fun processingRetryRequiresExactServerCapabilityAndStaysWorkspaceScoped() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val unsupported = ProcessingRunEntity(
            id = RUN_ID,
            workspaceId = WORKSPACE_ID,
            nodeId = NODE_ID,
            observationId = OBSERVATION_ID,
            profileRevisionId = PROFILE_ID,
            state = "failed_permanent",
            retryIdempotencySupported = false,
            requestedAt = 10L,
            updatedAt = 10L,
        )
        database.pandaryDao().upsertProcessingRun(unsupported)
        database.pandaryDao().upsertProcessingRun(
            unsupported.copy(
                id = OTHER_WORKSPACE_RUN_ID,
                workspaceId = OTHER_WORKSPACE_ID,
                retryIdempotencySupported = true,
            ),
        )

        val unsupportedFailure = runCatching {
            repository.retryProcessingRun(RUN_ID)
        }.exceptionOrNull()
        assertTrue(unsupportedFailure?.message.orEmpty().contains("server needs an update"))
        assertEquals(
            0,
            repository.observeSnapshot().first().outbox.count {
                it.operation == OutboxOperation.RetryProcessingRun
            },
        )
        assertEquals(
            listOf(RUN_ID),
            repository.observeSnapshot().first().processingRuns.map {
                it.id
            },
        )

        database.pandaryDao().upsertProcessingRun(
            unsupported.copy(retryIdempotencySupported = true),
        )
        repository.retryProcessingRun(RUN_ID)

        val operation = requireNotNull(
            database.pandaryDao().latestOpenOperation(
                RUN_ID,
                OutboxOperation.RetryProcessingRun.name,
            ),
        )
        assertEquals(WORKSPACE_ID, operation.workspaceId)
        assertEquals(
            RUN_ID,
            PrinterJson.format.decodeFromString<RetryProcessingRunOperationPayload>(
                operation.payloadJson,
            ).runId,
        )
    }

    @Test
    fun reclassificationQueuesOnlyReadyCachedImageEvidenceAndLeavesRecordUntouched() = runBlocking {
        repository.activateWorkspace(WORKSPACE_ID)
        val ready = remoteNode(NODE_ID, "Power bank", "Wrong description", version = 7).copy(
            recordState = "ready",
            observations = listOf(
                buildJsonObject {
                    put("id", OBSERVATION_ID)
                    putJsonArray("media") {
                        add(
                            buildJsonObject {
                                put("id", "019ff900-0000-7000-8000-000000000099")
                                put("mime_type", "image/jpeg")
                            },
                        )
                    }
                },
            ),
        )
        database.pandaryDao().upsertSyncedNode(ready.toEntity())

        repository.requestCanonicalNodeReclassification(
            NODE_ID,
            OBSERVATION_ID,
            "  This is a Bluetooth printer  ",
        )

        val operation = requireNotNull(
            database.pandaryDao().latestOpenOperation(
                NODE_ID,
                OutboxOperation.RequestReclassification.name,
            ),
        )
        val payload = PrinterJson.format.decodeFromString<
            RequestNodeReclassificationOperationPayload,
            >(
            operation.payloadJson,
        )
        assertEquals(OBSERVATION_ID, payload.observationId)
        assertEquals("This is a Bluetooth printer", payload.correctionNote)
        val unchanged = requireNotNull(database.pandaryDao().getSyncedNode(WORKSPACE_ID, NODE_ID))
        assertEquals(7, unchanged.version)
        assertEquals("Power bank", unchanged.title)

        val repeat = runCatching {
            repository.requestCanonicalNodeReclassification(NODE_ID, OBSERVATION_ID, null)
        }.exceptionOrNull()
        assertTrue(repeat?.message.orEmpty().contains("already waiting"))
    }

    private fun remoteNode(
        id: String,
        name: String,
        description: String?,
        version: Int,
        properties: kotlinx.serialization.json.JsonObject = buildJsonObject {},
        parentId: String? = null,
        kind: RemoteNodeKind = RemoteNodeKind("item", "Item"),
    ) = RemoteNodeDetail(
        id = id,
        parentId = parentId,
        kind = kind,
        provisionalName = name,
        description = description,
        recordState = "ready",
        version = version,
        properties = properties,
        createdAt = "2026-08-12T10:00:00Z",
        updatedAt = "2026-08-12T10:00:00Z",
        archivedAt = null,
    )

    private fun RemoteNodeDetail.toEntity(archivedAt: Long? = null, deletedAt: Long? = null) =
        SyncedNodeEntity(
            id = id,
            workspaceId = WORKSPACE_ID,
            parentId = parentId,
            kindKey = kind.key,
            title = provisionalName,
            recordState = recordState,
            version = version,
            representativeMediaId = representativeMediaId,
            detailJson = PrinterJson.format.encodeToString(this),
            archivedAt = archivedAt,
            deletedAt = deletedAt,
            updatedAt = 100,
        )

    private fun definition(key: String, type: String, schema: String) = AttributeDefinitionEntity(
        workspaceId = WORKSPACE_ID,
        stableKey = key,
        definitionId = "definition-$key",
        revision = 1,
        displayName = key.replaceFirstChar { it.titlecase() },
        valueType = type,
        valueSchemaJson = schema,
        facetable = false,
        searchable = true,
        displayPriority = 0,
        searchWeight = 1.0,
        applicableKindKeysJson = "[\"item\"]",
        isSystem = false,
        retiredAt = null,
        mutationPinSupported = true,
    )

    private fun cropDraft(
        mediaId: String,
        uploadId: String,
        path: String,
        sha256: String,
        byteSize: Long,
    ) = SplitDraft(
        source = SplitDraftSource(
            workspaceId = WORKSPACE_ID,
            nodeId = NODE_ID,
            expectedVersion = 7,
            kindKey = "item",
            kindLabel = "Item",
            title = "Crop source",
            canonicalQuantity = null,
            evidenceImages = listOf(
                SplitDraftEvidenceImage(
                    mediaId = mediaId,
                    label = "image/jpeg",
                    localPath = path,
                    localUploadId = uploadId,
                    localSha256 = sha256,
                    localByteSize = byteSize,
                ),
            ),
        ),
        mode = ManualSplitMode.CreateDistinctItems,
        parts = listOf(
            SplitDraftPart(
                id = "0198ca25-1111-7000-8000-000000000213",
                name = "Cropped one",
                crop = NodeSplitCrop(
                    sourceMediaId = mediaId,
                    coordinateSpace = NORMALIZED_ORIENTATION_V1,
                    rect = NodeSplitCropRect(
                        x = BigDecimal.ZERO,
                        y = BigDecimal.ZERO,
                        width = BigDecimal.ONE,
                        height = BigDecimal.ONE,
                    ),
                ),
            ),
            SplitDraftPart(
                id = "0198ca25-1111-7000-8000-000000000214",
                name = "Second result",
            ),
        ),
    )

    private suspend fun insertCropCapture() {
        database.pandaryDao().upsertCapture(
            CaptureEntity(
                id = NODE_ID,
                workspaceId = WORKSPACE_ID,
                locationId = "crop-fixture",
                mode = CaptureMode.Snap.name,
                title = "Crop source",
                textNote = null,
                photoPath = null,
                audioPath = null,
                quantity = null,
                createdAt = 1L,
                updatedAt = 1L,
                syncState = SyncState.Synced.name,
            ),
        )
    }

    private fun sha256(bytes: ByteArray): String = MessageDigest.getInstance("SHA-256")
        .digest(bytes)
        .joinToString("") { byte -> "%02x".format(byte) }

    private companion object {
        const val WORKSPACE_ID = "0198ca25-1111-7000-8000-000000000002"
        const val NODE_ID = "0198ca25-1111-7000-8000-000000000004"
        const val OBSERVATION_ID = "0198ca25-1111-7000-8000-000000000005"
        const val RUN_ID = "0198ca25-1111-7000-8000-000000000006"
        const val PROFILE_ID = "0198ca25-1111-7000-8000-000000000007"
        const val OTHER_WORKSPACE_ID = "0198ca25-1111-7000-8000-000000000008"
        const val OTHER_WORKSPACE_RUN_ID = "0198ca25-1111-7000-8000-000000000009"
        const val DESTINATION_ID = "0198ca25-1111-7000-8000-000000000010"
        const val NON_STRUCTURAL_DESTINATION_ID = "0198ca25-1111-7000-8000-000000000011"
        const val OLD_PARENT_ID = "0198ca25-1111-7000-8000-000000000012"
        const val SECOND_NODE_ID = "0198ca25-1111-7000-8000-000000000013"
    }
}

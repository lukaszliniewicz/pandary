package io.github.lukaszliniewicz.pandary.sync

import android.content.Context
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import io.github.lukaszliniewicz.pandary.data.PandaryRepository
import io.github.lukaszliniewicz.pandary.data.local.CaptureEntity
import io.github.lukaszliniewicz.pandary.data.local.CapturePhotoEntity
import io.github.lukaszliniewicz.pandary.data.local.LocationEntity
import io.github.lukaszliniewicz.pandary.data.local.MediaUploadEntity
import io.github.lukaszliniewicz.pandary.data.local.OutboxEntity
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CapturePersistenceState
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryPlanState
import io.github.lukaszliniewicz.pandary.domain.LocationKind
import io.github.lukaszliniewicz.pandary.domain.MarkerStrategy
import io.github.lukaszliniewicz.pandary.domain.SyncState
import java.io.File
import java.io.IOException
import java.security.MessageDigest
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class CaptureRecoveryDrainerTest {
    private lateinit var context: Context
    private lateinit var database: PandaryDatabase
    private lateinit var repository: PandaryRepository
    private lateinit var scope: CoroutineScope
    private lateinit var photoFile: File

    @Before
    fun setUp() {
        context = ApplicationProvider.getApplicationContext()
        database = Room.inMemoryDatabaseBuilder(context, PandaryDatabase::class.java)
            .allowMainThreadQueries()
            .build()
        repository = PandaryRepository(database, context.filesDir)
        scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
        photoFile = File(
            context.filesDir,
            "capture-recovery-drainer/photo-${System.nanoTime()}.jpg",
        ).apply {
            parentFile!!.mkdirs()
            writeBytes(PHOTO_BYTES)
        }
    }

    @After
    fun tearDown() {
        photoFile.delete()
        photoFile.parentFile?.delete()
        scope.cancel()
        database.close()
    }

    @Test
    fun noteOnlyCreateCompletesAndLeavesSourceRowsUntouched() = runBlocking {
        val plan = createPlan(noteOnly = true)
        val before = sourceRows()
        val server = RecoveryFakeApi()
        val store = MemorySessionStore(session())

        val result = drainer(server, store).drain(plan.id)

        assertEquals(result.toString(), CaptureRecoveryPlanState.Completed, result.state)
        assertEquals(
            CaptureRecoveryPlanState.Completed,
            database.pandaryDao()
                .getCaptureRecoveryPlan(plan.id)!!.state.toPlanState(),
        )
        assertEquals(1, server.recoveryCalls)
        assertEquals(0, server.uploadSessionCalls)
        assertEquals(0, server.uploadCalls)
        assertEquals(0, server.completeCalls)
        assertTrue(server.requests.single().media.isEmpty())
        assertEquals(before, sourceRows())
    }

    @Test
    fun cancellationBeforeRecoveryCreateSideEffectPropagatesWithoutFailureState() {
        val plan = runBlocking { createPlan(noteOnly = true) }
        val before = runBlocking { sourceRows() }
        val cancellation = CancellationException("cancel before recovery receipt write")
        val server = RecoveryFakeApi().apply {
            cancelBeforeRecoverySideEffect = cancellation
        }

        val failure = runBlocking {
            runCatching { drainer(server, MemorySessionStore(session())).drain(plan.id) }
                .exceptionOrNull()
        }

        assertSame(cancellation, failure)
        assertEquals(0, server.recoveryCalls)
        assertTrue(server.requests.isEmpty())
        runBlocking {
            assertEquals(
                CaptureRecoveryPlanState.Planned,
                database.pandaryDao().getCaptureRecoveryPlan(plan.id)!!.state.toPlanState(),
            )
            assertEquals(before, sourceRows())
        }
    }

    @Test
    fun oneMediaHappyPathUsesStableManifestAndCompletesInOrder() = runBlocking {
        val plan = createPlan(noteOnly = false)
        val before = sourceRows()
        val server = RecoveryFakeApi()
        val store = MemorySessionStore(session())

        val result = drainer(server, store).drain(plan.id)

        assertEquals(result.toString(), CaptureRecoveryPlanState.Completed, result.state)
        assertEquals(1, result.uploadedMediaCount)
        assertEquals(1, server.recoveryCalls)
        assertEquals(1, server.uploadSessionCalls)
        assertEquals(1, server.uploadCalls)
        assertEquals(1, server.completeCalls)
        val request = server.requests.single()
        assertEquals(plan.targetBatchId, request.targetBatchId)
        assertEquals(plan.targetClientOperationId, request.targetClientOperationId)
        assertEquals(plan.targetEntryId, request.targetEntryId)
        assertEquals(plan.targetClientEntryId, request.targetClientEntryId)
        assertEquals(plan.targetNodeId, request.targetNodeId)
        assertEquals(plan.targetObservationId, request.targetObservationId)
        assertEquals(
            plan.media.single().clientUploadId,
            server.uploadRequests.single().clientUploadId,
        )
        assertEquals(plan.targetEntryId, server.uploadRequests.single().ingestionEntryId)
        assertEquals(before, sourceRows())
    }

    @Test
    fun hostileAbsoluteUploadUrlCannotChangeCanonicalBinaryDestination() = runBlocking {
        val plan = createPlan(noteOnly = false)
        val server = RecoveryFakeApi().apply {
            hostileUploadUrl = "https://evil.invalid/capture-recovery-upload"
        }
        val store = MemorySessionStore(session())

        val result = drainer(server, store).drain(plan.id)

        assertEquals(CaptureRecoveryPlanState.Completed, result.state)
        assertEquals(listOf("/api/v1/media/uploads/$UPLOAD_ID"), server.uploadPaths)
    }

    @Test
    fun hostileProtocolRelativeUploadUrlCannotChangeCanonicalBinaryDestination() = runBlocking {
        val plan = createPlan(noteOnly = false)
        val server = RecoveryFakeApi().apply { hostileUploadUrl = "//evil.invalid/upload" }
        val store = MemorySessionStore(session())

        val result = drainer(server, store).drain(plan.id)

        assertEquals(CaptureRecoveryPlanState.Completed, result.state)
        assertEquals(listOf("/api/v1/media/uploads/$UPLOAD_ID"), server.uploadPaths)
    }

    @Test
    fun replayAfterMetadataResponseLossReusesAllIdentities() = runBlocking {
        val plan = createPlan(noteOnly = true)
        val server = RecoveryFakeApi().apply { loseMetadataResponse = true }
        val store = MemorySessionStore(session())

        val first = drainer(server, store).drain(plan.id)
        assertTrue(first.retryable)
        assertEquals(CaptureRecoveryPlanState.Planned, first.state)
        assertEquals(
            CaptureRecoveryPlanState.Planned,
            database.pandaryDao()
                .getCaptureRecoveryPlan(plan.id)!!.state.toPlanState(),
        )

        server.loseMetadataResponse = false
        val second = drainer(server, store).drain(plan.id)

        assertEquals(CaptureRecoveryPlanState.Completed, second.state)
        assertEquals(2, server.recoveryCalls)
        assertEquals(server.requests[0], server.requests[1])
    }

    @Test
    fun replayAfterUploadResponseLossDeduplicatesStableUpload() = runBlocking {
        val plan = createPlan(noteOnly = false)
        val server = RecoveryFakeApi().apply { loseUploadResponse = true }
        val store = MemorySessionStore(session())

        val first = drainer(server, store).drain(plan.id)
        assertTrue(first.retryable)
        assertEquals(CaptureRecoveryPlanState.Uploading, first.state)
        assertEquals(
            CaptureRecoveryPlanState.Uploading,
            database.pandaryDao()
                .getCaptureRecoveryPlan(plan.id)!!.state.toPlanState(),
        )

        server.loseUploadResponse = false
        val second = drainer(server, store).drain(plan.id)

        assertEquals(CaptureRecoveryPlanState.Completed, second.state)
        assertEquals(2, server.recoveryCalls)
        assertEquals(2, server.uploadSessionCalls)
        assertEquals(1, server.uploadCalls)
        assertEquals(server.requests[0], server.requests[1])
        assertEquals(server.uploadRequests[0], server.uploadRequests[1])
    }

    @Test
    fun missingSourceBeforeReceiptMakesNoCallAndRestoredOriginalCanRetry() = runBlocking {
        val plan = createPlan(noteOnly = false)
        val before = sourceRows()
        photoFile.writeBytes(byteArrayOf(8, 6, 7, 5, 3, 0, 9))
        val server = RecoveryFakeApi()
        val store = MemorySessionStore(session())

        val result = drainer(server, store).drain(plan.id)

        assertEquals(CaptureRecoveryPlanState.PreflightFailed, result.state)
        assertEquals(
            CaptureRecoveryPlanState.PreflightFailed,
            database.pandaryDao()
                .getCaptureRecoveryPlan(plan.id)!!.state.toPlanState(),
        )
        assertEquals(0, server.recoveryCalls)
        assertEquals(before, sourceRows())

        photoFile.writeBytes(PHOTO_BYTES)
        val retried = drainer(server, store).drain(plan.id)

        assertEquals(CaptureRecoveryPlanState.Completed, retried.state)
        assertEquals(1, server.recoveryCalls)
        assertEquals(before, sourceRows())
    }

    @Test
    fun sourceMutationAfterSessionCreationMakesNoBinaryPut() = runBlocking {
        val plan = createPlan(noteOnly = false)
        val server = RecoveryFakeApi().apply { mutateBeforeUpload = true }
        val store = MemorySessionStore(session())

        val result = drainer(server, store).drain(plan.id)

        assertEquals(CaptureRecoveryPlanState.PreflightFailed, result.state)
        assertEquals(1, server.recoveryCalls)
        assertEquals(1, server.uploadSessionCalls)
        assertEquals(0, server.uploadCalls)
        assertEquals(
            CaptureRecoveryPlanState.PreflightFailed,
            database.pandaryDao()
                .getCaptureRecoveryPlan(plan.id)!!.state.toPlanState(),
        )
    }

    @Test
    fun strictReceiptMismatchConflictsWithoutUploading() = runBlocking {
        val plan = createPlan(noteOnly = false)
        val server = RecoveryFakeApi().apply { mismatchSourceCapture = true }
        val store = MemorySessionStore(session())

        val result = drainer(server, store).drain(plan.id)

        assertEquals(CaptureRecoveryPlanState.Conflict, result.state)
        assertEquals(0, server.uploadSessionCalls)
        assertEquals(0, server.uploadCalls)
        assertEquals(
            CaptureRecoveryPlanState.Conflict,
            database.pandaryDao()
                .getCaptureRecoveryPlan(plan.id)!!.state.toPlanState(),
        )

        val repeated = drainer(server, store).drain(plan.id)

        assertEquals(CaptureRecoveryPlanState.Conflict, repeated.state)
        assertFalse(repeated.retryable)
        assertEquals(1, server.recoveryCalls)
    }

    @Test
    fun strictManifestMismatchConflictsWithoutUploading() = runBlocking {
        val plan = createPlan(noteOnly = false)
        val server = RecoveryFakeApi().apply { mismatchManifestDigest = true }
        val store = MemorySessionStore(session())

        val result = drainer(server, store).drain(plan.id)

        assertEquals(CaptureRecoveryPlanState.Conflict, result.state)
        assertEquals(0, server.uploadSessionCalls)
        assertEquals(0, server.uploadCalls)
    }

    @Test
    fun unprocessableCreateIsTerminalAndDoesNotReplayWithoutANewPlan() = runBlocking {
        val plan = createPlan(noteOnly = false)
        val server = RecoveryFakeApi().apply {
            createError = PandaryApiException(422, "invalid recovery")
        }
        val store = MemorySessionStore(session())

        val first = drainer(server, store).drain(plan.id)
        val second = drainer(server, store).drain(plan.id)

        assertEquals(CaptureRecoveryPlanState.Failed, first.state)
        assertFalse(first.retryable)
        assertEquals(CaptureRecoveryPlanState.Failed, second.state)
        assertFalse(second.retryable)
        assertEquals(1, server.recoveryCalls)
        assertEquals(0, server.uploadCalls)
    }

    @Test
    fun unprocessableUploadIsTerminalAndDoesNotReplayWithoutANewPlan() = runBlocking {
        val plan = createPlan(noteOnly = false)
        val server = RecoveryFakeApi().apply {
            uploadSessionError = PandaryApiException(422, "invalid upload")
        }
        val store = MemorySessionStore(session())

        val first = drainer(server, store).drain(plan.id)
        val second = drainer(server, store).drain(plan.id)

        assertEquals(CaptureRecoveryPlanState.Failed, first.state)
        assertFalse(first.retryable)
        assertEquals(CaptureRecoveryPlanState.Failed, second.state)
        assertEquals(1, server.recoveryCalls)
        assertEquals(1, server.uploadSessionCalls)
        assertEquals(0, server.uploadCalls)
    }

    @Test
    fun unprocessableCompleteIsTerminalAfterTheBinaryWrite() = runBlocking {
        val plan = createPlan(noteOnly = false)
        val server = RecoveryFakeApi().apply {
            completeError = PandaryApiException(422, "completion rejected")
        }
        val store = MemorySessionStore(session())

        val first = drainer(server, store).drain(plan.id)
        val second = drainer(server, store).drain(plan.id)

        assertEquals(CaptureRecoveryPlanState.Failed, first.state)
        assertFalse(first.retryable)
        assertEquals(CaptureRecoveryPlanState.Failed, second.state)
        assertEquals(1, server.recoveryCalls)
        assertEquals(1, server.uploadCalls)
        assertEquals(1, server.completeCalls)
    }

    @Test
    fun workspaceMismatchBeforeStartMakesNoCalls() = runBlocking {
        val plan = createPlan(noteOnly = true)
        val server = RecoveryFakeApi()
        val store = MemorySessionStore(session(workspace = OTHER_WORKSPACE))

        val result = drainer(server, store).drain(plan.id)

        assertTrue(result.retryable)
        assertEquals(0, server.recoveryCalls)
        assertEquals(
            CaptureRecoveryPlanState.Planned,
            database.pandaryDao()
                .getCaptureRecoveryPlan(plan.id)!!.state.toPlanState(),
        )
    }

    @Test
    fun unauthorizedRefreshThatChangesWorkspaceDoesNotRetryOrWriteFurther() = runBlocking {
        val plan = createPlan(noteOnly = true)
        val server = RecoveryFakeApi().apply { unauthorized = true }
        val refreshed = authResponse(workspace = OTHER_WORKSPACE)
        val authApi = FakeAuthenticationApi(refreshed)
        val store = MemorySessionStore(session())
        val manager = MobileSessionManager(
            store = store,
            applicationScope = scope,
            apiFactory = { authApi },
        )
        val drainer = CaptureRecoveryDrainer(
            repository = repository,
            sessionManager = manager,
            apiFactory = { server },
        )

        val result = drainer.drain(plan.id)

        assertTrue(result.retryable)
        assertEquals(1, server.recoveryCalls)
        assertEquals(1, authApi.calls)
        assertEquals(0, server.recoveryCallsAfterRefresh)
        assertEquals(
            CaptureRecoveryPlanState.Planned,
            database.pandaryDao()
                .getCaptureRecoveryPlan(plan.id)!!.state.toPlanState(),
        )
    }

    private suspend fun createPlan(
        noteOnly: Boolean,
    ): io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryPlan {
        repository.activateWorkspace(TARGET_WORKSPACE)
        val targetLocation = repository.observeSnapshot().first().currentLocation!!
        database.pandaryDao().upsertLocation(sourceLocation())
        val capture = if (noteOnly) {
            CaptureEntity(
                id = SOURCE_CAPTURE,
                workspaceId = SOURCE_WORKSPACE,
                locationId = SOURCE_LOCATION,
                mode = CaptureMode.Write.name,
                title = "Recovered note",
                textNote = "A note retained by the source workspace",
                photoPath = null,
                audioPath = null,
                quantity = 2,
                createdAt = 10,
                updatedAt = 10,
                syncState = SyncState.Synced.name,
                persistenceState = CapturePersistenceState.Finalized.name,
            )
        } else {
            CaptureEntity(
                id = SOURCE_CAPTURE,
                workspaceId = SOURCE_WORKSPACE,
                locationId = SOURCE_LOCATION,
                mode = CaptureMode.Snap.name,
                title = "Recovered photo",
                textNote = null,
                photoPath = photoFile.absolutePath,
                audioPath = null,
                quantity = null,
                createdAt = 10,
                updatedAt = 10,
                syncState = SyncState.Pending.name,
                persistenceState = CapturePersistenceState.Finalized.name,
            )
        }
        database.pandaryDao().upsertCapture(capture)
        if (!noteOnly) {
            database.pandaryDao().upsertCapturePhotos(
                listOf(CapturePhotoEntity(SOURCE_CAPTURE, 0, photoFile.absolutePath)),
            )
            database.pandaryDao().upsertMediaUpload(
                MediaUploadEntity(
                    id = SOURCE_MEDIA,
                    workspaceId = SOURCE_WORKSPACE,
                    captureId = SOURCE_CAPTURE,
                    mediaKind = "photo",
                    position = 0,
                    path = photoFile.absolutePath,
                    mimeType = "image/jpeg",
                    sha256 = sha256(PHOTO_BYTES),
                    byteSize = PHOTO_BYTES.size.toLong(),
                    state = SyncState.Pending.name,
                    createdAt = 10,
                    updatedAt = 10,
                ),
            )
        }
        database.pandaryDao().insertOutbox(
            OutboxEntity(
                id = SOURCE_OUTBOX,
                workspaceId = SOURCE_WORKSPACE,
                aggregateType = "capture",
                aggregateId = SOURCE_CAPTURE,
                operation = "CreateObservation",
                createdAt = 10,
                state = SyncState.Pending.name,
            ),
        )
        return repository.createCaptureRecoveryPlan(
            sourceWorkspaceId = SOURCE_WORKSPACE,
            sourceCaptureId = SOURCE_CAPTURE,
            targetWorkspaceId = TARGET_WORKSPACE,
            targetLocationId = targetLocation.id,
        )
    }

    private fun drainer(
        server: RecoveryFakeApi,
        store: MemorySessionStore,
    ): CaptureRecoveryDrainer {
        server.photoFilePath = photoFile.absolutePath
        val manager = MobileSessionManager(
            store = store,
            applicationScope = scope,
            apiFactory = { error("refresh is not expected in this test") },
        )
        return CaptureRecoveryDrainer(
            repository = repository,
            sessionManager = manager,
            apiFactory = { session ->
                server.lastWorkspace = session.workspaceId
                server.apiFactoryCalls += 1
                server
            },
        )
    }

    private suspend fun sourceRows() = SourceRows(
        capture = database.pandaryDao().getCapture(SOURCE_CAPTURE),
        media = database.pandaryDao().getMediaUpload(SOURCE_MEDIA),
        photos = database.pandaryDao().getCapturePhotos(SOURCE_CAPTURE),
        outbox = database.pandaryDao().getOutbox(SOURCE_OUTBOX),
    )

    private fun session(workspace: String = TARGET_WORKSPACE) = StoredServerSession(
        serverUrl = "https://pandary.invalid",
        accessToken = "access-token",
        expiresAt = System.currentTimeMillis() + 3_600_000,
        accountEmail = "owner@example.test",
        workspaceName = "Target",
        accountId = ACCOUNT_ID,
        workspaceId = workspace,
        deviceId = DEVICE_ID,
        refreshToken = "refresh-token",
        refreshExpiresAt = System.currentTimeMillis() + 3_600_000,
    )

    private fun authResponse(workspace: String) = MobileAuthResponse(
        account = RemoteAccount(ACCOUNT_ID, "owner@example.test", "Owner", false),
        workspace = RemoteWorkspace(workspace, "Target", "target"),
        expiresAt = "2099-01-01T00:00:00Z",
        refreshExpiresAt = "2099-01-02T00:00:00Z",
        role = "member",
        accessToken = "refreshed-access",
        refreshToken = "refreshed-refresh",
        tokenType = "bearer",
    )

    private fun sourceLocation() = LocationEntity(
        id = SOURCE_LOCATION,
        workspaceId = SOURCE_WORKSPACE,
        parentId = null,
        parentScope = "__pandary_root__",
        name = "Source room",
        normalizedName = "source room",
        kind = LocationKind.Room.name,
        markerStrategy = MarkerStrategy.MarkLater.name,
        shortCode = "SOURCE-ROOM",
        createdAt = 1,
    )

    private fun sha256(bytes: ByteArray): String =
        MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") {
            "%02x".format(it)
        }

    private data class SourceRows(
        val capture: CaptureEntity?,
        val media: MediaUploadEntity?,
        val photos: List<CapturePhotoEntity>,
        val outbox: OutboxEntity?,
    )

    private class MemorySessionStore(var value: StoredServerSession?) : MobileSessionStore {
        override fun load(): StoredServerSession? = value
        override fun save(value: StoredServerSession) {
            this.value = value
        }
        override fun clear() {
            value = null
        }
    }

    private class FakeAuthenticationApi(private val response: MobileAuthResponse) :
        MobileAuthenticationApi {
        var calls = 0

        override suspend fun refresh(request: MobileRefreshRequest): MobileAuthResponse {
            calls += 1
            return response
        }
    }

    private class RecoveryFakeApi : CatalogueSyncApi {
        val requests = mutableListOf<CaptureRecoveryCreateRequest>()
        val uploadRequests = mutableListOf<UploadSessionRequest>()
        var recoveryCalls = 0
        var recoveryCallsAfterRefresh = 0
        var uploadSessionCalls = 0
        var uploadCalls = 0
        var completeCalls = 0
        var loseMetadataResponse = false
        var loseUploadResponse = false
        var mutateBeforeUpload = false
        var mismatchSourceCapture = false
        var mismatchManifestDigest = false
        var unauthorized = false
        var cancelBeforeRecoverySideEffect: CancellationException? = null
        var lastWorkspace: String? = null
        var apiFactoryCalls = 0
        var hostileUploadUrl: String? = null
        var createError: Throwable? = null
        var uploadSessionError: Throwable? = null
        var completeError: Throwable? = null
        val uploadPaths = mutableListOf<String>()
        private val committedUploads = mutableSetOf<String>()
        private var lastRequest: CaptureRecoveryCreateRequest? = null

        override suspend fun createCaptureRecovery(
            request: CaptureRecoveryCreateRequest,
        ): RemoteCaptureRecoveryView {
            cancelBeforeRecoverySideEffect?.let { throw it }
            recoveryCalls += 1
            if (lastWorkspace == OTHER_WORKSPACE) recoveryCallsAfterRefresh += 1
            requests += request
            lastRequest = request
            if (unauthorized) throw PandaryApiException(401, "expired")
            createError?.let { throw it }
            if (loseMetadataResponse) {
                loseMetadataResponse = false
                throw IOException("response lost after metadata acceptance")
            }
            return recoveryView(
                request,
                sourceCaptureId = if (mismatchSourceCapture) {
                    "wrong-source"
                } else {
                    request.sourceCaptureId
                },
                state = if (request.media.isEmpty()) "completed" else "accepted",
            )
        }

        override suspend fun completeCaptureRecovery(receiptId: String): RemoteCaptureRecoveryView {
            completeCalls += 1
            completeError?.let { throw it }
            return recoveryView(requireNotNull(lastRequest), state = "completed")
        }

        override suspend fun createUploadSession(
            request: UploadSessionRequest,
        ): RemoteUploadSession {
            uploadSessionCalls += 1
            uploadRequests += request
            uploadSessionError?.let { throw it }
            val committed = request.clientUploadId in committedUploads
            if (!committed && mutateBeforeUpload) {
                mutateBeforeUpload = false
                val path = File(requireNotNull(photoFilePath))
                path.writeBytes(byteArrayOf(1, 1, 2, 3, 5, 8))
            }
            return uploadView(request, committed)
        }

        override suspend fun uploadMedia(uploadUrl: String, file: File): RemoteUploadSession {
            uploadCalls += 1
            uploadPaths += uploadUrl
            committedUploads += requireNotNull(uploadRequests.lastOrNull()).clientUploadId
            val request = requireNotNull(uploadRequests.lastOrNull())
            if (loseUploadResponse) {
                loseUploadResponse = false
                throw IOException("response lost after upload commit")
            }
            return uploadView(request, committed = true)
        }

        override suspend fun me(): MobileSessionView = error("unused")
        override suspend fun changes(afterCursor: String?, limit: Int): RemoteChangePage =
            error("unused")
        override suspend fun node(nodeId: String): RemoteNodeDetail = error("unused")
        override suspend fun createNode(
            request: NodeCreateRequest,
            idempotencyKey: String,
        ): RemoteNodeDetail = error("unused")
        override suspend fun updateNode(
            nodeId: String,
            request: NodeUpdateRequest,
        ): RemoteNodeDetail = error("unused")
        override suspend fun moveNode(nodeId: String, request: NodeMoveRequest): RemoteNodeDetail =
            error("unused")
        override suspend fun archiveNode(
            nodeId: String,
            expectedVersion: Int,
            operationId: String,
            reason: String?,
        ): RemoteNodeDetail = error("unused")
        override suspend fun restoreNode(
            nodeId: String,
            expectedVersion: Int,
            operationId: String,
        ): RemoteNodeDetail = error("unused")
        override suspend fun createIngestionBatch(
            request: IngestionBatchRequest,
            idempotencyKey: String,
        ): RemoteIngestionBatch = error("unused")
        override suspend fun createLabel(request: LabelCreateRequest): List<RemoteLabel> =
            error("unused")

        private fun recoveryView(
            request: CaptureRecoveryCreateRequest,
            sourceCaptureId: String = request.sourceCaptureId,
            state: String,
        ) = RemoteCaptureRecoveryView(
            id = RECEIPT_ID,
            sourceWorkspaceId = request.sourceWorkspaceId,
            sourceCaptureId = sourceCaptureId,
            manifestDigest = if (mismatchManifestDigest) {
                "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
            } else {
                request.manifestDigest
            },
            targetBatchId = request.targetBatchId,
            targetClientOperationId = request.targetClientOperationId,
            targetEntryId = request.targetEntryId,
            targetClientEntryId = request.targetClientEntryId,
            targetNodeId = request.targetNodeId,
            targetObservationId = request.targetObservationId,
            destinationNodeId = request.destinationNodeId,
            expectedMediaCount = request.media.size,
            media = request.media.map {
                RemoteCaptureRecoveryMedia(
                    clientUploadId = it.clientUploadId,
                    expectedSha256 = it.expectedSha256,
                    expectedSize = it.expectedSize,
                    mimeType = it.mimeType,
                )
            },
            attachedMediaCount = if (state == "completed") request.media.size else 0,
            state = state,
            acceptedAt = "2026-08-20T12:00:00Z",
            completedAt = if (state == "completed") "2026-08-20T12:00:01Z" else null,
        )

        private fun uploadView(request: UploadSessionRequest, committed: Boolean) =
            RemoteUploadSession(
                id = UPLOAD_ID,
                clientUploadId = request.clientUploadId,
                ingestionEntryId = request.ingestionEntryId,
                expectedSha256 = request.expectedSha256,
                expectedSize = request.expectedSize,
                committedSize = if (committed) request.expectedSize else 0,
                mimeType = request.mimeType,
                status = if (committed) "committed" else "pending",
                expiresAt = "2099-01-01T00:00:00Z",
                media = if (committed) {
                    RemoteMediaAsset(
                        id = MEDIA_ASSET_ID,
                        sha256 = request.expectedSha256,
                        mimeType = request.mimeType,
                        byteSize = request.expectedSize,
                        status = "available",
                    )
                } else {
                    null
                },
                uploadUrl = if (committed) {
                    null
                } else {
                    hostileUploadUrl
                        ?: "/api/v1/media/uploads/$UPLOAD_ID"
                },
                deduplicated = committed,
            )

        var photoFilePath: String? = null
    }

    private fun String.toPlanState() = CaptureRecoveryPlanState.valueOf(this)

    private companion object {
        const val TARGET_WORKSPACE = "target-workspace"
        const val OTHER_WORKSPACE = "other-workspace"
        const val SOURCE_WORKSPACE = "source-workspace"
        const val SOURCE_LOCATION = "source-location"
        const val SOURCE_CAPTURE = "source-capture"
        const val SOURCE_MEDIA = "source-media"
        const val SOURCE_OUTBOX = "source-outbox"
        const val ACCOUNT_ID = "account-id"
        const val DEVICE_ID = "device-id"
        const val RECEIPT_ID = "00000000-0000-4000-8000-000000000099"
        const val UPLOAD_ID = "00000000-0000-4000-8000-000000000098"
        const val MEDIA_ASSET_ID = "00000000-0000-4000-8000-000000000097"
        val PHOTO_BYTES = byteArrayOf(0x01, 0x02, 0x03, 0x04, 0x05)
    }
}

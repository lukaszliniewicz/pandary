package io.github.lukaszliniewicz.pandary.data

import android.content.Context
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import io.github.lukaszliniewicz.pandary.data.local.CaptureEntity
import io.github.lukaszliniewicz.pandary.data.local.CapturePhotoEntity
import io.github.lukaszliniewicz.pandary.data.local.LocationEntity
import io.github.lukaszliniewicz.pandary.data.local.MediaUploadEntity
import io.github.lukaszliniewicz.pandary.data.local.OutboxEntity
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CapturePersistenceState
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryEligibility
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryManifestConflictException
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryPlanState
import io.github.lukaszliniewicz.pandary.domain.LocationKind
import io.github.lukaszliniewicz.pandary.domain.MarkerStrategy
import io.github.lukaszliniewicz.pandary.domain.SyncState
import java.io.File
import java.security.MessageDigest
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class CaptureRecoveryRepositoryTest {
    private lateinit var database: PandaryDatabase
    private lateinit var repository: PandaryRepository
    private lateinit var context: Context
    private lateinit var photoFile: File

    @Before
    fun setUp() {
        context = ApplicationProvider.getApplicationContext()
        database = Room.inMemoryDatabaseBuilder(context, PandaryDatabase::class.java)
            .allowMainThreadQueries()
            .build()
        repository = PandaryRepository(database, context.filesDir)
        photoFile = File(context.filesDir, "capture-recovery-tests/photo-${System.nanoTime()}.jpg")
            .apply {
                parentFile!!.mkdirs()
                writeBytes(PHOTO_BYTES)
            }
    }

    @After
    fun tearDown() {
        photoFile.delete()
        photoFile.parentFile?.delete()
        database.close()
    }

    @Test
    fun createsOneImmutablePlanPerLogicalCaptureWithoutTouchingSourceOrOutbox() = runBlocking {
        repository.activateWorkspace(TARGET_WORKSPACE)
        val targetLocation = repository.observeSnapshot().first().currentLocation!!
        insertSourcePhotoCapture()

        val beforeCapture = requireNotNull(database.pandaryDao().getCapture(SOURCE_CAPTURE))
        val beforeMedia = requireNotNull(database.pandaryDao().getMediaUpload(SOURCE_MEDIA))
        val beforeOutbox = requireNotNull(database.pandaryDao().getOutbox(SOURCE_OUTBOX))
        val candidates = repository.captureRecoveryCandidates(TARGET_WORKSPACE)
        assertEquals(1, candidates.size)
        assertEquals(
            candidates.single().toString(),
            CaptureRecoveryEligibility.Candidate,
            candidates.single().eligibility,
        )

        val plan = repository.createCaptureRecoveryPlan(
            sourceWorkspaceId = SOURCE_WORKSPACE,
            sourceCaptureId = SOURCE_CAPTURE,
            targetWorkspaceId = TARGET_WORKSPACE,
            targetLocationId = targetLocation.id,
        )
        assertEquals(CaptureRecoveryPlanState.Planned, plan.state)
        assertEquals("none", plan.processingIntent)
        assertEquals(1, plan.media.size)
        assertNotEquals(SOURCE_CAPTURE, plan.targetNodeId)
        assertEquals(
            listOf(
                plan.targetBatchId,
                plan.targetClientOperationId,
                plan.targetEntryId,
                plan.targetClientEntryId,
                plan.targetNodeId,
                plan.targetObservationId,
            ).distinct().size,
            6,
        )
        assertEquals(1, plan.media.map { it.clientUploadId }.distinct().size)
        assertEquals(beforeCapture, database.pandaryDao().getCapture(SOURCE_CAPTURE))
        assertEquals(beforeMedia, database.pandaryDao().getMediaUpload(SOURCE_MEDIA))
        assertEquals(beforeOutbox, database.pandaryDao().getOutbox(SOURCE_OUTBOX))
        assertEquals(1, database.pandaryDao().observeOutbox(SOURCE_WORKSPACE).first().size)

        val repeated = repository.createCaptureRecoveryPlan(
            SOURCE_WORKSPACE,
            SOURCE_CAPTURE,
            TARGET_WORKSPACE,
            targetLocation.id,
        )
        assertTrue(repeated.wasExisting)
        assertEquals(plan.id, repeated.id)
        assertEquals(plan.targetNodeId, repeated.targetNodeId)
        assertEquals(plan.media.single().clientUploadId, repeated.media.single().clientUploadId)
        assertEquals(1, database.pandaryDao().getCaptureRecoveryMedia(plan.id).size)
    }

    @Test
    fun changedSourceManifestConflictsWithoutWritingAnotherPlan() = runBlocking {
        repository.activateWorkspace(TARGET_WORKSPACE)
        val targetLocation = repository.observeSnapshot().first().currentLocation!!
        insertSourcePhotoCapture()
        val plan = repository.createCaptureRecoveryPlan(
            SOURCE_WORKSPACE,
            SOURCE_CAPTURE,
            TARGET_WORKSPACE,
            targetLocation.id,
        )

        photoFile.writeBytes(byteArrayOf(1, 3, 5, 7, 9, 11))
        database.pandaryDao().upsertMediaUpload(
            requireNotNull(database.pandaryDao().getMediaUpload(SOURCE_MEDIA)).copy(
                sha256 = sha256(photoFile.readBytes()),
                byteSize = photoFile.length(),
            ),
        )
        val conflict = runCatching {
            repository.createCaptureRecoveryPlan(
                SOURCE_WORKSPACE,
                SOURCE_CAPTURE,
                TARGET_WORKSPACE,
                targetLocation.id,
            )
        }.exceptionOrNull()
        assertTrue(conflict is CaptureRecoveryManifestConflictException)
        assertEquals(plan.id, database.pandaryDao().getCaptureRecoveryPlan(plan.id)?.id)
        assertEquals(1, database.pandaryDao().getCaptureRecoveryMedia(plan.id).size)
    }

    @Test
    fun noteOnlyCaptureIsEligibleAndCreatesNoRecoveryMediaRows() = runBlocking {
        repository.activateWorkspace(TARGET_WORKSPACE)
        val targetLocation = repository.observeSnapshot().first().currentLocation!!
        val noteCapture = CaptureEntity(
            id = NOTE_CAPTURE,
            workspaceId = SOURCE_WORKSPACE,
            locationId = SOURCE_LOCATION,
            mode = CaptureMode.Write.name,
            title = "A note from the old workspace",
            textNote = "Keep this note.",
            photoPath = null,
            audioPath = null,
            quantity = null,
            createdAt = 20L,
            updatedAt = 20L,
            syncState = SyncState.Synced.name,
            persistenceState = CapturePersistenceState.Finalized.name,
        )
        database.pandaryDao().upsertLocation(sourceLocation())
        database.pandaryDao().upsertCapture(noteCapture)

        val candidate = repository.captureRecoveryCandidates(TARGET_WORKSPACE).single()
        assertEquals(NOTE_CAPTURE, candidate.sourceCaptureId)
        assertEquals(CaptureRecoveryEligibility.Candidate, candidate.eligibility)
        val plan = repository.createCaptureRecoveryPlan(
            SOURCE_WORKSPACE,
            NOTE_CAPTURE,
            TARGET_WORKSPACE,
            targetLocation.id,
        )
        assertTrue(plan.media.isEmpty())
        assertTrue(database.pandaryDao().getCaptureRecoveryMedia(plan.id).isEmpty())
    }

    private suspend fun insertSourcePhotoCapture() {
        database.pandaryDao().upsertLocation(sourceLocation())
        database.pandaryDao().upsertCapture(
            CaptureEntity(
                id = SOURCE_CAPTURE,
                workspaceId = SOURCE_WORKSPACE,
                locationId = SOURCE_LOCATION,
                mode = CaptureMode.Snap.name,
                title = "Old photo",
                textNote = null,
                photoPath = photoFile.absolutePath,
                audioPath = null,
                quantity = null,
                createdAt = 10L,
                updatedAt = 10L,
                syncState = SyncState.Pending.name,
                persistenceState = CapturePersistenceState.Finalized.name,
            ),
        )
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
                createdAt = 10L,
                updatedAt = 10L,
            ),
        )
        database.pandaryDao().insertOutbox(
            OutboxEntity(
                id = SOURCE_OUTBOX,
                workspaceId = SOURCE_WORKSPACE,
                aggregateType = "capture",
                aggregateId = SOURCE_CAPTURE,
                operation = "CreateObservation",
                createdAt = 10L,
                state = SyncState.Pending.name,
            ),
        )
    }

    private fun sourceLocation() = LocationEntity(
        id = SOURCE_LOCATION,
        workspaceId = SOURCE_WORKSPACE,
        parentId = null,
        parentScope = "__pandary_root__",
        name = "Old room",
        normalizedName = "old room",
        kind = LocationKind.Room.name,
        markerStrategy = MarkerStrategy.MarkLater.name,
        shortCode = "PND-OLD-ROOM",
        createdAt = 1L,
    )

    private fun sha256(bytes: ByteArray): String =
        MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") {
            "%02x".format(it)
        }

    private companion object {
        const val TARGET_WORKSPACE = "target-workspace"
        const val SOURCE_WORKSPACE = "source-workspace"
        const val SOURCE_LOCATION = "source-location"
        const val SOURCE_CAPTURE = "source-capture"
        const val SOURCE_MEDIA = "source-media"
        const val SOURCE_OUTBOX = "source-outbox"
        const val NOTE_CAPTURE = "note-capture"
        val PHOTO_BYTES = byteArrayOf(9, 8, 7, 6, 5)
    }
}

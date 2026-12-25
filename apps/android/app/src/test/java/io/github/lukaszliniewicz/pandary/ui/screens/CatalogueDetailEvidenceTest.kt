package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.domain.CapturePhotoPreviewSource
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.CatalogueEvidenceImage
import io.github.lukaszliniewicz.pandary.domain.CatalogueObservationNoteEvidence
import io.github.lukaszliniewicz.pandary.domain.CatalogueTranscriptEvidence
import io.github.lukaszliniewicz.pandary.domain.CatalogueTranscriptKind
import io.github.lukaszliniewicz.pandary.domain.RecordState
import io.github.lukaszliniewicz.pandary.domain.canChooseRepresentativeMediaOnThisPhone
import io.github.lukaszliniewicz.pandary.domain.hasStoredCoverSelection
import io.github.lukaszliniewicz.pandary.domain.usesAutomaticOriginalCover
import java.io.File
import java.nio.file.Files
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CatalogueDetailEvidenceTest {
    @Test
    fun pendingCapturePhotosNeverBypassCanonicalIntegrityForTheSamePath() {
        val pending = CapturePhotoPreviewSource("/private/captures/photos/pending.jpg")
        val claimed = CapturePhotoPreviewSource("/private/captures/photos/canonical.jpg")
        val canonical = CatalogueEvidenceImage(
            mediaId = "00000000-0000-0000-0000-000000000201",
            observationId = "00000000-0000-0000-0000-000000000101",
            mimeType = "image/jpeg",
            role = "original",
            position = 0,
            localPath = claimed.path,
            localUploadId = "00000000-0000-0000-0000-000000000301",
            localSha256 = "a".repeat(64),
            localByteSize = 120,
        )
        val record = entry(evidenceImages = listOf(canonical)).copy(
            localCapturePhotoSources = listOf(claimed, pending),
        )
        assertEquals(
            listOf(CapturePhotoPreviewSource(claimed.path, "a".repeat(64), 120), pending),
            record.photoPreviewSources(),
        )
        assertEquals(
            listOf(pending),
            record.copy(evidenceImages = listOf(canonical.copy(localSha256 = null)))
                .photoPreviewSources(),
        )
    }

    @Test
    fun originalAudioCompletionReplaysWithoutReconfiguringThePreparedPlayer() {
        assertEquals(
            OriginalAudioPlayAction.PrepareAndPlay,
            originalAudioPlayAction(OriginalAudioPlaybackState.Ready),
        )
        assertEquals(
            OriginalAudioPlayAction.StartPreparedPlayer,
            originalAudioPlayAction(OriginalAudioPlaybackState.Paused),
        )
        assertEquals(
            OriginalAudioPlayAction.StartPreparedPlayer,
            originalAudioPlayAction(OriginalAudioPlaybackState.Completed),
        )
        assertEquals(
            OriginalAudioPlayAction.Ignore,
            originalAudioPlayAction(OriginalAudioPlaybackState.Preparing),
        )
        assertEquals(
            OriginalAudioPlayAction.Ignore,
            originalAudioPlayAction(OriginalAudioPlaybackState.Playing),
        )
        assertEquals(
            OriginalAudioPlayAction.Ignore,
            originalAudioPlayAction(OriginalAudioPlaybackState.Failed),
        )
    }

    @Test
    fun backgroundingPausesPlayingAudioAndCancelsPreparingAutostart() {
        assertEquals(
            OriginalAudioBackgroundAction.PausePlayer,
            originalAudioBackgroundAction(OriginalAudioPlaybackState.Playing),
        )
        assertEquals(
            OriginalAudioPlaybackState.Paused,
            originalAudioStateAfterBackground(OriginalAudioPlaybackState.Playing),
        )
        assertEquals(
            OriginalAudioBackgroundAction.ResetPreparingPlayer,
            originalAudioBackgroundAction(OriginalAudioPlaybackState.Preparing),
        )
        val afterPreparingStop =
            originalAudioStateAfterBackground(OriginalAudioPlaybackState.Preparing)
        assertEquals(OriginalAudioPlaybackState.Ready, afterPreparingStop)
        assertFalse(
            shouldStartPreparedOriginalAudio(
                isForeground = false,
                OriginalAudioPlaybackState.Preparing,
            ),
        )
        assertFalse(shouldStartPreparedOriginalAudio(isForeground = true, afterPreparingStop))
        assertTrue(
            shouldStartPreparedOriginalAudio(
                isForeground = true,
                OriginalAudioPlaybackState.Preparing,
            ),
        )
    }

    @Test
    fun equalLocalAndCanonicalTextNeverInfersAnObservationOrSuppressesEvidence() {
        val exact = "Keep this exactly as captured."
        val firstObservationId = "00000000-0000-0000-0000-000000000101"
        val secondObservationId = "00000000-0000-0000-0000-000000000102"
        val record = entry(
            localNote = exact,
            canonicalObservationEvidence = listOf(
                CatalogueObservationNoteEvidence(firstObservationId, exact),
                CatalogueObservationNoteEvidence(secondObservationId, exact),
            ),
        )
        val notes = capturedNoteEvidence(record)
        val groups = groupedTextEvidence(record)

        assertEquals(3, notes.size)
        assertEquals(exact, notes[0].text)
        assertTrue(notes[0].isOnPhone)
        assertFalse(notes[0].isCanonicalObservation)
        assertEquals(null, notes[0].observationId)
        assertEquals("On this phone", notes[0].provenanceLabel)
        assertEquals(exact, notes[1].text)
        assertFalse(notes[1].isOnPhone)
        assertTrue(notes[1].isCanonicalObservation)
        assertEquals(firstObservationId, notes[1].observationId)
        assertEquals("Cached canonical observation", notes[1].provenanceLabel)
        assertEquals(exact, notes[2].text)
        assertEquals(secondObservationId, notes[2].observationId)
        assertEquals(
            listOf(null, firstObservationId, secondObservationId),
            groups.map {
                it.observationId
            },
        )
        assertEquals(listOf(exact), groups[0].rawNotes.map { it.text })
        assertEquals(listOf(exact), groups[1].rawNotes.map { it.text })
        assertEquals(listOf(exact), groups[2].rawNotes.map { it.text })
    }

    @Test
    fun textEvidenceGroupsRawNotesGeneratedTranscriptsAndCorrectionsByExactObservation() {
        val observationId = "00000000-0000-0000-0000-000000000101"
        val generatedId = "00000000-0000-0000-0000-000000000201"
        val correctionId = "00000000-0000-0000-0000-000000000202"
        val entry = entry(
            canonicalObservationEvidence = listOf(
                CatalogueObservationNoteEvidence(observationId, "Raw spoken note"),
                CatalogueObservationNoteEvidence(null, "Legacy note without an observation ID"),
            ),
            transcriptHistory = listOf(
                CatalogueTranscriptEvidence(
                    id = generatedId,
                    observationId = observationId,
                    value = "Generated transcript",
                    sourceKind = "model",
                    confidence = 0.92,
                    reviewState = "accepted",
                    stageRunId = null,
                    supersedesId = null,
                    isCurrent = true,
                    createdAt = "2026-08-13T10:00:00Z",
                    transcriptKind = CatalogueTranscriptKind.Generated,
                ),
                CatalogueTranscriptEvidence(
                    id = correctionId,
                    observationId = observationId,
                    value = "Corrected transcript",
                    sourceKind = "user",
                    confidence = null,
                    reviewState = "superseded",
                    stageRunId = null,
                    supersedesId = generatedId,
                    isCurrent = false,
                    createdAt = "2026-08-13T10:01:00Z",
                    transcriptKind = CatalogueTranscriptKind.UserCorrection,
                ),
            ),
        )

        val groups = groupedTextEvidence(entry)

        assertEquals(listOf(observationId, null), groups.map { it.observationId })
        assertEquals(listOf("Raw spoken note"), groups.first().rawNotes.map { it.text })
        assertEquals(
            listOf("Generated transcript", "Corrected transcript"),
            groups.first().transcripts.map { it.value },
        )
        assertEquals(
            "Generated transcript · Current",
            transcriptEvidenceLabel(groups.first().transcripts[0]),
        )
        assertEquals(
            "User correction · Superseded",
            transcriptEvidenceLabel(groups.first().transcripts[1]),
        )
        assertTrue(
            transcriptEvidenceProvenance(groups.first().transcripts[0]).contains("92% confidence"),
        )
    }

    @Test
    fun readableAudioRequiresANonemptyRegularFileInsideAppPrivateCaptureAudio() {
        val appFiles = Files.createTempDirectory("pandary-app-files").toFile()
        val outside = Files.createTempFile("pandary-outside", ".m4a").toFile()
        try {
            val audioDirectory = File(appFiles, "captures/audio").apply { mkdirs() }
            val original = File(audioDirectory, "capture.m4a").apply { writeBytes(byteArrayOf(1)) }
            val empty = File(audioDirectory, "empty.m4a").apply { createNewFile() }

            assertTrue(isReadableAppPrivateAudioFile(original.path, appFiles))
            assertFalse(isReadableAppPrivateAudioFile(empty.path, appFiles))
            assertFalse(isReadableAppPrivateAudioFile(audioDirectory.path, appFiles))
            assertFalse(isReadableAppPrivateAudioFile(outside.path, appFiles))
            assertFalse(isReadableAppPrivateAudioFile(null, appFiles))
        } finally {
            appFiles.deleteRecursively()
            outside.delete()
        }
    }

    @Test
    fun coverSelectionRequiresCachedCanonicalEvidenceOrAManualReset() {
        val image = CatalogueEvidenceImage(
            mediaId = "00000000-0000-0000-0000-000000000201",
            observationId = "00000000-0000-0000-0000-000000000101",
            mimeType = "image/jpeg",
            role = "original",
            position = 0,
            localPath = null,
        )
        assertTrue(
            entry(evidenceImages = listOf(image)).canChooseRepresentativeMediaOnThisPhone(true),
        )
        assertTrue(
            entry(representativeMediaSource = "manual")
                .canChooseRepresentativeMediaOnThisPhone(true),
        )
        assertFalse(
            entry(evidenceImages = listOf(image)).canChooseRepresentativeMediaOnThisPhone(false),
        )
        assertFalse(
            entry(
                source = CatalogueEntrySource.Local,
                evidenceImages = listOf(image),
            ).canChooseRepresentativeMediaOnThisPhone(true),
        )
    }

    @Test
    fun workerCropAndUnknownPinsRemainDistinctFromAutomaticOriginalSelection() {
        val id = "00000000-0000-0000-0000-000000000201"
        val original = CatalogueEvidenceImage(
            mediaId = id,
            observationId = "00000000-0000-0000-0000-000000000101",
            mimeType = "image/jpeg",
            role = "original",
            position = 0,
            localPath = null,
        )
        val fallback = entry(
            representativeMediaId = id,
            representativeMediaSource = "automatic",
            evidenceImages = listOf(original),
        )
        assertTrue(fallback.usesAutomaticOriginalCover())
        assertFalse(fallback.hasStoredCoverSelection())
        val crop = entry(
            representativeMediaId = "crop",
            representativeMediaSource = "automatic",
            evidenceImages = listOf(original),
        )
        assertFalse(crop.usesAutomaticOriginalCover())
        assertTrue(crop.hasStoredCoverSelection())
        assertTrue(crop.canChooseRepresentativeMediaOnThisPhone(true))
        val historical =
            entry(representativeMediaId = "crop", representativeMediaSource = "unknown")
        assertFalse(historical.usesAutomaticOriginalCover())
        assertTrue(historical.hasStoredCoverSelection())
        assertTrue(historical.canChooseRepresentativeMediaOnThisPhone(true))
        assertFalse(
            entry(
                representativeMediaId = id,
                representativeMediaSource = "manual",
                evidenceImages = listOf(original),
            ).usesAutomaticOriginalCover(),
        )
    }

    private fun entry(
        localNote: String? = null,
        canonicalObservationNotes: List<String> = emptyList(),
        canonicalObservationEvidence: List<CatalogueObservationNoteEvidence> = emptyList(),
        canonicalObservationNoteCount: Int = canonicalObservationNotes.size,
        canonicalObservationNotesArePartial: Boolean = false,
        source: CatalogueEntrySource = CatalogueEntrySource.Canonical,
        evidenceImages: List<CatalogueEvidenceImage> = emptyList(),
        transcriptHistory: List<CatalogueTranscriptEvidence> = emptyList(),
        representativeMediaSource: String? = null,
        representativeMediaId: String? = null,
    ) = CatalogueEntry(
        id = "entry-1",
        source = source,
        title = "Field lantern",
        kindKey = "item",
        kindLabel = "Item",
        state = RecordState.Ready,
        locationBreadcrumb = "Garage",
        description = "Generated description",
        localNote = localNote,
        quantity = null,
        localPhotoPath = null,
        representativeMediaId = representativeMediaId,
        representativeMediaUrl = null,
        audioPath = null,
        labels = emptyList(),
        tags = emptyList(),
        facts = emptyList(),
        searchTerms = emptyList(),
        sortTimestamp = 0L,
        isCachedCanonical = true,
        canonicalObservationNotes = canonicalObservationNotes,
        canonicalObservationEvidence = canonicalObservationEvidence,
        canonicalObservationNoteCount = canonicalObservationNoteCount,
        canonicalObservationNotesArePartial = canonicalObservationNotesArePartial,
        evidenceImages = evidenceImages,
        transcriptHistory = transcriptHistory,
        transcriptHistoryCount = transcriptHistory.size,
        representativeMediaSource = representativeMediaSource,
    )
}

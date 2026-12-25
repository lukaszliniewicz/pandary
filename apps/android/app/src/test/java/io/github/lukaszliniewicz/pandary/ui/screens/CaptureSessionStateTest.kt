package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CaptureProcessingTiming
import io.github.lukaszliniewicz.pandary.domain.CaptureRecord
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.ui.CaptureTarget
import java.io.File
import java.nio.file.Files
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CaptureSessionStateTest {
    @Test
    fun aRequestNeedsWords() {
        val photo = CaptureRecord(
            id = "capture",
            locationId = "location",
            locationBreadcrumb = "Home",
            mode = CaptureMode.Snap,
            title = "Photo",
            textNote = null,
            photoPaths = listOf("/front.jpg"),
            audioPath = null,
            quantity = null,
            createdAt = 1,
            syncState = SyncState.Pending,
            processingTiming = CaptureProcessingTiming.Request,
        )
        assertTrue(photo.asksWithoutWords())
        assertTrue(photo.copy(textNote = "  ").asksWithoutWords())
        assertFalse(photo.copy(textNote = "Put it in the attic").asksWithoutWords())
        assertFalse(photo.copy(audioPath = "/voice.m4a").asksWithoutWords())
        assertFalse(
            photo.copy(processingTiming = CaptureProcessingTiming.Later).asksWithoutWords(),
        )
    }

    @Test
    fun everyPresetKeepsTheLiveCameraAvailableForAnAmendableEvidenceSession() {
        assertTrue(CaptureMode.Snap.usesLiveCamera())
        assertTrue(CaptureMode.SnapAndSpeak.usesLiveCamera())
        assertTrue(CaptureMode.SnapAndWrite.usesLiveCamera())
        assertTrue(CaptureMode.Speak.usesLiveCamera())
        assertTrue(CaptureMode.Write.usesLiveCamera())
    }

    @Test
    fun labelsUseUserFacingEvidenceNames() {
        assertEquals("Photo", CaptureMode.Snap.cameraFirstLabel)
        assertEquals("Photo + voice", CaptureMode.SnapAndSpeak.cameraFirstLabel)
        assertEquals("Photo + note", CaptureMode.SnapAndWrite.cameraFirstLabel)
        assertEquals("Voice", CaptureMode.Speak.cameraFirstLabel)
    }

    @Test
    fun restoredTransientPhasesExplainThatUncommittedEvidenceWasDiscarded() {
        assertEquals(null, CaptureSessionPhase.Idle.interruptionNotice())
        assertTrue(CaptureSessionPhase.TakingPhoto.interruptionNotice()!!.contains("photo"))
        assertTrue(
            CaptureSessionPhase.AddingNote.interruptionNotice()!!.contains(
                "acknowledged photos remain",
            ),
        )
        assertTrue(
            CaptureSessionPhase.Recording.interruptionNotice()!!.contains(
                "acknowledged photos remain",
            ),
        )
    }

    @Test
    fun saveNormalizesAnIncompletePresetWithoutDeletingAcknowledgedEvidence() {
        assertEquals(
            CaptureMode.Snap,
            record(mode = CaptureMode.SnapAndWrite).withModeForAcknowledgedEvidence().mode,
        )
        assertEquals(
            CaptureMode.Snap,
            record(mode = CaptureMode.SnapAndSpeak).withModeForAcknowledgedEvidence().mode,
        )
        assertEquals(
            CaptureMode.SnapAndWrite,
            record(mode = CaptureMode.SnapAndSpeak, textNote = "Useful detail")
                .withModeForAcknowledgedEvidence().mode,
        )
        assertEquals(
            CaptureMode.SnapAndSpeak,
            record(
                mode = CaptureMode.SnapAndWrite,
                textNote = "Useful detail",
                audioPath = "/files/note.m4a",
            )
                .withModeForAcknowledgedEvidence().mode,
        )
    }

    @Test
    fun emptyVoiceIdentityIsRecoverableButNotFinalizableEvidence() {
        val emptyVoice = record(mode = CaptureMode.Speak).copy(photoPaths = emptyList())

        assertTrue(emptyVoice.isEmptyVoiceDraft())
        assertFalse(emptyVoice.copy(audioPath = "/files/note.m4a").isEmptyVoiceDraft())
        assertFalse(record(mode = CaptureMode.Snap).isEmptyVoiceDraft())
    }

    @Test
    fun emptyVoiceRecoveryExcludesTheDraftBackingTheLiveRecorder() {
        val emptyVoice = record(mode = CaptureMode.Speak).copy(
            id = "live-voice",
            photoPaths = emptyList(),
            audioPath = null,
        )

        assertFalse(emptyVoice.requiresEmptyVoiceDraftRecovery(liveVoiceCaptureId = "live-voice"))
        assertTrue(emptyVoice.requiresEmptyVoiceDraftRecovery(liveVoiceCaptureId = null))
        assertTrue(emptyVoice.requiresEmptyVoiceDraftRecovery(liveVoiceCaptureId = "another-draft"))
        assertFalse(
            emptyVoice.copy(audioPath = "/files/note.m4a")
                .requiresEmptyVoiceDraftRecovery(liveVoiceCaptureId = null),
        )
        assertFalse(
            record(mode = CaptureMode.Snap)
                .requiresEmptyVoiceDraftRecovery(liveVoiceCaptureId = null),
        )
    }

    @Test
    fun activeDraftSettingsAreAmendedOnThatDraft() {
        val original = record(mode = CaptureMode.Snap).copy(
            processingTiming = CaptureProcessingTiming.Now,
            quantity = 1,
        )

        val amended = original.withAmendedSessionSettings(
            processingTiming = CaptureProcessingTiming.Later,
            quantity = 3,
        )

        assertEquals(CaptureProcessingTiming.Later, amended.processingTiming)
        assertEquals(3, amended.quantity)
        assertEquals(CaptureProcessingTiming.Now, original.processingTiming)
        assertEquals(1, original.quantity)
    }

    @Test
    fun persistedVoiceAndPhotoAppendKeepVoiceEvidenceOnTheSameDraft() {
        val original = record(mode = CaptureMode.Snap)
        val withVoice = original.withPersistedVoice("/files/note.m4a")
        val withPhoto = withVoice.withAppendedPhoto("/files/photo-2.jpg")

        assertEquals(CaptureMode.SnapAndSpeak, withVoice.mode)
        assertEquals("/files/note.m4a", withVoice.audioPath)
        assertEquals(listOf("/files/photo.jpg", "/files/photo-2.jpg"), withPhoto.photoPaths)
        assertEquals("/files/note.m4a", withPhoto.audioPath)
        assertEquals(listOf("/files/photo.jpg"), original.photoPaths)
    }

    @Test
    fun individualRemovalPreservesOtherEvidenceAndNormalizesTheCaptureMode() {
        val original = record(CaptureMode.SnapAndSpeak, "useful note", "/files/voice.m4a")
            .copy(photoPaths = listOf("/files/one.jpg", "/files/two.jpg"))
        val noFirstPhoto = original.withoutEvidence(DraftEvidenceRemoval.Photo("/files/one.jpg"))
        assertEquals(listOf("/files/two.jpg"), noFirstPhoto.photoPaths)
        assertEquals(original.audioPath, noFirstPhoto.audioPath)
        assertEquals(original.textNote, noFirstPhoto.textNote)
        val noVoice = noFirstPhoto.withoutEvidence(DraftEvidenceRemoval.Voice)
        assertEquals(CaptureMode.SnapAndWrite, noVoice.mode)
        assertEquals(null, noVoice.audioPath)
        val onlyPhoto = noVoice.withoutEvidence(DraftEvidenceRemoval.Note)
        assertEquals(CaptureMode.Snap, onlyPhoto.mode)
        val empty = onlyPhoto.withoutEvidence(DraftEvidenceRemoval.Photo("/files/two.jpg"))
        assertFalse(empty.hasAcknowledgedEvidence())
        assertFalse(empty.isEmptyVoiceDraft())
        assertEquals("2 photos · Voice note · Text note", original.draftEvidenceSummary)
        assertEquals("1 photo", onlyPhoto.draftEvidenceSummary)
    }

    @Test
    fun addingAfterPhotoRemovalCannotOverwriteARetainedPhoto() {
        val directory = Files.createTempDirectory("pandary-photo-removal").toFile()
        try {
            val target =
                CaptureTarget(
                    "draft",
                    File(directory, "draft.jpg"),
                    File(directory, "draft.m4a"),
                    File(directory, "draft.ready"),
                )
            val first = target.newPhotoFile().apply { writeText("first") }
            val second = target.newPhotoFile().apply { writeText("retained") }
            assertTrue(target.deleteOwnedPhotoFile(first.path))
            val third = target.newPhotoFile().apply { writeText("new photo") }
            assertTrue(third != second)
            assertEquals("retained", second.readText())
            val otherCapture = File(directory, "other.jpg").apply { writeText("other capture") }
            assertFalse(target.deleteOwnedPhotoFile(otherCapture.path))
            assertEquals("other capture", otherCapture.readText())
        } finally {
            directory.deleteRecursively()
        }
    }

    @Test
    fun replacementVoiceAttemptKeepsOldAudioUntilTheNewPointerIsDurablyChosen() {
        val directory = Files.createTempDirectory("pandary-voice-replacement").toFile()
        try {
            val target = CaptureTarget(
                id = "draft",
                photoFile = File(directory, "draft.jpg"),
                audioFile = File(directory, "draft.m4a"),
                audioReadyMarker = File(directory, "draft.m4a.ready"),
            )
            target.audioFile.writeText("old voice")
            val original =
                record(mode = CaptureMode.SnapAndSpeak, audioPath = target.audioFile.absolutePath)

            val failedAttempt = target.newVoiceAttempt().also {
                it.audioFile.writeText("failed voice")
            }
            assertTrue(target.markVoiceAttemptReady(failedAttempt).isSuccess)
            assertTrue(target.discardVoiceAttempt(failedAttempt))
            assertEquals("old voice", target.audioFile.readText())
            assertEquals(target.audioFile.absolutePath, original.audioPath)
            assertFalse(failedAttempt.audioFile.exists())

            val successfulAttempt = target.newVoiceAttempt().also {
                it.audioFile.writeText("new voice")
            }
            assertTrue(target.markVoiceAttemptReady(successfulAttempt).isSuccess)
            val updated = original.withPersistedVoice(successfulAttempt.audioFile.absolutePath)

            // The draft pointer changes before cleanup of the previous durable audio file.
            assertEquals(successfulAttempt.audioFile.absolutePath, updated.audioPath)
            assertEquals("old voice", target.audioFile.readText())
            target.clearVoiceAttemptMarker(successfulAttempt)
            assertTrue(target.deleteOwnedAudioFile(requireNotNull(original.audioPath)))
            assertFalse(target.audioFile.exists())
            assertEquals("new voice", successfulAttempt.audioFile.readText())
            assertEquals(null, target.recoverableVoiceAttempt())
        } finally {
            directory.deleteRecursively()
        }
    }

    @Test
    fun markerProtectedReplacementCanRecoverWithoutTreatingTheOldPointerAsLost() {
        val existing = record(
            mode = CaptureMode.SnapAndSpeak,
            audioPath = "/files/old-voice.m4a",
        )

        assertEquals(null, existing.recoverableVoiceRetry(hasRecoverableAudio = true))
        assertEquals(
            RecoverableVoiceRetry.PhotoVoice,
            existing.recoverableVoiceRetry(
                hasRecoverableAudio = true,
                replacesPersistedAudio = true,
            ),
        )
    }

    @Test
    fun recoveredVoiceOnlyReplacementRetainsTheOldAudioUntilRetryPersistsTheNewPointer() {
        val directory = Files.createTempDirectory("pandary-recovered-voice-only").toFile()
        try {
            val target = CaptureTarget(
                id = "voice-draft",
                photoFile = File(directory, "voice-draft.jpg"),
                audioFile = File(directory, "voice-draft.m4a"),
                audioReadyMarker = File(directory, "voice-draft.m4a.ready"),
            )
            target.audioFile.writeText("previous voice")
            val oldDraft = record(
                mode = CaptureMode.Speak,
                audioPath = target.audioFile.absolutePath,
            ).copy(photoPaths = emptyList())
            val replacement = target.newVoiceAttempt().also {
                it.audioFile.writeText("replacement voice")
            }
            assertTrue(target.markVoiceAttemptReady(replacement).isSuccess)

            // Process-death recovery sees an explicitly marker-paired replacement but retains
            // the durable draft, including its previous audio pointer, for the retry.
            val recoveredAttempt = requireNotNull(target.recoverableVoiceAttempt())
            assertEquals(
                replacement.audioFile.absolutePath,
                recoveredAttempt.audioFile.absolutePath,
            )
            assertEquals(
                RecoverableVoiceRetry.VoiceOnly,
                oldDraft.recoverableVoiceRetry(
                    hasRecoverableAudio = true,
                    replacesPersistedAudio = true,
                ),
            )
            assertEquals(target.audioFile.absolutePath, oldDraft.audioPath)

            // A failed retry changes neither the durable pointer nor either audio file.
            assertEquals("previous voice", target.audioFile.readText())
            assertEquals("replacement voice", recoveredAttempt.audioFile.readText())
            assertEquals(
                recoveredAttempt.audioFile.absolutePath,
                target.recoverableVoiceAttempt()?.audioFile?.absolutePath,
            )

            // On success, persistence chooses the new pointer first. Cleanup happens only after
            // that acknowledgement and can remove only the old app-owned path.
            val transition = VoiceReplacementPersistence(
                existingDraft = oldDraft,
                replacementAudioPath = recoveredAttempt.audioFile.absolutePath,
            )
            assertEquals(
                recoveredAttempt.audioFile.absolutePath,
                transition.draftAfterPersistence.audioPath,
            )
            assertEquals(target.audioFile.absolutePath, transition.previousAudioPath)
            assertEquals("previous voice", target.audioFile.readText())
            target.clearVoiceAttemptMarker(recoveredAttempt)
            assertTrue(target.deleteOwnedAudioFile(requireNotNull(transition.previousAudioPath)))
            assertFalse(target.audioFile.exists())
            assertEquals("replacement voice", recoveredAttempt.audioFile.readText())
        } finally {
            directory.deleteRecursively()
        }
    }

    @Test
    fun evidenceModesAllowPhotoTextVoiceAndPreserveEveryAcknowledgedSource() {
        val photo = record(mode = CaptureMode.Snap)
        val withText = photo.copy(textNote = "Label says 1978").withModeForAcknowledgedEvidence()
        val withVoice = withText.withPersistedVoice("/files/note.m4a")
        val withAnotherPhoto = withVoice.withAppendedPhoto("/files/photo-2.jpg")

        assertTrue(photo.hasAcknowledgedEvidence())
        assertEquals(CaptureMode.SnapAndWrite, withText.mode)
        assertEquals(CaptureMode.SnapAndSpeak, withVoice.mode)
        assertEquals("Label says 1978", withVoice.textNote)
        assertEquals("/files/note.m4a", withVoice.audioPath)
        assertEquals(listOf("/files/photo.jpg", "/files/photo-2.jpg"), withAnotherPhoto.photoPaths)
        assertEquals("Label says 1978", withAnotherPhoto.textNote)
        assertEquals("/files/note.m4a", withAnotherPhoto.audioPath)
    }

    @Test
    fun noteOnlyAndVoiceOnlyEvidenceBecomeValidLegacyDraftModes() {
        val empty = record(mode = CaptureMode.Snap).copy(
            photoPaths = emptyList(),
            textNote = null,
            audioPath = null,
        )
        val noteOnly = empty.copy(
            textNote = "Grandpa's stamp album",
        ).withModeForAcknowledgedEvidence()
        val voiceOnly = empty.withPersistedVoice("/files/stamp-note.m4a")

        assertFalse(empty.hasAcknowledgedEvidence())
        assertTrue(noteOnly.hasAcknowledgedEvidence())
        assertTrue(voiceOnly.hasAcknowledgedEvidence())
        assertEquals(CaptureMode.Write, noteOnly.mode)
        assertEquals(CaptureMode.Speak, voiceOnly.mode)
        assertEquals("Grandpa's stamp album", noteOnly.textNote)
        assertEquals("/files/stamp-note.m4a", voiceOnly.audioPath)
    }

    @Test
    fun markerBackedAudioRecreatesTheCorrectVoiceRetryState() {
        val directory = Files.createTempDirectory("pandary-marker-retry").toFile()
        val target = CaptureTarget(
            id = "draft",
            photoFile = File(directory, "draft.jpg"),
            audioFile = File(directory, "draft.m4a"),
            audioReadyMarker = File(directory, "draft.audio-ready"),
        )
        target.audioFile.writeText("voice")

        assertTrue(target.markAudioReady().isSuccess)
        assertTrue(target.hasRecoverableAudio())
        assertEquals(
            RecoverableVoiceRetry.PhotoVoice,
            record(
                mode = CaptureMode.SnapAndSpeak,
            ).recoverableVoiceRetry(target.hasRecoverableAudio()),
        )
        assertEquals(
            RecoverableVoiceRetry.VoiceOnly,
            record(mode = CaptureMode.Speak)
                .copy(photoPaths = emptyList())
                .recoverableVoiceRetry(target.hasRecoverableAudio()),
        )
        assertEquals(
            null,
            record(
                mode = CaptureMode.SnapAndSpeak,
            ).recoverableVoiceRetry(hasRecoverableAudio = false),
        )
        assertEquals(
            null,
            record(mode = CaptureMode.SnapAndSpeak, audioPath = "/files/persisted.m4a")
                .recoverableVoiceRetry(hasRecoverableAudio = true),
        )
        target.clearAudioReadyMarker()
        assertFalse(target.hasRecoverableAudio())
        directory.deleteRecursively()
    }

    @Test
    fun voiceOnlyDraftIsPersistedWithoutAudioBeforeRecordingStarts() {
        val draft = voiceOnlyDraftBeforeRecording(
            captureId = "voice-draft",
            locationId = "place",
            processingTiming = CaptureProcessingTiming.Later,
            quantity = 2,
        )

        assertEquals("voice-draft", draft.id)
        assertEquals(CaptureMode.Speak, draft.mode)
        assertEquals(null, draft.audioPath)
        assertEquals(CaptureProcessingTiming.Later, draft.processingTiming)
        assertEquals(2, draft.quantity)
    }

    @Test
    fun failedVoiceOnlyStopCleansAttemptBeforeDiscardingEmptyDraftOnce() {
        val directory = Files.createTempDirectory("pandary-voice-stop-failure").toFile()
        try {
            val target = CaptureTarget(
                id = "voice-draft",
                photoFile = File(directory, "voice-draft.jpg"),
                audioFile = File(directory, "voice-draft.m4a"),
                audioReadyMarker = File(directory, "voice-draft.m4a.ready"),
            )
            val attempt = target.newVoiceAttempt().also {
                it.audioFile.writeText("failed recording")
            }
            val emptyDraft = record(mode = CaptureMode.Speak).copy(
                id = target.id,
                photoPaths = emptyList(),
                audioPath = null,
            )
            var discardCalls = 0
            var attemptWasRemovedBeforeDiscard = false

            cleanupVoiceOnlyStopFailure(
                target = target,
                attempt = attempt,
                draft = emptyDraft,
                discardEmptyDraft = {
                    discardCalls += 1
                    attemptWasRemovedBeforeDiscard = !attempt.audioFile.exists()
                },
            )

            assertEquals(1, discardCalls)
            assertTrue(attemptWasRemovedBeforeDiscard)
            assertFalse(attempt.audioFile.exists())
        } finally {
            directory.deleteRecursively()
        }
    }

    private fun record(mode: CaptureMode, textNote: String? = null, audioPath: String? = null) =
        CaptureRecord(
            id = "draft",
            locationId = "place",
            locationBreadcrumb = "Place",
            mode = mode,
            title = "Draft",
            textNote = textNote,
            photoPaths = listOf("/files/photo.jpg"),
            audioPath = audioPath,
            quantity = null,
            createdAt = 1L,
            syncState = SyncState.Pending,
        )
}

package io.github.lukaszliniewicz.pandary.data

import java.nio.file.Files
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CaptureFilesTest {
    @Test
    fun markerPairedVoiceAttemptIsProtectedOnlyForItsActiveDraft() {
        val root = Files.createTempDirectory("pandary-voice-attempt").toFile()
        try {
            val audio = root.resolve("audio").apply { mkdirs() }
            val activeAttempt = audio.resolve("active-voice-attempt.m4a").apply {
                writeText("new voice")
            }
            val marker = voiceAttemptMarkerFile(audio, "active").apply {
                writeText("${activeAttempt.name}\n")
            }
            val outside = root.resolve("outside.m4a").apply { writeText("keep") }
            voiceAttemptMarkerFile(audio, "invalid").writeText("../${outside.name}\n")

            val protected = recoverableVoiceAttemptPaths(audio, "active")

            assertEquals(setOf(activeAttempt.absolutePath, marker.absolutePath), protected)
            assertEquals(
                activeAttempt.canonicalFile,
                recoverableVoiceAttemptFile(audio, "active")?.canonicalFile,
            )
            assertTrue(recoverableVoiceAttemptPaths(audio, "inactive").isEmpty())
            assertEquals(null, recoverableVoiceAttemptFile(audio, "invalid"))
            assertTrue(outside.exists())
        } finally {
            root.deleteRecursively()
        }
    }

    @Test
    fun startupCleanupDeletesOnlyUnreferencedDirectCaptureFiles() {
        val root = Files.createTempDirectory("pandary-captures").toFile()
        try {
            val photos = root.resolve("photos").apply { mkdirs() }
            val audio = root.resolve("audio").apply { mkdirs() }
            val referencedPhoto = photos.resolve("kept.jpg").apply { writeText("kept") }
            val orphanPhoto = photos.resolve("orphan.jpg").apply { writeText("orphan") }
            val orphanAudio = audio.resolve("orphan.m4a").apply { writeText("orphan") }
            val nested = photos.resolve("nested").apply { mkdirs() }.resolve("not-ours.jpg")
                .apply { writeText("nested") }

            val deleted = deleteOrphanedCaptureFiles(
                directories = listOf(photos, audio),
                referencedPaths = setOf(referencedPhoto.absolutePath),
            )

            assertEquals(2, deleted)
            assertTrue(referencedPhoto.exists())
            assertFalse(orphanPhoto.exists())
            assertFalse(orphanAudio.exists())
            assertTrue(nested.exists())
        } finally {
            root.deleteRecursively()
        }
    }

    @Test
    fun discardedDraftCleanupDeletesOnlyExplicitDirectCapturePaths() {
        val root = Files.createTempDirectory("pandary-discarded-captures").toFile()
        try {
            val photos = root.resolve("photos").apply { mkdirs() }
            val audio = root.resolve("audio").apply { mkdirs() }
            val photo = photos.resolve("discard.jpg").apply { writeText("discard") }
            val note = audio.resolve("discard.m4a").apply { writeText("discard") }
            val nested = photos.resolve("nested").apply { mkdirs() }.resolve("keep.jpg")
                .apply { writeText("keep") }
            val outside = root.resolve("outside.jpg").apply { writeText("keep") }

            val deleted = deleteDirectCaptureFiles(
                directories = listOf(photos, audio),
                paths = listOf(
                    photo.absolutePath,
                    note.absolutePath,
                    nested.absolutePath,
                    outside.absolutePath,
                ),
            )

            assertEquals(2, deleted)
            assertFalse(photo.exists())
            assertFalse(note.exists())
            assertTrue(nested.exists())
            assertTrue(outside.exists())
        } finally {
            root.deleteRecursively()
        }
    }
}
